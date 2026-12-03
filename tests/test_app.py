import re
from datetime import date, timedelta

import pytest

from hms import create_app
from hms.db import get_db, init_db, seed_demo

TOMORROW = (date.today() + timedelta(days=1)).isoformat()
PROFILE = {"slot_minutes": "15", "work_start": "09:00", "work_end": "13:00", "consultation_fee": "300"}
BASIC = {"first_name": "Test", "last_name": "Person", "date_of_birth": "1990-05-01",
         "gender": "Female", "phone": "9811112222"}


@pytest.fixture
def app(tmp_path):
    app = create_app({"TESTING": True, "DATABASE": str(tmp_path / "t.sqlite"), "SECRET_KEY": "test",
                      "UPLOAD_DIR": str(tmp_path / "up")})
    with app.app_context():
        init_db(admin_password="admin-pass-123")
        seed_demo()
    return app


@pytest.fixture
def client(app):
    return app.test_client()


def token(client, path="/login"):
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="_csrf" value="([^"]+)"', html).group(1)


def login(client, user="admin", pw="admin-pass-123"):
    t = token(client)
    return client.post("/login", data={"_csrf": t, "username": user, "password": pw})


def test_requires_login(client):
    assert client.get("/patients/").status_code == 302


def test_bad_password(client):
    r = login(client, pw="wrong")
    assert "Incorrect username or password" in r.get_data(as_text=True)


def test_csrf_enforced(client):
    login(client)
    r = client.post("/patients/new", data={"first_name": "A", "last_name": "B"})
    assert r.status_code == 400


def test_pages_render(client):
    login(client)
    for path in ["/", "/front-office/", "/patients/", "/patients/1", "/patients/new", "/appointments/",
                 "/appointments/?range=upcoming", "/appointments/new", "/appointments/1",
                 "/doctors/", "/doctors/new", "/doctors/1/edit", "/users/", "/users/new", "/account",
                 "/patients/1/edit", "/settings/fields", "/settings/lookups?cat=religion",
                 "/master/departments", "/master/departments/1", "/master/clinics", "/master/clinics/1",
                 "/users/new?type=Doctor", "/users/new?type=Doctor&doctor_id=2", "/users/1/edit",
                 "/users/?type=Doctor", "/doctors/?clinic_id=1"]:
        assert client.get(path, follow_redirects=True).status_code == 200, path


def test_register_patient_and_search(client, app):
    login(client)
    t = token(client, "/patients/new")
    r = client.post("/patients/new", data={"_csrf": t, **BASIC, "first_name": "Test", "last_name": "Person",
                                            "phone": "9811112222"})
    assert r.status_code == 302
    with app.app_context():
        p = get_db().execute("SELECT * FROM patients WHERE last_name = 'Person'").fetchone()
        assert p["mrn"].startswith(f"MRN{date.today().year}")
    assert "Test Person" in client.get("/patients/?q=9811112222").get_data(as_text=True)


def test_patient_validation(client):
    login(client)
    t = token(client, "/patients/new")
    r = client.post("/patients/new", data={"_csrf": t, "first_name": "", "last_name": "X",
                                            "date_of_birth": "2999-01-01"}, follow_redirects=True)
    body = r.get_data(as_text=True)
    assert "First name is required" in body and "future" in body


def test_booking_and_double_booking(client):
    login(client)
    slots = client.get(f"/appointments/slots?doctor_id=2&date={TOMORROW}").get_json()
    assert slots and slots[0] == "10:00"
    t = token(client, "/appointments/new")
    data = {"_csrf": t, "patient_id": 1, "doctor_id": 2, "appt_date": TOMORROW, "appt_time": "10:00"}
    assert client.post("/appointments/new", data=data).status_code == 302
    assert "10:00" not in client.get(f"/appointments/slots?doctor_id=2&date={TOMORROW}").get_json()
    r = client.post("/appointments/new", data={**data, "patient_id": 2}, follow_redirects=True)
    assert "no longer available" in r.get_data(as_text=True)


def test_past_date_rejected(client):
    login(client)
    t = token(client, "/appointments/new")
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    r = client.post("/appointments/new", data={"_csrf": t, "patient_id": 1, "doctor_id": 1,
                                                "appt_date": yesterday, "appt_time": "10:00"},
                    follow_redirects=True)
    assert "no longer available" in r.get_data(as_text=True)


