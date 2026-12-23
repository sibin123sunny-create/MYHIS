"""Software licence register (BIT-5)."""
import re
from datetime import date, datetime, timedelta
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from .db import audit, get_db
from .diagnostics import next_no
from .modules import can, requires

bp = Blueprint("sw_licences", __name__, url_prefix="/sw-licences")
TYPES = ("Per user", "Per device", "Concurrent", "Site", "Subscription", "Open source")
KEY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{15,}")  # looks like a full key

def _text(form, name, limit):
    return " ".join((form.get(name) or "").split())[:limit]

def _date(form, name, label, errors, required=False):
    v = (form.get(name) or "").strip()
    if not v:
        if required: errors.append(f"{label} is required.")
        return None
    try: date.fromisoformat(v)
    except ValueError: errors.append(f"Enter a valid {label.lower()}.")
    return v

def _licence(db, lid):
    r = db.execute("""SELECT l.*, c.contract_no, u.full_name AS owner_name
                      FROM sw_licences l LEFT JOIN asset_contracts c ON c.id=l.contract_id
                      LEFT JOIN users u ON u.id=l.owner_user_id WHERE l.id=?""", (lid,)).fetchone()
    if not r: abort(404)
    return r

def _form(form, errors):
    key_ref = _text(form, "key_reference", 200) or None
    key_last4 = _text(form, "key_last4", 8) or None
    # never store full keys/passwords
    for val, label in ((key_ref, "Key reference"), (key_last4, "Key last 4")):
        if val and KEY_RE.search(val) and len(re.sub(r'[^A-Za-z0-9-]','', val)) >= 16:
            errors.append(f"{label} must not contain a full licence key. Store only a reference/location and last 4 characters.")
    data = {
        "product": _text(form, "product", 160),
        "publisher": _text(form, "publisher", 120) or None,
        "version": _text(form, "version", 60) or None,
        "licence_type": (form.get("licence_type") or "").strip(),
        "seats": form.get("seats", type=int),
        "start_date": _date(form, "start_date", "Start date", errors),
        "expiry_date": _date(form, "expiry_date", "Expiry date", errors),
        "cost": None,
        "contract_id": form.get("contract_id", type=int),
        "owner_user_id": form.get("owner_user_id", type=int),
        "approved_software": 1 if form.get("approved_software") else 0,
        "key_reference": key_ref,
        "key_last4": key_last4[-4:] if key_last4 else None,
        "note": _text(form, "note", 1000) or None,
        "active": 1 if form.get("active", "1") == "1" else 0,
    }
    raw = (form.get("cost") or "").strip()
    if raw:
        try: data["cost"] = round(float(raw), 2)
        except ValueError: errors.append("Cost must be a number.")
    if not data["product"]: errors.append("Product is required.")
    if data["licence_type"] not in TYPES: errors.append("Choose a licence type.")
    if data["licence_type"] in ("Site","Open source"):
        data["seats"] = None
    elif data["seats"] is None or data["seats"] < 0:
        errors.append("Seats must be 0 or more.")
    if data["start_date"] and data["expiry_date"]:
        try:
            if date.fromisoformat(data["expiry_date"]) < date.fromisoformat(data["start_date"]):
                errors.append("Expiry date must be on or after start date.")
        except ValueError: pass
    return data

