"""NPHIES (KSA CHI) settings, payer mapping, pluggable transport and FHIR message log.

Blueprints:
- `nphies` (/master/nphies, menu `nphies_setup`): facility NPHIES licence ID, mode (`Mock` / `Sandbox` /
  `Production`), endpoint URL and insurer NPHIES payer ID / VAT number mapping.
- `nphies_msg` (/insurance/nphies, menu `nphies_messages`): FHIR R4 bundle generation, CHI profile validation,
  message log and transport dispatch (`MockTransport` for local simulation/tests, `HttpTransport` when CHI
  onboarding credentials and URL are configured).
"""
import errno
import http.client
import json
import socket
import ssl
import urllib.error
import urllib.request
from datetime import datetime

from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for

from . import dbapi
from .db import audit, get_db
from .diagnostics import next_no
from .einvoice import vat_number_problem
from .errors import RuleError
from .modules import require, requires
from .nphies_fhir import (
    build_claim_bundle,
    build_communication_bundle,
    build_eligibility_bundle,
    build_poll_bundle,
    parse_response,
    validate_bundle,
)

nphies = Blueprint("nphies", __name__, url_prefix="/master/nphies")
nphies_msg = Blueprint("nphies_msg", __name__, url_prefix="/insurance/nphies")
elig = Blueprint("elig", __name__, url_prefix="/insurance/eligibility")

MODES = ["Mock", "Sandbox", "Production"]
ELIG_PURPOSES = ["benefits", "discovery", "validation"]
MSG_TYPES = ["Eligibility", "Preauth", "Claim", "Communication", "Reconciliation", "Poll"]
MSG_STATUSES = ["Draft", "Validated", "Sent", "Acknowledged", "Error"]


# ---------------- settings & payers ----------------

def settings(db):
    r = db.execute("SELECT * FROM nphies_settings WHERE id = 1").fetchone()
    return dict(r) if r else {"id": 1, "enabled": 0, "mode": "Mock", "timeout_sec": 20}


def payer_for(db, company):
    if not company:
        return None
    return db.execute("SELECT * FROM nphies_payers WHERE company = ? COLLATE NOCASE AND active = 1", (company.strip(),)).fetchone()


# ---------------- pluggable transport ----------------