def test_status_flow_and_doctor_role(client, app):
    login(client)
    t = token(client, "/users/new")
    client.post("/users/new", data={"_csrf": t, "username": "drasha", "full_name": "Asha",
                                    "user_type": "Doctor", "doctor_link": 1, "password": "doctor-pass-1",
                                    "active": "1", "mod_front_office": "1", **PROFILE, "clinic_id": 1})
    client.post("/logout", data={"_csrf": t})
    login(client, "drasha", "doctor-pass-1")
    # Doctor 1 owns appointment 1 (seeded); appointment 2 belongs to doctor 2.
    assert client.get("/appointments/2").status_code == 403
    assert client.get("/users/").status_code == 403
    t = token(client, "/appointments/1")
    assert client.post("/appointments/1/status", data={"_csrf": t, "status": "Cancelled"}).status_code == 403
    client.post("/appointments/1/status", data={"_csrf": t, "status": "Checked-in"})
    client.post("/appointments/1/status", data={"_csrf": t, "status": "Completed"})
    client.post("/appointments/1/notes", data={"_csrf": t, "notes": "Viral fever. Rest."})
    with app.app_context():
        a = get_db().execute("SELECT status, notes FROM appointments WHERE id = 1").fetchone()
        assert a["status"] == "Completed" and a["notes"] == "Viral fever. Rest."
    # Completed is final.
    r = client.post("/appointments/1/status", data={"_csrf": t, "status": "Scheduled"}, follow_redirects=True)
    assert "Can&#39;t change" in r.get_data(as_text=True) or "Can't change" in r.get_data(as_text=True)


def test_receptionist_cannot_manage_doctors(client):
    login(client)
    t = token(client, "/users/new")
    client.post("/users/new", data={"_csrf": t, "username": "front", "full_name": "Front Desk",
                                    "user_type": "Normal User", "password": "front-pass-1", "active": "1",
                                    "mod_front_office": "1"})
    client.post("/logout", data={"_csrf": t})
    login(client, "front", "front-pass-1")
    assert client.get("/doctors/new").status_code == 403
    assert client.get("/patients/new").status_code == 200
    t = token(client, "/patients/1")
    assert client.post("/patients/1/delete", data={"_csrf": t}).status_code == 403


def test_open_redirect_blocked(client):
    t = token(client)
    r = client.post("/login?next=//evil.example", data={"_csrf": t, "username": "admin",
                                                         "password": "admin-pass-123"})
    assert r.headers["Location"] == "/"


# ---------------- configurable registration fields ----------------

def settings_form(app, client, changes):
    """Full settings form as currently configured, with `changes` applied: {key: (visible, mandatory)}."""
    from hms import fields as F
    with app.test_request_context():
        cfg = F.config()
    data = {"_csrf": token(client, "/settings/fields")}
    for f in F.FIELDS:
        vis, man = changes.get(f.key, (cfg[f.key].visible, cfg[f.key].mandatory))
        if vis:
            data[f"v_{f.key}"] = "1"
        if man:
            data[f"m_{f.key}"] = "1"
    return data


def test_hide_middle_name_and_make_last_name_optional(client, app):
    login(client)
    data = settings_form(app, client, {"middle_name": (False, False), "last_name": (True, False),
                                       "nationality": (True, True)})
    data["l_family_name"] = "Surname"
    assert client.post("/settings/fields", data=data).status_code == 302
    html = client.get("/patients/new").get_data(as_text=True)
    assert 'name="middle_name"' not in html
    assert "Surname" in html
    t = token(client, "/patients/new")
    form = {"_csrf": t, **BASIC, "phone": "9822223333"}
    form.pop("last_name")
    r = client.post("/patients/new", data=form, follow_redirects=True)
    assert "Nationality is required" in r.get_data(as_text=True)
    r = client.post("/patients/new", data={**form, "nationality": "Indian"})
    assert r.status_code == 302


def test_locked_first_name_cannot_be_hidden(client, app):
    login(client)
    data = settings_form(app, client, {"first_name": (False, False)})
    client.post("/settings/fields", data=data)
    assert 'name="first_name"' in client.get("/patients/new").get_data(as_text=True)