@bp.route("/")
@requires("sw_licences", "view")
def index():
    db = get_db()
    q = (request.args.get("q") or "").strip()
    expiring = request.args.get("expiring", type=int)
    where=["1=1"]; args=[]
    if q:
        like=f"%{q}%"; where.append("(l.product LIKE ? OR l.publisher LIKE ? OR l.licence_no LIKE ?)"); args += [like,like,like]
    if expiring in (30,60,90):
        today=date.today().isoformat(); upto=(date.today()+timedelta(days=expiring)).isoformat()
        where.append("l.expiry_date IS NOT NULL AND l.expiry_date>=? AND l.expiry_date<=?"); args += [today, upto]
    rows = db.execute(f"""SELECT l.*, (SELECT COUNT(*) FROM sw_licence_assignments a WHERE a.licence_id=l.id AND a.ended_at IS NULL) AS used_seats,
                                 (SELECT COUNT(*) FROM sw_licence_assignments a LEFT JOIN users u ON u.id = a.user_id
                                  LEFT JOIN assets ast ON ast.id = a.asset_id
                                  WHERE a.licence_id = l.id AND a.ended_at IS NULL
                                    AND ((a.user_id IS NOT NULL AND u.active = 0) OR ast.status = 'Disposed')) AS to_release
                          FROM sw_licences l WHERE {' AND '.join(where)} ORDER BY l.expiry_date IS NULL, l.expiry_date, l.id DESC LIMIT 500""", args).fetchall()
    return render_template("sw_licences/index.html", rows=rows, q=q, expiring=expiring or "", today=date.today().isoformat())

@bp.route("/new", methods=("GET","POST"))
@requires("sw_licences", "create")
def new():
    db = get_db()
    if request.method == "POST":
        errors=[]; data=_form(request.form, errors)
        if data["contract_id"] and not db.execute("SELECT 1 FROM asset_contracts WHERE id=?", (data["contract_id"],)).fetchone():
            errors.append("Choose a valid contract.")
        if data["owner_user_id"] and not db.execute("SELECT 1 FROM users WHERE id=? AND active=1", (data["owner_user_id"],)).fetchone():
            errors.append("Choose a valid owner.")
        if errors:
            for m in errors: flash(m, "error")
            return render_template("sw_licences/form.html", current=data, edit=False, types=TYPES, **_choices(db))
        data["licence_no"] = next_no(db, "sw_licences", "licence_no", "LIC")
        data["created_by"]=g.user["id"]
        cols=",".join(data.keys()); marks=",".join("?" for _ in data)
        lid = db.execute(f"INSERT INTO sw_licences ({cols}) VALUES ({marks})", list(data.values())).lastrowid
        audit("create","sw_licence",lid,data["licence_no"]); db.commit()
        flash(f"Licence {data['licence_no']} saved.", "success")
        return redirect(url_for("sw_licences.view", lid=lid))
    return render_template("sw_licences/form.html", current={"licence_type":"Per user","active":1,"approved_software":0}, edit=False, types=TYPES, **_choices(db))

@bp.route("/<int:lid>")
@requires("sw_licences", "view")
def view(lid):
    db = get_db(); lic=_licence(db,lid)
    assignments = db.execute("""SELECT a.*, u.full_name AS user_name, u.active AS user_active, ast.asset_tag, ast.name AS asset_name, ast.status AS asset_status
                                FROM sw_licence_assignments a
                                LEFT JOIN users u ON u.id=a.user_id
                                LEFT JOIN assets ast ON ast.id=a.asset_id
                                WHERE a.licence_id=? ORDER BY a.ended_at IS NOT NULL, a.assigned_at DESC""", (lid,)).fetchall()
    used = sum(1 for a in assignments if not a["ended_at"])
    seats = lic["seats"]
    pct = round((used / seats * 100), 1) if seats else None
    return render_template("sw_licences/view.html", lic=lic, assignments=assignments, used=used, seats=seats, pct=pct,
                           users=db.execute("SELECT id, full_name, active FROM users WHERE active=1 ORDER BY full_name").fetchall(),
                           assets=db.execute("SELECT id, asset_tag, name FROM assets WHERE status!='Disposed' ORDER BY asset_tag").fetchall(),
                           today=date.today().isoformat())

@bp.route("/<int:lid>/edit", methods=("GET","POST"))
@requires("sw_licences", "edit")
def edit(lid):
    db=get_db(); lic=_licence(db,lid)
    if request.method=="POST":
        errors=[]; data=_form(request.form, errors)
        if errors:
            for m in errors: flash(m,"error")
            data["id"]=lid; data["licence_no"]=lic["licence_no"]
            return render_template("sw_licences/form.html", current=data, edit=True, types=TYPES, **_choices(db))
        data["updated_at"]=datetime.now().strftime("%Y-%m-%d %H:%M:%S"); data["updated_by"]=g.user["id"]
        sets=",".join(f"{k}=?" for k in data)
        db.execute(f"UPDATE sw_licences SET {sets} WHERE id=?", [*data.values(), lid])
        audit("edit","sw_licence",lid); db.commit(); flash("Licence saved.","success")
        return redirect(url_for("sw_licences.view", lid=lid))
    return render_template("sw_licences/form.html", current=dict(lic), edit=True, types=TYPES, **_choices(db))

