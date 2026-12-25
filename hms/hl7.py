"""HL7 v2 interface hand-off (plan phase 57c): the HIS writes HL7 v2.5.1 messages into an outbox and the background
worker sends them over MLLP to an integration engine (e.g. Mirth Connect), which routes and transforms them for the
LIS, RIS / PACS, ERP or national platforms. This module is the hand-off, not an engine.

**Channels** are configured on the server only – `HMS_HL7_CHANNELS` (JSON list) or config `HL7_CHANNELS` – never on
a web page (a page that could change the address would let a stolen account send patient data elsewhere):
`[{"name": "mirth", "host": "10.0.0.5", "port": 6661, "events": ["ADT", "ORM"], "receiving_app": "MIRTH",
"receiving_facility": "LAB"}]`. `HMS_HL7_FACILITY` names this hospital in MSH-4 (default HAYAH).

**Events** (`emit`, called where the HIS records them; nothing is queued when no channel takes the event):
ADT^A28 patient registered · ADT^A31 patient details changed · ADT^A04 OP / ER visit opened · ADT^A01 admitted ·
ADT^A02 transferred · ADT^A03 discharged · ADT^A11 admission cancelled · ORM^O01 services ordered (one message per
order number, an ORC / OBR pair per service). The message is built when the event happens (the state at that time)
and kept in `hl7_messages` with a unique control id (MSH-10).

**Sending** (`send_pending`, job `hl7_send` every minute): per channel in order of creation; MLLP framing
(0x0B … 0x1C 0x0D); the ACK's MSA-1 / MSA-2 decide: AA / CA → Sent; AE / CE or no answer → Error, retried with
backoff (2, 4, 8 … up to 60 min) and the channel waits behind it (ADT order matters); AR / CR, or 10 attempts →
Failed, which no longer holds the channel back. *Interfaces (HL7)* (User Management, menu `hl7` view / resend,
granted by hand) lists the messages; *Send again* puts a Failed / Error message back to Pending, *Skip* drops one
(reason, audited). Opening a message (it holds patient data) is audited."""
import json
import os
import socket
import uuid
from datetime import datetime, timedelta

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for

from . import dbapi
from .db import audit, get_db
from .modules import requires

bp = Blueprint("hl7", __name__, url_prefix="/admin/hl7")

VERSION = "2.5.1"
SB, EB, CR = b"\x0b", b"\x1c", b"\x0d"
MAX_ATTEMPTS = 10
STATUSES = ["Pending", "Sent", "Error", "Failed", "Skipped"]
EVENTS = {  # event: (message type, trigger, message structure, family)
    "A28": ("ADT", "A28", "ADT_A05", "ADT"), "A31": ("ADT", "A31", "ADT_A05", "ADT"),
    "A04": ("ADT", "A04", "ADT_A01", "ADT"), "A01": ("ADT", "A01", "ADT_A01", "ADT"),
    "A02": ("ADT", "A02", "ADT_A02", "ADT"), "A03": ("ADT", "A03", "ADT_A03", "ADT"),
    "A11": ("ADT", "A11", "ADT_A09", "ADT"), "O01": ("ORM", "O01", "ORM_O01", "ORM"),
}


# ---------------------------------------------------------------- configuration

def channels():
    chans = current_app.config.get("HL7_CHANNELS")
    if chans is None:
        try:
            chans = json.loads(os.environ.get("HMS_HL7_CHANNELS") or "[]")
        except ValueError:
            current_app.logger.warning("HMS_HL7_CHANNELS is not valid JSON; no HL7 channel is active")
            chans = []
    return [c for c in chans if c.get("name") and c.get("host") and c.get("port")]


def facility():
    return current_app.config.get("HL7_FACILITY") or os.environ.get("HMS_HL7_FACILITY") or "HAYAH"


def sender():
    """MSH-4. With several facilities its code is added (E2-4); the MRN (PID-3) belongs to the group."""
    return f"{facility()}-{g.facility['code']}" if g.get("several_facilities") and g.get("facility") else facility()


# ---------------------------------------------------------------- building messages

def esc(v):
    """HL7 escaping of a field value (| ^ ~ \\ & and line breaks)."""
    if v is None:
        return ""
    s = str(v).replace("\\", "\\E\\").replace("|", "\\F\\").replace("^", "\\S\\").replace("~", "\\R\\")
    return s.replace("&", "\\T\\").replace("\r", " ").replace("\n", " ")


