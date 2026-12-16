"""CSSD loaner (vendor) sets and the implant register (phase 59c-3; SFDA traceability).

Loaner sets: a vendor lends an instrument / implant set for a surgery. It is received under a loaner number (LN…,
`cssd_loaners`) with its instruments counted; a temporary set (`cssd_sets.vendor_id`, code = loaner number) and one
copy are created so it runs the normal cycle before use – wash, inspection, packing, sterilization (implant loads wait
for a negative BI) – and is issued for its surgery like any set (`case_target` adds the surgery's loaner sets). After
use it is received dirty and washed again (decontaminated) before it goes back to the vendor with a return count; the
copy is then Retired and the temporary set made inactive.

Implant register: each implant placed in a patient is recorded on the OT case from its GS1 / UDI barcode
(`drugs.parse_barcode`: GTIN, lot, expiry, serial) – Item Master item matched by GTIN when there is one, else typed –
in `ot_implant_uses` (patient, visit, OT request / case, optional loaner set, the OT charge line of the same item when
there is one). `cssd.implants` finds the patients for a GTIN / lot / serial (an SFDA field safety notice).

Blueprint `cssdloan` (/cssd/loaners, on menu `cssd_process`).
"""
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..db import audit, get_db
from ..diagnostics import next_no
from ..errors import RuleError
from ..modules import requires
from . import add_copies, log, now_str, save_version

bp = Blueprint("cssdloan", __name__, url_prefix="/cssd/loaners")

LOANER_STATUSES = ["Received", "Returned"]
RETURNABLE = ("Washed", "Packed", "Sterile")   # decontaminated before it leaves


def parse_items(raw):
    """'2 x Bone holding forceps' per line → [(qty, name)]; a line without a quantity counts 1."""
    out = []
    for line in (raw or "").splitlines():
        line = " ".join(line.split())
        if not line:
            continue
        qty, name = 1, line
        head = line.split(" ", 1)
        if len(head) == 2 and head[0].isdigit():
            qty, name = int(head[0]), head[1]
            if name[:2].lower() == "x ":
                name = name[2:]
        out.append((qty, name[:120]))
    return out


LOANER_SQL = """SELECT l.*, v.name AS vendor_name, r.request_no, p.full_name AS patient_name, p.mrn, c.status AS copy_status,
                       c.barcode, u.full_name AS received_name, ru.full_name AS returned_name
                FROM cssd_loaners l JOIN vendors v ON v.id = l.vendor_id LEFT JOIN ot_requests r ON r.id = l.ot_request_id
                LEFT JOIN patients p ON p.id = r.patient_id LEFT JOIN cssd_copies c ON c.id = l.copy_id
                LEFT JOIN users u ON u.id = l.received_by LEFT JOIN users ru ON ru.id = l.returned_by"""