def _choices(db):
    return {
        "contracts": db.execute("SELECT id, contract_no, kind FROM asset_contracts WHERE status!='Terminated' ORDER BY id DESC").fetchall(),
        "owners": db.execute("SELECT id, full_name FROM users WHERE active=1 ORDER BY full_name").fetchall(),
    }

@bp.route("/<int:lid>/assign", methods=("POST",))
@requires("sw_licences", "edit")
def assign(lid):
    db=get_db(); lic=_licence(db,lid)
    user_id = request.form.get("user_id", type=int)
    asset_id = request.form.get("asset_id", type=int)
    trueup_reason = _text(request.form, "trueup_reason", 300) or None
    if not user_id and not asset_id:
        flash("Choose a user or an asset.", "error"); return redirect(url_for("sw_licences.view", lid=lid))
    if user_id and not db.execute("SELECT 1 FROM users WHERE id=? AND active=1",(user_id,)).fetchone():
        flash("Choose a valid user.", "error"); return redirect(url_for("sw_licences.view", lid=lid))
    if asset_id and not db.execute("SELECT 1 FROM assets WHERE id=?",(asset_id,)).fetchone():
        flash("Choose a valid asset.", "error"); return redirect(url_for("sw_licences.view", lid=lid))
    if lic["licence_type"] == "Per user" and not user_id:
        flash("Per-user licences must be assigned to a user.", "error"); return redirect(url_for("sw_licences.view", lid=lid))
    if lic["licence_type"] == "Per device" and not asset_id:
        flash("Per-device licences must be assigned to an asset.", "error"); return redirect(url_for("sw_licences.view", lid=lid))
    # duplicate active assignment
    dup = db.execute("""SELECT 1 FROM sw_licence_assignments WHERE licence_id=? AND ended_at IS NULL
                        AND ((user_id IS NOT NULL AND user_id=?) OR (asset_id IS NOT NULL AND asset_id=?))""",
                     (lid, user_id, asset_id)).fetchone()
    if dup:
        flash("This user/asset already has an active assignment.", "error"); return redirect(url_for("sw_licences.view", lid=lid))
    used = db.execute("SELECT COUNT(*) FROM sw_licence_assignments WHERE licence_id=? AND ended_at IS NULL",(lid,)).fetchone()[0]
    seats = lic["seats"]
    if seats is not None and used >= seats:
        if not (can("sw_licences","approve") and trueup_reason):
            flash("No seats available. An approve user must record a true-up reason to exceed seats.", "error")
            return redirect(url_for("sw_licences.view", lid=lid))
    db.execute("""INSERT INTO sw_licence_assignments (licence_id,user_id,asset_id,assigned_by,trueup_reason)
                  VALUES (?,?,?,?,?)""", (lid, user_id, asset_id, g.user["id"], trueup_reason))
    audit("assign","sw_licence",lid, f"user={user_id} asset={asset_id}"); db.commit(); flash("Assignment saved.","success")
    return redirect(url_for("sw_licences.view", lid=lid))

@bp.route("/<int:lid>/unassign/<int:aid>", methods=("POST",))
@requires("sw_licences", "edit")
def unassign(lid, aid):
    db=get_db(); _licence(db,lid)
    db.execute("UPDATE sw_licence_assignments SET ended_at=datetime('now','localtime'), ended_by=? WHERE id=? AND licence_id=? AND ended_at IS NULL",
               (g.user["id"], aid, lid))
    audit("unassign","sw_licence",lid,str(aid)); db.commit(); flash("Assignment ended.","success")
    return redirect(url_for("sw_licences.view", lid=lid))
