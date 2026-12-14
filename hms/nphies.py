"""NPHIES (KSA CHI) settings, payer mapping, pluggable transport and FHIR message log.

Blueprints:
- `nphies` (/master/nphies, menu `nphies_setup`): facility NPHIES licence ID, mode (`Mock` / `Sandbox` /
  `Production`), endpoint URL and insurer NPHIES payer ID / VAT number mapping.
- `nphies_msg` (/insurance/nphies, menu `nphies_messages`): FHIR R4 bundle generation, CHI profile validation,
  message log and transport dispatch (`MockTransport` for local simulation/tests, `HttpTransport` when CHI
  onboarding credentials and URL are configured).
"""
import json
import urllib.error
import urllib.request
from datetime import datetime

from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .diagnostics import next_no
from .einvoice import vat_number_problem
from .errors import RuleError
from .modules import require, requires
from .nphies_fhir import (
    build_claim_bundle,
    build_communication_bundle,
    build_eligibility_bundle,
    parse_response,
    validate_bundle,
)

nphies = Blueprint("nphies", __name__, url_prefix="/master/nphies")
nphies_msg = Blueprint("nphies_msg", __name__, url_prefix="/insurance/nphies")

MODES = ["Mock", "Sandbox", "Production"]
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
            resp_res = {
                "resourceType": "CoverageEligibilityResponse",
                "id": f"resp-{req_id[:8]}",
                "status": "active",
                "purpose": elig.get("purpose", ["benefits"]),
                "patient": elig.get("patient"),
                "created": now_iso,
                "insurer": elig.get("insurer"),
                "outcome": "complete",
                "disposition": "Eligible (Mock CHI sandbox)",
                "insurance": [{"coverage": (elig.get("insurance") or [{}])[0].get("coverage"), "inforce": True}],
            }
            outcome_text = "Eligible (Mock CHI sandbox)"
        elif event in ("priorauth-request", "claim-request"):
            claim = next((e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Claim"), {})
            use = claim.get("use", "claim")
            tot_val = ((claim.get("total") or {}).get("value")) or 0
            cur = ((claim.get("total") or {}).get("currency")) or "SAR"
            ref = f"CHI-{'PA' if use == 'preauthorization' else 'CLM'}-{req_id[:8].upper()}"
            resp_res = {
                "resourceType": "ClaimResponse",
                "id": f"resp-{req_id[:8]}",
                "status": "active",
                "type": claim.get("type"),
                "use": use,
                "patient": claim.get("patient"),
                "created": now_iso,
                "insurer": claim.get("insurer"),
                "requestor": claim.get("provider"),
                "outcome": "complete",
                "disposition": f"{'Pre-auth approved' if use == 'preauthorization' else 'Claim received'} (Mock CHI)",
                "preAuthRef": ref if use == "preauthorization" else None,
                "total": [{"category": {"coding": [{"code": "benefit"}]},
                           "amount": {"value": tot_val, "currency": cur}}],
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


class HttpTransport:
    """HTTP transport for CHI NPHIES Sandbox / Production endpoints (no external dependencies)."""

    def send(self, bundle, st):
        url = (st.get("endpoint_url") or "").strip()
        if not url:
            return {"ok": False, "http_status": None, "outcome_code": "error",
                    "outcome_text": "NPHIES endpoint URL is not configured (Master → NPHIES).", "response": None}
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
        except (urllib.error.URLError, ValueError, OSError) as e:
            return {"ok": False, "http_status": None, "outcome_code": "error",
                    "outcome_text": f"Connection error: {str(e)[:250]}", "response": None}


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


def send_message(db, mid, transport=None):
    """Dispatch a logged NPHIES message via the active transport and save its response. Caller commits."""
    m = db.execute("SELECT * FROM nphies_messages WHERE id = ?", (mid,)).fetchone()
    if m is None:
        abort(404)
    st = settings(db)
    if not st.get("enabled"):
        raise RuleError("NPHIES is switched off (enable it under Master → NPHIES first).",
                        back=url_for("nphies_msg.view", mid=mid) if request else None)
    bundle = json.loads(m["request_json"])
    ok_val, issues = validate_bundle(bundle)
    if not ok_val:
        raise RuleError("Fix profile validation issues before sending: " + issues[0],
                        back=url_for("nphies_msg.view", mid=mid) if request else None)
    tr = get_transport(st, override=transport)
    res = tr.send(bundle, st)
    new_status = "Acknowledged" if res["ok"] else "Error"
    resp_txt = json.dumps(res["response"], indent=2) if res.get("response") is not None else None
    db.execute(
        """UPDATE nphies_messages
           SET status = ?, http_status = ?, outcome_code = ?, outcome_text = ?, response_json = ?,
               sent_at = datetime('now', 'localtime')
           WHERE id = ?""",
        (new_status, res.get("http_status"), res.get("outcome_code"),
         (res.get("outcome_text") or "")[:300] or None, resp_txt, mid),
    )
    audit("nphies_send", "nphies_message", mid, f"{new_status} ({res.get('http_status') or '-'})")
    return new_status, res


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
        f"""SELECT DISTINCT code, code_system, description FROM encounter_diagnoses
            WHERE encounter_id IN ({marks}) ORDER BY dx_type = 'Primary' DESC, sort_order, id""",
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
                """SELECT p.service_name, s.sbs_code FROM ot_request_procedures p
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
                f"""SELECT bi.*, b.bill_at FROM bill_items bi JOIN bills b ON b.id = bi.bill_id
                    WHERE bi.bill_id IN ({marks}) ORDER BY bi.id""", bill_ids).fetchall():
            items.append({
                "description": bi["description"], "qty": bi["qty"], "rate": bi["rate"], "amount": bi["amount"],
                "code_system": bi["code_system"], "item_code": bi["item_code"],
                "service_date": (bi["bill_at"] or "")[:10],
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
        db.execute("""UPDATE nphies_payers SET company = ?, payer_id = ?, payer_name = ?, vat_number = ?, active = ?
                      WHERE id = ?""", (company, payer_id, payer_name, vat, active, pid))
        audit("update", "nphies_payer", pid, f"{company} -> {payer_id}")
    else:
        pid = db.execute("""INSERT INTO nphies_payers (company, payer_id, payer_name, vat_number, active, created_by)
                            VALUES (?, ?, ?, ?, ?, ?)""",
                         (company, payer_id, payer_name, vat, active, g.user["id"])).lastrowid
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
    return render_template("insurance/nphies_view.html", m=m, st=settings(db), ok_val=ok_val, issues=issues)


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
    new_status, res = send_message(db, mid)
    db.commit()
    if new_status == "Acknowledged":
        flash(f"NPHIES message acknowledged: {res.get('outcome_text')}", "success")
    else:
        flash(f"NPHIES error: {res.get('outcome_text')}", "error")
    return redirect(url_for("nphies_msg.view", mid=mid))