def test_hidden_field_value_is_kept_on_edit(client, app):
    login(client)
    with app.app_context():
        get_db().execute("UPDATE patients SET religion = 'Hinduism' WHERE id = 1")
        get_db().commit()
    client.post("/settings/fields", data=settings_form(app, client, {"religion": (False, False)}))
    t = token(client, "/patients/1/edit")
    r = client.post("/patients/1/edit", data={"_csrf": t, **BASIC, "first_name": "Arun", "phone": "9800000001"})
    assert r.status_code == 302
    with app.app_context():
        p = get_db().execute("SELECT religion, full_name FROM patients WHERE id = 1").fetchone()
        assert p["religion"] == "Hinduism" and p["full_name"] == "Arun Person"


def test_mandatory_documents_and_rows(client, app):
    import json
    login(client)
    client.post("/settings/fields", data=settings_form(app, client, {"documents": (True, True)}))
    t = token(client, "/patients/new")
    form = {"_csrf": t, **BASIC, "phone": "9833334444"}
    r = client.post("/patients/new", data=form, follow_redirects=True)
    assert "Add at least one entry under Identification documents" in r.get_data(as_text=True)
    bad = [{"doc_type": "Passport", "doc_value": "", "doc_valid_from": "2025-01-01"}]
    r = client.post("/patients/new", data={**form, "documents_json": json.dumps(bad)}, follow_redirects=True)
    assert "Document number is required" in r.get_data(as_text=True)
    good = [{"doc_type": "Passport", "doc_value": "P1234567", "doc_valid_from": "2025-01-01",
             "doc_valid_to": "2035-01-01"}]
    r = client.post("/patients/new", data={**form, "documents_json": json.dumps(good)})
    assert r.status_code == 302
    pid = int(r.headers["Location"].rsplit("/", 1)[1])
    assert "P1234567" in client.get(f"/patients/{pid}").get_data(as_text=True)
    assert "Test Person" in client.get("/patients/?q=P1234567").get_data(as_text=True)


def test_invalid_dropdown_value_rejected(client):
    login(client)
    t = token(client, "/patients/new")
    r = client.post("/patients/new", data={"_csrf": t, **BASIC, "gender": "Robot"}, follow_redirects=True)
    assert "Choose a valid gender" in r.get_data(as_text=True)


def test_lookup_add_and_disable(client, app):
    login(client)
    t = token(client, "/settings/lookups?cat=religion")
    client.post("/settings/lookups", data={"_csrf": t, "cat": "religion", "action": "add", "value": "Zoroastrianism"})
    assert "Zoroastrianism" in client.get("/patients/new").get_data(as_text=True)
    with app.app_context():
        lid = get_db().execute("SELECT id FROM lookups WHERE value = 'Zoroastrianism'").fetchone()["id"]
    client.post("/settings/lookups", data={"_csrf": t, "cat": "religion", "action": "toggle", "id": lid})
    assert "Zoroastrianism" not in client.get("/patients/new").get_data(as_text=True)


def test_receptionist_cannot_open_settings(client):
    login(client)
    t = token(client, "/users/new")
    client.post("/users/new", data={"_csrf": t, "username": "desk", "full_name": "Desk",
                                    "user_type": "Normal User", "password": "desk-pass-1", "active": "1",
                                    "mod_front_office": "1"})
    client.post("/logout", data={"_csrf": t})
    login(client, "desk", "desk-pass-1")
    assert client.get("/settings/fields").status_code == 403


def test_photo_upload(client, app):
    import io
    login(client)
    t = token(client, "/patients/new")
    data = {"_csrf": t, **BASIC, "phone": "9844445555", "photo": (io.BytesIO(b"\x89PNG fake"), "me.png")}
    r = client.post("/patients/new", data=data, content_type="multipart/form-data")
    pid = int(r.headers["Location"].rsplit("/", 1)[1])
    assert client.get(f"/patients/{pid}/photo").status_code == 200
    data = {"_csrf": t, **BASIC, "phone": "9855556666", "photo": (io.BytesIO(b"x"), "evil.exe")}
    r = client.post("/patients/new", data=data, content_type="multipart/form-data", follow_redirects=True)
    assert "Photo must be" in r.get_data(as_text=True)


# ---------------- modules, master data, personnel ----------------

def make_user(client, username, user_type="Normal User", modules=("front_office",), **extra):
    t = token(client, "/users/new")
    data = {"_csrf": t, "username": username, "full_name": username.title(), "user_type": user_type,
            "password": "secret-pass-1", "active": "1", **{f"mod_{m}": "1" for m in modules}, **extra}
    return client.post("/users/new", data=data)


def relogin(client, username, pw="secret-pass-1"):
    client.post("/logout", data={"_csrf": token(client, "/account")})
    login(client, username, pw)