def ts(value=None):
    """HL7 timestamp YYYYMMDDHHMMSS from 'YYYY-MM-DD HH:MM[:SS]' (or now)."""
    if not value:
        return datetime.now().strftime("%Y%m%d%H%M%S")
    digits = "".join(ch for ch in str(value) if ch.isdigit())
    return (digits + "000000")[:14] if len(digits) > 8 else digits[:8]


def seg(*fields):
    return "|".join(fields)


SEX = {"Male": "M", "Female": "F", "Other": "O"}


def pid_segment(p):
    name = "^".join(esc(p[k]) for k in ("last_name", "first_name", "middle_name")) if p["first_name"] else esc(p["full_name"])
    addr = "^".join(esc(p[k]) for k in ("home_address1", "home_address2", "home_city", "home_state", "home_zip",
                                         "home_country"))
    return seg("PID", "1", "", f"{esc(p['mrn'])}^^^{esc(facility())}^MR", "", name, "", ts(p["date_of_birth"]),
               SEX.get(p["gender"], "U"), "", "", addr, "", esc(p["phone"]))


def pv1_segment(db, e, admission=None, loc=None, discharge_at=None):
    cls = {"IP": "I", "ER": "E"}.get(e["encounter_type"], "O") if e else "O"
    doc = ""
    if e and e["doctor_id"]:
        d = db.execute("SELECT id, full_name FROM doctors WHERE id = ?", (e["doctor_id"],)).fetchone()
        doc = f"{d['id']}^{esc(d['full_name'])}" if d else ""
    dept = ""
    if e and e["department_id"]:
        r = db.execute("SELECT name FROM departments WHERE id = ?", (e["department_id"],)).fetchone()
        dept = esc(r["name"]) if r else ""
    where = "^".join(esc(x) for x in (loc or ("", "", "")))
    f = ["PV1", "1", cls, where] + [""] * 4 + [doc] + [""] * 1 + [dept]
    f += [""] * (19 - len(f)) + [esc(e["encounter_no"]) if e else ""]  # PV1-19 visit number
    f += [""] * (44 - len(f)) + [ts(admission["admitted_at"]) if admission else ts(e["encounter_at"]) if e else "",
                                  ts(discharge_at) if discharge_at else ""]
    return seg(*f)


def location(db, admission_id):
    from .ipd import MAIN_STAY, loc_join
    r = db.execute(f"""SELECT s.name AS station, COALESCE(w.name, 'Room ' || rm.room_no) AS ward, b.bed_no
                       FROM bed_stays st JOIN ip_beds b ON b.id = st.bed_id {loc_join()}
                       WHERE st.id = (SELECT MAX(id) FROM bed_stays WHERE admission_id = ? AND {MAIN_STAY})""",
                   (admission_id,)).fetchone()
    return (r["station"], r["ward"], r["bed_no"]) if r else ("", "", "")


def build(db, event, control_id, patient, enc=None, admission=None, orders=(), channel=None):
    mtype, trigger, struct, _fam = EVENTS[event]
    now = ts()
    msh = seg("MSH", "^~\\&", "HAYAH", esc(sender()), esc((channel or {}).get("receiving_app", "")),
              esc((channel or {}).get("receiving_facility", "")), now, "", f"{mtype}^{trigger}^{struct}", control_id,
              "P", VERSION, "", "", "AL", "NE", "", "UNICODE UTF-8")
    segs = [msh]
    if mtype == "ADT":
        segs.append(seg("EVN", trigger, now))
    segs.append(pid_segment(patient))
    if enc is not None or mtype == "ADT" and event not in ("A28", "A31"):
        loc = location(db, admission["id"]) if admission else None
        disch = admission["discharged_at"] if admission and event == "A03" else None
        segs.append(pv1_segment(db, enc, admission, loc, disch))
    for i, o in enumerate(orders, 1):
        prio = "S" if (o["priority"] or "").lower() in ("stat", "urgent") else "R"
        segs.append(seg("ORC", "NW", f"{o['id']}^HAYAH", "", esc(o["order_no"]), "", "", f"^^^^^{prio}", "", ts(o["ordered_at"])))
        segs.append(seg("OBR", str(i), f"{o['id']}^HAYAH", "", f"{esc(o['service_code'])}^{esc(o['service_name'])}^L",
                        prio, ts(None), "", "", "", "", "", "", esc(o["note"])))
    return "\r".join(segs) + "\r"