@bp.route("/", methods=("GET", "POST"))
@requires("cssd_process", "view")
def index():
    db = get_db()
    vendors = db.execute("SELECT id, code, name FROM vendors WHERE active = 1 ORDER BY name").fetchall()
    cases = db.execute("""SELECT r.id, r.request_no, r.scheduled_start, p.full_name AS patient_name, p.mrn FROM ot_requests r
                          JOIN patients p ON p.id = r.patient_id
                          WHERE r.status IN ('Requested', 'PAC done', 'Scheduled', 'Postponed', 'In OT')
                          ORDER BY r.scheduled_start IS NULL, r.scheduled_start, r.id DESC LIMIT 80""").fetchall()
    form = request.form
    if request.method == "POST":
        from ..modules import require
        require("cssd_process", "edit")
        errors = []
        vendor = next((v for v in vendors if v["id"] == form.get("vendor_id", type=int)), None)
        if vendor is None:
            errors.append("Choose the vendor lending the set.")
        name = " ".join((form.get("name") or "").split())[:100]
        if not name:
            errors.append("Enter the loaner set's name.")
        items = parse_items(form.get("items"))
        if not items:
            errors.append("List the instruments received, one per line (2 x Bone holding forceps).")
        elif any(q < 1 or q > 500 for q, _ in items):
            errors.append("Each quantity must be between 1 and 500.")
        rid = form.get("ot_request_id", type=int) or None
        if rid and not any(c["id"] == rid for c in cases):
            errors.append("Choose an open surgery from the list.")
        due_back = (form.get("due_back") or "")[:10] or None
        if due_back and due_back < now_str()[:10]:
            errors.append("The return date is in the past.")
        checker = form.get("checked_by", type=int)
        if not checker or checker == g.user["id"] or not db.execute(
                "SELECT 1 FROM users WHERE id = ? AND active = 1", (checker,)).fetchone():
            errors.append("A second person checks the count of a loaner set.")
        if errors:
            for m in dict.fromkeys(errors):
                flash(m, "error")
        else:
            no = next_no(db, "cssd_loaners", "loaner_no", "LN")
            packaging = db.execute("SELECT id FROM cssd_packaging WHERE active = 1 ORDER BY shelf_life_days DESC, id").fetchone()
            implant = 1 if form.get("implant") else 0
            sid = db.execute("""INSERT INTO cssd_sets (code, name, packaging_id, implant, notes, vendor_id, created_by)
                                VALUES (?, ?, ?, ?, ?, ?, ?)""",
                             (no, f"{name} ({vendor['name']})"[:120], packaging["id"] if packaging else None, implant,
                              "Loaner set", vendor["id"], g.user["id"])).lastrowid
            for n, (q, item) in enumerate(items):
                db.execute("INSERT INTO cssd_set_items (set_id, name, qty, sort) VALUES (?, ?, ?, ?)", (sid, item, q, n))
            save_version(db, sid, note="Loaner set as received")
            set_row = db.execute("SELECT * FROM cssd_sets WHERE id = ?", (sid,)).fetchone()
            add_copies(db, set_row, 1)
            cid = db.execute("SELECT id FROM cssd_copies WHERE set_id = ?", (sid,)).fetchone()["id"]
            note = " ".join((form.get("note") or "").split())[:300] or None
            lid = db.execute("""INSERT INTO cssd_loaners (loaner_no, vendor_id, ot_request_id, set_id, copy_id, name, implant,
                                                         due_back, note, received_by, checked_by)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                             (no, vendor["id"], rid, sid, cid, name, implant, due_back, note, g.user["id"], checker)).lastrowid
            log(db, cid, "Loaner received", note=f"{no} · {vendor['name']}", user_id=g.user["id"])
            audit("create", "cssd_loaner", lid, no)
            db.commit()
            flash(f"Loaner set {no} received: it goes through washing, inspection, packing and sterilization before use.",
                  "success")
            return redirect(url_for("cssdloan.index"))
    show = request.args.get("show") if request.args.get("show") in ("open", "all") else "open"
    rows = db.execute(f"{LOANER_SQL} {'WHERE l.status = ' + chr(39) + 'Received' + chr(39) if show == 'open' else ''} "
                      "ORDER BY l.received_at DESC LIMIT 200").fetchall()
    users = db.execute("""SELECT id, full_name FROM users WHERE active = 1 AND id != ? AND username IS NOT NULL
                          ORDER BY full_name""", (g.user["id"],)).fetchall()
    return render_template("cssd/loaners.html", rows=rows, show=show, vendors=vendors, cases=cases, users=users,
                           form=form, returnable=RETURNABLE, today=now_str()[:10])


@bp.route("/<int:lid>/return", methods=("POST",))
@requires("cssd_process", "edit")
def give_back(lid):
    """Back to the vendor: decontaminated first (washed or later), the count checked (shortfall needs a note)."""
    db = get_db()
    l = db.execute(LOANER_SQL + " WHERE l.id = ?", (lid,)).fetchone()
    if l is None:
        abort(404)
    back = url_for("cssdloan.index")
    if l["status"] != "Received":
        raise RuleError("This loaner set has already gone back to the vendor.", back=back)
    if l["copy_status"] not in RETURNABLE:
        raise RuleError("Wash (decontaminate) the loaner set before it goes back to the vendor.", back=back)
    count_ok = 1 if request.form.get("count_ok") else 0
    note = " ".join((request.form.get("return_note") or "").split())[:300] or None
    if not count_ok and not note:
        raise RuleError("Describe what is missing or damaged in the returned set.", back=back)
    collected = " ".join((request.form.get("collected_by") or "").split())[:80]
    if not collected:
        raise RuleError("Enter who collects the set for the vendor.", back=back)
    db.execute("""UPDATE cssd_loaners SET status = 'Returned', returned_at = ?, returned_by = ?, return_count_ok = ?,
                  return_note = ?, collected_by = ? WHERE id = ?""",
               (now_str(), g.user["id"], count_ok, note, collected, lid))
    k = db.execute("SELECT pack_id FROM cssd_copies WHERE id = ?", (l["copy_id"],)).fetchone()
    if k and k["pack_id"]:
        from . import leave_store
        leave_store(db, k["pack_id"])
        db.execute("UPDATE cssd_packs SET status = 'Returned unused' WHERE id = ? AND status IN ('Packed', 'Sterile')",
                   (k["pack_id"],))
    db.execute("UPDATE cssd_copies SET status = 'Retired', pack_id = NULL, updated_at = ? WHERE id = ?", (now_str(), l["copy_id"]))
    db.execute("UPDATE cssd_sets SET active = 0 WHERE id = ?", (l["set_id"],))
    log(db, l["copy_id"], "Loaner returned", note=f"{l['vendor_name']} · {collected}" + ("" if count_ok else f" · {note}"),
        user_id=g.user["id"])
    audit("cssd_loaner_return", "cssd_loaner", lid, "count ok" if count_ok else note)
    db.commit()
    flash(f"Loaner set {l['loaner_no']} returned to {l['vendor_name']}.", "success")
    return redirect(back)


@bp.route("/implants")
@requires("cssd_process", "view")
def implants():
    """Implant register: who received an implant with this GTIN / lot / serial (or name)."""
    db = get_db()
    q = " ".join((request.args.get("q") or "").split())[:80]
    rows = []
    if q:
        from ..drugs import parse_barcode
        parsed = parse_barcode(q) if q[:1] in "(0" else None
        keys = [x for x in (parsed and parsed["gtin"], parsed and parsed["lot"], parsed and parsed.get("serial")) if x]
        if not keys:
            keys = [q]
        like = [f"%{k}%" for k in keys]
        cond = " OR ".join("(u.gtin LIKE ? OR u.lot LIKE ? OR u.serial LIKE ? OR u.description LIKE ?)" for _ in like)
        args = [x for k in like for x in (k, k, k, k)]
        rows = db.execute(f"""SELECT u.*, p.full_name AS patient_name, p.mrn, r.request_no, l.loaner_no, v.name AS vendor_name
                              FROM ot_implant_uses u JOIN patients p ON p.id = u.patient_id
                              LEFT JOIN ot_requests r ON r.id = u.request_id LEFT JOIN cssd_loaners l ON l.id = u.loaner_id
                              LEFT JOIN vendors v ON v.id = l.vendor_id
                              WHERE u.removed_at IS NULL AND ({cond}) ORDER BY u.recorded_at DESC LIMIT 300""", args).fetchall()
        audit("view", "implant_register", None, q)
        db.commit()
    return render_template("cssd/implants.html", q=q, rows=rows)