def test_home_shows_only_permitted_modules(client):
    login(client)
    html = client.get("/").get_data(as_text=True)
    assert "Front Office" in html and "Master" in html and "Personnel" in html
    make_user(client, "nurse1", "Nurse")
    relogin(client, "nurse1")
    html = client.get("/").get_data(as_text=True)
    assert "Front Office" in html and "Clinics (Specialty)" not in html
    fo = client.get("/front-office/").get_data(as_text=True)
    assert "Front office today" in fo and "Dashboard" in fo
    assert client.get("/master/departments").status_code == 403
    assert client.get("/users/").status_code == 403
    assert client.get("/settings/fields").status_code == 403
    assert client.get("/patients/").status_code == 200


def test_personnel_user_cannot_create_or_edit_admins(client, app):
    login(client)
    make_user(client, "hr1", modules=("personnel",))
    relogin(client, "hr1")
    assert client.get("/users/").status_code == 200
    assert client.get("/patients/").status_code == 403
    assert client.get("/front-office/").status_code == 403
    assert "Front office today" not in client.get("/").get_data(as_text=True)
    assert client.get("/users/1/edit").status_code == 403  # the admin account
    make_user(client, "sneaky", modules=("personnel",), is_admin="1")
    with app.app_context():
        assert get_db().execute("SELECT role FROM users WHERE username = 'sneaky'").fetchone()["role"] != "admin"


def test_create_doctor_user_makes_bookable_profile(client, app):
    login(client)
    r = make_user(client, "drnew", "Doctor", **PROFILE, clinic_id="2", specialization="MD")
    assert r.status_code == 302
    with app.app_context():
        u = get_db().execute("SELECT * FROM users WHERE username = 'drnew'").fetchone()
        d = get_db().execute("SELECT * FROM doctors WHERE id = ?", (u["doctor_id"],)).fetchone()
        clinic = get_db().execute("SELECT * FROM clinics WHERE id = 2").fetchone()
    assert u["role"] == "doctor" and d["clinic_id"] == 2 and d["department_id"] == clinic["department_id"]
    assert client.get(f"/appointments/slots?doctor_id={d['id']}&date={TOMORROW}").get_json()
    assert "drnew" in client.get("/doctors/").get_data(as_text=True)


def test_doctor_user_requires_profile_fields(client):
    login(client)
    r = make_user(client, "drbad", "Doctor", slot_minutes="7", work_start="18:00", work_end="09:00")
    body = r.get_data(as_text=True)
    assert "department or clinic" in body and "slot length" in body


def test_changing_doctor_to_nurse_deactivates_profile(client, app):
    login(client)
    make_user(client, "drx", "Doctor", **PROFILE, clinic_id="1")
    with app.app_context():
        u = get_db().execute("SELECT * FROM users WHERE username = 'drx'").fetchone()
    t = token(client, f"/users/{u['id']}/edit")
    client.post(f"/users/{u['id']}/edit", data={"_csrf": t, "username": "drx", "full_name": "Drx",
                                                "user_type": "Nurse", "active": "1", "mod_front_office": "1"})
    with app.app_context():
        assert get_db().execute("SELECT active FROM doctors WHERE id = ?", (u["doctor_id"],)).fetchone()[0] == 0
        assert get_db().execute("SELECT role FROM users WHERE id = ?", (u["id"],)).fetchone()[0] == "receptionist"


def test_departments_and_clinics(client, app):
    login(client)
    t = token(client, "/master/departments")
    client.post("/master/departments", data={"_csrf": t, "name": "Endocrinology", "code": "endo", "active": "1"})
    r = client.post("/master/departments", data={"_csrf": t, "name": "endocrinology", "active": "1"},
                    follow_redirects=True)
    assert "already exists" in r.get_data(as_text=True)
    with app.app_context():
        dep = get_db().execute("SELECT * FROM departments WHERE name = 'Endocrinology'").fetchone()
    assert dep["code"] == "ENDO"
    client.post("/master/clinics", data={"_csrf": t, "name": "Diabetes Clinic", "department_id": dep["id"],
                                         "active": "1"})
    html = client.get(f"/master/clinics?department_id={dep['id']}").get_data(as_text=True)
    assert "Diabetes Clinic" in html
    r = client.post("/master/clinics", data={"_csrf": t, "name": "Orphan"}, follow_redirects=True)
    assert "Choose a department" in r.get_data(as_text=True)