# ---------------------------------------------------------------- the outbox

def emit(db, event, patient_id=None, encounter_id=None, admission_id=None, order_ids=()):
    """Queue `event` for every channel that takes its family (ADT / ORM). Never raises into the caller's work:
    an interface problem must not stop a registration or an admission (it is logged instead)."""
    try:
        fam = EVENTS[event][3]
        chans = [c for c in channels() if fam in (c.get("events") or ["ADT", "ORM"])]
        if not chans:
            return 0
        enc = db.execute("SELECT * FROM encounters WHERE id = ?", (encounter_id,)).fetchone() if encounter_id else None
        adm = db.execute("SELECT * FROM admissions WHERE id = ?", (admission_id,)).fetchone() if admission_id else None
        patient_id = patient_id or (adm["patient_id"] if adm else enc["patient_id"])
        p = db.execute("SELECT * FROM patients WHERE id = ?", (patient_id,)).fetchone()
        if adm is not None and enc is None:
            enc = db.execute("SELECT * FROM encounters WHERE id = ?", (adm["encounter_id"],)).fetchone()
        orders = [db.execute("SELECT * FROM service_orders WHERE id = ?", (oid,)).fetchone() for oid in order_ids]
        n = 0
        for c in chans:
            cid = uuid.uuid4().hex[:20].upper()
            msg = build(db, event, cid, p, enc, adm, orders, c)
            mtype, trigger = EVENTS[event][:2]
            with db.savepoint():  # a refused insert must not spoil the registration it belongs to
                db.execute("""INSERT INTO hl7_messages (channel, event, msg_type, control_id, patient_id, encounter_id,
                                  admission_id, payload, status, next_attempt_at)
                              VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Pending', datetime('now', 'localtime'))""",
                           (c["name"], event, f"{mtype}^{trigger}", cid, patient_id, encounter_id, admission_id, msg))
            n += 1
        return n
    except Exception as e:  # noqa: BLE001 – see docstring
        current_app.logger.warning("HL7 %s for patient %s not queued: %s", event, patient_id, e)
        return 0


def parse_ack(raw, control_id):
    """(code, text) from an ACK; ('', reason) when it isn't one."""
    text = raw.decode("utf-8", "replace").strip("\x0b\x1c\r\n ")
    for s in text.replace("\n", "\r").split("\r"):
        f = s.split("|")
        if f[0] == "MSA":
            code = f[1] if len(f) > 1 else ""
            if len(f) > 2 and f[2] and f[2] != control_id:
                return "", f"ACK for another message ({f[2]})"
            return code, f[3] if len(f) > 3 else ""
    return "", "no MSA segment in the answer"


def mllp_send(host, port, message, timeout=15):
    """Send one framed message, return the raw answer (up to the end block)."""
    with socket.create_connection((host, int(port)), timeout=timeout) as s:
        s.sendall(SB + message.encode("utf-8") + EB + CR)
        buf = b""
        while not buf.endswith(EB + CR):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
            if len(buf) > 1 << 20:
                break
        return buf