class MockTransport:
    """Deterministic local NPHIES simulator used in Mock mode and automated tests."""

    def __init__(self, handler=None):
        self.handler = handler

    def send(self, bundle, st):
        if self.handler is not None:
            return self.handler(bundle, st)
        ok, issues = validate_bundle(bundle)
        now_iso = datetime.now().strftime("%Y-%m-%dT%H:%M:%S+03:00")
        hdr = (bundle.get("entry") or [{}])[0].get("resource") or {}
        req_id = bundle.get("id") or "req"
        if not ok:
            oo = {
                "resourceType": "OperationOutcome",
                "issue": [{"severity": "error", "code": "invalid", "diagnostics": msg} for msg in issues],
            }
            return {"ok": False, "http_status": 422, "outcome_code": "error",
                    "outcome_text": "; ".join(issues[:3])[:300], "response": oo}

        event = ((hdr.get("eventCoding") or {}).get("code")) or ""
        resp_res = None
        if event == "eligibility-request":
            elig = next((e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "CoverageEligibilityRequest"), {})
            cov = next((e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Coverage"), {})
            end_date = ((cov.get("period") or {}).get("end")) or ""
            today_iso = datetime.now().strftime("%Y-%m-%d")
            inforce = not (end_date and end_date < today_iso)
            disp = "Eligible (Mock CHI sandbox)" if inforce else f"Policy expired on {end_date} (Mock CHI sandbox)"
            resp_res = {
                "resourceType": "CoverageEligibilityResponse",
                "id": f"resp-{req_id[:8]}",
                "status": "active",
                "purpose": elig.get("purpose", ["benefits"]),
                "patient": elig.get("patient"),
                "created": now_iso,
                "insurer": elig.get("insurer"),
                "outcome": "complete",
                "disposition": disp,
                "insurance": [{
                    "coverage": (elig.get("insurance") or [{}])[0].get("coverage"),
                    "inforce": inforce,
                    "item": [{"category": {"coding": [{"code": "30", "display": "Medical Coverage"}]},
                              "name": "OP / IP / Pharmacy benefits active" if inforce else "Coverage inactive"}] if inforce else [],
                }],
            }
            outcome_text = disp
        elif event == "priorauth-request":
            claim = next((e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Claim"), {})
            tot_val = ((claim.get("total") or {}).get("value")) or 0
            cur = ((claim.get("total") or {}).get("currency")) or "SAR"
            ref = f"CHI-PA-{req_id[:8].upper()}"
            resp_res = {
                "resourceType": "ClaimResponse",
                "id": f"resp-{req_id[:8]}",
                "status": "active",
                "type": claim.get("type"),
                "use": "preauthorization",
                "patient": claim.get("patient"),
                "created": now_iso,
                "insurer": claim.get("insurer"),
                "requestor": claim.get("provider"),
                "outcome": "complete",
                "disposition": "Approved (Mock CHI)",
                "preAuthRef": ref,
                "preAuthPeriod": {"start": datetime.now().strftime("%Y-%m-%d")},
                "total": [{"category": {"coding": [{"code": "benefit"}]},
                           "amount": {"value": tot_val, "currency": cur}}],
            }
            outcome_text = resp_res["disposition"]
        elif event == "claim-request":
            claim = next((e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Claim"), {})
            tot_val = ((claim.get("total") or {}).get("value")) or 0
            cur = ((claim.get("total") or {}).get("currency")) or "SAR"
            resp_res = {
                "resourceType": "ClaimResponse",
                "id": f"resp-{req_id[:8]}",
                "status": "active",
                "type": claim.get("type"),
                "use": "claim",
                "patient": claim.get("patient"),
                "created": now_iso,
                "insurer": claim.get("insurer"),
                "requestor": claim.get("provider"),
                "outcome": "queued",
                "disposition": "Claim received for adjudication (Mock CHI)",
                "total": [{"category": {"coding": [{"code": "submitted"}]},
                           "amount": {"value": tot_val, "currency": cur}}],
            }
            outcome_text = resp_res["disposition"]
        elif event == "poll-request":
            task = next((e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Task"), {})
            inputs = {((i.get("type") or {}).get("coding") or [{}])[0].get("code"): i for i in task.get("input", [])}
            msg_kind = (inputs.get("include-message-type") or {}).get("valueCode") or "claim-response"
            ref_val = (inputs.get("reference") or {}).get("valueString") or req_id[:8].upper()
            if msg_kind == "payment-reconciliation":
                rem_ref = f"CHI-REM-{req_id[:8].upper()}"
                resp_res = {
                    "resourceType": "PaymentReconciliation",
                    "id": f"pr-{req_id[:8]}",
                    "status": "active",
                    "outcome": "complete",
                    "disposition": f"Payment reconciliation for {ref_val} (Mock CHI)",
                    "paymentDate": datetime.now().strftime("%Y-%m-%d"),
                    "paymentIdentifier": {"value": rem_ref},
                    "paymentAmount": {"value": 0, "currency": "SAR"},
                    "detail": [],
                }
                outcome_text = resp_res["disposition"]
            else:
                ref = f"CHI-PA-{req_id[:8].upper()}"
                resp_res = {
                    "resourceType": "ClaimResponse",
                    "id": f"resp-{req_id[:8]}",
                    "status": "active",
                    "use": "preauthorization",
                    "created": now_iso,
                    "outcome": "complete",
                    "disposition": "Approved on poll (Mock CHI)",
                    "preAuthRef": ref,
                }
                outcome_text = resp_res["disposition"]
        else:
            resp_res = {
                "resourceType": "OperationOutcome",
                "issue": [{"severity": "information", "code": "informational",
                           "diagnostics": "Acknowledged by Mock CHI sandbox"}],
            }
            outcome_text = "Acknowledged by Mock CHI sandbox"

        resp_bundle = {
            "resourceType": "Bundle",
            "id": f"resp-bundle-{req_id[:8]}",
            "type": "message",
            "timestamp": now_iso,
            "entry": [
                {"resource": {"resourceType": "MessageHeader", "id": f"hdr-{req_id[:8]}",
                              "eventCoding": hdr.get("eventCoding"),
                              "response": {"identifier": hdr.get("id"), "code": "ok"}}},
                {"resource": resp_res},
            ],
        }
        return {"ok": True, "http_status": 200, "outcome_code": "complete",
                "outcome_text": outcome_text[:300], "response": resp_bundle}


def endpoint_problem(url):
    """Why an endpoint URL is refused (None when fine): HTTPS only, and never a local / private / link-local host
    (no file: reads, no probing of the hospital network or cloud metadata from the server – SSRF)."""
    import ipaddress
    from urllib.parse import urlsplit
    try:
        u = urlsplit((url or "").strip())
    except ValueError:
        return "Enter a valid https:// address for the CHI endpoint."
    if u.scheme != "https" or not u.hostname:
        return "The CHI endpoint must be an https:// address."
    host = u.hostname.lower()
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        return "The CHI endpoint can't be a local address."
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
        return "The CHI endpoint can't be a private or local network address."
    return None


class HttpTransport:
    """HTTP transport for CHI NPHIES Sandbox / Production endpoints (no external dependencies)."""

    def send(self, bundle, st):
        url = (st.get("endpoint_url") or "").strip()
        if not url:
            return {"ok": False, "http_status": None, "outcome_code": "error",
                    "outcome_text": "NPHIES endpoint URL is not configured (Master → NPHIES).", "response": None, "fate": "not_sent"}
        why = endpoint_problem(url)
        if why:
            return {"ok": False, "http_status": None, "outcome_code": "error", "outcome_text": why, "response": None,
                    "fate": "not_sent"}
        timeout = int(st.get("timeout_sec") or 20)
        body = json.dumps(bundle).encode("utf-8")
        req = urllib.request.Request(
            url, data=body, method="POST",
            headers={"Content-Type": "application/fhir+json", "Accept": "application/fhir+json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                data = json.loads(raw) if raw.strip() else {}
                parsed = parse_response(data)
                ok = 200 <= resp.status < 300 and parsed["outcome"] != "error"
                return {"ok": ok, "http_status": resp.status, "outcome_code": parsed["outcome"],
                        "outcome_text": parsed["disposition"][:300], "response": data}
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", errors="replace") if e.fp else ""
            try:
                data = json.loads(raw) if raw.strip() else None
            except ValueError:
                data = {"raw": raw[:1000]}
            parsed = parse_response(data) if isinstance(data, dict) else {"disposition": f"HTTP {e.code}"}
            return {"ok": False, "http_status": e.code, "outcome_code": "error",
                    "outcome_text": (parsed.get("disposition") or f"HTTP {e.code}")[:300], "response": data}
        except (urllib.error.URLError, http.client.HTTPException, ValueError, OSError) as e:
            return {"ok": False, "http_status": None, "outcome_code": "error",
                    "outcome_text": f"Connection error: {str(e)[:250]}", "response": None,
                    "fate": "not_sent" if _never_connected(e) else "no_answer"}


def _never_connected(e):
    """Certain that nothing left this server: no address, refused, no route or a certificate that isn't valid. A time-out isn't:
    the payer may have the message."""
    why = getattr(e, "reason", e)
    return isinstance(why, (socket.gaierror, ConnectionRefusedError, ssl.SSLCertVerificationError)) or (
        isinstance(why, OSError) and why.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN))


# What the payer's decision on each kind of message looks like. Anything else is not a decision and changes no record.
DECISIONS = {"Eligibility": ("CoverageEligibilityResponse",), "Preauth": ("ClaimResponse",), "Claim": ("ClaimResponse",),
             "Poll": ("ClaimResponse",), "Reconciliation": ("PaymentReconciliation", "ClaimResponse")}
FATES = ("not_sent", "refused", "no_answer", "nothing_new")  # kept in nphies_messages.outcome_code


def fate_of(msg_type, res):
    """None when the payer answered, else what happened to the message: `not_sent` (it never arrived), `refused` (NPHIES didn't accept
    it, the payer never saw it), `no_answer` (the payer may have it), `nothing_new` (asked, but the payer hasn't decided)."""
    if res.get("fate"):
        return res["fate"]
    resp, code = res.get("response"), res.get("http_status") or 0
    parsed = parse_response(resp) if isinstance(resp, dict) else {}
    if parsed.get("resource_type") in DECISIONS.get(msg_type, ()):
        return None
    if code == 429:
        return "not_sent"
    if code == 408 or code >= 500:
        return "no_answer"
    if parsed.get("outcome") == "error" or 400 <= code < 500:
        return "refused"
    if isinstance(resp, dict) and resp.get("resourceType") in ("Bundle", "OperationOutcome"):
        if msg_type == "Communication":
            return None
        if msg_type in ("Poll", "Reconciliation"):
            return "nothing_new"
    return "no_answer"


def get_transport(st, override=None):
    if override is not None:
        return override
    if (st.get("mode") or "Mock") == "Mock":
        return MockTransport()
    return HttpTransport()


# ---------------- message builders & dispatch ----------------

def record_message(db, msg_type, bundle_id, bundle, payer_id=None, patient_id=None,
                   encounter_id=None, preauth_id=None, claim_id=None):
    """Validate an outbound FHIR Bundle and insert a row in `nphies_messages`. Caller commits."""
    ok, issues = validate_bundle(bundle)
    status = "Validated" if ok else "Error"
    outcome_code = "ok" if ok else "validation"
    outcome_text = "Passed CHI profile validation" if ok else "; ".join(issues)[:300]
    mno = next_no(db, "nphies_messages", "message_no", "NPH")
    uid = g.user["id"] if g.get("user") else None
    mid = db.execute(
        """INSERT INTO nphies_messages
           (message_no, bundle_id, msg_type, direction, patient_id, encounter_id, preauth_id, claim_id,
            payer_id, status, outcome_code, outcome_text, request_json, created_by)
           VALUES (?, ?, ?, 'Outbound', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (mno, bundle_id, msg_type, patient_id, encounter_id, preauth_id, claim_id,
         payer_id, status, outcome_code, outcome_text, json.dumps(bundle, indent=2), uid),
    ).lastrowid
    audit("nphies_build", "nphies_message", mid, f"{msg_type} {status}")
    return mid, ok, issues


def _give_up_after(st):
    """Seconds after which a message without an answer is no longer on its way."""
    return int(st.get("timeout_sec") or 20) + 60


def being_sent(db, m, st=None):
    """The message left less than a minute after the time limit ago: its answer may still come."""
    if m["status"] != "Sent" or not m["sent_at"] or m["outcome_code"]:  # with an outcome the call is over
        return False
    age = (datetime.now() - datetime.fromisoformat(m["sent_at"])).total_seconds()
    return age < _give_up_after(st or settings(db))


def refuse_unanswered(db, msg_type, preauth_id=None, claim_id=None):
    """The payer may already have the last message of this kind: a second one could be a second claim. The user decides on the
    message's page (57d-4 rule 7: never repeated automatically)."""
    col, rid = ("preauth_id", preauth_id) if preauth_id else ("claim_id", claim_id)
    m = db.execute(f"SELECT id, message_no FROM nphies_messages WHERE {col} = ? AND msg_type = ? AND status = 'Sent' ORDER BY id DESC LIMIT 1",
                   (rid, msg_type)).fetchone()
    if m:
        raise RuleError(f"{m['message_no']} was sent and has no answer yet. Send that message again instead of starting a new one.",
                        back=url_for("nphies_msg.view", mid=m["id"]) if request else None)


def send_message(db, mid, transport=None):
    """Send a logged NPHIES message and save the answer. **Commits**: what the caller has written so far is saved together with
    the mark "Sent" before the call, so nobody waits for the payer (57d-4 rule 7). Afterwards the answer is saved and a new write
    transaction is open: read again what you are about to change. A message that stays "Sent" has no answer; the user can send
    the same message again from its page."""
    m = db.execute("SELECT * FROM nphies_messages WHERE id = ?", (mid,)).fetchone()
    if m is None:
        abort(404)
    st = settings(db)
    back = url_for("nphies_msg.view", mid=mid) if request else None
    if not st.get("enabled"):
        raise RuleError("NPHIES is switched off (enable it under Master → NPHIES first).", back=back)
    if being_sent(db, m, st):
        raise RuleError(f"{m['message_no']} is being sent right now. Wait for the answer, then reload the page.", back=back)
    bundle = json.loads(m["request_json"])
    ok_val, issues = validate_bundle(bundle)
    if not ok_val:
        raise RuleError("Fix profile validation issues before sending: " + issues[0], back=back)
    tr = get_transport(st, override=transport)
    db.execute("""UPDATE nphies_messages SET status = 'Sent', sent_at = datetime('now', 'localtime'), http_status = NULL,
                  outcome_code = NULL, outcome_text = NULL, response_json = NULL WHERE id = ?""", (mid,))
    db.commit()
    dbapi.outside_call(db)
    res = tr.send(bundle, st)
    fate = fate_of(m["msg_type"], res)
    if fate == "no_answer" and m["msg_type"] != "Eligibility":  # asking twice about the cover does no harm, a second claim does
        new_status = "Sent"
    elif fate in (None, "nothing_new"):
        new_status = "Acknowledged" if res["ok"] or fate else "Error"
    else:
        new_status = "Error"
    res["fate"] = fate
    resp_txt = json.dumps(res["response"], indent=2) if res.get("response") is not None else None
    for attempt in (1, 2, 3):  # the answer is worth waiting for: only storing it is repeated, never the call
        try:
            db.begin_write()
            db.execute(
                """UPDATE nphies_messages
                   SET status = ?, http_status = ?, outcome_code = ?, outcome_text = ?, response_json = ? WHERE id = ?""",
                (new_status, res.get("http_status"), fate or res.get("outcome_code"), (res.get("outcome_text") or "")[:300] or None,
                 resp_txt, mid))
            audit("nphies_send", "nphies_message", mid, f"{fate or new_status} ({res.get('http_status') or '-'})")
            db.commit()  # by itself: a rule that refuses the next step must not take the answer with it
            db.begin_write()
            break
        except dbapi.OperationalError as e:
            db.rollback()
            if attempt == 3 or not dbapi.is_busy(e):
                raise
    return new_status, res


def _need_decision(res, number, mid, back=None):
    """Go on only with the payer's decision. The message and what happened to it are saved; the record stays as it is."""
    page = url_for("nphies_msg.view", mid=mid) if request else None
    if res["fate"] == "not_sent":
        raise RuleError(f"The message for {number} did not reach NPHIES. Nothing was changed; try again later.", back=page)
    if res["fate"] == "refused":
        raise RuleError(f"NPHIES did not accept the message for {number}, so the payer has not seen it. Nothing was changed; correct it "
                        "and send it again.", back=page)
    if res["fate"] == "no_answer":
        raise RuleError(f"NPHIES gave no usable answer for {number}: the payer may have received it. Nothing was changed; send this "
                        "message again.", back=page)
    if res["fate"] == "nothing_new":
        raise RuleError(f"The payer has not answered {number} yet. Nothing was changed; ask again later.", back=back or page)


def _changed_meanwhile(db, entity, rid, number, mid):
    """Someone changed the record while the payer was answering: their change stays, the answer is on the message."""
    audit("nphies_not_applied", entity, rid, f"message {mid}")
    db.commit()
    raise RuleError(f"{number} was changed by someone else while NPHIES was answering. The answer is saved on this message but was not "
                    "applied: compare them and enter it by hand if needed.",
                    back=url_for("nphies_msg.view", mid=mid) if request else None)


def _dx_from_text(db, raw_text):
    """Fallback parser for diagnoses stored as text (`J06.9 Acute URI; ...`)."""
    from .codesets import diagnosis_system
    sys_name = diagnosis_system(db)
    out = []
    for part in (raw_text or "").split(";"):
        p = part.strip()
        if not p:
            continue
        bits = p.split(None, 1)
        code = bits[0][:20]
        desc = bits[1] if len(bits) > 1 else p
        out.append({"code": code, "code_system": sys_name, "description": desc})
    return out


def _encounter_diagnoses(db, enc_ids):
    if not enc_ids:
        return []
    marks = ",".join("?" * len(enc_ids))
    return [dict(r) for r in db.execute(
        f"""SELECT code, code_system, description FROM encounter_diagnoses
            WHERE encounter_id IN ({marks}) GROUP BY code, code_system, description
            ORDER BY MAX(CASE WHEN dx_type = 'Primary' THEN 1 ELSE 0 END) DESC, MIN(sort_order), MIN(id)""",
        enc_ids,
    ).fetchall()]


def build_for_preauth(db, paid):
    """Build & validate a Prior Authorization FHIR bundle for `insurance_preauths.id = paid`."""
    from .insurance import get_preauth
    pa = get_preauth(paid)
    st = settings(db)
    pol = db.execute("SELECT * FROM patient_insurance WHERE id = ?", (pa["insurance_id"],)).fetchone()
    pat = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pa["patient_id"],)).fetchone()
    if pol is None or pat is None:
        abort(404)
    payer = payer_for(db, pa["ins_company"])
    enc = db.execute("SELECT * FROM encounters WHERE id = ?", (pa["encounter_id"],)).fetchone() if pa["encounter_id"] else None
    dxs = _encounter_diagnoses(db, [pa["encounter_id"]]) if pa["encounter_id"] else []
    if not dxs:
        dxs = _dx_from_text(db, pa["diagnosis"])
    items = []
    if pa["ot_request_id"]:
        for raw in json.loads(pa["items_json"] or "[]"):
            items.append({"description": raw.get("description") or "Surgery",
                          "qty": 1, "rate": raw.get("amount", 0), "amount": raw.get("amount", 0),
                          "code_system": "SBS" if raw.get("sbs_code") else None,
                          "item_code": raw.get("sbs_code")})
        if not any(x.get("item_code") for x in items):
            procs = db.execute(
                """SELECT p.name AS service_name, s.sbs_code FROM ot_request_procedures p
                   LEFT JOIN services s ON s.id = p.service_id WHERE p.request_id = ? ORDER BY p.id""",
                (pa["ot_request_id"],),
            ).fetchall()
            if procs and items and procs[0]["sbs_code"]:
                items[0]["code_system"], items[0]["item_code"] = "SBS", procs[0]["sbs_code"]
    elif pa["encounter_id"]:
        for o in db.execute(
                """SELECT o.service_name, o.qty, o.rate, o.amount, o.ordered_at, s.sbs_code
                   FROM service_orders o LEFT JOIN services s ON s.id = o.service_id
                   WHERE o.encounter_id = ? AND o.status != 'Cancelled' ORDER BY o.id""",
                (pa["encounter_id"],)).fetchall():
            items.append({"description": o["service_name"], "qty": o["qty"], "rate": o["rate"], "amount": o["amount"],
                          "service_date": (o["ordered_at"] or "")[:10],
                          "code_system": "SBS" if o["sbs_code"] else None, "item_code": o["sbs_code"]})
    if not items:
        for raw in json.loads(pa["items_json"] or "[]"):
            items.append({"description": raw.get("description") or pa["source_type"], "qty": 1,
                          "rate": raw.get("amount", 0), "amount": raw.get("amount", 0),
                          "code_system": "SBS" if raw.get("sbs_code") else None, "item_code": raw.get("sbs_code")})
    if not items:
        items = [{"description": pa["summary"] or pa["diagnosis"], "qty": 1,
                  "rate": pa["requested_amount"], "amount": pa["requested_amount"]}]
    doctor_id = enc["doctor_id"] if enc else None
    if not doctor_id and pa["ot_request_id"]:
        ot = db.execute("SELECT surgeon_id FROM ot_requests WHERE id = ?", (pa["ot_request_id"],)).fetchone()
        doctor_id = ot["surgeon_id"] if ot else None
    bid, bundle = build_claim_bundle(
        db, st, payer, pat, pol, items, dxs, use="preauthorization",
        ref_no=pa["preauth_no"], doctor_id=doctor_id, encounter=enc, notes=pa["clinical_summary"],
    )
    return record_message(
        db, "Preauth", bid, bundle, payer_id=payer["payer_id"] if payer else None,
        patient_id=pat["id"], encounter_id=pa["encounter_id"], preauth_id=pa["id"],
    )


def build_for_claim(db, cid):
    """Build & validate a Claim FHIR bundle for `insurance_claims.id = cid`."""
    from .insurance import get_claim
    c = get_claim(cid)
    st = settings(db)
    pol = db.execute("SELECT * FROM patient_insurance WHERE id = ?", (c["insurance_id"],)).fetchone()
    pat = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (c["patient_id"],)).fetchone()
    if pol is None or pat is None:
        abort(404)
    payer = payer_for(db, c["ins_company"])
    cbills = db.execute("SELECT bill_id FROM insurance_claim_bills WHERE claim_id = ? ORDER BY id", (cid,)).fetchall()
    bill_ids = [r["bill_id"] for r in cbills]
    marks = ",".join("?" * len(bill_ids))
    bill_rows = db.execute(f"SELECT id, encounter_id, bill_at FROM bills WHERE id IN ({marks}) ORDER BY id",
                           bill_ids).fetchall() if bill_ids else []
    enc_ids = list(dict.fromkeys(b["encounter_id"] for b in bill_rows if b["encounter_id"]))
    enc = db.execute("SELECT * FROM encounters WHERE id = ?", (enc_ids[0],)).fetchone() if enc_ids else None
    dxs = _encounter_diagnoses(db, enc_ids)
    if not dxs:
        dxs = _dx_from_text(db, c["diagnosis_codes"])
    items = []
    if bill_ids:
        for bi in db.execute(
                f"""SELECT bi.*, b.bill_at, b.patient_share, b.gross, sv.loinc_code FROM bill_items bi
                    JOIN bills b ON b.id = bi.bill_id
                    LEFT JOIN service_orders so ON so.id = bi.order_id
                    LEFT JOIN services sv ON sv.id = so.service_id
                    WHERE bi.bill_id IN ({marks}) ORDER BY bi.id""", bill_ids).fetchall():
            share = round((bi["patient_share"] or 0) * (bi["amount"] or 0) / bi["gross"], 2) if bi["gross"] else 0
            items.append({
                "description": bi["description"], "qty": bi["qty"], "rate": bi["rate"], "amount": bi["amount"],
                "code_system": bi["code_system"], "item_code": bi["item_code"], "loinc_code": bi["loinc_code"],
                "service_date": (bi["bill_at"] or "")[:10], "patient_share": share,
            })
    bid, bundle = build_claim_bundle(
        db, st, payer, pat, pol, items, dxs, use="claim",
        ref_no=c["claim_no"], doctor_id=enc["doctor_id"] if enc else None,
        encounter=enc, preauth_ref=c["approval_no"], notes=c["clinical_notes"],
    )
    return record_message(
        db, "Claim", bid, bundle, payer_id=payer["payer_id"] if payer else None,
        patient_id=pat["id"], encounter_id=enc["id"] if enc else None, claim_id=c["id"],
    )


# ---------------- Master → NPHIES routes ----------------

@nphies.route("/", methods=("GET", "POST"))
@requires("nphies_setup", "view")
def settings_view():
    db = get_db()
    st = settings(db)
    pid = request.args.get("pid", type=int)
    current_payer = db.execute("SELECT * FROM nphies_payers WHERE id = ?", (pid,)).fetchone() if pid else None
    if pid and current_payer is None:
        abort(404)
    if request.method == "POST":
        require("nphies_setup", "edit")
        f = request.form
        mode = f.get("mode") or "Mock"
        if mode not in MODES:
            raise RuleError("Choose a valid NPHIES mode.", back=url_for("nphies.settings_view"))
        timeout = f.get("timeout_sec", 20, type=int) or 20
        if not 5 <= timeout <= 120:
            raise RuleError("Timeout must be 5 to 120 seconds.", back=url_for("nphies.settings_view"))
        d = {
            "enabled": 1 if f.get("enabled") else 0,
            "mode": mode,
            "provider_name": " ".join(f.get("provider_name", "").split())[:150] or None,
            "provider_id": " ".join(f.get("provider_id", "").split())[:60] or None,
            "chi_id": " ".join(f.get("chi_id", "").split())[:60] or None,
            "endpoint_url": f.get("endpoint_url", "").strip()[:250] or None,
            "timeout_sec": timeout,
        }
        if d["enabled"] and (not d["provider_name"] or not d["provider_id"]):
            raise RuleError("To enable NPHIES, enter the Provider name and NPHIES provider licence ID.",
                            back=url_for("nphies.settings_view"))
        if d["mode"] != "Mock" and not d["endpoint_url"]:
            raise RuleError("Enter the CHI endpoint URL for Sandbox or Production mode.",
                            back=url_for("nphies.settings_view"))
        if d["endpoint_url"] and endpoint_problem(d["endpoint_url"]):
            raise RuleError(endpoint_problem(d["endpoint_url"]), back=url_for("nphies.settings_view"))
        cols = list(d)
        db.execute(f"""INSERT INTO nphies_settings (id, {', '.join(cols)}, updated_at, updated_by)
                       VALUES (1, {', '.join('?' * len(cols))}, datetime('now', 'localtime'), ?)
                       ON CONFLICT(id) DO UPDATE SET {', '.join(c + ' = excluded.' + c for c in cols)},
                       updated_at = excluded.updated_at, updated_by = excluded.updated_by""",
                   [*d.values(), g.user["id"]])
        audit("nphies_settings", "nphies_settings", 1, f"{d['mode']} ({'on' if d['enabled'] else 'off'})")
        db.commit()
        flash("NPHIES settings saved.", "success")
        return redirect(url_for("nphies.settings_view"))

    from .fields import lookups
    payers = db.execute("SELECT * FROM nphies_payers ORDER BY active DESC, company").fetchall()
    mapped_companies = {p["company"].lower() for p in payers}
    unmapped = [co for co in lookups().get("insurance_company", []) if co.lower() not in mapped_companies]
    return render_template("master/nphies.html", st=st, modes=MODES, payers=payers,
                           current_payer=current_payer or {"active": 1}, pid=pid,
                           companies=lookups().get("insurance_company", []), unmapped=unmapped)


@nphies.route("/payers", methods=("POST",))
@nphies.route("/payers/<int:pid>", methods=("POST",))
@requires("nphies_setup", "edit")
def payer_save(pid=None):
    db = get_db()
    if pid and not db.execute("SELECT 1 FROM nphies_payers WHERE id = ?", (pid,)).fetchone():
        abort(404)
    f = request.form
    back = url_for("nphies.settings_view", pid=pid) if pid else url_for("nphies.settings_view")
    company = " ".join(f.get("company", "").split())[:120]
    payer_id = " ".join(f.get("payer_id", "").split())[:60]
    payer_name = " ".join(f.get("payer_name", "").split())[:150] or None
    vat = "".join(f.get("vat_number", "").split())[:20] or None
    address = " ".join(f.get("address", "").split())[:200] or None
    active = 1 if f.get("active") else 0
    if not company or not payer_id:
        raise RuleError("Insurance company and NPHIES payer ID are required.", back=back)
    if vat and vat_number_problem(vat):
        raise RuleError(vat_number_problem(vat), back=back)
    dup = db.execute("SELECT id FROM nphies_payers WHERE company = ? COLLATE NOCASE AND id != ?",
                     (company, pid or 0)).fetchone()
    if dup:
        raise RuleError(f"{company} already has a NPHIES payer mapping.", back=back)
    if pid:
        db.execute("""UPDATE nphies_payers SET company = ?, payer_id = ?, payer_name = ?, vat_number = ?, address = ?,
                      active = ? WHERE id = ?""", (company, payer_id, payer_name, vat, address, active, pid))
        audit("update", "nphies_payer", pid, f"{company} -> {payer_id}")
    else:
        pid = db.execute("""INSERT INTO nphies_payers (company, payer_id, payer_name, vat_number, address, active, created_by)
                            VALUES (?, ?, ?, ?, ?, ?, ?)""",
                         (company, payer_id, payer_name, vat, address, active, g.user["id"])).lastrowid
        audit("create", "nphies_payer", pid, f"{company} -> {payer_id}")
    db.commit()
    flash(f"NPHIES payer mapping saved for {company}.", "success")
    return redirect(url_for("nphies.settings_view"))


# ---------------- Insurance & Claims → NPHIES Messages routes ----------------

@nphies_msg.route("/")
@requires("nphies_messages", "view")
def index():
    db = get_db()
    mtype = request.args.get("type", "")
    status = request.args.get("status", "")
    q = request.args.get("q", "").strip()
    where, params = ["1 = 1"], []
    if mtype in MSG_TYPES:
        where.append("m.msg_type = ?")
        params.append(mtype)
    if status in MSG_STATUSES:
        where.append("m.status = ?")
        params.append(status)
    if q:
        where.append("(m.message_no LIKE ? OR COALESCE(p.mrn, '') LIKE ? OR COALESCE(p.full_name, '') LIKE ? OR COALESCE(m.payer_id, '') LIKE ?)")
        params += [f"%{q}%"] * 4
    rows = db.execute(
        f"""SELECT m.*, p.mrn, p.full_name AS patient_name, pa.preauth_no, cl.claim_no
            FROM nphies_messages m
            LEFT JOIN patients p ON p.id = m.patient_id
            LEFT JOIN insurance_preauths pa ON pa.id = m.preauth_id
            LEFT JOIN insurance_claims cl ON cl.id = m.claim_id
            WHERE {' AND '.join(where)} ORDER BY m.id DESC LIMIT 200""", params).fetchall()
    return render_template("insurance/nphies_messages.html", rows=rows, st=settings(db),
                           mtype=mtype, status=status, q=q, types=MSG_TYPES, statuses=MSG_STATUSES)


@nphies_msg.route("/<int:mid>")
@requires("nphies_messages", "view")
def view(mid):
    db = get_db()
    m = db.execute(
        """SELECT m.*, p.mrn, p.full_name AS patient_name, pa.preauth_no, cl.claim_no, u.full_name AS created_by_name
           FROM nphies_messages m
           LEFT JOIN patients p ON p.id = m.patient_id
           LEFT JOIN insurance_preauths pa ON pa.id = m.preauth_id
           LEFT JOIN insurance_claims cl ON cl.id = m.claim_id
           LEFT JOIN users u ON u.id = m.created_by
           WHERE m.id = ?""", (mid,)).fetchone()
    if m is None:
        abort(404)
    bundle = json.loads(m["request_json"])
    ok_val, issues = validate_bundle(bundle)
    st = settings(db)
    return render_template("insurance/nphies_view.html", m=m, st=st, ok_val=ok_val, issues=issues, waiting=being_sent(db, m, st))


@nphies_msg.route("/<int:mid>/json")
@requires("nphies_messages", "view")
def download_json(mid):
    db = get_db()
    m = db.execute("SELECT message_no, request_json FROM nphies_messages WHERE id = ?", (mid,)).fetchone()
    if m is None:
        abort(404)
    return Response(m["request_json"], mimetype="application/fhir+json",
                    headers={"Content-Disposition": f"attachment; filename={m['message_no']}.json"})


@nphies_msg.route("/preauth/<int:paid>/build", methods=("POST",))
@requires("nphies_messages", "create")
def preauth_build(paid):
    db = get_db()
    mid, ok, issues = build_for_preauth(db, paid)
    db.commit()
    if ok:
        flash("NPHIES Prior Authorization FHIR bundle generated and validated.", "success")
    else:
        flash(f"FHIR bundle generated with {len(issues)} validation issue(s): {issues[0]}", "warning")
    return redirect(url_for("nphies_msg.view", mid=mid))


@nphies_msg.route("/claim/<int:cid>/build", methods=("POST",))
@requires("nphies_messages", "create")
def claim_build(cid):
    db = get_db()
    mid, ok, issues = build_for_claim(db, cid)
    db.commit()
    if ok:
        flash("NPHIES Claim FHIR bundle generated and validated.", "success")
    else:
        flash(f"FHIR bundle generated with {len(issues)} validation issue(s): {issues[0]}", "warning")
    return redirect(url_for("nphies_msg.view", mid=mid))


@nphies_msg.route("/<int:mid>/send", methods=("POST",))
@requires("nphies_messages", "edit")
def send(mid):
    db = get_db()
    new_status, res = resend(db, mid)
    db.commit()
    if new_status == "Acknowledged":
        flash(f"NPHIES message acknowledged: {res.get('outcome_text')}", "success")
    else:
        flash(f"NPHIES error: {res.get('outcome_text')}", "error")
    return redirect(url_for("nphies_msg.view", mid=mid))


# ---------------- Phase 51: Eligibility, Pre-auth & Claim Transactions ----------------

def eligibilities_for(db, pid, eid=None, limit=10):
    """Recent NPHIES eligibility checks for a patient (optionally filtered to an encounter)."""
    where, params = ["el.patient_id = ?"], [pid]
    if eid:
        where.append("el.encounter_id = ?")
        params.append(eid)
    return db.execute(
        f"""SELECT el.*, u.full_name AS checked_by_name, m.message_no
            FROM insurance_eligibilities el
            LEFT JOIN users u ON u.id = el.checked_by
            LEFT JOIN nphies_messages m ON m.id = el.message_id
            WHERE {' AND '.join(where)} ORDER BY el.id DESC LIMIT ?""",
        [*params, limit],
    ).fetchall()


def check_eligibility(db, pid, ins_id, eid=None, purpose="benefits", transport=None, back=None):
    """Run a NPHIES CoverageEligibilityRequest for a patient's policy. Commits before the call (`send_message`); the caller
    commits the result."""
    if purpose not in ELIG_PURPOSES:
        purpose = "benefits"
    st = settings(db)
    if not st.get("enabled"):
        raise RuleError("NPHIES is switched off (enable it under Master → NPHIES first).", back=back)
    pat = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone()
    pol = db.execute("SELECT * FROM patient_insurance WHERE id = ? AND patient_id = ? AND deleted = 0",
                     (ins_id, pid)).fetchone() if ins_id else None
    if pat is None or pol is None:
        raise RuleError("Choose a valid insurance policy of this patient.", back=back)
    enc = db.execute("SELECT * FROM encounters WHERE id = ? AND patient_id = ?", (eid, pid)).fetchone() if eid else None
    payer = payer_for(db, pol["ins_company"])
    bid, bundle = build_eligibility_bundle(db, st, payer, pat, pol, encounter=enc, purpose=purpose)
    mid, ok_val, issues = record_message(
        db, "Eligibility", bid, bundle, payer_id=payer["payer_id"] if payer else None,
        patient_id=pid, encounter_id=eid,
    )
    elg_no = next_no(db, "insurance_eligibilities", "eligibility_no", "ELG")
    uid = g.user["id"] if g.get("user") else None
    if not ok_val:
        elgid = db.execute(
            """INSERT INTO insurance_eligibilities
               (eligibility_no, patient_id, insurance_id, encounter_id, ins_company, ins_policy_number,
                purpose, status, benefit_summary, message_id, checked_by)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'Error', ?, ?, ?)""",
            (elg_no, pid, pol["id"], eid, pol["ins_company"] or "Insurance",
             pol["ins_policy_number"] or "—", purpose, "; ".join(issues)[:400], mid, uid),
        ).lastrowid
        audit("eligibility_error", "insurance_eligibility", elgid, issues[0][:200])
        return elgid, "Error", "; ".join(issues[:2])

    elgid = db.execute(
        """INSERT INTO insurance_eligibilities
           (eligibility_no, patient_id, insurance_id, encounter_id, ins_company, ins_policy_number,
            purpose, status, response_ref, message_id, checked_by)
           VALUES (?, ?, ?, ?, ?, ?, ?, 'Pending', ?, ?, ?)""",
        (elg_no, pid, pol["id"], eid, pol["ins_company"] or "Insurance",
         pol["ins_policy_number"] or "—", purpose, bid, mid, uid),
    ).lastrowid
    new_msg_st, res = send_message(db, mid, transport=transport)
    return (elgid, *_apply_eligibility(db, elgid, new_msg_st, res))


def _apply_eligibility(db, elgid, new_msg_st, res):
    parsed = parse_response(res["response"]) if res.get("response") and not res.get("fate") else {"outcome": "error", "disposition": res.get("outcome_text") or "Error"}
    if new_msg_st != "Acknowledged" or parsed["outcome"] == "error":
        elg_status, inforce = "Error", None
        summary = (parsed.get("disposition") or res.get("outcome_text") or "Eligibility check failed")[:400]
    else:
        inforce = 1 if parsed.get("inforce") else 0
        elg_status = "Eligible" if inforce else "Ineligible"
        summary = (parsed.get("benefit_summary") or parsed.get("disposition") or elg_status)[:400]
    db.execute("UPDATE insurance_eligibilities SET status = ?, inforce = ?, benefit_summary = ? WHERE id = ?",
               (elg_status, inforce, summary, elgid))
    audit("eligibility_check", "insurance_eligibility", elgid, f"{elg_status}: {summary[:120]}")
    return elg_status, summary


def _apply_preauth_response(db, pa, mid, res):
    """Apply a NPHIES ClaimResponse / OperationOutcome to `insurance_preauths`."""
    parsed = parse_response(res.get("response")) if res.get("response") else {"outcome": "error", "disposition": res.get("outcome_text") or "Error"}
    outcome = parsed.get("outcome") or "error"
    disp = (parsed.get("disposition") or res.get("outcome_text") or "").strip()
    uid = g.user["id"] if g.get("user") else None
    now_str = db.execute("SELECT datetime('now', 'localtime')").fetchone()[0]
    today_str = now_str[:10]
    disp_low = disp.lower()

    if outcome == "queued":
        db.execute(
            """UPDATE insurance_preauths
               SET status = CASE WHEN status = 'Draft' THEN 'Submitted' ELSE status END,
                   submitted_at = COALESCE(submitted_at, ?), submitted_by = COALESCE(submitted_by, ?),
                   nphies_status = 'Queued', nphies_msg_id = ?
               WHERE id = ?""",
            (now_str, uid, mid, pa["id"]),
        )
        return "Submitted", disp or "Queued at payer"
    if outcome == "partial" or "info requested" in disp_low or "additional info" in disp_low:
        db.execute(
            """UPDATE insurance_preauths
               SET status = 'Info requested', decision_note = ?, decision_at = ?, decision_by = ?,
                   submitted_at = COALESCE(submitted_at, ?), submitted_by = COALESCE(submitted_by, ?),
                   nphies_status = 'Info requested', nphies_msg_id = ?
               WHERE id = ?""",
            (disp[:400] or "Additional clinical information requested", now_str, uid, now_str, uid, mid, pa["id"]),
        )
        return "Info requested", disp
    if outcome == "error" or "reject" in disp_low or "denied" in disp_low:
        db.execute(
            """UPDATE insurance_preauths
               SET status = 'Rejected', decision_note = ?, decision_at = ?, decision_by = ?,
                   submitted_at = COALESCE(submitted_at, ?), submitted_by = COALESCE(submitted_by, ?),
                   nphies_status = 'Rejected', nphies_msg_id = ?
               WHERE id = ?""",
            (disp[:400] or "Rejected by NPHIES payer", now_str, uid, now_str, uid, mid, pa["id"]),
        )
        from .contracts import apply_item_decisions
        apply_item_decisions(db, pa["id"], "Rejected")
        return "Rejected", disp

    # Approved or Partly approved
    app_amt = round(float(parsed["approved_total"]) if parsed.get("approved_total") is not None else pa["requested_amount"], 2)
    app_amt = min(max(app_amt, 0.0), pa["requested_amount"])
    new_st = "Partly approved" if app_amt < pa["requested_amount"] - 0.005 or "partly" in disp_low else "Approved"
    app_ref = (parsed.get("preauth_ref") or pa["approval_no"] or f"NPH-{mid}")[:80]
    db.execute(
        """UPDATE insurance_preauths
           SET status = ?, payer_ref = COALESCE(payer_ref, ?), approval_no = ?, approved_amount = ?,
               valid_from = COALESCE(valid_from, ?),
               submitted_at = COALESCE(submitted_at, ?), submitted_by = COALESCE(submitted_by, ?),
               decision_at = ?, decision_by = ?, decision_note = ?, nphies_status = ?, nphies_msg_id = ?
           WHERE id = ?""",
        (new_st, app_ref, app_ref, app_amt, today_str, now_str, uid, now_str, uid,
         disp[:400] or f"Approved via NPHIES ({app_ref})", new_st, mid, pa["id"]),
    )
    if new_st == "Approved":  # a partial approval by total is allocated per item on the pre-authorisation page
        from .contracts import apply_item_decisions
        apply_item_decisions(db, pa["id"], "Approved", approval_no=app_ref)
    return new_st, disp


def send_preauth(db, paid, transport=None):
    """Build and send a Prior Authorization FHIR message via NPHIES and update status from ClaimResponse."""
    from .insurance import get_preauth
    pa = get_preauth(paid)
    back = url_for("preauth.view", paid=paid) if request else None
    if pa["status"] in ("Approved", "Cancelled"):
        raise RuleError(f"{pa['preauth_no']} is already {pa['status'].lower()}.", back=back)
    refuse_unanswered(db, "Preauth", preauth_id=paid)
    mid, ok_val, issues = build_for_preauth(db, paid)
    if not ok_val:
        db.commit()
        raise RuleError("CHI validation failed before send: " + issues[0], back=url_for("nphies_msg.view", mid=mid) if request else None)
    _, res = send_message(db, mid, transport=transport)
    _need_decision(res, pa["preauth_no"], mid, back)
    now = get_preauth(paid)
    if now["status"] != pa["status"]:
        _changed_meanwhile(db, "preauth", paid, pa["preauth_no"], mid)
    new_st, disp = _apply_preauth_response(db, now, mid, res)
    audit("nphies_preauth", "preauth", paid, f"{new_st}: {disp[:120]}")
    return mid, new_st, disp


def poll_preauth(db, paid, transport=None):
    """Poll NPHIES for deferred ClaimResponse on a Submitted / Info requested pre-authorisation."""
    from .insurance import get_preauth
    pa = get_preauth(paid)
    back = url_for("preauth.view", paid=paid) if request else None
    if pa["status"] not in ("Submitted", "Info requested"):
        raise RuleError("Poll is available for Submitted or Info requested pre-authorisations.", back=back)
    refuse_unanswered(db, "Poll", preauth_id=paid)
    st = settings(db)
    payer = payer_for(db, pa["ins_company"])
    bid, bundle = build_poll_bundle(db, st, payer, pa["payer_ref"] or pa["preauth_no"], focus_kind="Claim")
    mid, ok_val, issues = record_message(
        db, "Poll", bid, bundle, payer_id=payer["payer_id"] if payer else None,
        patient_id=pa["patient_id"], encounter_id=pa["encounter_id"], preauth_id=pa["id"],
    )
    if not ok_val:
        raise RuleError("Poll validation failed: " + issues[0], back=back)
    _, res = send_message(db, mid, transport=transport)
    _need_decision(res, pa["preauth_no"], mid, back)
    now = get_preauth(paid)
    if now["status"] != pa["status"]:
        _changed_meanwhile(db, "preauth", paid, pa["preauth_no"], mid)
    new_st, disp = _apply_preauth_response(db, now, mid, res)
    audit("nphies_poll", "preauth", paid, f"{new_st}: {disp[:120]}")
    return mid, new_st, disp


def communicate_preauth(db, paid, message_text, attach_notes=True, attach_results=True, transport=None):
    """Send clinical follow-up information (Communication) with optional chart notes/results for a pre-auth."""
    from .insurance import get_preauth
    pa = get_preauth(paid)
    back = url_for("preauth.view", paid=paid) if request else None
    if pa["status"] not in ("Submitted", "Info requested"):
        raise RuleError("Follow-up communication applies to Submitted or Info requested pre-authorisations.", back=back)
    msg_txt = (message_text or "").strip()[:1000]
    if not msg_txt:
        raise RuleError("Enter the clinical response or follow-up message for the insurer.", back=back)
    refuse_unanswered(db, "Communication", preauth_id=paid)
    attachments = []
    if attach_notes:
        where = "encounter_id = ?" if pa["encounter_id"] else "patient_id = ?"
        val = pa["encounter_id"] or pa["patient_id"]
        for n in db.execute(
                f"SELECT template_name, vals, recorded_at FROM clinical_notes WHERE {where} AND deleted = 0 ORDER BY id DESC LIMIT 3",
                (val,)).fetchall():
            vals_d = json.loads(n["vals"] or "{}") if n["vals"] else {}
            txt = "; ".join(f"{k}: {v}" for k, v in vals_d.items() if v) if isinstance(vals_d, dict) else ""
            attachments.append({"title": f"Clinical note: {n['template_name']} ({n['recorded_at'][:10]})",
                                "content_type": "text/plain", "text": txt or n["template_name"]})
    if attach_results and pa["encounter_id"]:
        for r in db.execute(
                """SELECT o.service_name, res.impression, res.authorised_at FROM diag_results res
                   JOIN service_orders o ON o.id = res.order_id
                   WHERE o.encounter_id = ? AND res.status = 'Authorised' ORDER BY res.id DESC LIMIT 3""",
                (pa["encounter_id"],)).fetchall():
            attachments.append({"title": f"Result: {r['service_name']}", "content_type": "text/plain",
                                "text": r["impression"] or r["service_name"]})
    st = settings(db)
    payer = payer_for(db, pa["ins_company"])
    pat = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pa["patient_id"],)).fetchone()
    bid, bundle = build_communication_bundle(db, st, payer, pat, pa["payer_ref"] or pa["preauth_no"], msg_txt,
                                             about_type="Claim", attachments=attachments)
    mid, ok_val, issues = record_message(
        db, "Communication", bid, bundle, payer_id=payer["payer_id"] if payer else None,
        patient_id=pa["patient_id"], encounter_id=pa["encounter_id"], preauth_id=pa["id"],
    )
    if not ok_val:
        db.commit()
        raise RuleError("Communication validation failed: " + issues[0], back=url_for("nphies_msg.view", mid=mid) if request else None)
    msg_st, res = send_message(db, mid, transport=transport)
    _need_decision(res, pa["preauth_no"], mid, back)
    if get_preauth(paid)["status"] != pa["status"]:
        _changed_meanwhile(db, "preauth", paid, pa["preauth_no"], mid)
    _apply_communication(db, paid, mid, msg_st)
    audit("nphies_communication", "preauth", paid, f"{msg_st} ({len(attachments)} attachment(s))")
    return mid, msg_st, len(attachments)


def _apply_communication(db, paid, mid, msg_st):
    if msg_st == "Acknowledged":
        db.execute(
            """UPDATE insurance_preauths SET status = 'Submitted', nphies_status = 'Communicated', nphies_msg_id = ?,
               submitted_at = COALESCE(submitted_at, datetime('now', 'localtime')) WHERE id = ?""",
            (mid, paid),
        )


def send_claim(db, cid, transport=None):
    """Build and dispatch an Insurance Claim via NPHIES and move Draft -> Submitted (or Denied)."""
    from .insurance import get_claim
    c = get_claim(cid)
    back = url_for("claims.view", cid=cid) if request else None
    if c["status"] not in ("Draft", "Submitted"):
        raise RuleError(f"{c['claim_no']} is {c['status'].lower()}: only Draft or Submitted claims can be dispatched.", back=back)
    refuse_unanswered(db, "Claim", claim_id=cid)
    mid, ok_val, issues = build_for_claim(db, cid)
    if not ok_val:
        db.commit()
        raise RuleError("CHI validation failed before send: " + issues[0], back=url_for("nphies_msg.view", mid=mid) if request else None)
    msg_st, res = send_message(db, mid, transport=transport)
    _need_decision(res, c["claim_no"], mid, back)
    if get_claim(cid)["status"] != c["status"]:
        _changed_meanwhile(db, "insurance_claim", cid, c["claim_no"], mid)
    return (mid, *_apply_claim_response(db, cid, mid, msg_st, res))


def _apply_claim_response(db, cid, mid, msg_st, res):
    from .insurance import _recalc_claim
    parsed = parse_response(res.get("response")) if res.get("response") else {"outcome": "error", "disposition": res.get("outcome_text") or "Error"}
    disp = (parsed.get("disposition") or res.get("outcome_text") or "").strip()
    now_str = db.execute("SELECT datetime('now', 'localtime')").fetchone()[0]
    uid = g.user["id"] if g.get("user") else None
    msg_row = db.execute("SELECT message_no FROM nphies_messages WHERE id = ?", (mid,)).fetchone()
    sub_ref = msg_row["message_no"] if msg_row else f"NPH-{mid}"

    if msg_st != "Acknowledged" or parsed["outcome"] == "error" or "denied" in disp.lower():
        reason = disp[:300] or "Claim rejected by NPHIES"
        dcode = parsed.get("denial_code")
        db.execute(
            """UPDATE insurance_claims SET status = 'Denied', denial_reason = ?, denied_at = ?, denied_by = ?,
               nphies_status = 'Denied', nphies_msg_id = ? WHERE id = ?""",
            (reason, now_str, uid, mid, cid),
        )
        db.execute(
            "UPDATE insurance_claim_bills SET disallowed_amount = claimed_amount, denial_reason = ?, denial_code = ? WHERE claim_id = ?",
            (reason[:200], dcode, cid),
        )
        _recalc_claim(db, cid)
        audit("nphies_claim_denied", "insurance_claim", cid, reason[:120])
        return "Denied", reason

    db.execute(
        """UPDATE insurance_claims
           SET status = CASE WHEN status = 'Draft' THEN 'Submitted' ELSE status END,
               submission_ref = COALESCE(submission_ref, ?),
               submitted_on = COALESCE(submitted_on, ?),
               submitted_at = COALESCE(submitted_at, ?),
               submitted_by = COALESCE(submitted_by, ?),
               nphies_status = ?, nphies_msg_id = ?
           WHERE id = ?""",
        (sub_ref, now_str[:10], now_str, uid, (parsed["outcome"] or "Sent").title(), mid, cid),
    )
    audit("nphies_claim_send", "insurance_claim", cid, f"{parsed['outcome']}: {disp[:120]}")
    return "Submitted", disp


def sync_claim_remittance(db, cid, transport=None, mode=None):
    """Fetch NPHIES PaymentReconciliation / ClaimResponse and apply payments/disallowances onto the claim."""
    from .insurance import get_claim
    c = get_claim(cid)
    back = url_for("claims.view", cid=cid) if request else None
    if c["status"] not in ("Submitted", "Partly settled"):
        raise RuleError("Remittance sync applies to Submitted or Partly settled claims.", back=back)
    refuse_unanswered(db, "Reconciliation", claim_id=cid)
    st = settings(db)
    payer = payer_for(db, c["ins_company"])
    bid, bundle = build_poll_bundle(db, st, payer, c["submission_ref"] or c["claim_no"], focus_kind="PaymentReconciliation")
    mid, ok_val, issues = record_message(
        db, "Reconciliation", bid, bundle, payer_id=payer["payer_id"] if payer else None,
        patient_id=c["patient_id"], claim_id=c["id"],
    )
    if not ok_val:
        raise RuleError("Reconciliation poll validation failed: " + issues[0], back=back)
    msg_st, res = send_message(db, mid, transport=transport)
    _need_decision(res, c["claim_no"], mid, back)
    now = get_claim(cid)
    if (now["status"], now["total_paid"], now["total_disallowed"]) != (c["status"], c["total_paid"], c["total_disallowed"]):
        _changed_meanwhile(db, "insurance_claim", cid, c["claim_no"], mid)
    return (mid, *_apply_remittance_response(db, now, mid, msg_st, res, mode))


def _apply_remittance_response(db, c, mid, msg_st, res, mode=None):
    """`c`: the claim as it is now, read after the answer came."""
    from .fields import lookups
    from .insurance import _recalc_claim, apply_remittance
    cid = c["id"]
    back = url_for("claims.view", cid=cid) if request else None
    pay_modes = lookups()["payment_mode"]
    chosen_mode = mode if mode in pay_modes else ("Bank transfer" if "Bank transfer" in pay_modes else pay_modes[0])
    parsed = parse_response(res.get("response")) if res.get("response") else {"outcome": "error", "disposition": res.get("outcome_text") or "Error"}
    disp = (parsed.get("disposition") or res.get("outcome_text") or "").strip()

    if msg_st != "Acknowledged" or parsed["outcome"] == "error":
        reason = disp[:300] or "Claim denied on adjudication"
        dcode = parsed.get("denial_code")
        if c["total_paid"] <= 0.005:
            db.execute(
                """UPDATE insurance_claims SET status = 'Denied', denial_reason = ?,
                   denied_at = datetime('now', 'localtime'), denied_by = ?,
                   nphies_status = 'Denied', nphies_msg_id = ? WHERE id = ?""",
                (reason, g.user["id"] if g.get("user") else None, mid, cid),
            )
            db.execute(
                "UPDATE insurance_claim_bills SET disallowed_amount = claimed_amount, denial_reason = ?, denial_code = ? WHERE claim_id = ?",
                (reason[:200], dcode, cid),
            )
            _recalc_claim(db, cid)
            audit("nphies_claim_denied", "insurance_claim", cid, reason[:120])
            return "Denied", reason
        raise RuleError(f"NPHIES returned error: {reason}", back=back)

    cbills = db.execute("SELECT * FROM insurance_claim_bills WHERE claim_id = ? ORDER BY id", (cid,)).fetchall()
    parsed_lines = []
    if parsed["resource_type"] == "PaymentReconciliation":
        by_bill = {d["bill_no"]: d for d in parsed.get("details", []) if d.get("bill_no")}
        if by_bill:
            for cb in cbills:
                claim_rem = round(cb["claimed_amount"] - cb["paid_amount"] - cb["disallowed_amount"], 2)
                det = by_bill.get(cb["bill_no"])
                if not det or claim_rem <= 0.005:
                    continue
                pamt = min(round(det["paid"], 2), claim_rem)
                damt = min(round(det["disallowed"], 2), round(claim_rem - pamt, 2))
                parsed_lines.append((cb, pamt, damt, det.get("denial_reason") or (disp if damt > 0 else None), det.get("denial_code")))
        else:
            rem_pool = round(float(parsed.get("payment_amount") or 0), 2)
            # The simulator answers with 0 and no details -> settle the full remaining claimed balances. A real payer's 0 is no payment.
            settle_full = rem_pool <= 0.005 and (settings(db).get("mode") or "Mock") == "Mock"
            for cb in cbills if settle_full or rem_pool > 0.005 else ():
                claim_rem = round(cb["claimed_amount"] - cb["paid_amount"] - cb["disallowed_amount"], 2)
                if claim_rem <= 0.005:
                    continue
                if settle_full:
                    parsed_lines.append((cb, claim_rem, 0.0, None, None))
                else:
                    take = min(claim_rem, rem_pool)
                    rem_pool = round(rem_pool - take, 2)
                    damt = round(claim_rem - take, 2) if parsed.get("outcome") == "complete" else 0.0
                    parsed_lines.append((cb, take, damt, disp if damt > 0 else None, None))
        rem_no = (parsed.get("payment_ref") or f"NPH-REM-{mid}")[:80]
        rec_on = parsed.get("payment_date") or datetime.now().strftime("%Y-%m-%d")
    else:
        # ClaimResponse fallback: approved_total across remaining bills
        pool = round(float(parsed.get("approved_total") if parsed.get("approved_total") is not None else c["total_claimed"]), 2)
        for cb in cbills:
            claim_rem = round(cb["claimed_amount"] - cb["paid_amount"] - cb["disallowed_amount"], 2)
            if claim_rem <= 0.005:
                continue
            take = min(claim_rem, pool)
            pool = round(pool - take, 2)
            damt = round(claim_rem - take, 2)
            parsed_lines.append((cb, take, damt, disp if damt > 0 else None, parsed.get("denial_code")))
        rem_no = f"NPH-CR-{mid}"
        rec_on = datetime.now().strftime("%Y-%m-%d")

    tot_paid = sum(x[1] for x in parsed_lines)
    tot_dis = sum(x[2] for x in parsed_lines)
    if tot_paid <= 0.005 and tot_dis > 0.005 and c["total_paid"] <= 0.005:
        reason = next((x[3] for x in parsed_lines if x[3]), disp or "Claim denied")[:300]
        db.execute(
            """UPDATE insurance_claims SET status = 'Denied', denial_reason = ?,
               denied_at = datetime('now', 'localtime'), denied_by = ?,
               nphies_status = 'Denied', nphies_msg_id = ? WHERE id = ?""",
            (reason, g.user["id"] if g.get("user") else None, mid, cid),
        )
        for cb, _, damt, rsn, dcode in parsed_lines:
            db.execute("UPDATE insurance_claim_bills SET disallowed_amount = ?, denial_reason = ?, denial_code = ? WHERE id = ?",
                       (round(cb["disallowed_amount"] + damt, 2), rsn, dcode, cb["id"]))
        _recalc_claim(db, cid)
        audit("nphies_claim_denied", "insurance_claim", cid, reason[:120])
        return "Denied", reason

    if tot_paid <= 0.005 and tot_dis <= 0.005:
        raise RuleError("No payable or disallowed amounts returned in NPHIES response.", back=back)

    tot_p, tot_d, new_status = apply_remittance(
        db, cid, rem_no, rec_on, chosen_mode, parsed.get("outcome") == "complete",
        f"NPHIES {parsed['resource_type']} ({disp})"[:300], parsed_lines,
    )
    db.execute("UPDATE insurance_claims SET nphies_status = 'Reconciled', nphies_msg_id = ? WHERE id = ?", (mid, cid))
    return new_status, f"Paid {tot_p:.2f}, disallowed {tot_d:.2f}"


def resend(db, mid, transport=None):
    """Send a message again from its page. When it had no decision yet, the answer is now applied as if it had come the first time –
    if the record still allows it."""
    from .insurance import get_claim, get_preauth
    m = db.execute("SELECT * FROM nphies_messages WHERE id = ?", (mid,)).fetchone()
    if m is None:
        abort(404)
    undecided = m["status"] == "Sent" or m["outcome_code"] in FATES
    number = m["message_no"]
    if undecided and (m["preauth_id"] or m["claim_id"]):
        col = "preauth_id" if m["preauth_id"] else "claim_id"
        newer = db.execute(f"""SELECT message_no FROM nphies_messages WHERE {col} = ? AND msg_type = ? AND id > ? AND status IN ('Sent', 'Acknowledged')
                               ORDER BY id DESC LIMIT 1""", (m[col], m["msg_type"], mid)).fetchone()
        if newer:
            raise RuleError(f"{newer['message_no']} was sent after this message and replaces it. Use that one.",
                            back=url_for("nphies_msg.view", mid=mid) if request else None)
        number = get_preauth(m["preauth_id"])["preauth_no"] if m["preauth_id"] else get_claim(m["claim_id"])["claim_no"]
    status, res = send_message(db, mid, transport=transport)
    if m["msg_type"] != "Eligibility":
        _need_decision(res, number, mid)
    if not undecided:
        return status, res
    if m["msg_type"] == "Eligibility":
        e = db.execute("SELECT id FROM insurance_eligibilities WHERE message_id = ? AND status IN ('Pending', 'Error')", (mid,)).fetchone()
        if e:
            _apply_eligibility(db, e["id"], status, res)
    elif m["preauth_id"]:
        pa = get_preauth(m["preauth_id"])
        if pa["status"] not in (("Draft", "Submitted", "Info requested") if m["msg_type"] == "Preauth" else ("Submitted", "Info requested")):
            _changed_meanwhile(db, "preauth", pa["id"], pa["preauth_no"], mid)
        if m["msg_type"] == "Communication":
            _apply_communication(db, pa["id"], mid, status)
        else:
            _apply_preauth_response(db, pa, mid, res)
        audit("nphies_resend", "preauth", pa["id"], m["message_no"])
    elif m["claim_id"]:
        c = get_claim(m["claim_id"])
        if c["status"] not in (("Draft", "Submitted") if m["msg_type"] == "Claim" else ("Submitted", "Partly settled")):
            _changed_meanwhile(db, "insurance_claim", c["id"], c["claim_no"], mid)
        if m["msg_type"] == "Claim":
            _apply_claim_response(db, c["id"], mid, status, res)
        else:
            _apply_remittance_response(db, c, mid, status, res)
        audit("nphies_resend", "insurance_claim", c["id"], m["message_no"])
    return status, res


# ---------------- Eligibility routes ----------------

@elig.route("/")
@requires("ins_eligibility", "view")
def index():
    db = get_db()
    status = request.args.get("status", "")
    q = request.args.get("q", "").strip()
    pid = request.args.get("pid", type=int)
    where, params = ["p.deleted = 0"], []
    if status in ("Eligible", "Ineligible", "Error", "Pending"):
        where.append("el.status = ?")
        params.append(status)
    if q:
        where.append("(el.eligibility_no LIKE ? OR p.mrn LIKE ? OR p.full_name LIKE ? OR el.ins_policy_number LIKE ?)")
        params += [f"%{q}%"] * 4
    rows = db.execute(
        f"""SELECT el.*, p.full_name AS patient_name, p.mrn, e.encounter_no, u.full_name AS checked_by_name,
                   m.message_no
            FROM insurance_eligibilities el
            JOIN patients p ON p.id = el.patient_id
            LEFT JOIN encounters e ON e.id = el.encounter_id
            LEFT JOIN users u ON u.id = el.checked_by
            LEFT JOIN nphies_messages m ON m.id = el.message_id
            WHERE {' AND '.join(where)} ORDER BY el.id DESC LIMIT 200""", params).fetchall()
    insured_patients = db.execute(
        """SELECT p.id, p.mrn, p.full_name, i.id AS insurance_id, i.ins_company, i.ins_policy_number
           FROM patient_insurance i JOIN patients p ON p.id = i.patient_id
           WHERE i.deleted = 0 AND p.deleted = 0 ORDER BY i.id DESC LIMIT 100"""
    ).fetchall()
    return render_template("insurance/eligibility.html", rows=rows, status=status, q=q, pid=pid,
                           insured_patients=insured_patients, purposes=ELIG_PURPOSES, st=settings(db))


@elig.route("/check", methods=("POST",))
@requires("ins_eligibility", "create")
def check():
    from .auth import safe_path
    db = get_db()
    f = request.form
    pid = f.get("patient_id", type=int)
    ins_id = f.get("insurance_id", type=int)
    eid = f.get("encounter_id", type=int)
    purpose = f.get("purpose") or "benefits"
    if not ins_id and pid:
        r = db.execute("SELECT id FROM patient_insurance WHERE patient_id = ? AND deleted = 0 ORDER BY sort, id LIMIT 1",
                       (pid,)).fetchone()
        ins_id = r["id"] if r else None
    elif ins_id and not pid:
        r = db.execute("SELECT patient_id FROM patient_insurance WHERE id = ? AND deleted = 0", (ins_id,)).fetchone()
        pid = r["patient_id"] if r else None
    dest = safe_path(f.get("next")) or url_for("elig.index")
    _, elg_status, summary = check_eligibility(db, pid, ins_id, eid=eid, purpose=purpose, back=dest)
    db.commit()
    flash(f"NPHIES eligibility: {elg_status} – {summary}", "success" if elg_status == "Eligible" else "warning")
    return redirect(dest)


# ---------------- Pre-auth & Claim NPHIES dispatch routes ----------------

@nphies_msg.route("/preauth/<int:paid>/send", methods=("POST",))
@requires("nphies_messages", "create")
def preauth_send(paid):
    require("ins_preauth", "edit")
    db = get_db()
    _, new_st, disp = send_preauth(db, paid)
    db.commit()
    flash(f"NPHIES pre-authorisation: {new_st} – {disp}",
          "success" if new_st in ("Approved", "Partly approved", "Submitted") else "warning")
    return redirect(url_for("preauth.view", paid=paid))


@nphies_msg.route("/preauth/<int:paid>/poll", methods=("POST",))
@requires("nphies_messages", "edit")
def preauth_poll(paid):
    require("ins_preauth", "edit")
    db = get_db()
    _, new_st, disp = poll_preauth(db, paid)
    db.commit()
    flash(f"NPHIES poll response: {new_st} – {disp}",
          "success" if new_st in ("Approved", "Partly approved") else "warning")
    return redirect(url_for("preauth.view", paid=paid))


@nphies_msg.route("/preauth/<int:paid>/communicate", methods=("POST",))
@requires("nphies_messages", "create")
def preauth_communicate(paid):
    require("ins_preauth", "edit")
    db = get_db()
    f = request.form
    _, msg_st, n_att = communicate_preauth(
        db, paid, f.get("message_text"),
        attach_notes=bool(f.get("attach_notes")),
        attach_results=bool(f.get("attach_results")),
    )
    db.commit()
    flash(f"NPHIES communication ({n_att} attachment(s)): {msg_st}.",
          "success" if msg_st == "Acknowledged" else "error")
    return redirect(url_for("preauth.view", paid=paid))


@nphies_msg.route("/claim/<int:cid>/send", methods=("POST",))
@requires("nphies_messages", "create")
def claim_send(cid):
    require("ins_claims", "edit")
    db = get_db()
    _, new_st, disp = send_claim(db, cid)
    db.commit()
    flash(f"NPHIES claim submission: {new_st} – {disp}",
          "success" if new_st == "Submitted" else "error")
    return redirect(url_for("claims.view", cid=cid))


@nphies_msg.route("/claim/<int:cid>/sync", methods=("POST",))
@requires("nphies_messages", "edit")
def claim_sync(cid):
    require("ins_claims", "approve")
    db = get_db()
    _, new_st, disp = sync_claim_remittance(db, cid)
    db.commit()
    flash(f"NPHIES remittance sync: {new_st} – {disp}",
          "success" if new_st in ("Settled", "Partly settled") else "warning")
    return redirect(url_for("claims.view", cid=cid))