def send_pending(db, now=None):
    """Send what is due on every channel. Returns {"sent": n, "error": n, "failed": n}."""
    now = now or datetime.now()
    out = {"sent": 0, "error": 0, "failed": 0}
    for c in channels():
        rows = db.execute("""SELECT * FROM hl7_messages WHERE channel = ? AND status IN ('Pending', 'Error')
                             ORDER BY id""", (c["name"],)).fetchall()
        for m in rows:
            if m["next_attempt_at"] and m["next_attempt_at"] > now.strftime("%Y-%m-%d %H:%M:%S"):
                break  # waits its turn; later messages wait behind it
            attempts = m["attempts"] + 1
            dbapi.outside_call(db)
            try:
                code, text = parse_ack(mllp_send(c["host"], c["port"], m["payload"], c.get("timeout", 15)),
                                       m["control_id"])
            except OSError as e:
                code, text = "", f"connection: {e}"
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if code in ("AA", "CA"):
                db.execute("""UPDATE hl7_messages SET status = 'Sent', attempts = ?, ack_code = ?, last_error = NULL,
                              sent_at = ? WHERE id = ?""", (attempts, code, stamp, m["id"]))
                out["sent"] += 1
                db.commit()
                continue
            if code in ("AR", "CR") or attempts >= MAX_ATTEMPTS:
                db.execute("""UPDATE hl7_messages SET status = 'Failed', attempts = ?, ack_code = ?, last_error = ?
                              WHERE id = ?""", (attempts, code or None, text[:500], m["id"]))
                out["failed"] += 1
                db.commit()
                continue  # a rejected message no longer holds the channel back
            wait = min(2 ** attempts, 60)
            db.execute("""UPDATE hl7_messages SET status = 'Error', attempts = ?, ack_code = ?, last_error = ?,
                          next_attempt_at = ? WHERE id = ?""",
                       (attempts, code or None, text[:500], (now + timedelta(minutes=wait)).strftime("%Y-%m-%d %H:%M:%S"),
                        m["id"]))
            out["error"] += 1
            db.commit()
            break  # keep the order: the channel waits for this one
    return out


# ---------------------------------------------------------------- pages

@bp.route("/")
@requires("hl7", "view")
def index():
    db = get_db()
    status = request.args.get("status", "")
    chan = request.args.get("channel", "")
    where, args = [], []
    if status in STATUSES:
        where.append("m.status = ?")
        args.append(status)
    if chan:
        where.append("m.channel = ?")
        args.append(chan)
    rows = db.execute(f"""SELECT m.id, m.channel, m.event, m.msg_type, m.control_id, m.status, m.attempts, m.ack_code,
                                 m.last_error, m.created_at, m.sent_at, m.next_attempt_at, p.mrn
                          FROM hl7_messages m LEFT JOIN patients p ON p.id = m.patient_id
                          {'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY m.id DESC LIMIT 200""", args).fetchall()
    counts = {r[0] + "|" + r[1]: r[2] for r in db.execute(
        "SELECT channel, status, COUNT(*) FROM hl7_messages GROUP BY channel, status")}
    return render_template("hl7/index.html", rows=rows, chans=channels(), counts=counts, STATUSES=STATUSES,
                           status=status, channel=chan, facility=facility())


@bp.route("/<int:mid>")
@requires("hl7", "view")
def view(mid):
    m = get_db().execute("""SELECT m.*, p.mrn, p.full_name FROM hl7_messages m LEFT JOIN patients p ON p.id = m.patient_id
                            WHERE m.id = ?""", (mid,)).fetchone()
    if m is None:
        abort(404)
    return render_template("hl7/view.html", m=m, segments=m["payload"].strip("\r").split("\r"))


@bp.route("/<int:mid>/resend", methods=("POST",))
@requires("hl7", "resend")
def resend(mid):
    db = get_db()
    m = db.execute("SELECT * FROM hl7_messages WHERE id = ?", (mid,)).fetchone()
    if m is None or m["status"] not in ("Failed", "Error", "Skipped"):
        abort(404)
    db.execute("""UPDATE hl7_messages SET status = 'Pending', attempts = 0, next_attempt_at = datetime('now', 'localtime')
                  WHERE id = ?""", (mid,))
    audit("hl7_resend", "hl7_message", mid, m["msg_type"])
    db.commit()
    flash(f"Message {m['control_id']} will be sent again.", "success")
    return redirect(url_for("hl7.view", mid=mid))


@bp.route("/<int:mid>/skip", methods=("POST",))
@requires("hl7", "resend")
def skip(mid):
    db = get_db()
    m = db.execute("SELECT * FROM hl7_messages WHERE id = ?", (mid,)).fetchone()
    if m is None or m["status"] not in ("Pending", "Error", "Failed"):
        abort(404)
    reason = request.form.get("reason", "").strip()[:200]
    if not reason:
        flash("Enter why the message is skipped (e.g. entered in the other system by hand).", "error")
        return redirect(url_for("hl7.view", mid=mid))
    db.execute("UPDATE hl7_messages SET status = 'Skipped', last_error = ? WHERE id = ?", (f"Skipped: {reason}", mid))
    audit("hl7_skip", "hl7_message", mid, reason)
    db.commit()
    flash(f"Message {m['control_id']} skipped.", "success")
    return redirect(url_for("hl7.view", mid=mid))
