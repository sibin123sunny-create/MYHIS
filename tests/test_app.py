import re
from datetime import date, datetime, timedelta

import pytest

from hms import create_app
from hms.db import get_db, init_db, seed_demo

TOMORROW = (date.today() + timedelta(days=1)).isoformat()
PROFILE = {"slot_minutes": "15", "work_start": "09:00", "work_end": "13:00", "et_1": "1", "fee_1": "300"}
BASIC = {"first_name": "Test", "last_name": "Person", "date_of_birth": "1990-05-01",
         "gender": "Female", "phone": "9811112222"}


@pytest.fixture
def app(tmp_path):
    app = create_app({"TESTING": True, "DATABASE": str(tmp_path / "t.sqlite"), "SECRET_KEY": "test",
                      "UPLOAD_DIR": str(tmp_path / "up"), "DOWNTIME_DIR": str(tmp_path / "downtime"),
                      "DR_DIR": str(tmp_path / "dr"), "DR_STORE": str(tmp_path / "drs"),
                      "DR_MARKER": str(tmp_path / "dr_restored.json"), "BACKUP_FOLDERS": [],
                      "HL7_CHANNELS": []})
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
                 "/doctors/", "/doctors/new", "/doctors/1/edit", "/doctors/1/link", "/employees/",
                 "/employees/new", "/account", "/patients/1/edit", "/settings/fields",
                 "/settings/lookups?cat=religion", "/master/departments", "/master/departments/1",
                 "/master/clinics", "/master/clinics/1", "/master/vitals", "/master/vitals/1",
                 "/master/vital-categories", "/master/vital-categories/2", "/master/vital-templates", "/master/vital-templates/new",
                 "/master/vital-templates/1", "/nursing/templates/", "/employees/new?type=Doctor",
                 "/employees/new?type=Doctor&doctor_id=2", "/employees/1/edit", "/employees/?type=Doctor",
                 "/doctors/?clinic_id=1", "/users/", "/users/new", "/users/1/edit",
                 "/patients/1/print", "/appointments/1/print", "/billing/", "/emr/", "/emr/?tab=walkin",
                 "/emr/patient/1", "/emr/patient/1?tab=medications", "/emr/patient/1?tab=reports",
                 "/emr/patient/1?tab=visits", "/encounters/token-display", "/master/deleted/?kind=medication",
                 "/nursing/", "/nursing/?tab=done", "/master/deleted/?kind=vitals", "/emr/patient/1?tab=vitals",
                 "/master/templates/", "/master/templates/new", "/master/templates/1", "/master/templates/1/heading/1",
                 "/master/templates/1/preview", "/notes/nursing", "/emr/patient/1?tab=notes",
                 "/master/deleted/?kind=clinical_note"]:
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
    html = client.get("/appointments/new").get_data(as_text=True)
    # the patient picker must not sit in a <label>: a click on a result would also click "Change" and clear it
    picker = html[html.index('id="registeredBox"'):html.index('id="guestBox"')]
    assert "<label" not in picker and 'id="changePatient"' in picker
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
    pid = int(r.headers["Location"].split("?")[0].rsplit("/", 1)[1])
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


def test_photo_upload(client, app):
    import io
    login(client)
    t = token(client, "/patients/new")
    data = {"_csrf": t, **BASIC, "phone": "9844445555", "photo": (io.BytesIO(b"\x89PNG fake"), "me.png")}
    r = client.post("/patients/new", data=data, content_type="multipart/form-data")
    pid = int(r.headers["Location"].split("?")[0].rsplit("/", 1)[1])
    assert client.get(f"/patients/{pid}/photo").status_code == 200
    data = {"_csrf": t, **BASIC, "phone": "9855556666", "photo": (io.BytesIO(b"x"), "evil.exe")}
    r = client.post("/patients/new", data=data, content_type="multipart/form-data", follow_redirects=True)
    assert "Photo must be" in r.get_data(as_text=True)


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


# ---------------- employees, doctors, User Management ----------------

FRONT_DESK = ["fo_dashboard:view", "patients:view", "patients:create", "patients:edit", "patients:print",
              "appointments:view", "appointments:create", "appointments:edit", "appointments:cancel",
              "appointments:print", "encounters:view", "encounters:create", "encounters:edit",
              "encounters:cancel", "encounters:print"]
DOCTOR = ["fo_dashboard:view", "patients:view", "appointments:view", "appointments:edit", "appointments:consult",
          "encounters:view", "encounters:consult", "emr_patients:view", "emr_patients:consult"]
ENCOUNTER = {"encounter_type": "OP", "visit_type": "New", "payer_type": "Self pay", "referral_source": "Self"}


def check_in(client, aid, **extra):
    """Check in an appointment: the encounter form, posted."""
    t = token(client, f"/encounters/new?appointment_id={aid}")
    return client.post("/encounters/new", data={"_csrf": t, "appointment_id": aid, **ENCOUNTER, **extra})


def make_employee(client, app, name, user_type="Normal User", **extra):
    t = token(client, "/employees/new")
    client.post("/employees/new", data={"_csrf": t, "full_name": name, "user_type": user_type, "active": "1",
                                        **extra})
    with app.app_context():
        return get_db().execute("SELECT id FROM users WHERE full_name = ? ORDER BY id DESC",
                                (name,)).fetchone()["id"]


def make_login(client, eid, username, privs=(), pw="secret-pass-1", **extra):
    t = token(client, "/users/new")
    data = {"_csrf": t, "employee_id": eid, "username": username, "password": pw, "confirm_password": pw,
            **{f"p:{p}": "1" for p in privs}, **extra}
    return client.post("/users/new", data=data)


def make_user(client, app, username, privs=FRONT_DESK, user_type="Normal User"):
    eid = make_employee(client, app, username.title(), user_type)
    make_login(client, eid, username, privs)
    return eid


def relogin(client, username, pw="secret-pass-1"):
    client.post("/logout", data={"_csrf": token(client, "/account")})
    login(client, username, pw)


def test_status_flow_and_doctor_privileges(client, app):
    login(client)
    eid = make_employee(client, app, "Dr. Asha Menon", "Doctor")
    client.post("/doctors/1/link", data={"_csrf": token(client, "/doctors/1/link"), "user_id": eid})
    make_login(client, eid, "drasha", DOCTOR)
    relogin(client, "drasha")
    # Doctor 1 owns appointment 1 (seeded); appointment 2 belongs to doctor 2.
    assert client.get("/appointments/2").status_code == 403
    assert client.get("/employees/").status_code == 403
    t = token(client, "/appointments/1")
    assert client.post("/appointments/1/status", data={"_csrf": t, "status": "Cancelled"}).status_code == 403
    # checking in creates an encounter: the doctor can't (no Encounter → Create)
    r = client.post("/appointments/1/status", data={"_csrf": t, "status": "Checked-in"}, follow_redirects=True)
    assert "Encounter → Create" in r.get_data(as_text=True)
    relogin(client, "admin", "admin-pass-123")
    eid_enc = int(check_in(client, 1).headers["Location"].split("?")[0].rsplit("/", 1)[1])
    relogin(client, "drasha")
    assert "My patients in clinic" in client.get("/front-office/").get_data(as_text=True)
    t = token(client, f"/encounters/{eid_enc}")
    client.post(f"/emr/encounter/{eid_enc}/notes", data={"_csrf": t, "notes": "Viral fever. Rest.", "close": "1"})
    with app.app_context():
        a = get_db().execute("SELECT status FROM appointments WHERE id = 1").fetchone()
        e = get_db().execute("SELECT status, notes FROM encounters WHERE id = ?", (eid_enc,)).fetchone()
    assert a["status"] == "Completed" and e["status"] == "Closed" and e["notes"] == "Viral fever. Rest."
    r = client.post("/appointments/1/status", data={"_csrf": t, "status": "Scheduled"}, follow_redirects=True)
    assert "Can&#39;t change" in r.get_data(as_text=True) or "Can't change" in r.get_data(as_text=True)


def test_front_desk_privileges(client, app):
    login(client)
    make_user(client, app, "front")
    relogin(client, "front")
    assert client.get("/doctors/new").status_code == 403
    assert client.get("/settings/fields").status_code == 403
    assert client.get("/users/").status_code == 403
    assert client.get("/patients/new").status_code == 200
    assert client.get("/patients/1/print").status_code == 200
    t = token(client, "/patients/1")
    assert client.post("/patients/1/delete", data={"_csrf": t}).status_code == 403
    r = check_in(client, 1)
    enc = int(r.headers["Location"].split("?")[0].rsplit("/", 1)[1])
    t = token(client, f"/encounters/{enc}")
    assert client.post(f"/emr/encounter/{enc}/notes", data={"_csrf": t, "notes": "x"}).status_code == 403
    assert client.post(f"/encounters/{enc}/close", data={"_csrf": t}).status_code == 403
    html = client.get("/").get_data(as_text=True)
    assert "Front Office" in html and "Clinics (Specialty)" not in html and "User Management" not in html


def test_view_only_privilege_hides_and_blocks_actions(client, app):
    login(client)
    eid = make_user(client, app, "viewer", ["patients:view"])
    relogin(client, "viewer")
    html = client.get("/patients/").get_data(as_text=True)
    assert "Register patient" not in html
    page = client.get("/patients/1").get_data(as_text=True)
    assert "Edit</a>" not in page and "Print</a>" not in page and "Book appointment" not in page
    assert client.get("/patients/new").status_code == 403
    assert client.get("/patients/1/print").status_code == 403
    assert client.get("/appointments/").status_code == 403
    assert client.get("/front-office/").status_code == 403  # dashboard not granted
    side = client.get("/patients/").get_data(as_text=True)
    assert "Patient Registration" in side and ">Appointment<" not in side
    # the administrator grants print; any action also gives view
    relogin(client, "admin", "admin-pass-123")
    t = token(client, f"/users/{eid}/edit")
    client.post(f"/users/{eid}/edit", data={"_csrf": t, "username": "viewer", "can_login": "1",
                                           "p:patients:print": "1", "p:appointments:create": "1"})
    with app.app_context():
        privs = {(r[0], r[1]) for r in get_db().execute(
            "SELECT menu, action FROM user_privileges WHERE user_id = ?", (eid,))}
    assert privs == {("patients", "view"), ("patients", "print"), ("appointments", "view"),
                     ("appointments", "create")}
    relogin(client, "viewer")
    assert client.get("/patients/1/print").status_code == 200


def test_user_manager_cannot_escalate(client, app):
    login(client)
    eid = make_user(client, app, "hr1", ["employees:view", "employees:create", "employees:edit",
                                         "users:view", "users:create", "users:edit"])
    relogin(client, "hr1")
    assert client.get("/employees/").status_code == 200
    assert client.get("/patients/").status_code == 403
    assert client.get("/employees/1/edit").status_code == 403  # the administrator
    assert client.get("/users/1/edit").status_code == 403
    other = make_employee(client, app, "Sneaky")
    make_login(client, other, "sneaky", ["employees:view", "patients:delete"], is_admin="1")
    with app.app_context():
        row = get_db().execute("SELECT role FROM users WHERE username = 'sneaky'").fetchone()
        privs = {(r[0], r[1]) for r in get_db().execute(
            "SELECT menu, action FROM user_privileges WHERE user_id = ?", (other,))}
    assert row["role"] != "admin"
    assert privs == {("employees", "view")}  # hr1 doesn't hold patients:delete, so can't grant it
    t = token(client, f"/users/{eid}/edit")
    r = client.post(f"/users/{eid}/edit", data={"_csrf": t, "username": "hr1"}, follow_redirects=True)
    assert "can&#39;t disable your own login" in r.get_data(as_text=True)


def test_login_validation_and_disable(client, app):
    login(client)
    eid = make_employee(client, app, "Temp Person")
    r = make_login(client, eid, "temp1", FRONT_DESK, confirm_password="different-1")
    assert "Passwords don&#39;t match" in r.get_data(as_text=True)
    r = make_login(client, eid, "temp1", [])
    assert "at least one privilege" in r.get_data(as_text=True)
    make_login(client, eid, "temp1", FRONT_DESK)
    t = token(client, f"/users/{eid}/edit")
    client.post(f"/users/{eid}/edit", data={"_csrf": t, "username": "temp1", **{f"p:{p}": "1" for p in FRONT_DESK}})
    relogin(client, "temp1")
    assert client.get("/").status_code == 302  # login disabled: back to the sign-in page


def test_employee_has_no_login_until_created(client, app):
    login(client)
    eid = make_employee(client, app, "Ravi Porter", employee_no="E-77")
    with app.app_context():
        e = get_db().execute("SELECT * FROM users WHERE id = ?", (eid,)).fetchone()
    assert e["can_login"] == 0 and e["username"] is None and e["password_hash"] is None
    assert f"/users/new?employee_id={eid}" in client.get("/employees/").get_data(as_text=True)
    assert "Ravi Porter" in client.get("/users/new").get_data(as_text=True)
    assert "Ravi Porter" not in client.get("/users/").get_data(as_text=True)


def test_non_md_employee_becomes_bookable_doctor(client, app):
    login(client)
    eid = make_employee(client, app, "Priya Physio", "Non MD", designation="Physiotherapist", setup_doctor="1")
    nurse = make_employee(client, app, "Nina Nurse", "Nurse")
    html = client.get("/doctors/new").get_data(as_text=True)
    assert "Priya Physio · Physiotherapist" in html and "Nina Nurse</option>" not in html
    t = token(client, "/doctors/new")
    r = client.post("/doctors/new", data={"_csrf": t, "employee_id": nurse, **PROFILE, "clinic_id": "1"},
                    follow_redirects=True)
    assert "Choose an employee (Doctor or Non MD)" in r.get_data(as_text=True)
    r = client.post("/doctors/new", data={"_csrf": t, "employee_id": eid, "slot_minutes": "7",
                                          "work_start": "18:00", "work_end": "09:00"}, follow_redirects=True)
    body = r.get_data(as_text=True)
    assert "department or clinic" in body and "slot length" in body
    r = client.post("/doctors/new", data={"_csrf": t, "employee_id": eid, **PROFILE, "clinic_id": "2"})
    assert r.status_code == 302
    with app.app_context():
        u = get_db().execute("SELECT * FROM users WHERE id = ?", (eid,)).fetchone()
        d = get_db().execute("SELECT * FROM doctors WHERE id = ?", (u["doctor_id"],)).fetchone()
        clinic = get_db().execute("SELECT * FROM clinics WHERE id = 2").fetchone()
    assert u["user_type"] == "Non MD" and u["role"] == "doctor"
    assert d["full_name"] == "Priya Physio" and d["department_id"] == clinic["department_id"]
    assert client.get(f"/appointments/slots?doctor_id={d['id']}&date={TOMORROW}").get_json()


def test_new_clinician_employee_goes_to_doctor_setup(client):
    login(client)
    t = token(client, "/employees/new")
    r = client.post("/employees/new", data={"_csrf": t, "full_name": "Dr. New", "user_type": "Doctor",
                                            "active": "1", "setup_doctor": "1"})
    assert "/doctors/new?employee_id=" in r.headers["Location"]


def test_changing_doctor_to_nurse_deactivates_profile(client, app):
    login(client)
    eid = make_employee(client, app, "Dr X", "Doctor")
    client.post("/doctors/new", data={"_csrf": token(client, "/doctors/new"), "employee_id": eid, **PROFILE,
                                      "clinic_id": "1"})
    with app.app_context():
        did = get_db().execute("SELECT doctor_id FROM users WHERE id = ?", (eid,)).fetchone()[0]
    assert did
    t = token(client, f"/employees/{eid}/edit")
    client.post(f"/employees/{eid}/edit", data={"_csrf": t, "full_name": "Dr X", "user_type": "Nurse", "active": "1"})
    with app.app_context():
        assert get_db().execute("SELECT active FROM doctors WHERE id = ?", (did,)).fetchone()[0] == 0
        u = get_db().execute("SELECT role, doctor_id FROM users WHERE id = ?", (eid,)).fetchone()
    assert u["role"] == "receptionist" and u["doctor_id"] is None


def test_link_existing_doctor_profile(client, app):
    login(client)
    make_employee(client, app, "Dr. Wrong Type", "Normal User")
    eid = make_employee(client, app, "Dr. Asha Menon", "Doctor", phone="9000000001")
    html = client.get("/doctors/").get_data(as_text=True)
    assert "Not linked" in html and "/doctors/1/link" in html
    page = client.get("/doctors/1/link").get_data(as_text=True)
    assert "Dr. Wrong Type" not in page and "selected" in page  # same name pre-selected
    t = token(client, "/doctors/1/link")
    assert client.post("/doctors/1/link", data={"_csrf": t, "user_id": eid}).status_code == 302
    with app.app_context():
        u = get_db().execute("SELECT * FROM users WHERE id = ?", (eid,)).fetchone()
        d = get_db().execute("SELECT * FROM doctors WHERE id = 1").fetchone()
    assert u["doctor_id"] == 1 and u["user_type"] == "Doctor" and u["role"] == "doctor"
    assert d["phone"] == "9000000001"
    assert "Edit employee details" in client.get("/doctors/1/edit").get_data(as_text=True)
    r = client.post("/doctors/1/link", data={"_csrf": t, "user_id": eid}, follow_redirects=True)
    assert "already linked" in r.get_data(as_text=True)


def test_old_database_is_migrated(tmp_path):
    """A database from before optional logins and privileges: the users table is rebuilt and
    each login gets privileges matching its old modules and role."""
    import sqlite3
    path = tmp_path / "old.sqlite"
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE,
            full_name TEXT NOT NULL, password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('admin', 'receptionist', 'doctor')),
            doctor_id INTEGER, active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT (datetime('now')));
        INSERT INTO users (username, full_name, password_hash, role) VALUES ('old', 'Old User', 'x', 'receptionist');
    """)
    con.close()
    app = create_app({"TESTING": True, "DATABASE": str(path), "SECRET_KEY": "t", "UPLOAD_DIR": str(tmp_path)})
    with app.app_context():
        db = get_db()
        cols = {r["name"]: r["notnull"] for r in db.execute("PRAGMA table_info(users)")}
        row = db.execute("SELECT * FROM users WHERE username = 'old'").fetchone()
        privs = {(r[0], r[1]) for r in db.execute("SELECT menu, action FROM user_privileges WHERE user_id = ?",
                                                  (row["id"],))}
    assert cols["username"] == 0 and cols["password_hash"] == 0
    assert row["full_name"] == "Old User" and row["can_login"] == 1 and row["user_type"] == "Normal User"
    assert ("patients", "create") in privs and ("appointments", "cancel") in privs
    assert ("patients", "delete") not in privs and ("appointments", "consult") not in privs
    assert ("settings", "view") not in privs


def test_add_doctor_with_new_employee_inline(client, app):
    login(client)
    html = client.get("/doctors/new").get_data(as_text=True)
    assert 'value="new"' in html and 'name="emp_full_name"' in html
    t = token(client, "/doctors/new")
    new = {"employee_id": "new", "emp_full_name": "Dana Dietitian", "emp_user_type": "Non MD",
           "emp_designation": "Dietitian", "emp_employee_no": "E-500", "emp_phone": "9000000500"}
    # schedule errors: nothing is saved, the typed employee details come back
    r = client.post("/doctors/new", data={"_csrf": t, **new, "slot_minutes": "7", "clinic_id": "1",
                                          "work_start": "09:00", "work_end": "13:00"}, follow_redirects=True)
    assert "slot length" in r.get_data(as_text=True) and 'value="Dana Dietitian"' in r.get_data(as_text=True)
    # a Nurse can't be a doctor
    r = client.post("/doctors/new", data={"_csrf": t, **new, "emp_user_type": "Nurse", **PROFILE, "clinic_id": "1"},
                    follow_redirects=True)
    assert "Doctor or Non MD" in r.get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM users WHERE full_name = 'Dana Dietitian'").fetchone()[0] == 0
    r = client.post("/doctors/new", data={"_csrf": t, **new, **PROFILE, "clinic_id": "1"})
    assert r.status_code == 302
    with app.app_context():
        u = get_db().execute("SELECT * FROM users WHERE full_name = 'Dana Dietitian'").fetchone()
        d = get_db().execute("SELECT * FROM doctors WHERE id = ?", (u["doctor_id"],)).fetchone()
    assert u["user_type"] == "Non MD" and u["employee_no"] == "E-500" and u["can_login"] == 0
    assert d["full_name"] == "Dana Dietitian" and d["phone"] == "9000000500" and d["active"] == 1


def test_create_login_with_new_employee_inline(client, app):
    login(client)
    t = token(client, "/users/new")
    base = {"_csrf": t, "employee_id": "new", "emp_full_name": "Nora Nurse", "emp_user_type": "Nurse",
            "emp_employee_no": "N-9", "username": "nora", "password": "secret-pass-1",
            "confirm_password": "secret-pass-1", **{f"p:{p}": "1" for p in FRONT_DESK}}
    r = client.post("/users/new", data={**base, "confirm_password": "nope-nope-1"})
    assert "Passwords don&#39;t match" in r.get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM users WHERE full_name = 'Nora Nurse'").fetchone()[0] == 0
    assert client.post("/users/new", data=base).status_code == 302
    with app.app_context():
        u = get_db().execute("SELECT * FROM users WHERE username = 'nora'").fetchone()
    assert u["full_name"] == "Nora Nurse" and u["user_type"] == "Nurse" and u["employee_no"] == "N-9"
    assert "N-9" in client.get(f"/users/{u['id']}/edit").get_data(as_text=True)  # employee details shown
    relogin(client, "nora")
    assert client.get("/patients/").status_code == 200


def test_inline_employee_needs_employee_create_privilege(client, app):
    login(client)
    make_user(client, app, "um1", ["users:view", "users:create", "fo_dashboard:view"])
    relogin(client, "um1")
    assert 'value="new"' not in client.get("/users/new").get_data(as_text=True)
    t = token(client, "/users/new")
    r = client.post("/users/new", data={"_csrf": t, "employee_id": "new", "emp_full_name": "X", "emp_user_type": "Nurse",
                                        "username": "xx1", "password": "secret-pass-1",
                                        "confirm_password": "secret-pass-1", "p:fo_dashboard:view": "1"})
    assert r.status_code == 403


def test_delete_patient_is_soft_and_restorable(client, app):
    login(client)
    t = token(client, "/patients/new")
    r = client.post("/patients/new", data={"_csrf": t, **BASIC, "phone": "9866667777"})
    pid = int(r.headers["Location"].split("?")[0].rsplit("/", 1)[1])
    r = client.post("/appointments/new", data={"_csrf": t, "patient_id": pid, "doctor_id": 2,
                                               "appt_date": TOMORROW, "appt_time": "10:00"})
    aid = int(r.headers["Location"].split("?")[0].rsplit("/", 1)[1])
    # an upcoming appointment blocks the delete
    r = client.post(f"/patients/{pid}/delete", data={"_csrf": t}, follow_redirects=True)
    assert "Cancel them before deleting" in r.get_data(as_text=True)
    client.post(f"/appointments/{aid}/status", data={"_csrf": t, "status": "Cancelled"})
    r = client.post(f"/patients/{pid}/delete", data={"_csrf": t}, follow_redirects=True)
    assert "was deleted" in r.get_data(as_text=True)
    # hidden everywhere in the application
    assert client.get(f"/patients/{pid}").status_code == 404
    assert client.get(f"/patients/{pid}/edit").status_code == 404
    assert client.get(f"/appointments/{aid}").status_code == 404
    assert "Test Person" not in client.get("/patients/?q=9866667777").get_data(as_text=True)
    assert client.get("/appointments/patient-search?q=9866667777").get_json() == []
    assert "Test Person" not in client.get(f"/appointments/?date={TOMORROW}").get_data(as_text=True)
    r = client.post("/appointments/new", data={"_csrf": t, "patient_id": pid, "doctor_id": 2,
                                               "appt_date": TOMORROW, "appt_time": "10:20"}, follow_redirects=True)
    assert "Select a patient" in r.get_data(as_text=True)
    # ...but still in the database with its appointment, and one column brings it back
    with app.app_context():
        db = get_db()
        p = db.execute("SELECT * FROM patients WHERE id = ?", (pid,)).fetchone()
        assert p["deleted"] == 1 and p["deleted_at"] and p["deleted_by"] == 1
        assert db.execute("SELECT COUNT(*) FROM appointments WHERE patient_id = ?", (pid,)).fetchone()[0] == 1
        db.execute("UPDATE patients SET deleted = 0 WHERE id = ?", (pid,))
        db.commit()
    assert client.get(f"/patients/{pid}").status_code == 200
    assert client.get(f"/appointments/{aid}").status_code == 200
    assert "Test Person" in client.get("/patients/?q=9866667777").get_data(as_text=True)


def test_restore_patient_from_deleted_records(client, app):
    login(client)
    t = token(client, "/patients/new")
    r = client.post("/patients/new", data={"_csrf": t, **BASIC, "phone": "9877778888"})
    pid = int(r.headers["Location"].split("?")[0].rsplit("/", 1)[1])
    client.post(f"/patients/{pid}/delete", data={"_csrf": t})
    html = client.get("/master/deleted/").get_data(as_text=True)
    assert "Test Person" in html and "System Administrator" in html
    r = client.post("/master/deleted/restore", data={"_csrf": t, "kind": "patient", "id": pid}, follow_redirects=True)
    assert "Patient restored" in r.get_data(as_text=True)
    assert client.get(f"/patients/{pid}").status_code == 200
    assert "Nothing has been deleted" in client.get("/master/deleted/?kind=patient").get_data(as_text=True)
    with app.app_context():
        p = get_db().execute("SELECT deleted, deleted_at FROM patients WHERE id = ?", (pid,)).fetchone()
    assert p["deleted"] == 0 and p["deleted_at"] is None


def test_removed_document_row_is_soft_deleted(client, app):
    import json
    login(client)
    t = token(client, "/patients/new")
    docs = [{"doc_type": "Passport", "doc_value": "P111"}, {"doc_type": "Passport", "doc_value": "P222"}]
    r = client.post("/patients/new", data={"_csrf": t, **BASIC, "phone": "9888889999",
                                            "documents_json": json.dumps(docs)})
    pid = int(r.headers["Location"].split("?")[0].rsplit("/", 1)[1])
    with app.app_context():
        rows = [dict(x) for x in get_db().execute(
            "SELECT * FROM patient_documents WHERE patient_id = ? ORDER BY id", (pid,))]
    keep = {k: v for k, v in rows[0].items() if k.startswith("doc_") or k == "id"}
    keep["doc_value"] = "P111-X"  # edited in place, P222 removed
    client.post(f"/patients/{pid}/edit", data={"_csrf": t, **BASIC, "phone": "9888889999",
                                                "documents_json": json.dumps([keep])})
    with app.app_context():
        after = {r["id"]: dict(r) for r in get_db().execute(
            "SELECT * FROM patient_documents WHERE patient_id = ?", (pid,))}
    assert len(after) == 2  # nothing removed from the database
    assert after[rows[0]["id"]]["doc_value"] == "P111-X" and after[rows[0]["id"]]["deleted"] == 0
    assert after[rows[1]["id"]]["deleted"] == 1
    page = client.get(f"/patients/{pid}").get_data(as_text=True)
    assert "P111-X" in page and "P222" not in page
    assert "Test Person" not in client.get("/patients/?q=P222").get_data(as_text=True)
    assert "P222" in client.get("/master/deleted/?kind=patient_document").get_data(as_text=True)
    client.post("/master/deleted/restore", data={"_csrf": t, "kind": "patient_document", "id": rows[1]["id"]})
    assert "P222" in client.get(f"/patients/{pid}").get_data(as_text=True)


def test_replaced_photo_is_kept_and_restorable(client, app):
    import io
    login(client)
    t = token(client, "/patients/new")
    r = client.post("/patients/new", data={"_csrf": t, **BASIC, "phone": "9899990000",
                                            "photo": (io.BytesIO(b"\x89PNG one"), "a.png")},
                    content_type="multipart/form-data")
    pid = int(r.headers["Location"].split("?")[0].rsplit("/", 1)[1])
    with app.app_context():
        first = get_db().execute("SELECT photo FROM patients WHERE id = ?", (pid,)).fetchone()["photo"]
    client.post(f"/patients/{pid}/edit", data={"_csrf": t, **BASIC, "phone": "9899990000", "remove_photo": "1"})
    with app.app_context():
        assert get_db().execute("SELECT photo FROM patients WHERE id = ?", (pid,)).fetchone()["photo"] is None
        ph = get_db().execute("SELECT * FROM patient_photos WHERE patient_id = ?", (pid,)).fetchone()
    assert ph["photo"] == first and ph["deleted"] == 1
    assert client.get(f"/master/deleted/photo/{ph['id']}").status_code == 200  # file still on disk
    client.post("/master/deleted/restore", data={"_csrf": t, "kind": "patient_photo", "id": ph["id"]})
    with app.app_context():
        assert get_db().execute("SELECT photo FROM patients WHERE id = ?", (pid,)).fetchone()["photo"] == first


def test_deleted_records_needs_privileges(client, app):
    login(client)
    eid = make_user(client, app, "auditor", ["recycle_bin:view"])
    make_user(client, app, "front2")
    relogin(client, "front2")
    assert client.get("/master/deleted/").status_code == 403
    relogin(client, "auditor")
    html = client.get("/master/deleted/").get_data(as_text=True)
    assert "Deleted Records" in html and "Restore</button>" not in html
    t = token(client, "/master/deleted/")
    assert client.post("/master/deleted/restore", data={"_csrf": t, "kind": "patient", "id": 1}).status_code == 403


# ---------------- booking before registration ----------------

def book_guest(client, **extra):
    t = token(client, "/appointments/new")
    data = {"_csrf": t, "patient_mode": "new", "guest_name": "Walk In Caller", "guest_phone": "9700000001",
            "guest_gender": "Female", "guest_age": "34", "doctor_id": 2, "appt_date": TOMORROW,
            "appt_time": "10:00", **extra}
    return client.post("/appointments/new", data=data)


def test_book_unregistered_then_register_at_checkin(client, app):
    login(client)
    r = book_guest(client)
    assert r.status_code == 302
    aid = int(r.headers["Location"].split("?")[0].rsplit("/", 1)[1])
    with app.app_context():
        a = get_db().execute("SELECT * FROM appointments WHERE id = ?", (aid,)).fetchone()
        n_patients = get_db().execute("SELECT COUNT(*) FROM patients").fetchone()[0]
    assert a["patient_id"] is None and a["guest_name"] == "Walk In Caller" and a["guest_age"] == 34
    assert n_patients == 4  # no patient record, no MRN
    lst = client.get(f"/appointments/?date={TOMORROW}").get_data(as_text=True)
    assert "Walk In Caller" in lst and "Unregistered" in lst
    view = client.get(f"/appointments/{aid}").get_data(as_text=True)
    assert "Not registered yet" in view and "Register &amp; check in" in view
    assert "Not registered" in client.get(f"/appointments/{aid}/print").get_data(as_text=True)
    # check-in sends the front desk to registration, pre-filled from the booking
    t = token(client, f"/appointments/{aid}")
    r = client.post(f"/appointments/{aid}/status", data={"_csrf": t, "status": "Checked-in"})
    assert f"/patients/new?appt_id={aid}" in r.headers["Location"]
    form = client.get(r.headers["Location"]).get_data(as_text=True)
    assert 'value="Walk"' in form and 'value="9700000001"' in form and "Register &amp; continue to check-in" in form
    r = client.post(f"/patients/new?appt_id={aid}&checkin=1",
                    data={"_csrf": t, **BASIC, "first_name": "Walk", "last_name": "In Caller",
                          "phone": "9700000001", "appt_id": aid, "checkin": "1"})
    assert r.headers["Location"].endswith(f"/encounters/new?appointment_id={aid}")  # then the encounter
    assert check_in(client, aid).status_code == 302
    with app.app_context():
        a = get_db().execute("SELECT * FROM appointments WHERE id = ?", (aid,)).fetchone()
        p = get_db().execute("SELECT * FROM patients WHERE id = ?", (a["patient_id"],)).fetchone()
    assert a["status"] == "Checked-in" and p["mrn"].startswith("MRN") and p["full_name"] == "Walk In Caller"
    assert "Unregistered" not in client.get(f"/appointments/{aid}").get_data(as_text=True)


def test_register_patient_picked_from_unregistered_booking(client, app):
    login(client)
    r = book_guest(client)
    aid = int(r.headers["Location"].split("?")[0].rsplit("/", 1)[1])
    # Patient Registration (the list page and the new-patient form) lists the booking; picking it pre-fills the form
    listed = client.get("/patients/").get_data(as_text=True)
    assert "Booked without registration?" in listed and "Walk In Caller" in listed
    assert f"/patients/new?appt_id={aid}" in listed and "1 appointment for a patient not registered yet" in listed
    assert "Walk In Caller" not in client.get("/patients/?q=zzz").get_data(as_text=True)  # not while searching
    side = listed  # the sidebar of the Patient Registration page
    assert side.index(">Appointment<") < side.index(">Patient Registration<")  # Appointment first in Front Office
    html = client.get("/patients/new").get_data(as_text=True)
    assert "Booked without registration?" in html and "Walk In Caller" in html
    assert f"/patients/new?appt_id={aid}" in html
    form = client.get(f"/patients/new?appt_id={aid}").get_data(as_text=True)
    assert "Registering Walk In Caller" in form and 'value="9700000001"' in form and "Not this booking" in form
    assert "Booked without registration?" not in form
    t = token(client, "/patients/new")
    r = client.post(f"/patients/new?appt_id={aid}",
                    data={"_csrf": t, **BASIC, "first_name": "Walk", "last_name": "In Caller",
                          "phone": "9700000001", "appt_id": aid})
    assert r.headers["Location"].endswith(f"/appointments/{aid}")
    with app.app_context():
        a = get_db().execute("SELECT * FROM appointments WHERE id = ?", (aid,)).fetchone()
    assert a["patient_id"] is not None and a["status"] == "Scheduled"
    # registered now: no longer offered
    assert "Walk In Caller" not in client.get("/patients/new").get_data(as_text=True)


def test_booking_warns_when_mobile_is_registered(client, app):
    login(client)
    r = book_guest(client, guest_phone="98000 00001")  # Arun Kumar's number, formatted differently
    body = r.get_data(as_text=True)
    assert r.status_code == 200 and "belongs to a registered patient" in body and "Arun Kumar" in body
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM appointments WHERE guest_name IS NOT NULL").fetchone()[0] == 0
    r = book_guest(client, guest_phone="98000 00001", confirm_new="1")
    assert r.status_code == 302


def test_unregistered_booking_validation(client):
    login(client)
    body = book_guest(client, guest_name="", guest_phone="abc", guest_age="200").get_data(as_text=True)
    assert "Enter the patient&#39;s name" in body and "Enter the mobile number in digits" in body and "Age must be" in body


def test_link_unregistered_booking_to_existing_patient(client, app):
    login(client)
    r = book_guest(client, guest_phone="9800000002", confirm_new="1")
    aid = int(r.headers["Location"].split("?")[0].rsplit("/", 1)[1])
    form = client.get(f"/patients/new?appt_id={aid}&checkin=1").get_data(as_text=True)
    assert "Already registered?" in form and "Meera Nair" in form
    t = token(client, f"/appointments/{aid}")
    r = client.post(f"/appointments/{aid}/link-patient", data={"_csrf": t, "patient_id": 2, "checkin": "1"},
                    follow_redirects=True)
    assert "Check in – new encounter" in r.get_data(as_text=True) and "Meera Nair" in r.get_data(as_text=True)
    check_in(client, aid)
    with app.app_context():
        a = get_db().execute("SELECT patient_id, status FROM appointments WHERE id = ?", (aid,)).fetchone()
    assert a["patient_id"] == 2 and a["status"] == "Checked-in"


def test_checkin_of_unregistered_needs_registration_privilege(client, app):
    login(client)
    r = book_guest(client)
    aid = int(r.headers["Location"].split("?")[0].rsplit("/", 1)[1])
    make_user(client, app, "checker", ["fo_dashboard:view", "appointments:view", "appointments:edit"])
    relogin(client, "checker")
    t = token(client, f"/appointments/{aid}")
    r = client.post(f"/appointments/{aid}/status", data={"_csrf": t, "status": "Checked-in"}, follow_redirects=True)
    assert "isn&#39;t registered yet" in r.get_data(as_text=True)
    # a no-show never gets an MRN
    client.post(f"/appointments/{aid}/status", data={"_csrf": t, "status": "No-show"})
    with app.app_context():
        a = get_db().execute("SELECT patient_id, status FROM appointments WHERE id = ?", (aid,)).fetchone()
    assert a["patient_id"] is None and a["status"] == "No-show"


def test_old_appointments_table_is_migrated(app, tmp_path):
    """Databases from before unregistered bookings have NOT NULL patient_id: rebuilt, rows kept."""
    import sqlite3
    path = app.config["DATABASE"]
    con = sqlite3.connect(path)
    n = con.execute("SELECT COUNT(*) FROM appointments").fetchone()[0]
    con.executescript(f"""
        PRAGMA foreign_keys = OFF;
        CREATE TABLE old_appts AS SELECT * FROM appointments;
        DROP TABLE appointments;
        CREATE TABLE appointments (id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
            doctor_id INTEGER NOT NULL, appt_date TEXT NOT NULL, appt_time TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Scheduled', reason TEXT, notes TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')), created_by INTEGER);
        INSERT INTO appointments (id, patient_id, doctor_id, appt_date, appt_time, status, reason, notes,
            created_at, created_by) SELECT id, patient_id, doctor_id, appt_date, appt_time, status, reason, notes,
            created_at, created_by FROM old_appts;
        DROP TABLE old_appts;
    """)
    con.close()
    app2 = create_app({"TESTING": True, "DATABASE": path, "SECRET_KEY": "t", "UPLOAD_DIR": str(tmp_path)})
    with app2.app_context():
        db = get_db()
        info = {r["name"]: r["notnull"] for r in db.execute("PRAGMA table_info(appointments)")}
        idx = {r["name"] for r in db.execute("PRAGMA index_list(appointments)")}
        assert db.execute("SELECT COUNT(*) FROM appointments").fetchone()[0] == n
    assert info["patient_id"] == 0 and "guest_name" in info and "uq_appt_slot" in idx


# ---------------- encounters ----------------

def walk_in(client, pid, doctor_id=1, **extra):
    t = token(client, f"/encounters/new?patient_id={pid}")
    return client.post("/encounters/new", data={"_csrf": t, "patient_id": pid, "doctor_id": doctor_id,
                                                "chief_complaint": "Headache", **ENCOUNTER, **extra})


def test_walk_in_encounter_numbering_and_follow_up(client, app):
    login(client)
    assert "Type name, phone or MRN" in client.get("/encounters/new").get_data(as_text=True)  # pick patient
    r = walk_in(client, 3)
    assert r.status_code == 302
    year = date.today().year
    with app.app_context():
        e = get_db().execute("SELECT * FROM encounters ORDER BY id DESC").fetchone()
    assert e["encounter_no"] == f"OP{year}000001" and e["appointment_id"] is None and e["status"] == "Open"
    assert e["department_id"] and e["clinic_id"] == 1 and e["chief_complaint"] == "Headache"
    # same doctor again today: warned, needs confirmation
    r = walk_in(client, 3)
    assert r.status_code == 200 and "already has an open encounter" in r.get_data(as_text=True)
    assert walk_in(client, 3, confirm_open="1").status_code == 302
    # the form now suggests Follow-up for this doctor
    form = client.get("/encounters/new?patient_id=3&doctor_id=1").get_data(as_text=True)
    assert '<option value="3" selected>Follow Up' in form  # the doctor's follow-up encounter type
    # emergency encounters are numbered separately
    walk_in(client, 4, encounter_type="ER")
    with app.app_context():
        nos = [r[0] for r in get_db().execute("SELECT encounter_no FROM encounters ORDER BY id")]
    assert nos == [f"OP{year}000001", f"OP{year}000002", f"ER{year}000001"]
    listing = client.get("/encounters/").get_data(as_text=True)
    assert f"OP{year}000002" in listing and "Walk-in" in listing
    assert f"OP{year}000001" in client.get("/patients/3").get_data(as_text=True)
    # the reason for visit is for the doctor only (user, 16 Dec): not on the visit slip or the prescription,
    # shown on the EMR worklist / chart as "Reason for visit", never copied into the chief complaints
    assert "Headache" not in client.get(f"/encounters/{e['id']}/print").get_data(as_text=True)
    assert "Headache" not in client.get(f"/emr/encounter/{e['id']}/prescription").get_data(as_text=True)
    assert "Reason for visit" in client.get("/encounters/new?patient_id=3").get_data(as_text=True)
    chart = client.get(f"/emr/patient/3?eid={e['id']}").get_data(as_text=True)
    assert "Reason for visit: <strong>Headache" in chart


def test_encounter_insurance_payer_needs_patient_insurance(client, app):
    import json
    login(client)
    r = walk_in(client, 1, payer_type="Insurance")
    assert "Choose the patient&#39;s insurance" in r.get_data(as_text=True)
    t = token(client, "/patients/1/edit")
    ins = [{"ins_company": "Star Health", "ins_policy_number": "POL-9", "ins_valid_to": "2099-12-31"}]
    client.post("/patients/1/edit", data={"_csrf": t, **BASIC, "first_name": "Arun", "phone": "9800000001",
                                          "insurance_json": json.dumps(ins)})
    form = client.get("/encounters/new?patient_id=1").get_data(as_text=True)
    assert "Star Health" in form and '<option selected>Insurance</option>' in form  # defaults to insurance
    with app.app_context():
        iid = get_db().execute("SELECT id FROM patient_insurance WHERE patient_id = 1").fetchone()["id"]
    r = walk_in(client, 1, payer_type="Insurance", insurance_id=iid)
    eid = int(r.headers["Location"].split("?")[0].rsplit("/", 1)[1])
    assert "Star Health" in client.get(f"/encounters/{eid}").get_data(as_text=True)


def test_cancel_encounter_returns_appointment_to_scheduled(client, app):
    login(client)
    r = check_in(client, 1)
    eid = int(r.headers["Location"].split("?")[0].rsplit("/", 1)[1])
    with app.app_context():
        assert get_db().execute("SELECT status FROM appointments WHERE id = 1").fetchone()[0] == "Checked-in"
    assert "Encounter" in client.get("/appointments/1").get_data(as_text=True)
    t = token(client, f"/encounters/{eid}")
    r = client.post(f"/encounters/{eid}/cancel", data={"_csrf": t, "reason": ""}, follow_redirects=True)
    assert "Give a reason" in r.get_data(as_text=True)
    client.post(f"/encounters/{eid}/cancel", data={"_csrf": t, "reason": "Wrong patient"})
    with app.app_context():
        assert get_db().execute("SELECT status FROM appointments WHERE id = 1").fetchone()[0] == "Scheduled"
        assert get_db().execute("SELECT status FROM encounters WHERE id = ?", (eid,)).fetchone()[0] == "Cancelled"
    assert client.get(f"/encounters/{eid}/edit", follow_redirects=True).get_data(as_text=True).count(
        "Only open encounters") == 1
    # checking in again works, and cancelling the checked-in appointment cancels its encounter
    eid2 = int(check_in(client, 1).headers["Location"].split("?")[0].rsplit("/", 1)[1])
    client.post("/appointments/1/status", data={"_csrf": t, "status": "Cancelled"})
    with app.app_context():
        assert get_db().execute("SELECT status FROM encounters WHERE id = ?", (eid2,)).fetchone()[0] == "Cancelled"


def test_completing_appointment_closes_encounter_and_edit(client, app):
    login(client)
    eid = int(check_in(client, 2, chief_complaint="Chest pain").headers["Location"].split("?")[0].rsplit("/", 1)[1])
    t = token(client, f"/encounters/{eid}/edit")
    r = client.post(f"/encounters/{eid}/edit", data={"_csrf": t, **ENCOUNTER, "visit_type": "Follow-up",
                                                    "payer_type": "Corporate", "referred_by": "Dr. Out"})
    assert r.status_code == 302
    client.post("/appointments/2/status", data={"_csrf": t, "status": "Completed"})
    with app.app_context():
        e = get_db().execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone()
    assert e["status"] == "Closed" and e["closed_at"] and e["visit_type"] == "Follow-up"
    assert e["payer_type"] == "Corporate" and e["referred_by"] == "Dr. Out" and e["doctor_id"] == 2


def test_register_and_create_encounter(client, app):
    login(client)
    t = token(client, "/patients/new")
    r = client.post("/patients/new", data={"_csrf": t, **BASIC, "phone": "9811110000", "then": "encounter"})
    assert "/encounters/new?patient_id=" in r.headers["Location"]


def test_existing_visits_get_encounters_on_upgrade(app, client, tmp_path):
    login(client)
    make_user(client, app, "deskold", ["fo_dashboard:view", "appointments:view", "appointments:edit"])
    import sqlite3
    path = app.config["DATABASE"]
    con = sqlite3.connect(path)
    con.executescript("""
        UPDATE appointments SET status = 'Completed', notes = 'Old note' WHERE id = 1;
        UPDATE appointments SET status = 'Checked-in' WHERE id = 2;
        DROP TABLE encounters;
        DELETE FROM user_privileges WHERE menu = 'encounters';
    """)
    con.close()
    app2 = create_app({"TESTING": True, "DATABASE": path, "SECRET_KEY": "t", "UPLOAD_DIR": str(tmp_path)})
    with app2.app_context():
        db = get_db()
        encs = {r["appointment_id"]: dict(r) for r in db.execute("SELECT * FROM encounters")}
        uid = db.execute("SELECT id FROM users WHERE username = 'deskold'").fetchone()[0]
        privs = {r[0] for r in db.execute("SELECT action FROM user_privileges WHERE user_id = ? AND menu = 'encounters'",
                                          (uid,))}
    assert set(encs) == {1, 2}
    assert encs[1]["status"] == "Closed" and encs[1]["notes"] == "Old note" and encs[2]["status"] == "Open"
    assert privs == {"view", "edit", "create"}


# ---------------- tokens, billing, EMR ----------------

def enc_id(r):
    return int(r.headers["Location"].split("?")[0].rsplit("/", 1)[1])


def bill_of(app, eid):
    with app.app_context():
        return get_db().execute("SELECT * FROM bills WHERE encounter_id = ?", (eid,)).fetchone()


def test_encounter_gets_token_and_bill(client, app):
    login(client)
    r = check_in(client, 1)  # Dr. Asha Menon, fee 300
    assert "Token 1; bill INV" in client.get(r.headers["Location"]).get_data(as_text=True)
    e1 = enc_id(r)
    e2 = enc_id(walk_in(client, 2, doctor_id=1))
    e3 = enc_id(walk_in(client, 3, doctor_id=2))  # another doctor's queue starts at 1
    with app.app_context():
        tokens = [get_db().execute("SELECT token_no FROM encounters WHERE id = ?", (i,)).fetchone()[0]
                  for i in (e1, e2, e3)]
    assert tokens == [1, 2, 1]
    b = bill_of(app, e1)
    year = date.today().year
    assert b["bill_no"] == f"INV{year}000001" and b["net"] == 300 and b["status"] == "Unpaid"
    assert bill_of(app, e3)["net"] == 800 and bill_of(app, e3)["bill_no"] == f"INV{year}000003"
    page = client.get(f"/encounters/{e1}").get_data(as_text=True)
    assert b["bill_no"] in page and "Token" in page
    slip = client.get(f"/encounters/{e1}/print").get_data(as_text=True)
    assert "token-slip" in slip and b["bill_no"] in slip
    # changing the doctor moves the patient to that doctor's queue and re-prices an unpaid bill
    t = token(client, f"/encounters/{e2}/edit")
    client.post(f"/encounters/{e2}/edit", data={"_csrf": t, **ENCOUNTER, "doctor_id": 2})
    with app.app_context():
        assert get_db().execute("SELECT token_no FROM encounters WHERE id = ?", (e2,)).fetchone()[0] == 2
    b2 = bill_of(app, e2)
    assert b2["net"] == 800
    with app.app_context():
        assert "Dr. Rahul Varma" in get_db().execute("SELECT description FROM bill_items WHERE bill_id = ?",
                                                     (b2["id"],)).fetchone()[0]


def test_bill_payment_discount_and_print(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    bid = bill_of(app, eid)["id"]
    t = token(client, f"/billing/{bid}")
    r = client.post(f"/billing/{bid}/pay", data={"_csrf": t, "amount": "500", "mode": "Cash"}, follow_redirects=True)
    assert "more than the balance" in r.get_data(as_text=True)
    client.post(f"/billing/{bid}/discount", data={"_csrf": t, "discount": "50"})
    assert bill_of(app, eid)["net"] == 250
    client.post(f"/billing/{bid}/pay", data={"_csrf": t, "amount": "100", "mode": "UPI", "reference": "U1"})
    b = bill_of(app, eid)
    assert b["status"] == "Partly paid" and b["paid"] == 100
    r = client.post(f"/billing/{bid}/discount", data={"_csrf": t, "discount": "250"}, follow_redirects=True)
    assert "less than what" in r.get_data(as_text=True)
    client.post(f"/billing/{bid}/pay", data={"_csrf": t, "amount": "150", "mode": "Cash"})
    assert bill_of(app, eid)["status"] == "Paid"
    listing = client.get("/billing/").get_data(as_text=True)
    assert b["bill_no"] in listing and "250.00" in listing
    assert b["bill_no"] in client.get(f"/billing/?q={b['bill_no']}").get_data(as_text=True)
    printed = client.get(f"/billing/{bid}/print").get_data(as_text=True)
    assert "Net payable" in printed and "UPI" in printed


def test_paid_bill_must_be_refunded_before_cancelling_encounter(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    bid = bill_of(app, eid)["id"]
    t = token(client, f"/billing/{bid}")
    client.post(f"/billing/{bid}/pay", data={"_csrf": t, "amount": "300", "mode": "Cash"})
    r = client.post(f"/encounters/{eid}/cancel", data={"_csrf": t, "reason": "Error"}, follow_redirects=True)
    assert "Cancel the bill (refund) first" in r.get_data(as_text=True)
    r = client.post("/appointments/1/status", data={"_csrf": t, "status": "Cancelled"}, follow_redirects=True)
    assert "Cancel the bill (refund) first" in r.get_data(as_text=True)
    r = client.post(f"/billing/{bid}/cancel", data={"_csrf": t, "reason": "Error"}, follow_redirects=True)
    assert "Choose how the money is refunded" in r.get_data(as_text=True)
    client.post(f"/billing/{bid}/cancel", data={"_csrf": t, "reason": "Error", "refund_mode": "Cash"})
    b = bill_of(app, eid)
    assert b["status"] == "Cancelled" and b["paid"] == 0
    client.post(f"/encounters/{eid}/cancel", data={"_csrf": t, "reason": "Error"})
    with app.app_context():
        assert get_db().execute("SELECT status FROM encounters WHERE id = ?", (eid,)).fetchone()[0] == "Cancelled"
    # an unpaid bill is cancelled together with its encounter
    eid2 = enc_id(check_in(client, 1))
    client.post(f"/encounters/{eid2}/cancel", data={"_csrf": t, "reason": "Error"})
    assert bill_of(app, eid2)["status"] == "Cancelled"


def test_emr_patient_list_tabs_and_call_token(client, app):
    login(client)
    e1 = enc_id(check_in(client, 1))            # appointment patient, checked in (Dr. Asha)
    e2 = enc_id(walk_in(client, 4, doctor_id=1))  # walk-in (Dr. Asha)
    page = client.get("/emr/?doctor_id=1").get_data(as_text=True)
    tiles = re.findall(r'<div class="n">(\d+)</div><div class="l">([^<]+)</div>', page)
    assert dict((l, int(n)) for n, l in tiles) == {"All patients": 2, "Appointment patients": 1,
                                                   "Checked-in patients": 1, "Walk-in patients": 1}
    allp = client.get("/emr/").get_data(as_text=True)  # every doctor: appointments 2 and 3 not arrived
    assert "Meera Nair" in allp and "Not arrived" in allp and "Fatima Sheikh" in allp
    walkins = client.get("/emr/?tab=walkin").get_data(as_text=True)
    assert "Fatima Sheikh" in walkins and "Arun Kumar" not in walkins
    checked = client.get("/emr/?tab=checkedin").get_data(as_text=True)
    assert "Arun Kumar" in checked and "Fatima Sheikh" not in checked
    t = token(client, "/emr/")
    r = client.post(f"/emr/encounter/{e2}/call", data={"_csrf": t, "back": "/emr/?tab=walkin"})
    assert r.headers["Location"].endswith("/emr/?tab=walkin")
    with app.app_context():
        e = get_db().execute("SELECT called_at, call_count FROM encounters WHERE id = ?", (e2,)).fetchone()
    assert e["called_at"] and e["call_count"] == 1
    assert "Call again" in client.get("/emr/?tab=walkin").get_data(as_text=True)
    display = client.get("/encounters/token-display").get_data(as_text=True)
    assert "Dr. Asha Menon" in display and '<div class="num">2</div>' in display
    assert client.post("/emr/encounter/999/call", data={"_csrf": t}).status_code == 404


def test_emr_doctor_sees_only_own_patients(client, app):
    login(client)
    check_in(client, 1)  # Dr. Asha (doctor 1)
    check_in(client, 2)  # Dr. Rahul (doctor 2)
    eid = make_employee(client, app, "Dr. Asha Login", "Doctor")
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET doctor_id = 1, role = 'doctor' WHERE id = ?", (eid,))
        db.commit()
    make_login(client, eid, "asha", ["emr_patients:view", "emr_patients:consult", "encounters:view"])
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET role = 'doctor', doctor_id = 1 WHERE id = ?", (eid,))
        db.commit()
    relogin(client, "asha")
    page = client.get("/emr/?doctor_id=2").get_data(as_text=True)
    assert "Arun Kumar" in page and "Meera Nair" not in page
    assert client.get("/emr/patient/2").status_code == 403
    assert client.get("/emr/patient/1").status_code == 200


def test_emr_chart_medications_reports_and_prescription(client, app):
    import io
    login(client)
    eid = enc_id(check_in(client, 1))
    chart = client.get("/emr/patient/1").get_data(as_text=True)  # defaults to the open encounter
    assert "Save &amp; close visit" in chart and "Call token" in chart
    t = token(client, "/emr/patient/1")
    client.post(f"/emr/encounter/{eid}/notes", data={"_csrf": t, "notes": "Viral fever", "chief_complaint": "Fever"})
    # medications
    r = client.post("/emr/patient/1/medications", data={"_csrf": t, "eid": eid, "drug": ""}, follow_redirects=True)
    assert "Choose the generic and recommended dose" in r.get_data(as_text=True)
    r = client.post("/emr/patient/1/medications", data={"_csrf": t, "eid": eid, "drug": "X", "route": "Bogus"},
                    follow_redirects=True)
    assert "valid route" in r.get_data(as_text=True)
    for drug in ("Paracetamol 500 mg", "Cetirizine 10 mg"):
        client.post("/emr/patient/1/medications", data={"_csrf": t, "eid": eid, "drug": drug, "dose": "1 tab",
                                                        "route": "Oral", "frequency": "BD (twice daily)",
                                                        "duration": "5 days"})
    with app.app_context():
        mids = [r["id"] for r in get_db().execute("SELECT id FROM medications ORDER BY id")]
    client.post(f"/emr/medication/{mids[1]}/stop", data={"_csrf": t, "reason": "Not needed"})
    lst = client.get("/emr/").get_data(as_text=True)
    assert "Active medications (1)" in lst and "Paracetamol 500 mg" in lst
    client.post(f"/emr/medication/{mids[0]}/delete", data={"_csrf": t})
    with app.app_context():
        assert get_db().execute("SELECT deleted FROM medications WHERE id = ?", (mids[0],)).fetchone()[0] == 1
    assert "Paracetamol" in client.get("/master/deleted/?kind=medication").get_data(as_text=True)
    client.post("/master/deleted/restore", data={"_csrf": t, "kind": "medication", "id": mids[0]})
    rx = client.get(f"/emr/encounter/{eid}/prescription").get_data(as_text=True)
    assert "Paracetamol 500 mg" in rx and "Cetirizine 10 mg" in rx
    # clinical reports
    r = client.post("/emr/patient/1/reports", data={"_csrf": t, "eid": eid, "report_type": "Laboratory",
                                                    "title": "CBC"}, follow_redirects=True)
    assert "Enter the result or attach" in r.get_data(as_text=True)
    r = client.post("/emr/patient/1/reports", data={"_csrf": t, "eid": eid, "report_type": "Radiology",
                                                    "title": "Chest X-ray", "file": (io.BytesIO(b"x"), "a.exe")},
                    content_type="multipart/form-data", follow_redirects=True)
    assert "must be a PDF or an image" in r.get_data(as_text=True)
    client.post("/emr/patient/1/reports", data={"_csrf": t, "eid": eid, "report_type": "Laboratory",
                                                "title": "CBC", "result": "Hb 9.8 g/dL (low)", "abnormal": "1"})
    client.post("/emr/patient/1/reports", data={"_csrf": t, "eid": eid, "report_type": "Radiology",
                                                "title": "Chest X-ray", "file": (io.BytesIO(b"%PDF-1.4"), "cxr.pdf")},
                content_type="multipart/form-data")
    with app.app_context():
        reps = get_db().execute("SELECT * FROM clinical_reports ORDER BY id").fetchall()
    assert len(reps) == 2 and reps[0]["abnormal"] == 1 and reps[1]["file"].endswith(".pdf")
    assert client.get(f"/emr/report/{reps[1]['id']}/file").data == b"%PDF-1.4"
    page = client.get("/emr/patient/1?tab=reports").get_data(as_text=True)
    assert "Hb 9.8" in page and "Abnormal" in page
    assert "Clinical reports (2)" in client.get("/emr/").get_data(as_text=True)
    # save & close from the chart closes the encounter and completes the appointment
    client.post(f"/emr/encounter/{eid}/notes", data={"_csrf": t, "notes": "Done", "close": "1"})
    with app.app_context():
        assert get_db().execute("SELECT status FROM appointments WHERE id = 1").fetchone()[0] == "Completed"
    visits = client.get(f"/emr/patient/1?tab=visits").get_data(as_text=True)
    assert "Closed" in visits and "Fever" in visits


def test_emr_write_actions_need_consult(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    make_user(client, app, "viewer", ["emr_patients:view"])
    relogin(client, "viewer")
    t = token(client, "/emr/")
    page = client.get("/emr/patient/1").get_data(as_text=True)
    assert "Add medication" not in page and "Call token" not in page
    assert client.post(f"/emr/encounter/{eid}/call", data={"_csrf": t}).status_code == 403
    assert client.post("/emr/patient/1/medications", data={"_csrf": t, "drug": "X"}).status_code == 403
    assert client.post(f"/emr/encounter/{eid}/notes", data={"_csrf": t, "notes": "x"}).status_code == 403
    assert client.get("/billing/").status_code == 403


def test_billing_and_emr_privileges_on_upgrade(app, client):
    """An existing database gets billing for front desk and EMR for doctors."""
    login(client)
    fd = make_user(client, app, "desk", FRONT_DESK)
    doc = make_user(client, app, "doc", DOCTOR, "Doctor")
    with app.app_context():
        db = get_db()
        for tbl in ("payments", "bill_items", "bills"):
            db.execute(f"DROP TABLE {tbl}")
        db.execute("DELETE FROM user_privileges WHERE menu IN ('billing', 'emr_patients')")
        db.commit()
        from hms.db import migrate
        migrate()
        privs = {(r[0], r[1], r[2]) for r in db.execute("SELECT user_id, menu, action FROM user_privileges")}
    assert (fd, "billing", "edit") in privs and (fd, "billing", "view") in privs
    assert (doc, "emr_patients", "consult") in privs and (doc, "billing", "view") not in privs
    assert (fd, "emr_patients", "view") not in privs


def test_front_office_note_to_doctor_shows_in_emr(client, app):
    login(client)
    eid = enc_id(check_in(client, 1, doctor_note="Needs a Tamil translator"))
    page = client.get(f"/encounters/{eid}").get_data(as_text=True)
    assert "Note to doctor" in page and "Needs a Tamil translator" in page and "Consultation notes" not in page
    assert "Needs a Tamil translator" in client.get("/emr/?tab=checkedin").get_data(as_text=True)
    assert "Note from front office" in client.get("/emr/patient/1").get_data(as_text=True)
    # a front desk user changes it on the encounter page
    make_user(client, app, "front")
    relogin(client, "front")
    t = token(client, f"/encounters/{eid}")
    client.post(f"/encounters/{eid}/doctor-note", data={"_csrf": t, "doctor_note": "Patient is violent"})
    with app.app_context():
        e = get_db().execute("""SELECT e.doctor_note, u.username FROM encounters e
                                JOIN users u ON u.id = e.doctor_note_by WHERE e.id = ?""", (eid,)).fetchone()
    assert e["doctor_note"] == "Patient is violent" and e["username"] == "front"
    # editing the encounter without touching the note keeps its author
    t = token(client, f"/encounters/{eid}/edit")
    client.post(f"/encounters/{eid}/edit", data={"_csrf": t, **ENCOUNTER, "doctor_note": "Patient is violent"})
    with app.app_context():
        assert get_db().execute("SELECT doctor_note_by FROM encounters WHERE id = ?", (eid,)).fetchone()[0] \
            == get_db().execute("SELECT id FROM users WHERE username = 'front'").fetchone()[0]
    client.post(f"/encounters/{eid}/doctor-note", data={"_csrf": t, "doctor_note": ""})  # optional: can be cleared
    with app.app_context():
        e = get_db().execute("SELECT doctor_note, doctor_note_by FROM encounters WHERE id = ?", (eid,)).fetchone()
    assert e["doctor_note"] is None and e["doctor_note_by"] is None
    # a user without Encounter → Edit can't change it
    relogin(client, "admin", "admin-pass-123")
    make_user(client, app, "looker", ["encounters:view"])
    relogin(client, "looker")
    t = token(client, f"/encounters/{eid}")
    assert "Save note" not in client.get(f"/encounters/{eid}").get_data(as_text=True)
    assert client.post(f"/encounters/{eid}/doctor-note", data={"_csrf": t, "doctor_note": "x"}).status_code == 403


# ---------------- nursing triage & vitals ----------------

VITALS = {"bp_systolic": "150", "bp_diastolic": "95", "pulse": "88", "temperature": "37.2", "resp_rate": "18",
          "spo2": "97", "weight_kg": "72", "height_cm": "170", "pain_score": "3",
          "fall_risk": "Low", "notes": "Came with son"}


def latest_set(app, eid):
    """The latest vitals set of an encounter: header row and {code: value}."""
    with app.app_context():
        db = get_db()
        v = db.execute("""SELECT v.*, c.name AS category FROM vitals v LEFT JOIN vital_categories c ON c.id = v.category_id
                          WHERE encounter_id = ? AND v.deleted = 0 ORDER BY v.id DESC LIMIT 1""", (eid,)).fetchone()
        vals = {r["code"]: (r["value_num"] if r["value_text"] is None else r["value_text"]) for r in db.execute(
            """SELECT p.code, x.value_num, x.value_text FROM vital_values x JOIN vital_params p ON p.id = x.param_id
               WHERE x.vitals_id = ?""", (v["id"],))} if v else {}
    return v, vals


def category_id(app, name):
    with app.app_context():
        return get_db().execute("SELECT id FROM vital_categories WHERE name = ?", (name,)).fetchone()[0]


def test_nurse_records_vitals_and_doctor_sees_them(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    nurse = make_employee(client, app, "Nurse Mary", "Nurse")
    make_login(client, nurse, "mary", ["nursing_triage:view", "nursing_triage:create"])
    relogin(client, "mary")
    pending = client.get("/nursing/").get_data(as_text=True)
    assert "Arun Kumar" in pending and "Record vitals" in pending
    assert client.get("/emr/").status_code == 403  # nurses don't open the EMR
    t = token(client, f"/nursing/encounter/{eid}")
    r = client.post(f"/nursing/encounter/{eid}", data={"_csrf": t, **VITALS})
    assert r.status_code == 302
    v, vals = latest_set(app, eid)
    assert vals["bp_systolic"] == 150 and vals["temperature"] == 37.2 and vals["fall_risk"] == "Low"
    assert v["category"] == "General" and v["triage_level"] is None  # OP encounter: General, no triage
    assert "<strong>Arun Kumar</strong>" not in client.get("/nursing/").get_data(as_text=True)  # no longer pending
    assert "Arun Kumar" in client.get("/nursing/?tab=done").get_data(as_text=True)
    relogin(client, "admin", "admin-pass-123")
    lst = client.get("/emr/?tab=checkedin").get_data(as_text=True)
    assert "<b>150/95</b>" in lst and 'vt high' in lst  # BP flagged high
    chart = client.get("/emr/patient/1").get_data(as_text=True)
    assert "this visit" in chart and "24.9" in chart  # BMI 72 / 1.7²
    # Patient view: body measures in the banner, summary cards, the visit list and its filters
    pv = client.get(f"/emr/patient/1?eid={eid}&tab=overview").get_data(as_text=True)
    assert "Previous visits <span class=\"count muted\">(1)</span>" in pv and "pv-visit t-op selected" in pv
    assert '<div class="pv-num n-abnormal"><span>Abnormal</span><b>1</b></div>' in pv  # BP flagged high
    assert "<b>72</b><span>Weight kg</span>" in pv and "<b>24.9</b><span>BMI</span>" in pv
    assert 'data-tip="CPOE – Orders (0)"' in pv
    assert "No visits in this range" in client.get(f"/emr/patient/1?tab=overview&vtype=IP").get_data(as_text=True)
    assert "No visits in this range" in client.get("/emr/patient/1?tab=overview&q=nomatch").get_data(as_text=True)
    old = client.get("/emr/patient/1?tab=overview&from=2020-01-01&to=2020-01-31").get_data(as_text=True)
    assert "No visits in this range" in old and 'value="2020-01-01"' in old
    assert "Previous visits" in client.get("/emr/patient/2").get_data(as_text=True)  # no open visit: Patient view
    assert "Came with son" in client.get("/emr/patient/1?tab=vitals").get_data(as_text=True)


def test_vitals_validation_and_fahrenheit(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    t = token(client, f"/nursing/encounter/{eid}")
    post = lambda **d: client.post(f"/nursing/encounter/{eid}", data={"_csrf": t, **d},
                                   follow_redirects=True).get_data(as_text=True)
    assert "Enter at least one vital sign" in post()
    assert "Enter both systolic and diastolic" in post(bp_systolic="120")
    assert "Diastolic pressure must be lower" in post(bp_systolic="80", bp_diastolic="90")
    assert "Pulse must be between" in post(pulse="400")
    assert "SpO₂ must be a number" in post(spo2="abc")
    assert "valid fall risk" in post(fall_risk="Extreme")
    page = post(temperature="102.2", temp_unit="F", spo2="86")  # 39 °C; SpO₂ 86 is critical
    assert "Critical: SpO₂" in page
    _v, vals = latest_set(app, eid)
    assert vals == {"temperature": 39.0, "spo2": 86}
    assert 'vt critical' in client.get("/emr/").get_data(as_text=True)


def test_repeat_vitals_latest_shown_and_soft_delete(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    t = token(client, f"/nursing/encounter/{eid}")
    client.post(f"/nursing/encounter/{eid}", data={"_csrf": t, "pulse": "120"})
    client.post(f"/nursing/encounter/{eid}", data={"_csrf": t, "pulse": "84"})
    lst = client.get("/emr/").get_data(as_text=True)
    assert "P <b>84</b>" in lst and "P <b>120</b>" not in lst
    with app.app_context():
        vid = get_db().execute("SELECT MAX(id) FROM vitals").fetchone()[0]
    client.post(f"/nursing/vitals/{vid}/delete", data={"_csrf": t})
    assert "P <b>120</b>" in client.get("/emr/").get_data(as_text=True)  # previous set is latest again
    assert "Vital signs" in client.get("/master/deleted/?kind=vitals").get_data(as_text=True)
    client.post("/master/deleted/restore", data={"_csrf": t, "kind": "vitals", "id": vid})
    assert "P <b>84</b>" in client.get("/emr/").get_data(as_text=True)
    # closed encounters take no more vitals
    client.post(f"/encounters/{eid}/close", data={"_csrf": t})
    r = client.post(f"/nursing/encounter/{eid}", data={"_csrf": t, "pulse": "70"}, follow_redirects=True)
    assert "only be recorded while the encounter is open" in r.get_data(as_text=True)


def test_vitals_need_privileges_and_nurses_get_them_on_upgrade(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    make_user(client, app, "front", FRONT_DESK)
    nurse = make_user(client, app, "nina", ["fo_dashboard:view"], "Nurse")
    relogin(client, "front")
    t = token(client, "/front-office/")
    assert client.get("/nursing/").status_code == 403
    assert client.post(f"/nursing/encounter/{eid}", data={"_csrf": t, "pulse": "80"}).status_code == 403
    relogin(client, "admin", "admin-pass-123")
    with app.app_context():
        db = get_db()
        db.execute("DROP TABLE vitals")
        db.commit()
        from hms.db import migrate
        migrate()
        privs = {(r[0], r[1]) for r in db.execute("SELECT user_id, action FROM user_privileges "
                                                  "WHERE menu = 'nursing_triage'")}
    assert {(nurse, "view"), (nurse, "create"), (nurse, "delete")} <= privs
    assert not any(u != nurse for u, _ in privs)


def test_emergency_category_records_triage_and_nurse_can_switch(client, app):
    login(client)
    walk_in(client, 4, encounter_type="ER")
    er = enc_id_last(app)
    form = client.get(f"/nursing/encounter/{er}").get_data(as_text=True)
    assert "Triage level" in form and "Height" not in form  # Emergency: triage, no height
    t = token(client, f"/nursing/encounter/{er}")
    em = category_id(app, "Emergency")
    r = client.post(f"/nursing/encounter/{er}", data={"_csrf": t, "category_id": em, "triage_level": "9"},
                    follow_redirects=True)
    assert "valid triage level" in r.get_data(as_text=True)
    assert "or the triage level" in client.post(f"/nursing/encounter/{er}", data={"_csrf": t, "category_id": em},
                                                follow_redirects=True).get_data(as_text=True)
    client.post(f"/nursing/encounter/{er}", data={"_csrf": t, "category_id": em, "triage_level": "2"})
    v, vals = latest_set(app, er)
    assert v["triage_level"] == 2 and v["category"] == "Emergency" and vals == {}
    assert "2 – Emergent" in client.get("/emr/").get_data(as_text=True)
    # OP encounter: General has no triage, so a posted level is ignored …
    op = enc_id(check_in(client, 1))
    form = client.get(f"/nursing/encounter/{op}").get_data(as_text=True)
    assert "Triage level" not in form and "Height" in form
    client.post(f"/nursing/encounter/{op}", data={"_csrf": t, "pulse": "80", "triage_level": "1"})
    v, _ = latest_set(app, op)
    assert v["triage_level"] is None and v["category"] == "General"
    # … unless the nurse switches the category to Emergency
    assert "Triage level" in client.get(f"/nursing/encounter/{op}?category_id={em}").get_data(as_text=True)
    client.post(f"/nursing/encounter/{op}", data={"_csrf": t, "category_id": em, "pulse": "80", "triage_level": "3"})
    v, _ = latest_set(app, op)
    assert v["triage_level"] == 3 and v["category"] == "Emergency"
    assert "Emergency" in client.get("/emr/patient/1?tab=vitals").get_data(as_text=True)


def enc_id_last(app):
    with app.app_context():
        return get_db().execute("SELECT MAX(id) FROM encounters").fetchone()[0]


def test_vitals_master_custom_vital_and_department_category(client, app):
    login(client)
    t = token(client, "/master/vitals")
    post = lambda **d: client.post("/master/vitals", data={"_csrf": t, "active": "1", "input_type": "number", **d},
                                   follow_redirects=True).get_data(as_text=True)
    assert "Code: 2–30" in post(name="Notes vital", code="notes")
    assert "low value is above" in post(name="Head circumference", code="head_circ", min_value="70", max_value="20")
    assert "Vital saved" in post(name="Head circumference", code="head_circ", short_name="HC", unit="cm",
                                 decimals="1", min_value="20", max_value="70", normal_low="32", normal_high="52")
    assert "already exists" in post(name="Other", code="head_circ")
    assert "dropdown values" in post(name="Mood", code="mood", input_type="select")
    with app.app_context():
        db = get_db()
        hc = db.execute("SELECT id FROM vital_params WHERE code = 'head_circ'").fetchone()[0]
        pulse = db.execute("SELECT id FROM vital_params WHERE code = 'pulse'").fetchone()[0]
    # a category for the encounter's department becomes its default
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        dept = get_db().execute("SELECT department_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
    t = token(client, "/master/vital-categories")
    r = client.post("/master/vital-categories", data={"_csrf": t, "name": "Pediatric", "encounter_type": "OP",
                                                      "department_id": dept, "param_id": [hc, pulse], "active": "1"},
                    follow_redirects=True)
    assert "Vital category saved" in r.get_data(as_text=True)
    form = client.get(f"/nursing/encounter/{eid}").get_data(as_text=True)
    assert "Head circumference (cm)" in form and "Blood pressure" not in form
    client.post(f"/nursing/encounter/{eid}", data={"_csrf": t, "head_circ": "30.5", "pulse": "90"})
    v, vals = latest_set(app, eid)
    assert v["category"] == "Pediatric" and vals == {"head_circ": 30.5, "pulse": 90}
    assert "HC <b>30.5</b> ▼" in client.get("/emr/").get_data(as_text=True)  # below normal
    r = client.post(f"/nursing/encounter/{eid}", data={"_csrf": t, "head_circ": "90"}, follow_redirects=True)
    assert "Head circumference must be between 20 and 70 cm" in r.get_data(as_text=True)
    # an inactive vital leaves the form; built-in codes and types can't change
    client.post(f"/master/vitals/{hc}", data={"_csrf": t, "name": "Head circumference", "short_name": "HC",
                                              "unit": "cm", "decimals": "1", "input_type": "number"})
    form = client.get(f"/nursing/encounter/{eid}").get_data(as_text=True)
    assert 'name="head_circ"' not in form and "HC <b>30.5</b>" in form  # still in the history
    client.post(f"/master/vitals/{pulse}", data={"_csrf": t, "name": "Heart rate", "input_type": "text",
                                                 "code": "hr", "active": "1"})
    with app.app_context():
        p = get_db().execute("SELECT code, name, input_type FROM vital_params WHERE id = ?", (pulse,)).fetchone()
    assert tuple(p) == ("pulse", "Heart rate", "number")
    # privileges: view alone can't change the masters
    make_user(client, app, "looker", ["vital_params:view", "vital_categories:view"])
    relogin(client, "looker")
    t = token(client, "/master/vitals")
    assert "Add vital" not in client.get("/master/vitals").get_data(as_text=True)
    assert client.post("/master/vitals", data={"_csrf": t, "name": "X", "code": "xx"}).status_code == 403
    assert client.post("/master/vital-categories", data={"_csrf": t, "name": "Y"}).status_code == 403


def test_vitals_recorded_before_the_master_are_converted(client, app):
    login(client)
    op = enc_id(check_in(client, 1))
    with app.app_context():
        db = get_db()
        db.execute("""INSERT INTO vitals (patient_id, encounter_id, bp_systolic, bp_diastolic, pulse, fall_risk,
                          triage_level) VALUES (1, ?, 130, 85, 76, 'High', 3)""", (op,))
        for table in ("vital_values", "vital_category_params", "vital_categories", "vital_params"):
            db.execute(f"DROP TABLE {table}")
        db.commit()
        from hms.db import migrate
        migrate()
    v, vals = latest_set(app, op)
    assert vals == {"bp_systolic": 130, "bp_diastolic": 85, "pulse": 76, "fall_risk": "High"}
    assert v["category"] == "Emergency" and v["triage_level"] == 3  # it had a triage level
    lst = client.get("/emr/").get_data(as_text=True)
    assert "<b>130/85</b>" in lst and "Fall risk <b>High</b> ▲" in lst


def test_mandatory_vitals_must_be_entered(client, app):
    login(client)
    with app.app_context():
        ids = {r["code"]: r["id"] for r in get_db().execute("SELECT id, code FROM vital_params")}
    t = token(client, "/master/vitals")
    for code, extra in (("spo2", {"name": "SpO₂", "short_name": "SpO₂", "unit": "%", "min_value": "50",
                                  "max_value": "100", "normal_low": "95", "critical_low": "90"}),
                        ("bp_systolic", {"name": "Systolic BP", "short_name": "SBP", "unit": "mmHg",
                                         "min_value": "50", "max_value": "300"})):
        client.post(f"/master/vitals/{ids[code]}", data={"_csrf": t, "active": "1", "is_mandatory": "1", **extra})
    assert "Mandatory" in client.get("/master/vitals").get_data(as_text=True)
    eid = enc_id(check_in(client, 1))
    form = client.get(f"/nursing/encounter/{eid}").get_data(as_text=True)
    assert 'name="spo2" value="" inputmode="numeric" required' in form and 'placeholder="Diastolic" required' in form
    post = lambda **d: client.post(f"/nursing/encounter/{eid}", data={"_csrf": t, **d},
                                   follow_redirects=True).get_data(as_text=True)
    assert "Required: Blood pressure, SpO₂." in post(pulse="80")
    assert "Required: Blood pressure." in post(pulse="80", spo2="98", bp_systolic="120")
    assert "Vitals recorded" in post(pulse="80", spo2="98", bp_systolic="120", bp_diastolic="80")
    # not on the category's form → not required (Pediatric-like category without them)
    t2 = token(client, "/master/vital-categories")
    client.post("/master/vital-categories", data={"_csrf": t2, "name": "Quick", "param_id": [ids["pulse"]],
                                                  "active": "1"})
    quick = category_id(app, "Quick")
    assert "Vitals recorded" in post(category_id=quick, pulse="82")
    # untick → optional again
    client.post(f"/master/vitals/{ids['spo2']}", data={"_csrf": t, "active": "1", "name": "SpO₂", "unit": "%"})
    assert "Required: Blood pressure." in post(pulse="80")


# ---------------- vital templates (scored assessments) ----------------

def morse_answers(app, picks):
    """Form data choosing, per Morse question (in order), the answer at that index."""
    with app.app_context():
        db = get_db()
        tid = db.execute("SELECT id FROM vital_templates WHERE name = 'Morse Fall Scale'").fetchone()[0]
        qs = db.execute("SELECT id FROM vital_template_questions WHERE template_id = ? ORDER BY sort_order", (tid,)).fetchall()
        data = {"template_id": tid}
        for q, i in zip(qs, picks):
            if i is not None:
                ans = db.execute("SELECT id FROM vital_template_answers WHERE question_id = ? ORDER BY sort_order",
                                 (q["id"],)).fetchall()
                data[f"q{q['id']}"] = ans[i]["id"]
    return data


def test_nurse_fills_vital_template_and_doctor_sees_score(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    menu = client.get("/nursing/").get_data(as_text=True)
    assert ">Vitals<" in menu and ">Vital Templates<" in menu and "Triage &amp; Vitals" not in menu
    assert "Fill template" in client.get("/nursing/templates/").get_data(as_text=True)
    page = client.get(f"/nursing/encounter/{eid}".replace("encounter", "templates/encounter")
                      + "?template_id=1").get_data(as_text=True)
    assert "History of falling" in page and "Holds on to furniture" in page
    t = token(client, f"/nursing/templates/encounter/{eid}")
    url = f"/nursing/templates/encounter/{eid}"
    r = client.post(url, data={"_csrf": t, **morse_answers(app, [1, 0, 1, None, 0, 0])}, follow_redirects=True)
    assert "Answer every question (1 not answered)" in r.get_data(as_text=True)
    # fall 25 + aid 15 + IV 20 + impaired gait 20 = 80 → High risk (critical)
    r = client.post(url, data={"_csrf": t, "notes": "Unsteady", **morse_answers(app, [1, 0, 1, 1, 2, 0])},
                    follow_redirects=True).get_data(as_text=True)
    assert "Morse Fall Scale for Arun Kumar: score 80 – High risk. Inform the doctor." in r
    with app.app_context():
        a = get_db().execute("SELECT * FROM assessments WHERE encounter_id = ?", (eid,)).fetchone()
        n = get_db().execute("SELECT COUNT(*), SUM(score) FROM assessment_answers WHERE assessment_id = ?",
                             (a["id"],)).fetchone()
    assert a["total_score"] == 80 and a["result"] == "High risk" and a["flag"] == "critical" and tuple(n) == (6, 80)
    lst = client.get("/emr/").get_data(as_text=True)
    assert 'vt critical' in lst and "Morse Fall Scale <b>80</b> High risk" in lst
    chart = client.get("/emr/patient/1?tab=vitals").get_data(as_text=True)
    assert "Assessments (vital templates)" in chart and "Holds on to furniture" not in chart and "Unsteady" in chart
    assert "Morse Fall Scale <b>80</b>" in client.get("/emr/patient/1").get_data(as_text=True)  # at a glance
    # a later, lower score replaces it on the list
    client.post(url, data={"_csrf": t, **morse_answers(app, [0, 0, 0, 0, 0, 0])})
    lst = client.get("/emr/").get_data(as_text=True)
    assert "Morse Fall Scale <b>0</b> Low risk" in lst and "<b>80</b>" not in lst
    # removed in error → previous one is back; restorable
    with app.app_context():
        last = get_db().execute("SELECT MAX(id) FROM assessments").fetchone()[0]
    client.post(f"/nursing/templates/assessment/{last}/delete", data={"_csrf": t})
    assert "Morse Fall Scale <b>80</b>" in client.get("/emr/").get_data(as_text=True)
    assert "Vital template (assessment)" in client.get("/master/deleted/?kind=assessment").get_data(as_text=True)
    # closed encounters take no more
    client.post(f"/encounters/{eid}/close", data={"_csrf": t})
    r = client.post(url, data={"_csrf": t, **morse_answers(app, [0, 0, 0, 0, 0, 0])}, follow_redirects=True)
    assert "only be filled in while the encounter is open" in r.get_data(as_text=True)


def test_vital_template_master_editor(client, app):
    login(client)
    t = token(client, "/master/vital-templates/new")
    base = {"_csrf": t, "name": "Pain assessment", "active": "1", "sort_order": "20",
            "q_key": ["a", "b"], "q_text_a": "Pain at rest", "a_text_a": ["None", "Mild", "Severe"],
            "a_score_a": ["0", "1", "3"], "q_text_b": "Pain on movement", "a_text_b": ["None", "Severe"],
            "a_score_b": ["0", "3"], "b_min": ["0", "2", "5"], "b_max": ["1", "4", ""],
            "b_result": ["No / mild pain", "Moderate pain", "Severe pain"], "b_flag": ["", "high", "critical"]}
    post = lambda **d: client.post("/master/vital-templates/new", data={**base, **d},
                                   follow_redirects=True).get_data(as_text=True)
    assert "give at least two answers" in post(a_text_b=["None"], a_score_b=["0"])
    assert "numeric score" in post(a_score_b=["0", "lots"])
    assert "from score is above" in post(b_min=["5", "2", "5"])
    assert "Add at least one question" in post(q_key=[])
    assert "already exists" in post(name="morse fall scale")
    assert "Vital template saved" in post()
    with app.app_context():
        tid = get_db().execute("SELECT id FROM vital_templates WHERE name = 'Pain assessment'").fetchone()[0]
    page = client.get("/master/vital-templates").get_data(as_text=True)
    assert "Pain assessment" in page and "Moderate pain" in page
    # the nurse uses it: 1 + 3 = 4 → Moderate pain
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        db = get_db()
        qs = db.execute("SELECT id FROM vital_template_questions WHERE template_id = ? ORDER BY sort_order", (tid,)).fetchall()
        pick = {f"q{q['id']}": db.execute("SELECT id FROM vital_template_answers WHERE question_id = ? "
                                          "ORDER BY score DESC", (q["id"],)).fetchall()[i]["id"]
                for q, i in zip(qs, (1, 0))}
    r = client.post(f"/nursing/templates/encounter/{eid}", data={"_csrf": t, "template_id": tid, **pick},
                    follow_redirects=True).get_data(as_text=True)
    assert "score 4 – Moderate pain" in r
    # editing the template later doesn't change what was recorded
    t2 = token(client, f"/master/vital-templates/{tid}")
    client.post(f"/master/vital-templates/{tid}", data={**base, "_csrf": t2, "q_text_a": "Resting pain"})
    with app.app_context():
        assert get_db().execute("SELECT question FROM assessment_answers ORDER BY sort_order").fetchone()[0] \
            == "Pain at rest"
    # inactive templates aren't offered
    client.post(f"/master/vital-templates/{tid}", data={**base, "_csrf": t2, "active": ""})
    page = client.get(f"/nursing/templates/encounter/{eid}").get_data(as_text=True)
    assert ">Pain assessment</option>" not in page and "Pain assessment <b>4</b>" in page  # history stays
    # privileges
    make_user(client, app, "looker", ["vital_templates:view"])
    relogin(client, "looker")
    t = token(client, "/master/vital-templates")
    assert "Add template" not in client.get("/master/vital-templates").get_data(as_text=True)
    assert client.post("/master/vital-templates/new", data={**base, "_csrf": t}).status_code == 403


def test_vital_templates_privileges_and_upgrade_grant(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    nurse = make_user(client, app, "nina", ["nursing_triage:view", "nursing_triage:create"], "Nurse")
    relogin(client, "nina")
    t = token(client, "/nursing/")
    assert client.get("/nursing/templates/").status_code == 403
    assert client.post(f"/nursing/templates/encounter/{eid}", data={"_csrf": t}).status_code == 403
    relogin(client, "admin", "admin-pass-123")
    with app.app_context():
        db = get_db()
        db.execute("DROP TABLE assessment_answers")
        db.execute("DROP TABLE assessments")
        db.commit()
        from hms.db import migrate
        migrate()
        privs = {r[0] for r in db.execute("SELECT action FROM user_privileges WHERE user_id = ? "
                                          "AND menu = 'nursing_assessments'", (nurse,))}
    assert privs == {"view", "create"}  # same as their Vitals privileges


# ---------------- Master → Templates and clinical notes ----------------

import json as _json

PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="


def make_form_template(app, name, ttype="doctor", heads=(), **cols):
    """A template straight into the database; heads: dicts with heading, layout and other columns."""
    with app.app_context():
        db = get_db()
        d = {"name": name, "template_type": ttype, **cols}
        tid = db.execute(f"INSERT INTO form_templates ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                         list(d.values())).lastrowid
        for i, h in enumerate(heads, 1):
            h = {**h, "template_id": tid, "sort_order": i, "layout": _json.dumps(h["layout"])}
            db.execute(f"INSERT INTO form_headings ({', '.join(h)}) VALUES ({', '.join('?' * len(h))})", list(h.values()))
        db.commit()
    return tid


def row(*cols):
    return {"t": "row", "cols": list(cols)}


def test_form_template_master_and_designer(client, app):
    login(client)
    page = client.get("/master/templates/").get_data(as_text=True)
    assert "General OPD Consultation" in page and "Nursing Progress Note" in page
    t = token(client, "/master/templates/new")
    post = lambda url, **d: client.post(url, data={"_csrf": t, **d}, follow_redirects=True).get_data(as_text=True)
    base = {"name": "Pediatric Note", "template_type": "doctor", "visit_type": "OP", "active": "1",
            "verification_required": "1", "copy_note": "1"}
    assert "Tick the genders" in post("/master/templates/new", **base, gender_on="1")
    assert "age from is above" in post("/master/templates/new", **base, age_on="1", age_from="10",
                                       age_from_unit="Years", age_to="5", age_to_unit="Years")
    assert "Enter the main heading" in post("/master/templates/new", **base, action="add_heading")
    r = client.post("/master/templates/new", data={"_csrf": t, **base, "age_on": "1", "age_to": "14", "age_to_unit": "Years",
                                                   "action": "add_heading", "main_heading": "History"})
    assert "/heading/" in r.headers["Location"]
    with app.app_context():
        db = get_db()
        tpl = db.execute("SELECT * FROM form_templates WHERE name = 'Pediatric Note'").fetchone()
        hid = db.execute("SELECT id FROM form_headings WHERE template_id = ?", (tpl["id"],)).fetchone()[0]
    assert tpl["verification_required"] == 1 and tpl["age_to"] == 14 and tpl["age_to_unit"] == "Years"
    url = f"/master/templates/{tpl['id']}/heading/{hid}"
    designer = client.get(url).get_data(as_text=True)
    assert "Create/Modify Main Heading" in designer and "RichText" in designer and "Abbreviation" in designer
    bad = [row({"id": "eaaaa1", "type": "radio", "label": "", "options": ["Only"]}),
           row({"id": "eaaaa2", "type": "image", "label": "Body", "image": "data:text/html;base64,PHNjcmlwdD4="})]
    body = post(url, heading="History", active="1", layout=_json.dumps(bad))
    assert "at least 2 options" in body and "caption" in body and "PNG, JPEG or WebP" in body
    good = [{"t": "header", "text": "Birth history"},
            row({"id": "eaaaa1", "type": "radio", "label": "Delivery", "options": ["Normal", "C-section"], "required": True},
                {"id": "eaaaa1", "type": "input", "label": "Birth weight"},  # duplicate id gets a new one
                {"type": "nonsense"}),
            row({"type": "image", "label": "Body diagram", "image": PNG}),
            row({"type": "abbreviation", "label": "Notes", "abbr": [["c/o", "complains of"], ["bad key", "x"]]})]
    assert "Heading “History” saved" in post(url, heading="History", active="1", confidential="1", layout=_json.dumps(good))
    with app.app_context():
        h = get_db().execute("SELECT * FROM form_headings WHERE id = ?", (hid,)).fetchone()
    layout = _json.loads(h["layout"])
    assert h["confidential"] == 1 and [b["t"] for b in layout] == ["header", "row", "row", "row"]
    ids = [el["id"] for b in layout if b["t"] == "row" for el in b["cols"]]
    assert len(ids) == 4 and len(set(ids)) == 4 and layout[1]["cols"][0]["required"] is True
    assert layout[3]["cols"][0]["abbr"] == [["c/o", "complains of"]]
    # a second heading; reorder; preview; remove
    client.post(f"/master/templates/{tpl['id']}", data={"_csrf": t, **base, "action": "add_heading", "main_heading": "Plan"})
    edit = client.get(f"/master/templates/{tpl['id']}").get_data(as_text=True)
    assert edit.index(">History") < edit.index(">Plan") and "Birth weight" in edit
    client.post(f"/master/templates/{tpl['id']}/heading/{hid}/move", data={"_csrf": t, "dir": "down"})
    edit = client.get(f"/master/templates/{tpl['id']}").get_data(as_text=True)
    assert edit.index(">Plan") < edit.index(">History")
    assert "Delivery" in client.get(f"/master/templates/{tpl['id']}/preview").get_data(as_text=True)
    assert "removed" in post(f"/master/templates/{tpl['id']}/heading/{hid}/delete")
    assert "already exists" in post("/master/templates/new", **base)


def test_template_master_needs_privileges(client, app):
    login(client)
    make_user(client, app, "vic", ["form_templates:view"])
    relogin(client, "vic")
    t = token(client, "/master/templates/1")
    assert client.get("/master/templates/").status_code == 200
    assert client.post("/master/templates/1", data={"_csrf": t, "name": "X", "template_type": "doctor"}).status_code == 403
    assert client.post("/master/templates/1/heading/1", data={"_csrf": t, "heading": "X"}).status_code == 403
    assert client.post("/master/templates/1/heading/1/delete", data={"_csrf": t}).status_code == 403


def test_doctor_note_with_verification_confidential_and_copy(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        e = get_db().execute("SELECT e.patient_id, p.gender FROM encounters e JOIN patients p ON p.id = e.patient_id "
                             "WHERE e.id = ?", (eid,)).fetchone()
    pid = e["patient_id"]
    other = "Female" if e["gender"] == "Male" else "Male"
    tid = make_form_template(app, "Cardiology Note", verification_required=1, copy_note=1, claim_applicable=1, heads=[
        {"heading": "Findings", "layout": [
            row({"id": "edx001", "type": "input", "label": "Diagnosis", "required": True},
                {"id": "esym01", "type": "checkbox", "label": "Symptoms", "options": ["Chest pain", "Dyspnoea"]}),
            row({"id": "eplan1", "type": "richtext", "label": "Plan"},
                {"id": "edate1", "type": "date", "label": "Review on"})]},
        {"heading": "Private remarks", "confidential": 1, "layout": [row({"id": "esec01", "type": "input", "label": "Remark"})]},
        {"heading": "Only other gender", "genders": other, "layout": [row({"id": "eoth01", "type": "input", "label": "Hidden"})]},
    ])
    make_form_template(app, "Not for this patient", genders=other,
                       heads=[{"heading": "X", "layout": [row({"id": "enot01", "type": "input", "label": "X"})]}])
    make_form_template(app, "ER only", visit_type="ER",
                       heads=[{"heading": "X", "layout": [row({"id": "eer001", "type": "input", "label": "X"})]}])
    chart = client.get(f"/emr/patient/{pid}?eid={eid}&tab=notes").get_data(as_text=True)
    assert "Cardiology Note" in chart and "General OPD Consultation" in chart
    assert "Nursing Progress Note" not in chart and "Not for this patient" not in chart and "ER only" not in chart
    url = f"/notes/encounter/{eid}"
    form = client.get(f"{url}?kind=emr&template_id={tid}").get_data(as_text=True)
    assert "Findings" in form and "Private remarks" in form and "Only other gender" not in form
    assert "Copy previous note" not in form
    t = token(client, f"{url}?kind=emr&template_id={tid}")
    data = {"_csrf": t, "kind": "emr", "template_id": tid}
    r = client.post(url, data={**data, "v_esym01": "Chest pain"}, follow_redirects=True).get_data(as_text=True)
    assert "Required: Diagnosis (Findings)" in r
    r = client.post(url, data={**data, "v_edx001": "Stable angina", "v_esym01": ["Chest pain", "Bogus"],
                               "v_eplan1": "<p onclick='x()'>Start <b>aspirin</b></p><script>alert(1)</script>",
                               "v_edate1": "not a date", "v_esec01": "Family dispute", "v_eoth01": "ignored"})
    nid = int(r.headers["Location"].rsplit("/", 1)[1])
    with app.app_context():
        n = get_db().execute("SELECT * FROM clinical_notes WHERE id = ?", (nid,)).fetchone()
    vals = _json.loads(n["vals"])
    assert n["status"] == "Pending verification" and n["claim_applicable"] == 1
    assert vals == {"edx001": "Stable angina", "esym01": ["Chest pain"], "eplan1": "<p>Start <b>aspirin</b></p>",
                    "esec01": "Family dispute"}
    assert [h["heading"] for h in _json.loads(n["structure"])] == ["Findings", "Private remarks"]
    page = client.get(f"/notes/{nid}").get_data(as_text=True)
    assert "Stable angina" in page and "<b>aspirin</b>" in page and "alert(1)" not in page
    assert "✓ Verify" not in page  # not by the author
    t = token(client, f"/notes/{nid}")
    assert client.post(f"/notes/{nid}/verify", data={"_csrf": t}).status_code == 403
    # the author corrects the note while it is unverified
    r = client.post(f"/notes/{nid}/edit", data={"_csrf": t, "v_edx001": "Unstable angina", "v_esec01": "Family dispute"},
                    follow_redirects=True).get_data(as_text=True)
    assert "Note updated" in r and "Unstable angina" in r
    # copy previous note
    form = client.get(f"{url}?kind=emr&template_id={tid}").get_data(as_text=True)
    assert "Copy previous note" in form
    assert 'value="Unstable angina"' in client.get(f"{url}?kind=emr&template_id={tid}&copy=1").get_data(as_text=True)
    # another doctor verifies; without the Confidential privilege the private heading stays hidden
    make_user(client, app, "drver", ["emr_patients:view", "emr_patients:verify", "patients:view"], "Doctor")
    relogin(client, "drver")
    page = client.get(f"/notes/{nid}").get_data(as_text=True)
    assert "Unstable angina" in page and "Family dispute" not in page and "Confidential –" in page
    t = token(client, f"/notes/{nid}")
    r = client.post(f"/notes/{nid}/verify", data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    assert "Note verified" in r and "verified by Drver" in r
    relogin(client, "admin", "admin-pass-123")
    page = client.get(f"/notes/{nid}").get_data(as_text=True)
    assert "Family dispute" in page and ">Correct<" not in page and ">Delete<" not in page
    t = token(client, f"/notes/{nid}")
    assert client.post(f"/notes/{nid}/edit", data={"_csrf": t, "v_edx001": "X"}).status_code == 403
    assert client.post(f"/notes/{nid}/delete", data={"_csrf": t}).status_code == 403


def test_nurses_notes_privileges_delete_and_upgrade_grant(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    nurse = make_user(client, app, "nora", ["nursing_notes:view", "nursing_notes:create", "nursing_notes:delete",
                                            "nursing_triage:view", "nursing_triage:create"], "Nurse")
    relogin(client, "nora")
    assert "Write note" in client.get("/notes/nursing").get_data(as_text=True)
    url = f"/notes/encounter/{eid}"
    with app.app_context():
        db = get_db()
        tid = db.execute("SELECT id FROM form_templates WHERE name = 'Nursing Progress Note'").fetchone()[0]
        doc_tid = db.execute("SELECT id FROM form_templates WHERE name = 'General OPD Consultation'").fetchone()[0]
        layout = _json.loads(db.execute("SELECT layout FROM form_headings WHERE template_id = ?", (tid,)).fetchone()[0])
    when, notes = layout[0]["cols"][0]["id"], layout[2]["cols"][0]["id"]
    page = client.get(f"{url}?kind=nursing").get_data(as_text=True)
    assert "Nursing Progress Note" in page and "General OPD Consultation" not in page
    t = token(client, f"{url}?kind=nursing")
    # a doctor template can't be filled from Nursing
    r = client.post(url, data={"_csrf": t, "kind": "emr", "template_id": doc_tid}, follow_redirects=True)
    assert "Choose a template" in r.get_data(as_text=True)
    r = client.post(url, data={"_csrf": t, "kind": "nursing", "template_id": tid, f"v_{when}": "2026-01-02T10:30",
                               f"v_{notes}": "pt comfortable"})
    nid = int(r.headers["Location"].rsplit("/", 1)[1])
    page = client.get(f"/notes/{nid}").get_data(as_text=True)
    assert "pt comfortable" in page and ">Saved<" in page
    t = token(client, f"/notes/{nid}")
    r = client.post(f"/notes/{nid}/delete", data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    assert "entered in error" in r
    assert client.get(f"/notes/{nid}").status_code == 404
    relogin(client, "admin", "admin-pass-123")
    assert "Nursing Progress Note" in client.get("/master/deleted/?kind=clinical_note").get_data(as_text=True)
    # upgrade: Vitals users get Nurses Notes, EMR consult users get Verify and Confidential
    doc = make_user(client, app, "drup", ["emr_patients:view", "emr_patients:consult"], "Doctor")
    with app.app_context():
        db = get_db()
        db.execute("DELETE FROM user_privileges WHERE menu = 'nursing_notes'")
        db.execute("DROP TABLE clinical_notes")
        db.commit()
        from hms.db import migrate
        migrate()
        privs = lambda uid, menu: {r[0] for r in db.execute("SELECT action FROM user_privileges WHERE user_id = ? AND menu = ?",
                                                            (uid, menu))}
        assert privs(nurse, "nursing_notes") == {"view", "create"}
        assert {"verify", "confidential"} <= privs(doc, "emr_patients")


def test_rich_text_sanitizer_and_age_limits():
    from hms.form_templates import age_in, applies, sanitize_html
    assert sanitize_html('<p style="x">Hi <a href="javascript:x">there</a><img src=x onerror=y></p>') == "<p>Hi there</p>"
    assert sanitize_html("<p><br></p>") == ""
    assert sanitize_html("1 < 2 & <i>ok</i>") == "1 &lt; 2 &amp; <i>ok</i>"
    born = date(2020, 3, 15)
    assert age_in(born, "Years", date(2026, 3, 14)) == 5 and age_in(born, "Months", date(2020, 5, 15)) == 2
    lim = {"genders": "Female|Unknown", "age_from": 2, "age_from_unit": "Years", "age_to": 14, "age_to_unit": "Years"}
    assert applies(lim, "Female", "2015-01-01") and applies(lim, None, None)
    assert not applies(lim, "Male", "2015-01-01") and not applies(lim, "Female", "1990-01-01")


def test_chief_complaint_and_icd10_masters(client, app):
    login(client)
    html = client.get("/master/complaints").get_data(as_text=True)
    assert "Fever" in html and "Chief Complaints" in html
    t = token(client, "/master/complaints")
    r = client.post("/master/complaints", data={"_csrf": t, "name": "fever", "active": "1"}, follow_redirects=True)
    assert "already in the list" in r.get_data(as_text=True)
    r = client.post("/master/complaints", data={"_csrf": t, "name": "Hiccups", "sort_order": "5", "active": "1"},
                    follow_redirects=True)
    assert "Chief complaint saved" in r.get_data(as_text=True)
    html = client.get("/master/icd10?q=J06").get_data(as_text=True)
    assert "J06.9" in html and "Acute upper respiratory infection" in html
    t = token(client, "/master/icd10")
    post = lambda **d: client.post("/master/icd10", data={"_csrf": t, "active": "1", **d},
                                   follow_redirects=True).get_data(as_text=True)
    assert "an ICD-10 code such as" in post(code="hello", description="X")
    assert "J06.9 is already in the ICD-10 list" in post(code="j069", description="Dup")
    assert "A15.0 saved" in post(code="a150", description="Tuberculosis of lung")
    csv_data = "Code,Description\nB05.9,Measles without complication\nI10,Hypertension (renamed)\nnot a code,x\n"
    import io
    r = client.post("/master/icd10/import", data={"_csrf": t, "update": "1",
                                                  "file": (io.BytesIO(csv_data.encode()), "codes.csv")},
                    content_type="multipart/form-data", follow_redirects=True).get_data(as_text=True)
    assert "1 added, 1 updated, 2 lines skipped" in r
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT description FROM icd10_codes WHERE code = 'I10'").fetchone()[0] == "Hypertension (renamed)"
        assert db.execute("SELECT 1 FROM icd10_codes WHERE code = 'B05.9'").fetchone()
    # view-only users can't change the lists
    make_user(client, app, "cora", ["chief_complaints:view", "icd10:view"])
    relogin(client, "cora")
    assert client.get("/master/icd10").status_code == 200
    t = token(client, "/master/complaints")
    assert client.post("/master/complaints", data={"_csrf": t, "name": "X"}).status_code == 403
    assert client.post("/master/icd10", data={"_csrf": t, "code": "B06.9", "description": "X"}).status_code == 403
    assert client.post("/master/icd10/import", data={"_csrf": t}).status_code == 403


def test_emr_entry_complaints_and_icd10_diagnoses(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        db = get_db()
        pid = db.execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
        cc = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM chief_complaints")}
        icd = {r["code"]: r["id"] for r in db.execute("SELECT id, code FROM icd10_codes")}
    chart = client.get(f"/emr/patient/{pid}?eid={eid}").get_data(as_text=True)
    assert "EMR entry" in chart and 'data-name="Fever"' in chart and "Diagnosis" in chart
    t = token(client, f"/emr/patient/{pid}?eid={eid}")
    with app.app_context():
        get_db().execute("UPDATE encounters SET chief_complaint = 'Fever since Monday' WHERE id = ?", (eid,))
        get_db().commit()
    assert "Reason for visit: <strong>Fever since Monday" in client.get(f"/emr/patient/{pid}?eid={eid}").get_data(as_text=True)
    client.post(f"/emr/encounter/{eid}/notes", data={"_csrf": t, "entry": "1", "notes": "Seen."})
    with app.app_context():  # nothing picked yet: the check-in complaint stays
        assert get_db().execute("SELECT chief_complaint FROM encounters WHERE id = ?", (eid,)).fetchone()[0] ==             "Fever since Monday"
    found = client.get("/emr/icd10?q=upper resp").get_json()
    assert [r["code"] for r in found["results"]] == ["J06.9"]
    assert client.get("/emr/icd10?q=j069").get_json()["results"][0]["code"] == "J06.9"
    assert client.get("/emr/icd10").get_json() == {"frequent": True, "results": []}
    t = token(client, f"/emr/patient/{pid}?eid={eid}")
    r = client.post(f"/emr/encounter/{eid}/notes", data={
        "_csrf": t, "entry": "1", "notes": "Throat congested.",
        "cc_id": [cc["Fever"], cc["Cough"], cc["Fever"], "999"], "cc_dur": ["3", "", "1", "1"],
        "cc_unit": ["Days", "Days", "Days", "Days"], "complaint_text": "worse at night",
        "dx_id": [icd["R50.9"], icd["J06.9"], "99999"], "dx_type": ["Secondary", "Primary", "Primary"],
        "dx_cert": ["Final", "Provisional", "Final"], "dx_remark": ["", "viral", ""]}, follow_redirects=True)
    assert "Consultation saved" in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        e = db.execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone()
        assert e["chief_complaint"] == "Fever (3 Days), Cough; worse at night"
        dx = db.execute("SELECT code, dx_type, certainty, remark FROM encounter_diagnoses WHERE encounter_id = ? "
                        "ORDER BY sort_order", (eid,)).fetchall()
        assert [tuple(d) for d in dx] == [("R50.9", "Secondary", "Final", None), ("J06.9", "Primary", "Provisional", "viral")]
    # the most used codes are offered before typing; the prescription and visits show the diagnosis
    assert [r["code"] for r in client.get("/emr/icd10").get_json()["results"]] == ["J06.9", "R50.9"] or \
        {r["code"] for r in client.get("/emr/icd10").get_json()["results"]} == {"J06.9", "R50.9"}
    rx = client.get(f"/emr/encounter/{eid}/prescription").get_data(as_text=True)
    assert "J06.9</span> – Acute upper respiratory infection, unspecified (مبدئي · provisional)" in rx
    assert "R50.9" in client.get(f"/emr/patient/{pid}?eid={eid}&tab=visits").get_data(as_text=True)
    # no primary chosen → the first becomes primary; removing all clears them
    r = client.post(f"/emr/encounter/{eid}/notes", data={
        "_csrf": t, "entry": "1", "dx_id": [icd["I10"], icd["E11.9"]], "dx_type": ["Secondary", "Secondary"],
        "dx_cert": ["Final", "Final"], "dx_remark": ["", ""]})
    with app.app_context():
        db = get_db()
        assert [tuple(d) for d in db.execute("SELECT code, dx_type FROM encounter_diagnoses WHERE encounter_id = ? "
                                             "ORDER BY sort_order", (eid,))] == [("I10", "Primary"), ("E11.9", "Secondary")]
        assert db.execute("SELECT chief_complaint FROM encounters WHERE id = ?", (eid,)).fetchone()[0] is None
    client.post(f"/emr/encounter/{eid}/notes", data={"_csrf": t, "entry": "1", "close": "1"})
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM encounter_diagnoses WHERE encounter_id = ?", (eid,)).fetchone()[0] == 0
        assert db.execute("SELECT status FROM encounters WHERE id = ?", (eid,)).fetchone()[0] == "Closed"
    view = client.get(f"/emr/patient/{pid}?eid={eid}").get_data(as_text=True)
    assert "No diagnosis yet." not in view and "Edit visit" in view  # closed: read-only until opened for editing
    client.post(f"/emr/encounter/{eid}/edit", data={"_csrf": t})
    view = client.get(f"/emr/patient/{pid}?eid={eid}").get_data(as_text=True)
    assert "No diagnosis yet." in view and "Editing the closed visit" in view  # same day: can still be corrected


def test_service_master_categories_subcategories_and_department_mapping(client, app):
    login(client)
    html = client.get("/master/services/categories").get_data(as_text=True)
    for name in ("Laboratory", "Radiology", "Cardiology", "OP Procedures", "Surgery"):
        assert name in html
    with app.app_context():
        db = get_db()
        cat = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM service_categories")}
        dept = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM departments")}
        hema = db.execute("SELECT id FROM service_subcategories WHERE name = 'Hematology'").fetchone()[0]
        xray = db.execute("SELECT id FROM service_subcategories WHERE name = 'X-Ray'").fetchone()[0]
    assert "Laboratory" in dept and "Radiology" in dept
    t = token(client, "/master/services/")
    post = lambda path, **d: client.post(path, data={"_csrf": t, "active": "1", **d},
                                         follow_redirects=True).get_data(as_text=True)
    assert "already exists" in post("/master/services/categories", name="laboratory")
    assert "Category Physiotherapy saved" in post("/master/services/categories", name="Physiotherapy", code="PHY")
    assert "already has a sub-category" in post("/master/services/subcategories", category_id=cat["Laboratory"],
                                                 name="hematology")
    assert "Sub-category Coagulation saved" in post("/master/services/subcategories", category_id=cat["Laboratory"],
                                                    name="Coagulation", department_id=dept["Cardiology"])
    assert "move to another category" in post(f"/master/services/subcategories/{hema}",
                                                    category_id=cat["Radiology"], name="Hematology")
    # services: validation, sub-category must belong to the category, department inherited or overridden
    assert "Code L001 is already used" in post("/master/services/", code="l001", name="X", category_id=cat["Laboratory"],
                                               price="10")
    assert "belong to the chosen category" in post("/master/services/", code="L100", name="X",
                                                           category_id=cat["Laboratory"], subcategory_id=xray, price="10")
    assert "Price: a number" in post("/master/services/", code="L100", name="X", category_id=cat["Laboratory"], price="-5")
    assert "L100 Prothrombin Time saved" in post("/master/services/", code="l100", name="Prothrombin Time",
                                                 category_id=cat["Laboratory"], price="300")
    with app.app_context():
        db = get_db()
        sub = db.execute("SELECT id FROM service_subcategories WHERE name = 'Coagulation'").fetchone()[0]
        sid = db.execute("SELECT id FROM services WHERE code = 'L100'").fetchone()[0]
    post(f"/master/services/{sid}", code="L100", name="Prothrombin Time", category_id=cat["Laboratory"],
         subcategory_id=sub, price="300")
    from hms.services import SERVICE_SQL
    with app.app_context():
        s = get_db().execute(f"{SERVICE_SQL} WHERE v.id = ?", (sid,)).fetchone()
        assert s["department"] == "Cardiology" and s["dept_inherited"]  # from the sub-category
        lab = get_db().execute(f"{SERVICE_SQL} WHERE v.code = 'L002'").fetchone()
        assert lab["department"] == "Laboratory"  # from the category
    html = client.get(f"/master/services/?category_id={cat['Laboratory']}&q=prothrombin").get_data(as_text=True)
    assert "Prothrombin Time" in html and "300.00" in html
    # view-only users can look but not change
    make_user(client, app, "sam", ["services:view"])
    relogin(client, "sam")
    assert client.get("/master/services/").status_code == 200
    t = token(client, "/master/services/")
    assert client.post("/master/services/", data={"_csrf": t, "code": "Z1"}).status_code == 403
    assert client.post("/master/services/categories", data={"_csrf": t, "name": "Z"}).status_code == 403
    assert client.post("/master/services/subcategories", data={"_csrf": t, "name": "Z"}).status_code == 403


def test_emr_service_orders_billed_at_front_office(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))  # consultation fee 300
    with app.app_context():
        db = get_db()
        pid = db.execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
        svc = {r["code"]: r["id"] for r in db.execute("SELECT id, code FROM services")}
        lab = db.execute("SELECT id FROM service_categories WHERE name = 'Laboratory'").fetchone()[0]
    chart = client.get(f"/emr/patient/{pid}?eid={eid}&tab=orders").get_data(as_text=True)
    assert "Order services" in chart and "OP Procedures" in chart and "No services ordered" in chart
    found = client.get(f"/emr/orders/services?q=cbc").get_json()["results"]
    assert [r["code"] for r in found] == ["L001"]
    assert all(r["category"] == "Laboratory" for r in client.get(f"/emr/orders/services?category_id={lab}").get_json()["results"])
    t = token(client, f"/emr/patient/{pid}?eid={eid}&tab=orders")
    url = f"/emr/orders/encounter/{eid}"
    r = client.post(url, data={"_csrf": t, "svc_id": [svc["L001"], svc["R001"], svc["L001"]], "svc_qty": ["1", "2", "1"],
                               "svc_priority": ["STAT", "Bogus", "Routine"], "svc_note": ["anaemia?", "", ""]},
                    follow_redirects=True).get_data(as_text=True)
    assert "placed: 2 services, to be billed at the front office" in r
    with app.app_context():
        db = get_db()
        orders = db.execute("SELECT * FROM service_orders WHERE encounter_id = ? ORDER BY id", (eid,)).fetchall()
        assert [(o["service_code"], o["qty"], o["priority"], o["amount"]) for o in orders] == \
            [("L001", 1, "STAT", 250), ("R001", 2, "Routine", 700)]
        assert orders[0]["order_no"] == orders[1]["order_no"] and orders[0]["order_no"].startswith("ORD")
        assert all(o["bill_id"] is None for o in orders)  # not billed until the front office does it
        cb = db.execute("SELECT * FROM bills WHERE encounter_id = ?", (eid,)).fetchone()
        assert cb["bill_type"] == "Consultation" and cb["gross"] == 300
        order_no = orders[0]["order_no"]
    assert "Unbilled" in client.get(f"/emr/patient/{pid}?eid={eid}&tab=orders").get_data(as_text=True)
    assert "already ordered in this visit" in client.post(url, data={"_csrf": t, "svc_id": svc["L001"], "svc_qty": "1",
                                                                     "svc_priority": "Routine", "svc_note": ""},
                                                          follow_redirects=True).get_data(as_text=True)
    req = client.get(f"/emr/orders/requisition/{order_no}").get_data(as_text=True)
    assert "Laboratory" in req and "Radiology" in req and "anaemia?" in req and "Complete Blood Count" in req
    # front office: Billing → New invoice lists the patient, then their unbilled services
    html = client.get("/billing/").get_data(as_text=True)
    assert "1 patient to bill" in html
    html = client.get("/billing/new").get_data(as_text=True)
    assert "Bill services" in html and f"pid={pid}" in html
    html = client.get(f"/billing/new?pid={pid}").get_data(as_text=True)
    assert "Complete Blood Count" in html and order_no in html
    t = token(client, f"/billing/new?pid={pid}")
    assert "Tick the services" in client.post(f"/billing/new?pid={pid}", data={"_csrf": t, "pid": pid},
                                              follow_redirects=True).get_data(as_text=True)
    # bill the CBC only: the X-ray stays to be billed
    r = client.post(f"/billing/new?pid={pid}", data={"_csrf": t, "pid": pid, "order_id": orders[0]["id"]},
                    follow_redirects=True).get_data(as_text=True)
    assert "created for 1 service" in r and "Laboratory" in r and "Services" in r
    with app.app_context():
        db = get_db()
        b = db.execute("SELECT * FROM bills WHERE encounter_id = ? AND bill_type = 'Services'", (eid,)).fetchone()
        assert b["gross"] == 250 and b["bill_no"].startswith("INV")
        assert db.execute("SELECT bill_id FROM service_orders WHERE id = ?", (orders[0]["id"],)).fetchone()[0] == b["id"]
        assert db.execute("SELECT bill_id FROM service_orders WHERE id = ?", (orders[1]["id"],)).fetchone()[0] is None
    # billing the CBC again is refused
    r = client.post(f"/billing/new?pid={pid}", data={"_csrf": t, "pid": pid, "order_id": [orders[0]["id"], orders[1]["id"]]},
                    follow_redirects=True).get_data(as_text=True)
    assert "billed or cancelled meanwhile" in r
    # the doctor can cancel the unbilled X-ray, not the billed CBC
    r = client.post(f"/emr/orders/{orders[0]['id']}/cancel", data={"_csrf": t, "reason": ""}, follow_redirects=True)
    assert "Enter the reason" in r.get_data(as_text=True)
    r = client.post(f"/emr/orders/{orders[1]['id']}/cancel", data={"_csrf": t, "reason": "Not needed"},
                    follow_redirects=True).get_data(as_text=True)
    assert "X-Ray" in r and "cancelled" in r
    r = client.post(f"/emr/orders/{orders[0]['id']}/cancel", data={"_csrf": t, "reason": "x"},
                    follow_redirects=True).get_data(as_text=True)
    assert "must be cancelled in Billing first" in r
    # cancelling the invoice puts the CBC back to be billed
    client.post(f"/billing/{b['id']}/pay", data={"_csrf": t, "amount": "250", "mode": "Cash"})
    r = client.post(f"/billing/{b['id']}/cancel", data={"_csrf": t, "reason": "Wrong patient", "refund_mode": "Cash"},
                    follow_redirects=True).get_data(as_text=True)
    assert "can be billed again" in r
    with app.app_context():
        db = get_db()
        o = db.execute("SELECT * FROM service_orders WHERE id = ?", (orders[0]["id"],)).fetchone()
        assert o["bill_id"] is None and o["status"] == "Ordered"
        assert db.execute("SELECT paid FROM bills WHERE id = ?", (b["id"],)).fetchone()[0] == 0  # refunded
    assert "Complete Blood Count" in client.get(f"/billing/new?pid={pid}").get_data(as_text=True)
    # a user without the create privilege can't make invoices
    make_user(client, app, "cashier", ["billing:view", "billing:edit"])
    relogin(client, "cashier")
    assert client.get("/billing/new").status_code == 403
    client.post("/logout", data={"_csrf": token(client, "/account")})
    login(client)
    t = token(client, f"/emr/patient/{pid}?eid={eid}&tab=orders")
    # orders need an open visit (or one closed today, see test_closed_visit_can_be_edited_until_midnight)
    client.post(f"/emr/encounter/{eid}/notes", data={"_csrf": t, "close": "1"})
    with app.app_context():
        db = get_db()
        db.execute("UPDATE encounters SET closed_at = datetime('now', 'localtime', '-1 day') WHERE id = ?", (eid,))
        db.commit()
    r = client.post(url, data={"_csrf": t, "svc_id": svc["P001"], "svc_qty": "1", "svc_priority": "Routine",
                               "svc_note": ""}, follow_redirects=True).get_data(as_text=True)
    assert "only be ordered while the visit is open" in r


def test_drug_masters_generic_dose_and_brand(client, app):
    login(client)
    html = client.get("/master/drugs/doses").get_data(as_text=True)
    assert "Paracetamol 500 MG Tablet" in html and "Paracetamol 1000 MG IV Infusion" in html
    assert "Adol 500 Tablet" in client.get("/master/drugs/items?q=adol").get_data(as_text=True)
    t = token(client, "/master/drugs/generics")
    post = lambda path, **d: client.post(path, data={"_csrf": t, "active": "1", **d},
                                         follow_redirects=True).get_data(as_text=True)
    assert "already in the list" in post("/master/drugs/generics", name="paracetamol")
    assert "Generic Diclofenac saved" in post("/master/drugs/generics", name="Diclofenac", drug_class="NSAID")
    with app.app_context():
        db = get_db()
        dic = db.execute("SELECT id FROM drug_generics WHERE name = 'Diclofenac'").fetchone()[0]
        para = db.execute("SELECT id FROM drug_generics WHERE name = 'Paracetamol'").fetchone()[0]
        para500 = db.execute("SELECT id FROM drug_doses WHERE generic_id = ? AND strength = '500 MG'", (para,)).fetchone()[0]
    assert "Choose the dosage form" in post("/master/drugs/doses", generic_id=dic, strength="50 mg", dosage_form="Bogus")
    assert "Diclofenac 50 MG Tablet saved" in post("/master/drugs/doses", generic_id=dic, strength="50 mg",
                                                   dosage_form="Tablet", route="Oral", default_dose="1 tablet",
                                                   default_frequency="BD (twice daily)", default_duration="5 days")
    assert "already has this strength" in post("/master/drugs/doses", generic_id=dic, strength="50 MG", dosage_form="Tablet")
    assert "move to another generic" in post(f"/master/drugs/doses/{para500}", generic_id=dic, strength="500 MG",
                                             dosage_form="Tablet")
    with app.app_context():
        d50 = get_db().execute("SELECT id FROM drug_doses WHERE generic_id = ?", (dic,)).fetchone()[0]
    assert "Voveran 50 Tablet saved" in post("/master/drugs/items", dose_id=d50, brand_name="Voveran 50 Tablet",
                                             code="v50", manufacturer="Novartis", pack="Strip of 10", price="3.5")
    assert "already listed for this dose" in post("/master/drugs/items", dose_id=d50, brand_name="voveran 50 tablet")
    assert "Code V50 is already used" in post("/master/drugs/items", dose_id=d50, brand_name="Other", code="V50")
    # view-only users can't change the masters
    make_user(client, app, "dina", ["drug_generics:view", "drug_doses:view", "drug_items:view"])
    relogin(client, "dina")
    assert client.get("/master/drugs/items").status_code == 200
    t = token(client, "/master/drugs/items")
    for path in ("/master/drugs/generics", "/master/drugs/doses", "/master/drugs/items"):
        assert client.post(path, data={"_csrf": t, "name": "X"}).status_code == 403


def test_prescribe_from_generic_dose_and_brand(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        db = get_db()
        pid = db.execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
        para = db.execute("SELECT id FROM drug_generics WHERE name = 'Paracetamol'").fetchone()[0]
        d500, d650 = [r[0] for r in db.execute("SELECT id FROM drug_doses WHERE generic_id = ? AND strength IN "
                                                 "('500 MG', '650 MG') ORDER BY strength", (para,))]
        adol = db.execute("SELECT id FROM drug_items WHERE brand_name = 'Adol 500 Tablet'").fetchone()[0]
    chart = client.get(f"/emr/patient/{pid}?eid={eid}&tab=medications").get_data(as_text=True)
    assert "rx-picker" in chart and "Search generic or brand" in chart
    found = client.get("/emr/drugs/search?q=parac").get_json()["results"]
    assert found[0]["name"] == "Paracetamol"
    by_brand = client.get("/emr/drugs/search?q=adol 500").get_json()["results"]
    assert by_brand[0]["brand"] == "Adol 500 Tablet" and by_brand[0]["dose_id"] == d500 and by_brand[0]["item_id"] == adol
    g = client.get(f"/emr/drugs/generic/{para}").get_json()
    labels = [d["label"] for d in g["doses"]]
    assert "Paracetamol 500 MG Tablet" in labels and "Paracetamol 1000 MG IV Infusion" in labels
    d = next(d for d in g["doses"] if d["id"] == d500)
    assert {b["name"] for b in d["brands"]} == {"Adol 500 Tablet", "Dolo 500 Tablet"} and d["route"] == "Oral"
    t = token(client, f"/emr/patient/{pid}?eid={eid}&tab=medications")
    url = f"/emr/patient/{pid}/medications"
    base = {"_csrf": t, "eid": eid, "dose": "1 tablet", "route": "Oral", "frequency": "TDS (three times daily)",
            "duration": "3 days"}
    r = client.post(url, data={**base, "generic_id": para, "dose_id": d500, "item_id": adol}, follow_redirects=True)
    assert "Adol 500 Tablet (Paracetamol 500 MG Tablet) added" in r.get_data(as_text=True)
    r = client.post(url, data={**base, "generic_id": para, "dose_id": d650}, follow_redirects=True)
    assert "Same medicine: Paracetamol is already in" in r.get_data(as_text=True)  # duplicate therapy needs a reason
    r = client.post(url, data={**base, "generic_id": para, "dose_id": d650, "interaction_reason": "Dose change"},
                    follow_redirects=True)
    assert "Paracetamol 650 MG Tablet added" in r.get_data(as_text=True)
    # a brand of another dose, a dose of another generic, nothing chosen
    assert "Choose the brand again" in client.post(url, data={**base, "generic_id": para, "dose_id": d650, "item_id": adol},
                                                   follow_redirects=True).get_data(as_text=True)
    assert "Choose the recommended dose again" in client.post(url, data={**base, "generic_id": para + 1, "dose_id": d500},
                                                              follow_redirects=True).get_data(as_text=True)
    assert "Choose the generic and recommended dose" in client.post(url, data=base, follow_redirects=True).get_data(as_text=True)
    with app.app_context():
        rows = get_db().execute("SELECT drug, generic_id, dose_id, item_id FROM medications WHERE encounter_id = ? "
                                "ORDER BY id", (eid,)).fetchall()
        assert [tuple(r) for r in rows] == [("Adol 500 Tablet (Paracetamol 500 MG Tablet)", para, d500, adol),
                                            ("Paracetamol 650 MG Tablet", para, d650, None)]
    rx = client.get(f"/emr/encounter/{eid}/prescription").get_data(as_text=True)
    assert "Adol 500 Tablet (Paracetamol 500 MG Tablet)" in rx


def test_pharmacy_op_panel_dispense_and_bill(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        db = get_db()
        pid = db.execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
        para = db.execute("SELECT id FROM drug_generics WHERE name = 'Paracetamol'").fetchone()[0]
        d500 = db.execute("SELECT id FROM drug_doses WHERE generic_id = ? AND strength = '500 MG'", (para,)).fetchone()[0]
        adol, dolo = [db.execute("SELECT id FROM drug_items WHERE brand_name = ?", (n,)).fetchone()[0]
                      for n in ("Adol 500 Tablet", "Dolo 500 Tablet")]
    t = token(client, f"/emr/patient/{pid}?eid={eid}&tab=medications")
    url = f"/emr/patient/{pid}/medications"
    base = {"_csrf": t, "eid": eid, "route": "Oral", "frequency": "TDS (three times daily)", "duration": "5 days"}
    client.post(url, data={**base, "dose": "2 tablets", "generic_id": para, "dose_id": d500, "item_id": adol})
    client.post(url, data={**base, "dose": "1 tablet", "drug": "Grandma's tonic"})  # free text: can't be billed
    client.post(url, data={"_csrf": t, "drug": "Home aspirin"})  # outside the visit: not for the pharmacy
    with app.app_context():
        meds = get_db().execute("SELECT id, drug, dispense_status FROM medications WHERE patient_id = ? ORDER BY id",
                                (pid,)).fetchall()
        assert [m["dispense_status"] for m in meds] == ["Pending", "Pending", None]
        m_adol, m_free = meds[0]["id"], meds[1]["id"]
    html = client.get("/pharmacy/").get_data(as_text=True)
    assert f"/pharmacy/encounter/{eid}" in html and ">Dispense<" in html
    html = client.get(f"/pharmacy/encounter/{eid}").get_data(as_text=True)
    assert "Adol 500 Tablet" in html and "Dolo 500 Tablet" in html and "not in the drug master" in html
    assert f'name="qty_{m_adol}" class="rx-qty" min="1" max="9999" value="30"' in html  # 2 × 3 a day × 5 days
    t = token(client, f"/pharmacy/encounter/{eid}")
    disp = f"/pharmacy/encounter/{eid}"
    assert "Tick the medicines" in client.post(disp, data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    r = client.post(disp, data={"_csrf": t, "med_id": m_free}, follow_redirects=True).get_data(as_text=True)
    assert "not in the Item Master" in r
    # medicines are issued from the pharmacy store: none in stock yet
    r = client.post(disp, data={"_csrf": t, "med_id": m_adol, f"item_{m_adol}": dolo, f"qty_{m_adol}": "30"},
                    follow_redirects=True).get_data(as_text=True)
    assert "only 0 in Outpatient Pharmacy Store" in r
    with app.app_context():
        db = get_db()
        ph = db.execute("SELECT id FROM inv_stores WHERE pharmacy_panel = 'OP'").fetchone()[0]
        nil = db.execute("SELECT id FROM tax_groups WHERE name LIKE 'Nil%'").fetchone()[0]
        # an expired batch is never issued
        db.execute("""INSERT INTO stock_batches (store_id, item_id, batch_no, expiry_date, qty, cost_rate)
                      VALUES (?, ?, 'OLD1', '2020-01-31', 100, 0.4)""", (ph, dolo))
        db.commit()
    r = client.post("/stock/entries/new", data={
        "_csrf": t, "store_id": ph, "item_id": [dolo, dolo], "batch_no": ["B2", "B1"],
        "expiry_date": ["2031-06-30", "2030-01-31"], "qty": ["25", "15"], "cost": ["0.5", "0.5"],
        "sale_price": ["0.8", "0.8"], "tax_group_id": [nil, nil]}, follow_redirects=True).get_data(as_text=True)
    assert "SE" in r and "stock added" in r
    r = client.post(disp, data={"_csrf": t, "med_id": m_adol, f"item_{m_adol}": dolo, f"qty_{m_adol}": "41"},
                    follow_redirects=True).get_data(as_text=True)
    assert "only 40 in Outpatient Pharmacy Store" in r
    assert "stock 40" in client.get(disp).get_data(as_text=True)
    # the pharmacist gives Dolo instead of the prescribed Adol
    r = client.post(disp, data={"_csrf": t, "med_id": m_adol, f"item_{m_adol}": dolo, f"qty_{m_adol}": "30"},
                    follow_redirects=True).get_data(as_text=True)
    assert "Pharmacy invoice PHM" in r and "Dolo 500 Tablet" in r and "24.00" in r  # 30 × 0.80
    with app.app_context():
        db = get_db()
        left = dict(db.execute("SELECT batch_no, qty FROM stock_batches WHERE item_id = ? AND store_id = ?", (dolo, ph)).fetchall())
        assert left == {"OLD1": 100, "B1": 0, "B2": 10}   # first expiry first, expired skipped
        assert db.execute("SELECT SUM(qty) FROM dispense_batches").fetchone()[0] == 30
    with app.app_context():
        db = get_db()
        b = db.execute("SELECT * FROM bills WHERE bill_type = 'Pharmacy' AND encounter_id = ?", (eid,)).fetchone()
        assert b["bill_no"].startswith("PHM") and b["gross"] == 24
        m = db.execute("SELECT * FROM medications WHERE id = ?", (m_adol,)).fetchone()
        assert m["dispense_status"] == "Dispensed" and m["bill_id"] == b["id"]
        item = db.execute("SELECT * FROM bill_items WHERE bill_id = ?", (b["id"],)).fetchone()
        assert item["medication_id"] == m_adol and item["item_id"] == dolo and item["service"] == "medicine"
        # the consultation bill is untouched
        assert db.execute("SELECT gross FROM bills WHERE encounter_id = ? AND bill_type = 'Consultation'",
                          (eid,)).fetchone()[0] == 300
    # billing it twice is refused
    r = client.post(disp, data={"_csrf": t, "med_id": m_adol, f"item_{m_adol}": dolo, f"qty_{m_adol}": "30"},
                    follow_redirects=True).get_data(as_text=True)
    assert "billed or changed meanwhile" in r
    # the free-text medicine is not dispensed, then pending again
    assert "Enter the reason" in client.post(f"/pharmacy/medication/{m_free}/not-dispensed", data={"_csrf": t},
                                             follow_redirects=True).get_data(as_text=True)
    r = client.post(f"/pharmacy/medication/{m_free}/not-dispensed", data={"_csrf": t, "reason": "Not stocked"},
                    follow_redirects=True).get_data(as_text=True)
    assert "marked not dispensed" in r and "Not stocked" in r
    # nothing left to dispense: the visit drops off the waiting list
    assert f"/pharmacy/encounter/{eid}" not in client.get("/pharmacy/").get_data(as_text=True)
    assert f"/pharmacy/encounter/{eid}" in client.get("/pharmacy/?show=all").get_data(as_text=True)
    assert "pending again" in client.post(f"/pharmacy/medication/{m_free}/pending", data={"_csrf": t},
                                          follow_redirects=True).get_data(as_text=True)
    # pay, then cancel the pharmacy invoice with a refund: the medicine is pending again
    assert "Payment of 24.00" in client.post(f"/pharmacy/bill/{b['id']}/pay", data={"_csrf": t, "amount": "24", "mode": "Cash"},
                                             follow_redirects=True).get_data(as_text=True)
    r = client.post(f"/pharmacy/bill/{b['id']}/cancel", data={"_csrf": t, "reason": "Returned", "refund_mode": "Cash"},
                    follow_redirects=True).get_data(as_text=True)
    assert "medicines are back to pending" in r
    with app.app_context():
        db = get_db()
        m = db.execute("SELECT * FROM medications WHERE id = ?", (m_adol,)).fetchone()
        assert m["dispense_status"] == "Pending" and m["bill_id"] is None
        # the stock is back in its batches
        left = dict(db.execute("SELECT batch_no, qty FROM stock_batches WHERE item_id = ? AND store_id = ?", (dolo, ph)).fetchall())
        assert left == {"OLD1": 100, "B1": 15, "B2": 25}
        assert db.execute("SELECT SUM(qty) FROM stock_moves WHERE kind = 'Dispense return'").fetchone()[0] == 30
    assert client.get(f"/pharmacy/bill/{b['id']}/print").status_code == 200
    # a consultation bill can't be opened through the pharmacy
    with app.app_context():
        cb = get_db().execute("SELECT id FROM bills WHERE bill_type = 'Consultation'").fetchone()[0]
    assert client.get(f"/pharmacy/bill/{cb}").status_code == 404
    # privileges: view only can't bill
    make_user(client, app, "pharma", ["pharmacy_op:view"])
    relogin(client, "pharma")
    assert client.get(f"/pharmacy/encounter/{eid}").status_code == 200
    t = token(client, f"/pharmacy/encounter/{eid}")
    assert client.post(disp, data={"_csrf": t, "med_id": m_adol, f"item_{m_adol}": adol,
                                   f"qty_{m_adol}": "1"}).status_code == 403
    assert client.post(f"/pharmacy/medication/{m_free}/not-dispensed", data={"_csrf": t, "reason": "x"}).status_code == 403


def order_and_bill(client, app, codes, aid=1):
    """Check in, order the services in the EMR and bill them at the front office. Returns (eid, pid, {code: order})."""
    eid = enc_id(check_in(client, aid))
    with app.app_context():
        db = get_db()
        pid = db.execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
        svc = {r["code"]: r["id"] for r in db.execute("SELECT id, code FROM services")}
    t = token(client, f"/emr/patient/{pid}?eid={eid}&tab=orders")
    client.post(f"/emr/orders/encounter/{eid}", data={"_csrf": t, "svc_id": [svc[c] for c in codes],
                                                      "svc_qty": ["1"] * len(codes), "svc_priority": ["Routine"] * len(codes),
                                                      "svc_note": [""] * len(codes)})
    with app.app_context():
        orders = {o["service_code"]: o for o in get_db().execute(
            "SELECT * FROM service_orders WHERE encounter_id = ?", (eid,))}
    return eid, pid, orders


def bill_orders(client, pid, orders):
    t = token(client, f"/billing/new?pid={pid}")
    r = client.post(f"/billing/new?pid={pid}", data={"_csrf": t, "pid": pid, "order_id": [o["id"] for o in orders]},
                    follow_redirects=True).get_data(as_text=True)
    assert "created for" in r


def test_lab_sample_to_authorised_result(client, app):
    login(client)
    eid, pid, orders = order_and_bill(client, app, ["L001", "L003", "R001"])
    cbc, fbs = orders["L001"], orders["L003"]
    # not billed yet: not in the lab
    assert "Complete Blood Count" not in client.get("/lab/collection").get_data(as_text=True)
    bill_orders(client, pid, [cbc, fbs])
    html = client.get("/lab/collection").get_data(as_text=True)
    assert "Complete Blood Count" in html and "Fasting Blood Sugar" in html and "X-Ray" not in html
    assert "Blood – EDTA (purple)" in html
    t = token(client, "/lab/collection")
    assert "Tick the tests" in client.post("/lab/collection", data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    r = client.post("/lab/collection", data={"_csrf": t, "order_id": [cbc["id"], fbs["id"]]},
                    follow_redirects=True).get_data(as_text=True)
    assert "Samples SMP" in r and "Print labels" in r
    with app.app_context():
        db = get_db()
        samples = db.execute("SELECT * FROM lab_samples ORDER BY id").fetchall()
        assert [s["sample_type"] for s in samples] == ["Blood – EDTA (purple)", "Blood – Fluoride (grey)"]
        s_cbc, s_fbs = samples[0]["id"], samples[1]["id"]
        bid = db.execute("SELECT bill_id FROM service_orders WHERE id = ?", (cbc["id"],)).fetchone()[0]
    assert samples[0]["sample_no"] in client.get(f"/lab/labels?ids={s_cbc},{s_fbs}").get_data(as_text=True)
    # in progress: the invoice and the encounter can't be cancelled any more
    r = client.post(f"/billing/{bid}/cancel", data={"_csrf": t, "reason": "x"}, follow_redirects=True).get_data(as_text=True)
    assert "already in progress in Laboratory" in r
    r = client.post(f"/encounters/{eid}/cancel", data={"_csrf": t, "reason": "x"}, follow_redirects=True).get_data(as_text=True)
    assert "already in progress" in r
    # dispatch both, accept the CBC, reject the FBS
    assert "Fasting Blood Sugar" in client.get("/lab/dispatch").get_data(as_text=True)
    assert "2 samples dispatched" in client.post("/lab/dispatch", data={"_csrf": t, "sample_id": [s_cbc, s_fbs]},
                                                 follow_redirects=True).get_data(as_text=True)
    assert "1 sample accepted" in client.post("/lab/acceptance", data={"_csrf": t, "sample_id": s_cbc},
                                              follow_redirects=True).get_data(as_text=True)
    assert "Choose why" in client.post(f"/lab/sample/{s_fbs}/reject", data={"_csrf": t},
                                      follow_redirects=True).get_data(as_text=True)
    assert "back in Sample Collection" in client.post(f"/lab/sample/{s_fbs}/reject", data={"_csrf": t, "reason_code": "Haemolysed"},
                                                      follow_redirects=True).get_data(as_text=True)
    html = client.get("/lab/collection").get_data(as_text=True)
    assert "Fasting Blood Sugar" in html and "rejected: Haemolysed" in html
    # the rejected test is highlighted and counted for the collector
    assert "1 test needs a new sample" in html and 'class="row-rejected"' in html
    assert "collect-rejected" in html and "Rejected sample – collect again" in html
    # result entry
    html = client.get("/lab/results").get_data(as_text=True)
    assert "Complete Blood Count" in html and "Fasting Blood Sugar" not in html
    with app.app_context():
        params = {p["name"]: p["id"] for p in get_db().execute(
            "SELECT id, name FROM lab_parameters WHERE service_id = ?", (cbc["service_id"],))}
    url = f"/lab/result/{cbc['id']}"
    html = client.get(url).get_data(as_text=True)
    assert "Haemoglobin" in html and "13 – 17" in html
    hb, wbc = f"v_{params['Haemoglobin']}", f"v_{params['Total WBC count']}"
    assert "enter a number" in client.post(url, data={"_csrf": t, hb: "ten", "action": "draft"},
                                           follow_redirects=True).get_data(as_text=True)
    assert "draft saved" in client.post(url, data={"_csrf": t, hb: "10.2", wbc: "7", "action": "draft"},
                                        follow_redirects=True).get_data(as_text=True)
    assert "submitted for authorisation" in client.post(url, data={"_csrf": t, hb: "10.2", wbc: "7", "comment": "Anaemia",
                                                                   "action": "submit"}, follow_redirects=True).get_data(as_text=True)
    with app.app_context():
        r = get_db().execute("SELECT * FROM diag_results WHERE order_id = ?", (cbc["id"],)).fetchone()
        assert r["status"] == "Pending" and r["levels_required"] == 2  # Laboratory: two levels by default
        flags = {v["name"]: v["flag"] for v in get_db().execute("SELECT * FROM diag_result_values WHERE result_id = ?", (r["id"],))}
        assert flags["Haemoglobin"] == "L" and flags["Total WBC count"] is None
    rid = r["id"]
    # not visible to the doctor yet
    assert "Complete Blood Count" not in client.get(f"/emr/patient/{pid}?eid={eid}&tab=reports").get_data(as_text=True)
    assert client.get(f"/emr/result/{rid}").status_code == 404
    # level 1 returns it, then signs it after correction
    assert "Complete Blood Count" in client.get("/lab/authorise").get_data(as_text=True)
    aurl = f"/lab/authorise/{rid}"
    assert "returned for correction" in client.post(aurl, data={"_csrf": t, "action": "return", "reason": "Recheck WBC"},
                                                    follow_redirects=True).get_data(as_text=True)
    assert "Recheck WBC" in client.get("/lab/results").get_data(as_text=True)
    client.post(url, data={"_csrf": t, hb: "10.2", wbc: "7.4", "action": "submit"})
    assert "waiting for level 2" in client.post(aurl, data={"_csrf": t, "action": "authorise"},
                                                follow_redirects=True).get_data(as_text=True)
    # the same user can't sign level 2
    assert "another user must sign" in client.get(aurl).get_data(as_text=True)
    client.post(aurl, data={"_csrf": t, "action": "authorise"})
    with app.app_context():
        assert get_db().execute("SELECT status FROM diag_results WHERE id = ?", (rid,)).fetchone()[0] == "Pending"
    # a pathologist with only level 2 signs
    make_user(client, app, "pathologist", ["lab_authorise:view", "lab_authorise:level2"])
    relogin(client, "pathologist")
    t2 = token(client, aurl)
    assert "authorised: it is now visible in the EMR" in client.post(aurl, data={"_csrf": t2, "action": "authorise",
                                                                               "remark": "Iron studies advised"},
                                                                     follow_redirects=True).get_data(as_text=True)
    assert client.get("/lab/collection").status_code == 403
    client.post("/logout", data={"_csrf": token(client, "/account")})
    login(client)
    # the doctor sees it in the EMR, with the abnormal flag
    html = client.get(f"/emr/patient/{pid}?eid={eid}&tab=reports").get_data(as_text=True)
    assert "Complete Blood Count" in html and "1 abnormal" in html
    html = client.get(f"/emr/result/{rid}").get_data(as_text=True)
    assert "10.2" in html and "Low" in html and "Iron studies advised" in html
    assert "Result authorised" in client.get(f"/emr/patient/{pid}?eid={eid}&tab=orders").get_data(as_text=True)
    # front office prints it
    html = client.get("/lab/reports").get_data(as_text=True)
    assert f"/lab/reports/{eid}/print" in html and "1 of 2" in html
    html = client.get(f"/lab/reports/{eid}/print").get_data(as_text=True)
    assert "Laboratory report" in html and "Haemoglobin" in html and "10.2" in html and "Pathologist" in html
    # privileges: collection view only can't collect
    make_user(client, app, "phlebo", ["lab_collection:view"])
    relogin(client, "phlebo")
    t3 = token(client, "/lab/collection")
    assert client.post("/lab/collection", data={"_csrf": t3, "order_id": fbs["id"]}).status_code == 403
    assert client.get("/lab/reports").status_code == 403


def test_lab_sample_log_with_rejection_and_recollection(client, app):
    login(client)
    eid, pid, orders = order_and_bill(client, app, ["L001", "L003"])
    cbc, fbs = orders["L001"], orders["L003"]
    bill_orders(client, pid, [cbc, fbs])
    t = token(client, "/lab/collection")
    client.post("/lab/collection", data={"_csrf": t, "order_id": [cbc["id"], fbs["id"]]})
    with app.app_context():
        s_cbc, s_fbs = [r["id"] for r in get_db().execute("SELECT id FROM lab_samples ORDER BY id")]
    html = client.get("/lab/samples").get_data(as_text=True)
    assert "SMP" in html and "Fasting Blood Sugar" in html and "Collected" in html
    client.post("/lab/dispatch", data={"_csrf": t, "sample_id": [s_cbc, s_fbs]})
    client.post("/lab/acceptance", data={"_csrf": t, "sample_id": s_cbc})
    client.post(f"/lab/sample/{s_fbs}/reject", data={"_csrf": t, "reason_code": "Clotted"})
    html = client.get("/lab/samples?status=Awaiting+recollection").get_data(as_text=True)
    assert "Clotted" in html and "Complete Blood Count" not in html
    html = client.get(f"/lab/samples/{s_fbs}").get_data(as_text=True)
    assert "Rejected" in html and "Reason: Clotted" in html and "Awaiting recollection" in html
    assert "Fasting Blood Sugar" in html and "Waiting for a new sample" in html  # tests kept after the rejection
    # collect again: the new sample is linked to the rejected one
    client.post("/lab/collection", data={"_csrf": t, "order_id": [fbs["id"]]})
    with app.app_context():
        new = get_db().execute("SELECT * FROM lab_samples ORDER BY id DESC").fetchone()
    assert new["recollect_of"] == s_fbs
    html = client.get(f"/lab/samples/{s_fbs}").get_data(as_text=True)
    assert "Recollected" in html and new["sample_no"] in html and "In a later sample" in html
    html = client.get(f"/lab/samples/{new['id']}").get_data(as_text=True)
    assert "Recollection" in html and "2 samples were collected" in html
    assert "Recollected" in client.get("/lab/samples?status=Recollected").get_data(as_text=True)
    accepted = client.get(f"/lab/samples/{s_cbc}").get_data(as_text=True)
    assert "Accepted" in accepted and "Complete Blood Count" in accepted
    # an accepted sample found clotted at result entry: rejected from there, draft values cleared
    url = f"/lab/result/{cbc['id']}"
    with app.app_context():
        hb = get_db().execute("SELECT id FROM lab_parameters WHERE service_id = ? AND name = 'Haemoglobin'",
                              (cbc["service_id"],)).fetchone()[0]
    client.post(url, data={"_csrf": t, f"v_{hb}": "11", "action": "draft"})
    html = client.get(url).get_data(as_text=True)
    assert "Problem with the sample?" in html and "Insufficient quantity (QNS)" in html
    assert "Describe the problem" in client.post(f"/lab/result/{cbc['id']}/reject-sample", data={"_csrf": t, "reason_code": "Other"},
                                                 follow_redirects=True).get_data(as_text=True)
    assert "back in Sample Collection" in client.post(f"/lab/result/{cbc['id']}/reject-sample",
                                                      data={"_csrf": t, "reason_code": "Clotted", "reason": "micro clots"},
                                                      follow_redirects=True).get_data(as_text=True)
    with app.app_context():
        db = get_db()
        o = db.execute("SELECT * FROM service_orders WHERE id = ?", (cbc["id"],)).fetchone()
        s = db.execute("SELECT * FROM lab_samples WHERE id = ?", (s_cbc,)).fetchone()
        n_vals = db.execute("""SELECT COUNT(*) FROM diag_result_values x JOIN diag_results r ON r.id = x.result_id
                               WHERE r.order_id = ?""", (cbc["id"],)).fetchone()[0]
    assert o["work_status"] is None and o["sample_id"] is None and "Clotted – micro clots" in o["work_note"]
    assert s["status"] == "Rejected" and s["reject_code"] == "Clotted" and s["rejected_stage"] == "Result entry" and n_vals == 0
    assert "at result entry" in client.get(f"/lab/samples/{s_cbc}").get_data(as_text=True)
    html = client.get(f"/emr/patient/{pid}?eid={eid}&tab=orders").get_data(as_text=True)
    assert "Sample rejected – recollection pending" in html and "Clotted – micro clots" in html


def test_critical_lab_result_alert_notify_and_acknowledge(client, app):
    login(client)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE diag_settings SET auth_levels = 1 WHERE section = 'Laboratory'")
        db.commit()
        k = db.execute("""SELECT p.* FROM lab_parameters p JOIN services s ON s.id = p.service_id
                          WHERE s.code = 'L007' AND p.name = 'Potassium'""").fetchone()
    assert (k["crit_low"], k["crit_high"]) == (2.8, 6.2)  # default critical limits
    # set-up: critical limits are validated and listed
    t = token(client, f"/master/diagnostics/lab-tests/{k['service_id']}")
    murl = f"/master/diagnostics/lab-tests/{k['service_id']}/param/{k['id']}"
    body = client.post(murl, data={"_csrf": t, "name": "Potassium", "unit": "mmol/L", "value_type": "Numeric",
                                   "ref_low": "3.5", "ref_high": "5.1", "crit_low": "4", "crit_high": "6.2",
                                   "sort_order": "50", "active": "1"}, follow_redirects=True).get_data(as_text=True)
    assert "Critical low must not be above the reference low" in body
    assert "&lt; 2.8 or &gt; 6.2" in client.get(f"/master/diagnostics/lab-tests/{k['service_id']}").get_data(as_text=True)
    # a doctor of the visit (doctor 1) and another doctor
    t = token(client, "/users/new")
    dr = make_employee(client, app, "Dr. Asha Menon", "Doctor")
    client.post("/doctors/1/link", data={"_csrf": t, "user_id": dr})
    make_login(client, dr, "drasha", ["emr_patients:view", "emr_patients:consult", "emr_critical:view",
                                      "emr_critical:acknowledge"])
    other = make_employee(client, app, "Dr. Rahul Varma", "Doctor")
    client.post("/doctors/2/link", data={"_csrf": t, "user_id": other})
    make_login(client, other, "drrahul", ["emr_patients:view", "emr_critical:view", "emr_critical:acknowledge"])
    eid, pid, orders = order_and_bill(client, app, ["L007"])
    rft = orders["L007"]
    bill_orders(client, pid, [rft])
    t = token(client, "/lab/collection")
    client.post("/lab/collection", data={"_csrf": t, "order_id": rft["id"]})
    with app.app_context():
        sid = get_db().execute("SELECT id FROM lab_samples ORDER BY id DESC").fetchone()[0]
        params = {p["name"]: p["id"] for p in get_db().execute(
            "SELECT id, name FROM lab_parameters WHERE service_id = ?", (rft["service_id"],))}
    client.post("/lab/dispatch", data={"_csrf": t, "sample_id": sid})
    client.post("/lab/acceptance", data={"_csrf": t, "sample_id": sid})
    url = f"/lab/result/{rft['id']}"
    html = client.get(url).get_data(as_text=True)
    assert "Critical: &lt; 2.8 or &gt; 6.2" in html and 'data-chigh="6.2"' in html
    client.post(url, data={"_csrf": t, f"v_{params['Potassium']}": "6.9", f"v_{params['Sodium']}": "150",
                           f"v_{params['Creatinine']}": "1", "action": "submit"})
    with app.app_context():
        r = get_db().execute("SELECT * FROM diag_results WHERE order_id = ?", (rft["id"],)).fetchone()
        flags = {v["name"]: v["flag"] for v in get_db().execute("SELECT * FROM diag_result_values WHERE result_id = ?", (r["id"],))}
    assert flags["Potassium"] == "HH" and flags["Sodium"] == "H" and flags["Creatinine"] is None
    assert "1 critical" in client.get("/lab/authorise").get_data(as_text=True)
    assert "Critical high" in client.get(f"/lab/authorise/{r['id']}").get_data(as_text=True)
    with app.app_context():  # no alert before authorisation
        assert get_db().execute("SELECT COUNT(*) FROM critical_alerts").fetchone()[0] == 0
    client.post(f"/lab/authorise/{r['id']}", data={"_csrf": t, "action": "authorise"})
    with app.app_context():
        a = get_db().execute("SELECT * FROM critical_alerts").fetchone()
    assert a["status"] == "Open" and a["doctor_id"] == 1 and "Potassium 6.9 mmol/L (critical high)" == a["summary"]
    # the laboratory records whom it informed
    html = client.get("/critical/lab").get_data(as_text=True)
    assert "Not yet informed" in html and "Potassium 6.9" in html and "Critical results: 1" in html  # header badge
    assert "Enter whom you informed" in client.post(f"/critical/{a['id']}/notify", data={"_csrf": t, "notify_method": "Phone"},
                                                    follow_redirects=True).get_data(as_text=True)
    client.post(f"/critical/{a['id']}/notify", data={"_csrf": t, "notified_to": "Dr. Asha Menon", "notify_method": "Phone",
                                                     "read_back": "1"})
    assert "To inform" in client.get("/critical/lab").get_data(as_text=True)
    with app.app_context():
        a = get_db().execute("SELECT * FROM critical_alerts").fetchone()
    assert a["status"] == "Notified" and a["read_back"] == 1 and a["notified_to"] == "Dr. Asha Menon"
    # escalation: not overdue yet; after the escalation time (30 min) supervisors see it in the header
    assert "not overdue yet" in client.post(f"/critical/{a['id']}/escalate", data={"_csrf": t, "escalated_to": "HOD"},
                                            follow_redirects=True).get_data(as_text=True)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE critical_alerts SET created_at = datetime('now', 'localtime', '-45 minutes')")
        db.commit()
    html = client.get("/critical/lab?show=overdue").get_data(as_text=True)
    assert "⏰ Overdue: 1" in html and "Overdue · 45 min" in html and "Record escalation" in html
    client.post(f"/critical/{a['id']}/escalate", data={"_csrf": t, "escalated_to": "Dr. Head of Medicine",
                                                       "escalate_note": "Phoned, will see the patient"})
    html = client.get("/critical/lab?show=overdue").get_data(as_text=True)
    assert "to Dr. Head of Medicine" in html and "Record escalation" not in html
    # another doctor neither sees nor acknowledges it
    relogin(client, "drrahul")
    assert "Potassium 6.9" not in client.get("/critical/emr").get_data(as_text=True)
    t = token(client, "/critical/emr")
    assert client.post(f"/critical/{a['id']}/acknowledge", data={"_csrf": t, "ack_note": "x"}).status_code == 403
    assert client.post(f"/critical/{a['id']}/escalate", data={"_csrf": t, "escalated_to": "x"}).status_code == 403
    assert "overdue" not in client.get("/critical/emr").get_data(as_text=True).split("</header>")[0]
    # the doctor of the visit: header badge, chart banner, acknowledgement with the action taken
    relogin(client, "drasha")
    html = client.get(f"/emr/patient/{pid}").get_data(as_text=True)
    assert "Critical results: 1" in html and "Critical result – action needed" in html and "Potassium 6.9" in html
    assert "lab informed Dr. Asha Menon" in html
    t = token(client, "/critical/emr")
    assert "Enter the action taken" in client.post(f"/critical/{a['id']}/acknowledge", data={"_csrf": t},
                                                   follow_redirects=True).get_data(as_text=True)
    client.post(f"/critical/{a['id']}/acknowledge", data={"_csrf": t, "ack_note": "Patient recalled, ECG and repeat K+"})
    html = client.get(f"/emr/patient/{pid}").get_data(as_text=True)
    assert "action needed" not in html and "Critical results:" not in html.split("</header>")[0]
    assert "Patient recalled" in client.get("/critical/emr?show=all").get_data(as_text=True)
    with app.app_context():
        a = get_db().execute("SELECT * FROM critical_alerts").fetchone()
    assert a["status"] == "Acknowledged" and a["ack_note"].startswith("Patient recalled")


def test_critical_choice_flags_option_parameters(app):
    from hms.diagnostics import flag_for
    p = {"value_type": "Option", "crit_options": "Growth", "crit_low": None, "crit_high": None, "ref_low": None, "ref_high": None}
    assert flag_for(p, "Growth") == "C" and flag_for(p, "No growth after 5 days") is None
    n = {"value_type": "Numeric", "crit_options": None, "crit_low": 7, "crit_high": 20, "ref_low": 13, "ref_high": 17}
    assert [flag_for(n, v) for v in ("6.9", "7", "12", "15", "18", "20.5", "")] == ["LL", "L", "L", None, "H", "HH", None]


def test_radiology_worklist_report_and_pacs(client, app):
    import io
    login(client)
    eid, pid, orders = order_and_bill(client, app, ["R001", "C001"])
    xr, ecg = orders["R001"], orders["C001"]
    bill_orders(client, pid, [xr, ecg])
    html = client.get("/radiology/").get_data(as_text=True)
    assert "X-Ray Chest PA" in html and "ECG" not in html
    assert "ECG (12-lead)" in client.get("/cardiology/").get_data(as_text=True)
    t = token(client, "/radiology/")
    step = lambda s, **d: client.post(f"/radiology/order/{xr['id']}/{s}", data={"_csrf": t, **d},
                                      follow_redirects=True).get_data(as_text=True)
    assert "the list was out of date" in step("arrive")
    assert "acknowledged" in step("acknowledge")
    with app.app_context():
        db = get_db()
        acc = db.execute("SELECT accession_no FROM service_orders WHERE id = ?", (xr["id"],)).fetchone()[0]
        room = db.execute("SELECT id FROM diag_resources WHERE name = 'X-Ray Room 1'").fetchone()[0]
        ct = db.execute("SELECT id FROM diag_resources WHERE name = 'Echo Lab'").fetchone()[0]
    assert acc.startswith("ACC")
    assert "marked arrived" in step("arrive")
    assert "Choose the room" in step("start")
    assert "valid room" in step("start", resource_id=ct)  # a cardiology room
    assert "started" in step("start", resource_id=room)
    assert "X-Ray Room 1" in client.get("/radiology/?tab=progress").get_data(as_text=True)
    assert "completed" in step("complete")
    # PACS viewer link from the settings
    st = token(client, "/master/diagnostics/settings")
    assert "must start with http" in client.post("/master/diagnostics/settings", data={
        "_csrf": st, "section": "Radiology", "auth_levels": "1", "pacs_url": "ftp://x"}, follow_redirects=True).get_data(as_text=True)
    client.post("/master/diagnostics/settings", data={"_csrf": st, "section": "Radiology", "auth_levels": "1",
                                                      "level1_name": "Radiologist", "distinct_users": "1",
                                                      "pacs_url": "https://pacs.test/view?acc={accession}"})
    # critical results escalation time (Laboratory)
    assert "5 to 1440 minutes" in client.post("/master/diagnostics/settings", data={
        "_csrf": st, "section": "Laboratory", "auth_levels": "2", "crit_escalate_min": "2"}, follow_redirects=True).get_data(as_text=True)
    client.post("/master/diagnostics/settings", data={"_csrf": st, "section": "Laboratory", "auth_levels": "2",
                                                      "distinct_users": "1", "crit_escalate_min": "60"})
    with app.app_context():
        assert get_db().execute("SELECT crit_escalate_min FROM diag_settings WHERE section = 'Laboratory'").fetchone()[0] == 60
    url = f"/radiology/report/{xr['id']}"
    html = client.get(url).get_data(as_text=True)
    assert f"https://pacs.test/view?acc={acc}" in html
    r = client.post(url, data={"_csrf": t, "source": "Manual", "action": "submit"}, follow_redirects=True).get_data(as_text=True)
    assert "before submitting" in r
    r = client.post(url, data={"_csrf": t, "source": "PACS", "files": (io.BytesIO(b"x"), "a.exe"), "action": "draft"},
                    content_type="multipart/form-data", follow_redirects=True).get_data(as_text=True)
    assert "only images" in r
    r = client.post(url, data={"_csrf": t, "source": "PACS", "findings": "Lungs clear.", "impression": "Normal chest",
                               "files": [(io.BytesIO(b"\x89PNG img"), "chest.png"), (io.BytesIO(b"%PDF-1.4"), "report.pdf")],
                               "action": "submit"}, content_type="multipart/form-data", follow_redirects=True).get_data(as_text=True)
    assert "report submitted for authorisation" in r
    with app.app_context():
        db = get_db()
        res = db.execute("SELECT * FROM diag_results WHERE order_id = ?", (xr["id"],)).fetchone()
        files = db.execute("SELECT * FROM diag_result_files WHERE result_id = ? ORDER BY id", (res["id"],)).fetchall()
        assert res["source"] == "PACS" and [f["kind"] for f in files] == ["image", "report"]
    assert client.get(f"/radiology/report/{xr['id']}/print").status_code == 302  # not authorised yet
    r = client.post(f"/radiology/authorise/{res['id']}", data={"_csrf": t, "action": "authorise"},
                    follow_redirects=True).get_data(as_text=True)
    assert "authorised: it is now visible in the EMR" in r
    html = client.get(f"/radiology/report/{xr['id']}/print").get_data(as_text=True)
    assert "Normal chest" in html and f"/diagnostics/file/{files[0]['id']}" in html and "Radiologist" in html
    assert client.get(f"/diagnostics/file/{files[0]['id']}").data == b"\x89PNG img"
    html = client.get(f"/emr/result/{res['id']}").get_data(as_text=True)
    assert "Lungs clear." in html and "From PACS" in html and "Open in PACS viewer" in html
    # a lab-only user can't open radiology files or pages
    make_user(client, app, "labtech", ["lab_results:view"])
    relogin(client, "labtech")
    assert client.get(f"/diagnostics/file/{files[0]['id']}").status_code == 403
    assert client.get("/radiology/").status_code == 403


def test_diagnostics_setup_lab_parameters_and_rooms(client, app):
    login(client)
    html = client.get("/master/diagnostics/lab-tests").get_data(as_text=True)
    assert "Complete Blood Count" in html and "X-Ray" not in html
    with app.app_context():
        sid = get_db().execute("SELECT id FROM services WHERE code = 'L015'").fetchone()[0]
    url = f"/master/diagnostics/lab-tests/{sid}"
    assert "the result is entered as a text report" in client.get(url).get_data(as_text=True)
    t = token(client, url)
    post = lambda **d: client.post(url, data={"_csrf": t, "active": "1", **d}, follow_redirects=True).get_data(as_text=True)
    assert "low is above" in post(name="Size", value_type="Numeric", ref_low="5", ref_high="1")
    assert "Enter the choices" in post(name="Margin", value_type="Option")
    assert "Parameter Margin saved" in post(name="Margin", value_type="Option", options="Clear\nInvolved")
    assert "Clear / Involved" in client.get(url).get_data(as_text=True)
    assert "Sample type saved" in client.post(url, data={"_csrf": t, "form": "sample", "sample_type": "Tissue (formalin)"},
                                              follow_redirects=True).get_data(as_text=True)
    rt = token(client, "/master/diagnostics/resources")
    r = client.post("/master/diagnostics/resources", data={"_csrf": rt, "section": "Radiology", "name": "ct room",
                                                           "active": "1"}, follow_redirects=True).get_data(as_text=True)
    assert "already has a resource" in r
    assert "PET-CT saved" in client.post("/master/diagnostics/resources", data={"_csrf": rt, "section": "Radiology",
                                                                              "name": "PET-CT", "active": "1"},
                                         follow_redirects=True).get_data(as_text=True)
    # the category's worklist can be changed in the Service Master
    assert "Worklist" in client.get("/master/services/categories").get_data(as_text=True)


# ---------------- Purchase & Inventory ----------------

def inv_ids(app):
    with app.app_context():
        db = get_db()
        st = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM inv_stores")}
        tx = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM tax_groups")}
        dolo = db.execute("SELECT id FROM drug_items WHERE brand_name = 'Dolo 500 Tablet'").fetchone()[0]
    return st, tx, dolo


def last_id(app, table):
    with app.app_context():
        return get_db().execute(f"SELECT MAX(id) FROM {table}").fetchone()[0]


def test_item_master_types_and_tax_master(client, app):
    login(client)
    st, tx, dolo = inv_ids(app)
    t = token(client, "/master/drugs/items")
    # taxes: GST is CGST + SGST, VAT a single component
    html = client.get("/master/inventory/taxes").get_data(as_text=True)
    assert "CGST 9% + SGST 9%" in html and "VAT 15%" in html
    r = client.post("/master/inventory/taxes", data={"_csrf": t, "name": "GST 3%", "comp_name": ["CGST", "SGST", ""],
                                                     "comp_rate": ["1.5", "1.5", ""], "active": "1"},
                    follow_redirects=True).get_data(as_text=True)
    assert "GST 3% saved (3%)" in r
    assert "rate between 0 and 100" in client.post("/master/inventory/taxes", data={
        "_csrf": t, "name": "Bad", "comp_name": ["X"], "comp_rate": ["150"]}, follow_redirects=True).get_data(as_text=True)
    # a consumable has no recommended dose; a medicine must have one
    r = client.post("/master/drugs/items", data={"_csrf": t, "item_type": "Consumable", "brand_name": "Surgical gloves 7.0",
                                           "code": "GLV7", "uom": "Pair", "price": "15", "tax_group_id": tx["GST 12%"],
                                           "reorder_level": "50", "active": "1"}, follow_redirects=True).get_data(as_text=True)
    assert "Surgical gloves 7.0 saved" in r
    assert "Choose the recommended dose" in client.post("/master/drugs/items", data={
        "_csrf": t, "item_type": "Medicine", "brand_name": "No dose", "active": "1"}, follow_redirects=True).get_data(as_text=True)
    html = client.get("/master/drugs/items?type=Consumable").get_data(as_text=True)
    assert "Surgical gloves 7.0" in html and "Dolo 500 Tablet" not in html and "GST 12%" in html
    with app.app_context():
        g7 = get_db().execute("SELECT * FROM drug_items WHERE code = 'GLV7'").fetchone()
        assert g7["dose_id"] is None and g7["item_type"] == "Consumable" and g7["reorder_level"] == 50
    # not offered for prescribing (no dose), but found by the purchase item picker
    assert "Surgical" not in client.get("/emr/drugs/search?q=Surg").get_data(as_text=True)
    found = client.get(f"/inventory/api/items?q=glov&store_id={st['Pharmacy Main Store']}").get_json()["results"]
    assert found[0]["brand_name"] == "Surgical gloves 7.0" and found[0]["stock"] == 0
    # stores: a sub-store needs its main store; a second inpatient pharmacy
    r = client.post("/master/inventory/stores", data={"_csrf": t, "name": "Ward 3 Pharmacy", "store_type": "Sub",
                                                      "pharmacy_panel": "IP", "active": "1"}, follow_redirects=True)
    assert "Choose the main store that supplies this sub-store" in r.get_data(as_text=True)
    client.post("/master/inventory/stores", data={"_csrf": t, "name": "Ward 3 Pharmacy", "store_type": "Sub",
                                                  "main_store_id": st["Pharmacy Main Store"], "pharmacy_panel": "IP",
                                                  "active": "1"}, follow_redirects=True)
    with app.app_context():
        assert [x[0] for x in get_db().execute("SELECT name FROM inv_stores WHERE pharmacy_panel = 'IP' ORDER BY name")] ==             ["Inpatient Pharmacy Store", "Ward 3 Pharmacy"]
    # a main store with sub-stores can't become a sub-store
    r = client.post(f"/master/inventory/stores/{st['Pharmacy Main Store']}", data={
        "_csrf": t, "name": "Pharmacy Main Store", "store_type": "Sub", "main_store_id": st["General Main Store"], "active": "1"},
        follow_redirects=True)
    assert "it must stay a main store" in r.get_data(as_text=True)


def test_purchase_cycle_pr_rfq_po_grn_return_invoice_payment(client, app):
    login(client)
    st, tx, dolo = inv_ids(app)
    t = token(client, "/master/drugs/items")
    client.post("/master/drugs/items", data={"_csrf": t, "item_type": "Consumable", "brand_name": "Surgical gloves 7.0",
                                       "code": "GLV7", "uom": "Pair", "price": "15", "tax_group_id": tx["GST 12%"],
                                       "active": "1"})
    with app.app_context():
        glv = get_db().execute("SELECT id FROM drug_items WHERE code = 'GLV7'").fetchone()[0]
    # vendors
    for code, name in (("V1", "Medi Supply"), ("V2", "Care Distributors")):
        r = client.post("/vendors/new", data={"_csrf": t, "code": code, "name": name, "payment_terms_days": "30",
                                              "active": "1"}, follow_redirects=True).get_data(as_text=True)
        assert f"{name} saved" in r
    with app.app_context():
        v1, v2 = [get_db().execute("SELECT id FROM vendors WHERE code = ?", (c,)).fetchone()[0] for c in ("V1", "V2")]
    # purchase request → approval
    r = client.post("/purchase/requests/new", data={"_csrf": t, "store_id": st["Pharmacy Main Store"], "priority": "Normal",
                                                    "item_id": [glv, dolo], "qty": ["100", "50"], "remarks": ["", ""],
                                                    "action": "submit"}, follow_redirects=True).get_data(as_text=True)
    assert "submitted for approval" in r and "PR2" in r
    prid = last_id(app, "purchase_requests")
    assert "Give the reason" in client.post(f"/purchase/requests/{prid}/decide", data={"_csrf": t, "action": "reject"},
                                            follow_redirects=True).get_data(as_text=True)
    assert "approved" in client.post(f"/purchase/requests/{prid}/decide", data={"_csrf": t, "action": "approve"},
                                     follow_redirects=True).get_data(as_text=True)
    # RFQ to both vendors, quotations, comparison
    r = client.post(f"/purchase/rfq/new?pr_id={prid}", data={
        "_csrf": t, "pr_id": prid, "store_id": st["Pharmacy Main Store"], "vendor_ids": [v1, v2], "item_id": [glv, dolo],
        "qty": ["100", "50"], "pr_line_id": ["", ""]}, follow_redirects=True).get_data(as_text=True)
    assert "created for 2 vendors" in r
    rid = last_id(app, "rfqs")
    with app.app_context():
        lg, ld = [x[0] for x in get_db().execute("SELECT id FROM rfq_lines WHERE rfq_id = ? ORDER BY id", (rid,))]
    for vid, pg, pd in ((v1, "10", "0.5"), (v2, "9", "0.6")):
        r = client.post(f"/purchase/rfq/{rid}/quote", data={
            "_csrf": t, "vendor_id": vid, "quote_ref": f"Q-{vid}", f"rate_{lg}": pg, f"tax_{lg}": tx["GST 12%"],
            f"rate_{ld}": pd, f"tax_{ld}": tx["GST 5%"]}, follow_redirects=True).get_data(as_text=True)
        assert "2 items priced" in r
    # the cheapest per item: gloves from V2, Dolo from V1 → two draft orders
    r = client.post(f"/purchase/rfq/{rid}/select", data={"_csrf": t, f"sel_{lg}": v2, f"sel_{ld}": v1, "action": "order"},
                    follow_redirects=True).get_data(as_text=True)
    assert "Draft purchase orders" in r
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status FROM rfqs WHERE id = ?", (rid,)).fetchone()[0] == "Closed"
        assert db.execute("SELECT status FROM purchase_requests WHERE id = ?", (prid,)).fetchone()[0] == "Ordered"
        po = db.execute("SELECT * FROM purchase_orders WHERE vendor_id = ?", (v2,)).fetchone()
        assert po["status"] == "Draft" and po["net"] == 1008  # 100 × 9 + 12 % GST
        line = db.execute("SELECT * FROM po_lines WHERE po_id = ?", (po["id"],)).fetchone()
        assert '"CGST"' in line["tax_detail"] and line["tax_amount"] == 108
    pid = po["id"]
    # submit (re-save) and approve
    r = client.post(f"/purchase/orders/{pid}/edit", data={
        "_csrf": t, "vendor_id": v2, "store_id": st["Pharmacy Main Store"], "expected_date": "2099-01-01", "item_id": [glv],
        "qty": ["100"], "rate": ["9"], "discount_pct": [""], "tax_group_id": [tx["GST 12%"]], "pr_line_id": [""],
        "action": "submit"}, follow_redirects=True).get_data(as_text=True)
    assert "submitted for approval" in r and "CGST 6%" in r
    assert "approved" in client.post(f"/purchase/orders/{pid}/decide", data={"_csrf": t, "action": "approve"},
                                     follow_redirects=True).get_data(as_text=True)
    assert client.get(f"/purchase/orders/{pid}/print").status_code == 200
    # GRN against the order: no more than is due
    with app.app_context():
        pl = get_db().execute("SELECT id FROM po_lines WHERE po_id = ?", (pid,)).fetchone()[0]
    grn = {"_csrf": t, "po_id": pid, "supplier_doc_no": "INV-77", "received_date": "2026-01-10", "item_id": [glv],
           "po_line_id": [pl], "batch_no": [""], "expiry_date": [""], "qty": ["101"], "free_qty": ["5"],
           "rejected_qty": ["2"], "rate": ["9"], "discount_pct": [""], "tax_group_id": [tx["GST 12%"]], "mrp": [""],
           "action": "submit"}
    assert "more than the 100 still due" in client.post(f"/purchase/grn/new?po_id={pid}", data=grn,
                                                        follow_redirects=True).get_data(as_text=True)
    r = client.post(f"/purchase/grn/new?po_id={pid}", data={**grn, "qty": ["60"]}, follow_redirects=True).get_data(as_text=True)
    assert "submitted for approval" in r
    gid = last_id(app, "grns")
    r = client.post(f"/purchase/grn/{gid}/decide", data={"_csrf": t, "action": "approve"},
                    follow_redirects=True).get_data(as_text=True)
    assert "stock added to Pharmacy Main Store" in r
    with app.app_context():
        db = get_db()
        b = db.execute("SELECT * FROM stock_batches WHERE item_id = ? AND store_id = ?", (glv, st["Pharmacy Main Store"])).fetchone()
        assert b["qty"] == 65 and abs(b["cost_rate"] - 604.8 / 65) < 0.001   # free goods lower the unit cost
        assert db.execute("SELECT status FROM purchase_orders WHERE id = ?", (pid,)).fetchone()[0] == "Partly received"
        assert db.execute("SELECT received_qty FROM po_lines WHERE id = ?", (pl,)).fetchone()[0] == 60
    # transfer to a sub-store
    r = client.post("/stock/transfers/new", data={"_csrf": t, "from_store_id": st["Pharmacy Main Store"], "to_store_id": st["Inpatient Pharmacy Store"],
                                                  "item_id": [glv], "qty": ["20"]}, follow_redirects=True).get_data(as_text=True)
    assert "stock moved" in r
    assert "not enough usable stock" in client.post("/stock/transfers/new", data={
        "_csrf": t, "from_store_id": st["Pharmacy Main Store"], "to_store_id": st["Inpatient Pharmacy Store"], "item_id": [glv], "qty": ["999"]},
        follow_redirects=True).get_data(as_text=True)
    # purchase return of 5 to the vendor
    with app.app_context():
        bid = get_db().execute("SELECT id FROM stock_batches WHERE item_id = ? AND store_id = ?", (glv, st["Pharmacy Main Store"])).fetchone()[0]
    html = client.get(f"/purchase/returns/new?vendor_id={v2}&store_id={st['Pharmacy Main Store']}").get_data(as_text=True)
    assert f"qty_{bid}" in html
    r = client.post("/purchase/returns/new", data={"_csrf": t, "vendor_id": v2, "store_id": st["Pharmacy Main Store"],
                                                   f"qty_{bid}": "5", "reason": "Torn packs", "action": "save"},
                    follow_redirects=True).get_data(as_text=True)
    assert "waiting for approval" in r and "50.40" in r   # 5 × 9 + 12 %
    retid = last_id(app, "purchase_returns")
    assert "taken out of Pharmacy Main Store" in client.post(f"/purchase/returns/{retid}/approve", data={"_csrf": t},
                                                    follow_redirects=True).get_data(as_text=True)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT qty FROM stock_batches WHERE id = ?", (bid,)).fetchone()[0] == 40
        assert db.execute("SELECT SUM(qty) FROM stock_batches WHERE item_id = ?", (glv,)).fetchone()[0] == 60
    # supplier invoice: matched to the GRN, return set off
    inv = {"_csrf": t, "vendor_id": v2, "grn_ids": [gid], "return_ids": [retid], "supplier_invoice_no": "INV-77",
           "invoice_date": "2026-01-10", "invoice_amount": "650", "action": "save"}
    assert "explain the difference" in client.post("/payables/invoices/new", data=inv,
                                                   follow_redirects=True).get_data(as_text=True)
    r = client.post("/payables/invoices/new", data={**inv, "invoice_amount": "604.80"}, follow_redirects=True).get_data(as_text=True)
    assert "booked" in r
    iid = last_id(app, "supplier_invoices")
    with app.app_context():
        x = get_db().execute("SELECT * FROM supplier_invoices WHERE id = ?", (iid,)).fetchone()
        assert x["payable"] == 554.4 and x["due_date"] == "2026-02-09"   # 30 days' terms
    assert "already booked" in client.post("/payables/invoices/new", data={**inv, "invoice_amount": "604.80"},
                                           follow_redirects=True).get_data(as_text=True)
    assert "approved for payment" in client.post(f"/payables/invoices/{iid}/decide", data={"_csrf": t, "action": "approve"},
                                                 follow_redirects=True).get_data(as_text=True)
    pay = {"_csrf": t, "mode": "Bank transfer", "reference": "UTR1", "paid_on": "2026-01-15"}
    assert "300.00 paid" in client.post(f"/payables/payments/invoice/{iid}", data={**pay, "amount": "300"},
                                        follow_redirects=True).get_data(as_text=True)
    assert "cannot be more" in client.post(f"/payables/payments/invoice/{iid}", data={**pay, "amount": "300"},
                                           follow_redirects=True).get_data(as_text=True)
    client.post(f"/payables/payments/invoice/{iid}", data={**pay, "amount": "254.40"})
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status FROM supplier_invoices WHERE id = ?", (iid,)).fetchone()[0] == "Paid"
        payid = db.execute("SELECT MAX(id) FROM supplier_payments").fetchone()[0]
    assert client.get(f"/payables/payments/{payid}/voucher").status_code == 200
    assert "INV-77" in client.get("/payables/payments/?tab=Payments").get_data(as_text=True)
    # the rest will not come: close the order short
    assert "closed short" in client.post(f"/purchase/orders/{pid}/cancel", data={"_csrf": t, "action": "close", "note": "Discontinued"},
                                         follow_redirects=True).get_data(as_text=True)
    # stock screens and ledger
    assert "Surgical gloves 7.0" in client.get(f"/stock/?store_id={st['Inpatient Pharmacy Store']}").get_data(as_text=True)
    html = client.get(f"/stock/item/{glv}").get_data(as_text=True)
    assert "Transfer in" in html and "Purchase return" in html and "GRN" in html
    assert client.get("/stock/expiry?days=365").status_code == 200
    assert "Transfer out" in client.get("/stock/moves").get_data(as_text=True)
    # vendor price agreement is offered on the next order; evaluation from the records
    r = client.post(f"/vendors/{v1}/price", data={"_csrf": t, "item_id": dolo, "rate": "0.45", "valid_from": "2020-01-01",
                                                  "active": "1"}, follow_redirects=True).get_data(as_text=True)
    assert "Price agreement for Dolo 500 Tablet saved" in r
    found = client.get(f"/inventory/api/items?q=Dolo&vendor_id={v1}").get_json()["results"]
    assert found[0]["rate"] == 0.45
    html = client.get("/vendors/evaluation").get_data(as_text=True)
    assert "Care Distributors" in html and "3.2%" in html    # 2 rejected of 62 delivered
    r = client.post(f"/vendors/{v2}/evaluate", data={"_csrf": t, "period_from": "2026-01-01", "period_to": "2026-03-31",
                                                     "quality": "4", "delivery": "3", "price": "5", "service": "4"},
                    follow_redirects=True).get_data(as_text=True)
    assert "Evaluation of Care Distributors saved" in r


def test_purchase_privileges(client, app):
    login(client)
    st, tx, dolo = inv_ids(app)
    make_user(client, app, "storekeeper", ["inv_pr:view", "inv_pr:create", "inv_stock:view"])
    relogin(client, "storekeeper")
    t = token(client, "/purchase/requests/new")
    r = client.post("/purchase/requests/new", data={"_csrf": t, "store_id": st["Inpatient Pharmacy Store"], "item_id": [dolo], "qty": ["10"],
                                                    "remarks": [""], "action": "submit"}, follow_redirects=True)
    assert "submitted for approval" in r.get_data(as_text=True)
    prid = last_id(app, "purchase_requests")
    assert client.post(f"/purchase/requests/{prid}/decide", data={"_csrf": t, "action": "approve"}).status_code == 403
    assert client.get("/purchase/orders/").status_code == 403
    assert client.get("/stock/").status_code == 200
    assert client.get("/master/inventory/stores").status_code == 403


def test_stock_entry_store_request_and_transfer_rules(client, app):
    login(client)
    st, tx, dolo = inv_ids(app)
    with app.app_context():
        nil = get_db().execute("SELECT id FROM tax_groups WHERE name LIKE 'Nil%'").fetchone()[0]
    main, op, ip = st["Pharmacy Main Store"], st["Outpatient Pharmacy Store"], st["Inpatient Pharmacy Store"]
    t = token(client, "/stock/entries/new")
    # every column is required
    r = client.post("/stock/entries/new", data={"_csrf": t, "store_id": main, "item_id": [dolo], "batch_no": [""],
                                                "expiry_date": [""], "qty": ["10"], "cost": [""], "sale_price": ["0.4"],
                                                "tax_group_id": [""]}, follow_redirects=True).get_data(as_text=True)
    for m in ("enter the batch number", "enter the expiry date", "enter the cost price", "choose the tax"):
        assert m in r
    assert "below the cost price" in client.post("/stock/entries/new", data={
        "_csrf": t, "store_id": main, "item_id": [dolo], "batch_no": ["X"], "expiry_date": ["2031-01-31"], "qty": ["10"],
        "cost": ["0.5"], "sale_price": ["0.4"], "tax_group_id": [nil]}, follow_redirects=True).get_data(as_text=True)
    r = client.post("/stock/entries/new", data={"_csrf": t, "store_id": main, "item_id": [dolo], "batch_no": ["M1"],
                                                "expiry_date": ["2031-01-31"], "qty": ["100"], "cost": ["0.5"],
                                                "sale_price": ["1.25"], "tax_group_id": [nil]}, follow_redirects=True)
    assert "stock added" in r.get_data(as_text=True)
    with app.app_context():
        b = get_db().execute("SELECT * FROM stock_batches WHERE store_id = ? AND batch_no = 'M1'", (main,)).fetchone()
        assert b["qty"] == 100 and b["sale_price"] == 1.25 and b["tax_group_id"] == nil
    # transfers only go from a main store to a sub-store
    assert "sub-store asks for items" in client.post("/stock/transfers/new", data={
        "_csrf": t, "from_store_id": op, "to_store_id": ip, "item_id": [dolo], "qty": ["1"]},
        follow_redirects=True).get_data(as_text=True)
    assert "Transfer to a sub-store" in client.post("/stock/transfers/new", data={
        "_csrf": t, "from_store_id": main, "to_store_id": st["General Main Store"], "item_id": [dolo], "qty": ["1"]},
        follow_redirects=True).get_data(as_text=True)
    # the OP pharmacy asks its main store for 50; 30 are issued, then the rest
    r = client.post("/stock/requests/new", data={"_csrf": t, "from_store_id": op, "priority": "Urgent", "item_id": [dolo],
                                                 "qty": ["50"], "remarks": [""]}, follow_redirects=True).get_data(as_text=True)
    assert "sent to the main store" in r
    rid = last_id(app, "store_requests")
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT to_store_id FROM store_requests WHERE id = ?", (rid,)).fetchone()[0] == main
        ln = db.execute("SELECT id FROM store_request_lines WHERE request_id = ?", (rid,)).fetchone()[0]
    assert "only 50 still requested" in client.post(f"/stock/requests/{rid}/issue", data={"_csrf": t, f"issue_{ln}": "60"},
                                                    follow_redirects=True).get_data(as_text=True)
    r = client.post(f"/stock/requests/{rid}/issue", data={"_csrf": t, f"issue_{ln}": "30"}, follow_redirects=True)
    assert "the rest is still pending" in r.get_data(as_text=True)
    client.post(f"/stock/requests/{rid}/issue", data={"_csrf": t, f"issue_{ln}": "20"})
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status FROM store_requests WHERE id = ?", (rid,)).fetchone()[0] == "Issued"
        b = db.execute("SELECT * FROM stock_batches WHERE store_id = ? AND item_id = ?", (op, dolo)).fetchone()
        assert b["qty"] == 50 and b["batch_no"] == "M1" and b["sale_price"] == 1.25   # batch and price travel along
        assert db.execute("SELECT qty FROM stock_batches WHERE store_id = ? AND batch_no = 'M1'", (main,)).fetchone()[0] == 50
        assert db.execute("SELECT COUNT(*) FROM stock_transfers WHERE request_id = ?", (rid,)).fetchone()[0] == 2
    # a request can be rejected only with a reason
    client.post("/stock/requests/new", data={"_csrf": t, "from_store_id": ip, "item_id": [dolo], "qty": ["5"], "remarks": [""]})
    rid2 = last_id(app, "store_requests")
    assert "Give the reason" in client.post(f"/stock/requests/{rid2}/close", data={"_csrf": t, "action": "close"},
                                            follow_redirects=True).get_data(as_text=True)
    client.post(f"/stock/requests/{rid2}/close", data={"_csrf": t, "action": "close", "note": "Out of stock"})
    with app.app_context():
        assert get_db().execute("SELECT status FROM store_requests WHERE id = ?", (rid2,)).fetchone()[0] == "Rejected"


def test_pharmacy_panels_choose_store_and_inpatient_issue(client, app):
    login(client)
    st, tx, dolo = inv_ids(app)
    with app.app_context():
        db = get_db()
        nil = db.execute("SELECT id FROM tax_groups WHERE name LIKE 'Nil%'").fetchone()[0]
        p = db.execute("SELECT * FROM patients WHERE deleted = 0 ORDER BY id LIMIT 1").fetchone()
    ip = st["Inpatient Pharmacy Store"]
    t = token(client, "/stock/entries/new")
    client.post("/stock/entries/new", data={"_csrf": t, "store_id": ip, "item_id": [dolo, dolo], "batch_no": ["I2", "I1"],
                                            "expiry_date": ["2032-01-31", "2031-01-31"], "qty": ["10", "4"],
                                            "cost": ["0.5", "0.5"], "sale_price": ["2", "1.5"], "tax_group_id": [nil, nil]})
    # one store per panel: chosen automatically
    html = client.get("/pharmacy/ip/").get_data(as_text=True)
    assert "Inpatient Panel" in html and "Inpatient Pharmacy Store" in html and "Change store" not in html
    assert "Outpatient Pharmacy Store" in client.get("/pharmacy/").get_data(as_text=True)
    # a second inpatient pharmacy: the pharmacist chooses
    client.post("/master/inventory/stores", data={"_csrf": t, "name": "Ward 3 Pharmacy", "store_type": "Sub",
                                                  "main_store_id": st["Pharmacy Main Store"], "pharmacy_panel": "IP", "active": "1"})
    with app.app_context():
        w3 = get_db().execute("SELECT id FROM inv_stores WHERE name = 'Ward 3 Pharmacy'").fetchone()[0]
    with client.session_transaction() as s:
        s.pop("pharmacy_store_IP", None)
    r = client.get("/pharmacy/ip/")
    assert r.status_code == 302 and "/pharmacy/ip/store" in r.headers["Location"]
    html = client.get("/pharmacy/ip/store").get_data(as_text=True)
    assert "Ward 3 Pharmacy" in html and "Inpatient Pharmacy Store" in html
    client.post("/pharmacy/ip/store", data={"_csrf": t, "store_id": w3})
    assert "Change store" in client.get("/pharmacy/ip/").get_data(as_text=True)
    assert "only 0 in Ward 3 Pharmacy" in client.post(f"/pharmacy/ip/patient/{p['id']}", data={
        "_csrf": t, "item_id": [dolo], "qty": ["3"]}, follow_redirects=True).get_data(as_text=True)
    client.post("/pharmacy/ip/store", data={"_csrf": t, "store_id": ip})
    # issue 6: 4 from the first expiring batch at 1.50 and 2 at 2.00
    assert p["full_name"] in client.get(f"/pharmacy/ip/?q={p['mrn']}").get_data(as_text=True)
    r = client.post(f"/pharmacy/ip/patient/{p['id']}", data={"_csrf": t, "item_id": [dolo], "qty": ["6"]},
                    follow_redirects=True).get_data(as_text=True)
    assert "Pharmacy invoice PHM" in r and "10.00" in r
    with app.app_context():
        db = get_db()
        b = db.execute("SELECT * FROM bills WHERE bill_type = 'Pharmacy' ORDER BY id DESC LIMIT 1").fetchone()
        assert b["store_id"] == ip and b["encounter_id"] is None and b["net"] == 10
        left = dict(db.execute("SELECT batch_no, qty FROM stock_batches WHERE store_id = ?", (ip,)).fetchall())
        assert left == {"I1": 0, "I2": 8}
    assert b["bill_no"] in client.get("/pharmacy/ip/").get_data(as_text=True)
    # cancelling the invoice returns the stock
    r = client.post(f"/pharmacy/ip/bill/{b['id']}/cancel", data={"_csrf": t, "reason": "Wrong patient"},
                    follow_redirects=True).get_data(as_text=True)
    assert "cancelled" in r
    with app.app_context():
        left = dict(get_db().execute("SELECT batch_no, qty FROM stock_batches WHERE store_id = ?", (ip,)).fetchall())
        assert left == {"I1": 4, "I2": 10}
    # the Inpatient Panel has its own privilege
    make_user(client, app, "oppharm", ["pharmacy_op:view"])
    relogin(client, "oppharm")
    assert client.get("/pharmacy/ip/").status_code == 403


def test_no_known_allergies_status(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        pid = get_db().execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
    chart = f"/emr/patient/{pid}?eid={eid}&tab=allergies"
    html = client.get(chart).get_data(as_text=True)
    assert "Allergy status not recorded" in html and "✔ No known allergies" in html
    assert "Allergy status not recorded" in client.get(f"/pharmacy/patient/{pid}/allergies").get_data(as_text=True)
    t = token(client, chart)
    assert "Recorded: no known allergies" in client.post(f"/emr/allergies/patient/{pid}/nka", data={"_csrf": t, "eid": eid},
                                                         follow_redirects=True).get_data(as_text=True)
    html = client.get(chart).get_data(as_text=True)
    assert "✔ NKA" in html and "Allergy status not recorded" not in html and "Undo" in html
    assert "✔ NKA" in client.get(f"/pharmacy/patient/{pid}/allergies").get_data(as_text=True)
    assert 'class="badge nka"' in client.get("/pharmacy/ip/?q=Arun", follow_redirects=True).get_data(as_text=True)
    # recording an allergy ends "no known allergies"; NKA can't be recorded while an allergy is active
    client.post(f"/emr/allergies/patient/{pid}", data={"_csrf": t, "eid": eid, "allergen_type": "Food", "allergen": "Peanuts",
                                                       "reaction": "Hives", "severity": "Severe"})
    with app.app_context():
        assert get_db().execute("SELECT allergy_status FROM patients WHERE id = ?", (pid,)).fetchone()[0] is None
    assert "active allergies" in client.post(f"/emr/allergies/patient/{pid}/nka", data={"_csrf": t, "eid": eid},
                                             follow_redirects=True).get_data(as_text=True)
    assert "✔ NKA" not in client.get(chart).get_data(as_text=True)


def test_allergies_banner_prescribe_and_dispense_alerts(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    st, tx, dolo = inv_ids(app)
    with app.app_context():
        db = get_db()
        pid = db.execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
        g = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM drug_generics")}
        d500 = db.execute("SELECT id FROM drug_doses WHERE generic_id = ? AND strength = '500 MG'", (g["Paracetamol"],)).fetchone()[0]
        amoxclav = db.execute("SELECT id FROM drug_doses WHERE generic_id = ?", (g["Amoxicillin + Clavulanic Acid"],)).fetchone()[0]
        nil = db.execute("SELECT id FROM tax_groups WHERE name LIKE 'Nil%'").fetchone()[0]
    chart = f"/emr/patient/{pid}?eid={eid}"
    t = token(client, chart)
    add = f"/emr/allergies/patient/{pid}"
    # recording: a drug must be a generic from the master
    assert "not in the Generic Master" in client.post(add, data={
        "_csrf": t, "eid": eid, "allergen_type": "Drug", "allergen": "Panadolx", "severity": "Mild"},
        follow_redirects=True).get_data(as_text=True)
    assert "Add at least one reaction" in client.post(add, data={"_csrf": t, "allergen_type": "Food", "allergen": "Peanuts"},
                                                      follow_redirects=True).get_data(as_text=True)
    assert "choose the severity" in client.post(add, data={"_csrf": t, "allergen_type": "Food", "allergen": "Peanuts",
                                                           "reaction": ["Hives"], "severity": [""]},
                                                follow_redirects=True).get_data(as_text=True)
    client.post(add, data={"_csrf": t, "allergen_type": "Drug", "allergen": "paracetamol", "severity": "Moderate",
                           "reaction": "Rash"})
    # one drug class, several reactions with their own severity
    client.post(add, data={"_csrf": t, "allergen_type": "Drug class", "allergen": "Penicillin",
                           "reaction": ["Anaphylaxis", "Rash", ""], "severity": ["Life-threatening", "Mild", ""]})
    client.post(add, data={"_csrf": t, "allergen_type": "Food", "allergen": "Peanuts", "reaction": "Hives", "severity": "Severe"})
    # the same allergen again adds the new reactions to it
    r = client.post(add, data={"_csrf": t, "allergen_type": "Food", "allergen": "peanuts", "reaction": ["Hives", "Vomiting"],
                               "severity": ["Severe", "Moderate"]}, follow_redirects=True).get_data(as_text=True)
    assert "1 reaction added to the allergy to Peanuts" in r
    assert "already recorded" in client.post(add, data={"_csrf": t, "allergen_type": "Food", "allergen": "Peanuts",
                                                         "reaction": "hives", "severity": "Mild"},
                                             follow_redirects=True).get_data(as_text=True)
    html = client.get(chart).get_data(as_text=True)
    assert "allergy-banner" in html and "Rash <em>(Moderate)</em>" in html and "Penicillin</strong> (drug class)" in html
    assert "Anaphylaxis <em>(Life-threatening)</em>, Rash <em>(Mild)</em>" in html and "Allergies (3)" in html
    with app.app_context():
        db = get_db()
        pen = db.execute("SELECT * FROM patient_allergies WHERE allergen = 'Penicillin'").fetchone()
        assert pen["severity"] == "Life-threatening"
        rx = {r["reaction"]: r["id"] for r in db.execute("SELECT * FROM allergy_reactions WHERE allergy_id = ?", (pen["id"],))}
        assert set(rx) == {"Anaphylaxis", "Rash"}
    # reactions can be added to an allergy and removed (not the last one); the severity follows
    client.post(f"/emr/allergies/{pen['id']}/reactions", data={"_csrf": t, "reaction": "Wheeze", "severity": "Severe"})
    client.post(f"/emr/allergies/reaction/{rx['Anaphylaxis']}/remove", data={"_csrf": t, "reason": "Was the wheeze"})
    with app.app_context():
        assert get_db().execute("SELECT severity FROM patient_allergies WHERE id = ?", (pen["id"],)).fetchone()[0] == "Severe"
    # the check used before saving: generic, class (a combination of a penicillin) and free text
    chk = f"/emr/allergies/patient/{pid}/check"
    assert client.get(f"{chk}?generic_id={g['Paracetamol']}").get_json()["matches"] == ["Paracetamol: Rash (Moderate)"]
    assert "Penicillin" in client.get(f"{chk}?generic_id={g['Amoxicillin + Clavulanic Acid']}").get_json()["matches"][0]
    assert client.get(f"{chk}?generic_id={g['Ibuprofen']}").get_json()["matches"] == []
    assert len(client.get(f"{chk}?drug=Home paracetamol syrup").get_json()["matches"]) == 1
    # prescribing a match needs a reason
    url = f"/emr/patient/{pid}/medications"
    base = {"_csrf": t, "eid": eid, "dose": "1 tablet", "generic_id": g["Paracetamol"], "dose_id": d500, "item_id": dolo}
    r = client.post(url, data=base, follow_redirects=True).get_data(as_text=True)
    assert "Allergy alert" in r and "Give the reason to prescribe it anyway" in r
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM medications WHERE patient_id = ?", (pid,)).fetchone()[0] == 0
    r = client.post(url, data={**base, "allergy_reason": "Mild rash only; tolerated before"}, follow_redirects=True)
    assert "allergy alert overridden" in r.get_data(as_text=True)
    client.post(url, data={"_csrf": t, "eid": eid, "generic_id": g["Amoxicillin + Clavulanic Acid"], "dose_id": amoxclav,
                           "allergy_reason": "No alternative"})
    with app.app_context():
        db = get_db()
        m_para = db.execute("SELECT id FROM medications WHERE patient_id = ? AND generic_id = ?", (pid, g["Paracetamol"])).fetchone()[0]
        ov = db.execute("SELECT * FROM allergy_overrides WHERE context = 'Prescribe' ORDER BY id").fetchall()
        assert [(o["medication_id"] is not None, o["reason"]) for o in ov] == [(True, "Mild rash only; tolerated before"),
                                                                                (True, "No alternative")]
        ph = st["Outpatient Pharmacy Store"]
    client.post("/stock/entries/new", data={"_csrf": t, "store_id": ph, "item_id": [dolo], "batch_no": ["A1"],
                                            "expiry_date": ["2031-01-31"], "qty": ["50"], "cost": ["0.5"],
                                            "sale_price": ["0.8"], "tax_group_id": [nil]})
    # the pharmacy sees the banner and the alert, with the doctor's reason, and must give its own
    disp = f"/pharmacy/encounter/{eid}"
    html = client.get(disp).get_data(as_text=True)
    assert "allergy-banner" in html and "Prescribed anyway: Mild rash only" in html and f'name="allergy_reason_{m_para}"' in html
    assert f"/pharmacy/patient/{pid}/allergies" in html
    html = client.get(f"/pharmacy/patient/{pid}/allergies").get_data(as_text=True)
    assert "Wheeze" in html and "Peanuts" in html and "Mild rash only" in html
    html = client.get("/pharmacy/?show=all").get_data(as_text=True)
    assert "⚠ Allergy" in html and "Paracetamol" in html     # badge with the allergens in the panel list
    r = client.post(disp, data={"_csrf": t, "med_id": m_para, f"item_{m_para}": dolo, f"qty_{m_para}": "10"},
                    follow_redirects=True).get_data(as_text=True)
    assert "Give the reason to dispense it anyway" in r
    r = client.post(disp, data={"_csrf": t, "med_id": m_para, f"item_{m_para}": dolo, f"qty_{m_para}": "10",
                                f"allergy_reason_{m_para}": "Confirmed with Dr"}, follow_redirects=True).get_data(as_text=True)
    assert "Pharmacy invoice PHM" in r
    with app.app_context():
        o = get_db().execute("SELECT * FROM allergy_overrides WHERE context = 'Dispense'").fetchone()
        assert o["reason"] == "Confirmed with Dr" and o["bill_id"] and o["medication_id"] == m_para
    # Inpatient Panel: same check on issue
    ip = st["Inpatient Pharmacy Store"]
    client.post("/stock/entries/new", data={"_csrf": t, "store_id": ip, "item_id": [dolo], "batch_no": ["I1"],
                                            "expiry_date": ["2031-01-31"], "qty": ["20"], "cost": ["0.5"],
                                            "sale_price": ["0.8"], "tax_group_id": [nil]})
    assert "allergy-banner" in client.get(f"/pharmacy/ip/patient/{pid}").get_data(as_text=True)
    r = client.post(f"/pharmacy/ip/patient/{pid}", data={"_csrf": t, "item_id": [dolo], "qty": ["2"]},
                    follow_redirects=True).get_data(as_text=True)
    assert "Give the reason to issue anyway" in r and 'name="allergy_reason"' in r
    r = client.post(f"/pharmacy/ip/patient/{pid}", data={"_csrf": t, "item_id": [dolo], "qty": ["2"],
                                                         "allergy_reason": "Consultant approved"}, follow_redirects=True)
    assert "Pharmacy invoice PHM" in r.get_data(as_text=True)
    # an allergy entered in error stops matching; the override history stays on the chart
    with app.app_context():
        aid = get_db().execute("SELECT id FROM patient_allergies WHERE allergen = 'Paracetamol'").fetchone()[0]
    assert "Give the reason" in client.post(f"/emr/allergies/{aid}/close", data={"_csrf": t, "status": "Entered in error"},
                                            follow_redirects=True).get_data(as_text=True)
    client.post(f"/emr/allergies/{aid}/close", data={"_csrf": t, "status": "Entered in error", "reason": "Wrong patient"})
    assert client.get(f"{chk}?generic_id={g['Paracetamol']}").get_json()["matches"] == []
    html = client.get(chart + "&tab=allergies").get_data(as_text=True)
    assert "Allergies (2)" in html and "Entered in error" in html and "Consultant approved" in html
    # recording needs the consult privilege
    make_user(client, app, "viewer", ["emr_patients:view"])
    relogin(client, "viewer")
    assert client.post(add, data={"_csrf": token(client, chart), "allergen_type": "Food", "allergen": "Milk",
                                  "severity": "Mild"}).status_code == 403


def test_closed_visit_can_be_edited_until_midnight(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        db = get_db()
        pid = db.execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
        svc = {r["code"]: r["id"] for r in db.execute("SELECT id, code FROM services")}
    chart = f"/emr/patient/{pid}?eid={eid}"
    t = token(client, chart)
    client.post(f"/emr/encounter/{eid}/notes", data={"_csrf": t, "notes": "Seen", "close": "1"})
    html = client.get(chart + "&tab=orders").get_data(as_text=True)
    assert "Order services" not in html and "Edit visit" in html and "until 23:59 today" in html
    # the order forgotten before closing can still be placed today, and the front office bills it
    client.post(f"/emr/encounter/{eid}/edit", data={"_csrf": t, "tab": "orders"})
    assert "Order services" in client.get(chart + "&tab=orders").get_data(as_text=True)
    r = client.post(f"/emr/orders/encounter/{eid}", data={"_csrf": t, "svc_id": svc["L001"], "svc_qty": "1",
                                                          "svc_priority": "Routine", "svc_note": ""}, follow_redirects=True)
    assert "placed" in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status FROM encounters WHERE id = ?", (eid,)).fetchone()[0] == "Closed"
        mrn = db.execute("SELECT mrn FROM patients WHERE id = ?", (pid,)).fetchone()[0]
    assert "No patient with services to bill matches" not in client.get(f"/billing/new?q={mrn}").get_data(as_text=True)
    client.post(f"/emr/encounter/{eid}/edit", data={"_csrf": t, "done": "1"})
    assert "Order services" not in client.get(chart + "&tab=orders").get_data(as_text=True)
    # the next day the visit is locked: orders, prescriptions and notes are refused
    with app.app_context():
        db = get_db()
        db.execute("UPDATE encounters SET closed_at = datetime('now', 'localtime', '-1 day') WHERE id = ?", (eid,))
        db.commit()
    html = client.get(chart).get_data(as_text=True)
    assert "can no longer be changed" in html and "Edit visit" not in html
    assert "until 23:59" in client.post(f"/emr/encounter/{eid}/edit", data={"_csrf": t},
                                        follow_redirects=True).get_data(as_text=True)
    r = client.post(f"/emr/orders/encounter/{eid}", data={"_csrf": t, "svc_id": svc["R001"], "svc_qty": "1",
                                                          "svc_priority": "Routine", "svc_note": ""}, follow_redirects=True)
    assert "only be ordered while the visit is open" in r.get_data(as_text=True)
    assert "until 23:59" in client.post(f"/emr/encounter/{eid}/notes", data={"_csrf": t, "notes": "late"},
                                        follow_redirects=True).get_data(as_text=True)
    r = client.post(f"/emr/patient/{pid}/medications", data={"_csrf": t, "eid": eid, "drug": "Late tonic"},
                    follow_redirects=True)
    assert "until 23:59" in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM service_orders WHERE encounter_id = ?", (eid,)).fetchone()[0] == 1
        assert db.execute("SELECT notes FROM encounters WHERE id = ?", (eid,)).fetchone()[0] == "Seen"


def test_drug_interactions_and_duplicate_therapy(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        db = get_db()
        pid = db.execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
        gid = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM drug_generics")}
        assert db.execute("SELECT COUNT(*) FROM drug_interactions").fetchone()[0] >= 25  # starter list
    # master: list, add a rule for a generic not in the master yet, refuse a duplicate pair
    page = client.get("/master/drugs/interactions/").get_data(as_text=True)
    assert "Drug Interactions" in page and "Clarithromycin" in page and "not in master" in page
    t = token(client, "/master/drugs/interactions/")
    r = client.post("/master/drugs/interactions/", data={"_csrf": t, "a_type": "Generic", "a_value": "Metformin",
                    "b_type": "Generic", "b_value": "Contrastol", "severity": "Major", "effect": "Lactic acidosis",
                    "active": "1"}, follow_redirects=True).get_data(as_text=True)
    assert "Interaction Metformin + Contrastol saved" in r and "not in the Generic Master yet" in r
    r = client.post("/master/drugs/interactions/", data={"_csrf": t, "a_type": "Generic", "a_value": "contrastol",
                    "b_type": "Generic", "b_value": "metformin", "severity": "Minor", "effect": "x", "active": "1"},
                    follow_redirects=True).get_data(as_text=True)
    assert "already in the list" in r
    # a second NSAID for the class duplicate check
    client.post("/master/drugs/generics", data={"_csrf": t, "name": "Diclofenac", "drug_class": "NSAID", "active": "1"})
    client.post("/master/drugs/generics", data={"_csrf": t, "name": "Warfarin", "drug_class": "Anticoagulant", "active": "1"})
    with app.app_context():
        gid = {r["name"]: r["id"] for r in get_db().execute("SELECT id, name FROM drug_generics")}
    url = f"/emr/patient/{pid}/medications"
    t = token(client, f"/emr/patient/{pid}?eid={eid}&tab=medications")
    base = {"_csrf": t, "eid": eid, "dose": "1 tablet"}
    # home medicine typed as free text is resolved to its generic
    assert "added" in client.post(url, data={**base, "eid": "", "drug": "Warfarin 5 mg (home)"},
                                  follow_redirects=True).get_data(as_text=True)
    r = client.post(url, data={**base, "drug": "Azithromycin 500 mg"}, follow_redirects=True).get_data(as_text=True)
    assert "Moderate interaction with Warfarin 5 mg (home): Macrolides can raise the INR." in r  # class side (macrolide)
    assert "added" in client.post(url, data={**base, "drug": "Azithromycin 500 mg", "interaction_reason": "INR on day 3"},
                                  follow_redirects=True).get_data(as_text=True)
    check = f"/emr/allergies/patient/{pid}/check"
    alerts = client.get(f"{check}?generic_id={gid['Ibuprofen']}").get_json()["alerts"]
    assert alerts[0]["severity"] == "Major" and "Warfarin 5 mg (home)" in alerts[0]["text"] and alerts[0]["reason"]
    alerts = client.get(f"{check}?generic_id={gid['Ondansetron']}").get_json()["alerts"]
    assert [a["severity"] for a in alerts] == ["Moderate"] and "QT" in alerts[0]["text"] and "ECG" in alerts[0]["advice"]
    # Moderate needs a reason; with it the medicine is saved and the reason recorded
    r = client.post(url, data={**base, "drug": "Ondansetron 4 mg"}, follow_redirects=True).get_data(as_text=True)
    assert "Moderate interaction with Azithromycin 500 mg" in r and "Give the reason" in r
    r = client.post(url, data={**base, "drug": "Ondansetron 4 mg", "interaction_reason": "ECG normal today"},
                    follow_redirects=True).get_data(as_text=True)
    assert "interaction / duplicate alert overridden" in r and "prescribed anyway: ECG normal today" in r
    # Minor only: shown, no reason needed (Amlodipine vs a new NSAID)
    assert "added" in client.post(url, data={**base, "drug": "Amlodipine 5 mg"}, follow_redirects=True).get_data(as_text=True)
    client.post(url, data={**base, "drug": "Diclofenac 50 mg", "interaction_reason": "Short course"})
    # same class: a second NSAID is duplicate therapy
    alerts = client.get(f"{check}?generic_id={gid['Ibuprofen']}").get_json()["alerts"]
    kinds = {(a["kind"], a["severity"]) for a in alerts}
    assert ("Duplicate", "Duplicate") in kinds and ("Interaction", "Minor") in kinds and ("Interaction", "Major") in kinds
    assert any("Same drug class (NSAID)" in a["text"] for a in alerts)
    # same generic inside a combination
    alerts = client.get(f"{check}?drug=Amoxicillin").get_json()["alerts"]
    assert alerts == [] or all(a["kind"] != "Duplicate" for a in alerts)
    client.post(url, data={**base, "drug": "Amoxicillin + Clavulanic Acid 625 mg", "interaction_reason": "INR check"})
    alerts = client.get(f"{check}?generic_id={gid['Amoxicillin']}").get_json()["alerts"]
    assert any(a["kind"] == "Duplicate" and "Amoxicillin is already in" in a["text"] for a in alerts)
    # a stopped medicine no longer counts
    with app.app_context():
        db = get_db()
        db.execute("UPDATE medications SET status = 'Stopped' WHERE drug LIKE 'Warfarin%'")
        db.commit()
    alerts = client.get(f"{check}?generic_id={gid['Ibuprofen']}").get_json()["alerts"]
    assert all("Warfarin" not in a["text"] for a in alerts)
    # the pharmacist sees the reason
    html = client.get(f"/pharmacy/encounter/{eid}").get_data(as_text=True)
    assert "Prescribed anyway: ECG normal today" in html
    # privileges: view only cannot add rules
    make_user(client, app, "ivan", ["drug_interactions:view"])
    relogin(client, "ivan")
    assert client.get("/master/drugs/interactions/").status_code == 200
    t = token(client, "/master/drugs/interactions/")
    assert client.post("/master/drugs/interactions/", data={"_csrf": t}).status_code == 403


def test_inpatient_admission_transfer_billing_and_discharge(client, app):
    from datetime import datetime, timedelta
    login(client)
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        db = get_db()
        e = db.execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone()
        pid, doc = e["patient_id"], e["doctor_id"]
        bed = {r["bed_no"]: r["id"] for r in db.execute("SELECT id, bed_no FROM ip_beds")}
        cat = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM ip_bed_categories")}
        st1 = db.execute("SELECT id FROM ip_stations WHERE code = 'NS3'").fetchone()[0]  # rooms 201–203
        svc = {r["code"]: r["id"] for r in db.execute("SELECT id, code FROM services")}
    chart_url = f"/emr/patient/{pid}?eid={eid}"
    assert "Request admission" in client.get(chart_url).get_data(as_text=True)
    t = token(client, chart_url)
    r = client.post(f"/emr/ip/encounter/{eid}/request", data={"_csrf": t, "doctor_id": doc, "category_id": cat["Private Room"],
                    "priority": "Urgent", "reason": "Community acquired pneumonia"}, follow_redirects=True).get_data(as_text=True)
    assert "Admission requested" in r and "Admission requested" in client.get(chart_url).get_data(as_text=True)
    assert "already waiting" in client.post(f"/emr/ip/encounter/{eid}/request", data={"_csrf": t, "doctor_id": doc,
                    "priority": "Routine", "reason": "x"}, follow_redirects=True).get_data(as_text=True)
    page = client.get("/adt/requests").get_data(as_text=True)
    assert "Community acquired pneumonia" in page and "Waiting (1)" in page
    with app.app_context():
        rid = get_db().execute("SELECT id FROM admission_requests").fetchone()[0]
    # Private Room needs a 10000 deposit from self-pay patients
    t = token(client, f"/adt/admit?request_id={rid}")
    form = {"_csrf": t, "request_id": rid, "doctor_id": doc, "admission_type": "Planned", "reason": "Pneumonia",
            "payer_type": "Self pay", "bed_id": bed["202"], "mode": "Cash"}
    assert "needs a deposit of at least 10000.00" in client.post("/adt/admit", data={**form, "deposit": "500"},
                                                                 follow_redirects=True).get_data(as_text=True)
    r = client.post("/adt/admit", data={**form, "deposit": "10000"}, follow_redirects=True).get_data(as_text=True)
    assert "admitted: IP" in r and "deposit 10000.00 received" in r
    with app.app_context():
        db = get_db()
        a = db.execute("SELECT * FROM admissions").fetchone()
        ip = db.execute("SELECT * FROM encounters WHERE id = ?", (a["encounter_id"],)).fetchone()
        acct = db.execute("SELECT * FROM bills WHERE id = ?", (a["bill_id"],)).fetchone()
        assert ip["encounter_type"] == "IP" and ip["encounter_no"].startswith("IP") and acct["bill_no"].startswith("IPB")
        assert acct["paid"] == 10000 and db.execute("SELECT status FROM admission_requests").fetchone()[0] == "Admitted"
    aid, ipe = a["id"], a["encounter_id"]
    assert "already admitted" in client.get(f"/adt/admit?pid={pid}", follow_redirects=True).get_data(as_text=True)
    # lists: EMR and Nursing split OP / IP; the IP visit is not in the day's OP lists
    assert ip["encounter_no"] not in client.get("/emr/").get_data(as_text=True)
    emr_ip = client.get("/emr/?view=ip").get_data(as_text=True)
    assert ip["encounter_no"] in emr_ip and "Open chart" in emr_ip
    assert "Choose your nursing station" in client.get("/nursing/?view=ip").get_data(as_text=True)
    nurse = client.get(f"/nursing/?view=ip&station_id={st1}").get_data(as_text=True)
    assert "202" in nurse and "Awaiting arrival" in nurse and "Mark arrived in bed" in nurse
    client.post(f"/nursing/admission/{aid}/arrived", data={"_csrf": token(client, "/nursing/?view=ip")})
    nurse = client.get("/nursing/?view=ip").get_data(as_text=True)
    assert "Awaiting arrival" not in nurse and "Record vitals" in nurse
    assert "202" in client.get("/nursing/?view=ip").get_data(as_text=True)  # station kept
    assert "Write note" in client.get("/notes/nursing?view=ip").get_data(as_text=True)
    # services ordered for the inpatient go onto the IP account at once
    ipchart = f"/emr/patient/{pid}?eid={ipe}"
    page = client.get(ipchart).get_data(as_text=True)
    assert "Inpatient" in page and "Advise discharge" in page and "Save &amp; close visit" not in page
    t = token(client, ipchart)
    r = client.post(f"/emr/orders/encounter/{ipe}", data={"_csrf": t, "svc_id": [svc["L001"]], "svc_qty": ["1"],
                    "svc_priority": ["Routine"], "svc_note": [""]}, follow_redirects=True).get_data(as_text=True)
    assert "charged to the IP account" in r
    with app.app_context():
        o = get_db().execute("SELECT * FROM service_orders WHERE encounter_id = ?", (ipe,)).fetchone()
        assert o["bill_id"] == a["bill_id"]
    with app.app_context():
        from hms.diagnostics import billed_orders
        assert o["id"] in [x["id"] for x in billed_orders(get_db(), "Laboratory")]  # the lab can work on it unpaid
    # transfer to the ICU (per hour)
    t = token(client, f"/adt/admission/{aid}")
    r = client.post(f"/adt/admission/{aid}/transfer", data={"_csrf": t, "bed_id": bed["ICU-1"], "reason": "Desaturation"},
                    follow_redirects=True).get_data(as_text=True)
    assert "transferred from Room 202 to ICU · ICU-1" in r
    # bed charges: day 0 10:00 Private Room, day 1 20:00 to ICU (at least 28 h before now)
    d0 = (datetime.now() - timedelta(days=3)).replace(hour=10, minute=0, second=0, microsecond=0)  # any time of day
    t1, t2 = d0 + timedelta(days=1, hours=10), d0 + timedelta(days=1, hours=23)
    with app.app_context():
        db = get_db()
        s = db.execute("SELECT id FROM bed_stays WHERE admission_id = ? ORDER BY id", (aid,)).fetchall()
        db.execute("UPDATE bed_stays SET from_at = ?, to_at = ? WHERE id = ?", (str(d0), str(t1), s[0]["id"]))
        db.execute("UPDATE bed_stays SET from_at = ? WHERE id = ?", (str(t1), s[1]["id"]))
        db.execute("UPDATE admissions SET admitted_at = ? WHERE id = ?", (str(d0), aid))
        db.commit()
        from hms.ipd import bed_charges
        adm = db.execute("SELECT * FROM admissions WHERE id = ?", (aid,)).fetchone()
        lines = bed_charges(db, adm, str(t2))
        assert [(x["unit"], x["qty"], x["amount"]) for x in lines] == [("day", 1, 4000.0), ("hour", 13, 6500.0)]
        assert bed_charges(db, adm, str(d0 + timedelta(hours=2)))[0]["qty"] == 1  # same day: one day
    # discharge: advise (EMR), final bill, clearance, then ADT discharges
    t = token(client, ipchart)
    assert "Discharge must be advised first" in client.post(f"/adt/admission/{aid}/discharge", data={"_csrf": t},
                                                            follow_redirects=True).get_data(as_text=True)
    r = client.post(f"/emr/ip/admission/{aid}/advise", data={"_csrf": t, "discharge_type": "Normal"},
                    follow_redirects=True).get_data(as_text=True)
    assert "Discharge advised" in r
    acct_url = f"/ip-billing/{aid}"
    assert "Prepare final bill" in client.get(acct_url).get_data(as_text=True)
    assert "Final Billing" in client.get("/ip-billing/").get_data(as_text=True)
    t = token(client, acct_url)
    assert "Billing clearance is pending" in client.post(f"/adt/admission/{aid}/discharge", data={"_csrf": t},
                                                         follow_redirects=True).get_data(as_text=True)
    assert "Final bill prepared" in client.post(f"{acct_url}/finalise", data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    assert "final bill is prepared" in client.post(f"/emr/orders/encounter/{ipe}", data={"_csrf": t, "svc_id": [svc["R001"]],
                    "svc_qty": ["1"], "svc_priority": ["Routine"], "svc_note": [""]}, follow_redirects=True).get_data(as_text=True)
    with app.app_context():
        db = get_db()
        b = db.execute("SELECT * FROM bills WHERE id = ?", (a["bill_id"],)).fetchone()
        beds_posted = db.execute("SELECT COUNT(*) FROM bill_items WHERE bill_id = ? AND service = 'bed'", (b["id"],)).fetchone()[0]
    assert beds_posted == 2 and b["net"] > 10000
    due = round(b["net"] - b["paid"], 2)
    assert "Collect it before clearance" in client.post(f"{acct_url}/clear", data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    assert "more than the balance" in client.post(f"{acct_url}/payment", data={"_csrf": t, "kind": "Payment", "amount": due + 1,
                                                  "mode": "Cash"}, follow_redirects=True).get_data(as_text=True)
    client.post(f"{acct_url}/payment", data={"_csrf": t, "kind": "Payment", "amount": due, "mode": "Card"})
    assert "Billing clearance given" in client.post(f"{acct_url}/clear", data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    assert "discharge summary is not verified" in client.post(f"/adt/admission/{aid}/discharge", data={"_csrf": t},
                                                              follow_redirects=True).get_data(as_text=True)
    verify_summary_for_test(client, aid)
    r = client.post(f"/adt/admission/{aid}/discharge", data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    assert "discharged; ICU · ICU-1 goes to housekeeping for cleaning" in r
    with app.app_context():
        db = get_db()
        assert [tuple(x) for x in db.execute("""SELECT b.bed_no, c.reason FROM bed_cleaning c JOIN ip_beds b ON b.id = c.bed_id
                                               WHERE c.admission_id = ? ORDER BY c.id""", (aid,))] ==             [("202", "Transfer"), ("ICU-1", "Discharge")]
        assert db.execute("SELECT status FROM encounters WHERE id = ?", (ipe,)).fetchone()[0] == "Closed"
        assert db.execute("SELECT COUNT(*) FROM bed_stays WHERE to_at IS NULL").fetchone()[0] == 0
    assert "Available" in client.get("/adt/beds").get_data(as_text=True)
    # a second admission made in error is cancelled: the bed is free, nothing charged
    t = token(client, f"/adt/admit?pid={pid}")
    client.post("/adt/admit", data={"_csrf": t, "pid": pid, "doctor_id": doc, "admission_type": "Emergency", "reason": "Test",
                                    "payer_type": "Self pay", "bed_id": bed["M-01"], "mode": "Cash"})
    with app.app_context():
        aid2, ipe2 = get_db().execute("SELECT id, encounter_id FROM admissions ORDER BY id DESC").fetchone()
    # the front office can't close or cancel an admission
    assert "managed in ADT" in client.post(f"/encounters/{ipe2}/close", data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    r = client.post(f"/adt/admission/{aid2}/cancel", data={"_csrf": t, "reason": "Wrong patient"}, follow_redirects=True).get_data(as_text=True)
    assert "cancelled; the bed is free" in r
    with app.app_context():
        assert get_db().execute("SELECT status FROM encounters WHERE id = ?", (ipe2,)).fetchone()[0] == "Cancelled"
    # privileges: IP Billing view only cannot clear; ADT menus need their privileges
    make_user(client, app, "ivy", ["ip_billing:view", "adt_inpatients:view"])
    relogin(client, "ivy")
    assert client.get(acct_url).status_code == 200 and client.get("/adt/requests").status_code == 403
    t = token(client, acct_url)
    assert client.post(f"{acct_url}/clear", data={"_csrf": t}).status_code == 403
    assert client.post(f"/adt/admission/{aid}/transfer", data={"_csrf": t}).status_code == 403


def test_consultation_template_note_saved_with_the_entry(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        pid = get_db().execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
    tid = make_form_template(app, "Chest Exam", heads=[{"heading": "Examination", "layout": [
        row({"id": "cxm001", "type": "input", "label": "Air entry", "required": True},
            {"id": "cxm002", "type": "input", "label": "Added sounds"})]}])
    other = make_form_template(app, "ER exam", visit_type="ER",
                               heads=[{"heading": "X", "layout": [row({"id": "cxm003", "type": "input", "label": "X"})]}])
    chart_url = f"/emr/patient/{pid}?eid={eid}&tab=consultation"
    chart = client.get(chart_url).get_data(as_text=True)
    assert 'class="cn-template"' in chart and "Chest Exam" in chart and "ER exam" not in chart
    assert 'class="tabs"' not in chart and 'data-tip="Notes (0)"' in chart  # the rail replaces the tab row
    form = client.get(f"/emr/encounter/{eid}/note-form?template_id={tid}").get_data(as_text=True)
    assert "Examination" in form and 'name="v_cxm001"' in form
    assert client.get(f"/emr/encounter/{eid}/note-form?template_id={other}").status_code == 404
    t = token(client, chart_url)
    base = {"_csrf": t, "entry": "1", "notes": "Free text too", "note_template_id": tid}
    r = client.post(f"/emr/encounter/{eid}/notes", data={**base, "v_cxm002": "Crackles"}, follow_redirects=True)
    assert "required: Air entry (Examination)" in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM clinical_notes WHERE encounter_id = ?", (eid,)).fetchone()[0] == 0
        assert db.execute("SELECT notes FROM encounters WHERE id = ?", (eid,)).fetchone()[0] is None  # nothing saved
    r = client.post(f"/emr/encounter/{eid}/notes", data={**base, "v_cxm001": "Reduced right base",
                                                         "v_cxm002": "Crackles"}, follow_redirects=True)
    assert "Consultation saved with the Chest Exam note." in r.get_data(as_text=True)
    r = client.post(f"/emr/encounter/{eid}/notes", data={**base})  # template chosen but left empty: no note
    with app.app_context():
        db = get_db()
        notes = db.execute("SELECT * FROM clinical_notes WHERE encounter_id = ?", (eid,)).fetchall()
        assert len(notes) == 1 and _json.loads(notes[0]["vals"]) == {"cxm001": "Reduced right base", "cxm002": "Crackles"}
        assert db.execute("SELECT notes FROM encounters WHERE id = ?", (eid,)).fetchone()[0] == "Free text too"
    chart = client.get(chart_url).get_data(as_text=True)
    assert 'class="cn-chip"' in chart and 'data-tip="Notes (1)"' in chart


def test_emr_entry_steps_consultation_orders_medicines_completed(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        db = get_db()
        pid = db.execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
        svc = db.execute("SELECT id FROM services WHERE code = 'L001'").fetchone()[0]
    chart = f"/emr/patient/{pid}?eid={eid}"
    html = client.get(chart + "&tab=consultation").get_data(as_text=True)
    assert 'class="emr-flow"' in html and "Save &amp; next: Service orders" in html
    t = token(client, chart)
    # 1. consultation saved → the service orders step
    r = client.post(f"/emr/encounter/{eid}/notes", data={"_csrf": t, "entry": "1", "notes": "Seen"})
    assert r.headers["Location"].endswith("tab=orders")
    html = client.get(chart + "&tab=orders").get_data(as_text=True)
    assert "Save &amp; next: Medicines" in html and "EMR ✓" not in html
    # 2. orders are optional; what is in the basket is placed, then the medicines step
    r = client.post(f"/emr/orders/encounter/{eid}", data={"_csrf": t, "svc_id": svc, "svc_qty": "1",
                                                          "svc_priority": "Routine", "svc_note": "", "then": "medications"})
    assert r.headers["Location"].endswith("tab=medications")
    assert "Save &amp; complete EMR" in client.get(chart + "&tab=medications").get_data(as_text=True)
    # 3. a medicine still in the form is added, then the EMR note is completed
    r = client.post(f"/emr/patient/{pid}/medications", data={"_csrf": t, "eid": eid, "drug": "Vitamin D3 drops",
                                                             "complete": "1"}, follow_redirects=True)
    page = r.get_data(as_text=True)
    assert "EMR note completed." in page and "EMR ✓" in page and "Previous visits" in page  # back on Patient view
    with app.app_context():
        e = get_db().execute("SELECT status, emr_completed_at, emr_completed_by FROM encounters WHERE id = ?",
                             (eid,)).fetchone()
    assert e["emr_completed_at"] and e["emr_completed_by"] and e["status"] == "Open"  # the visit itself stays open
    assert "EMR completed" in client.get("/emr/?tab=checkedin").get_data(as_text=True)
    # without a medicine: completed straight from the medicines step
    eid2 = enc_id(check_in(client, 2))
    with app.app_context():
        pid2 = get_db().execute("SELECT patient_id FROM encounters WHERE id = ?", (eid2,)).fetchone()[0]
    r = client.post(f"/emr/encounter/{eid2}/complete", data={"_csrf": t})
    assert r.headers["Location"].endswith("tab=overview")
    with app.app_context():
        assert get_db().execute("SELECT emr_completed_at FROM encounters WHERE id = ?", (eid2,)).fetchone()[0]
    assert pid2
    # Consultation offers both: Save & next (default, first in the form) or Save & complete EMR straight away
    html = client.get(f"/emr/patient/{pid2}?eid={eid2}&tab=consultation").get_data(as_text=True)
    assert html.index("Save &amp; next: Service orders") < html.index("✓ Save &amp; complete EMR")
    eid3 = enc_id(check_in(client, 3))
    with app.app_context():
        pid3 = get_db().execute("SELECT patient_id FROM encounters WHERE id = ?", (eid3,)).fetchone()[0]
    r = client.post(f"/emr/encounter/{eid3}/notes", data={"_csrf": t, "entry": "1", "notes": "Review", "complete": "1"})
    assert r.headers["Location"].endswith("tab=overview")
    assert "Consultation saved and the EMR note completed." in client.get(r.headers["Location"]).get_data(as_text=True)
    with app.app_context():
        e3 = get_db().execute("SELECT status, emr_completed_at FROM encounters WHERE id = ?", (eid3,)).fetchone()
    assert e3["emr_completed_at"] and e3["status"] == "Open" and pid3


def admit_for_test(client, app, appt=1):
    """Check in, then admit straight to General Ward M-01 (F-01 for a woman; no deposit). Returns (pid, ip encounter
    id, admission)."""
    eid = enc_id(check_in(client, appt))
    with app.app_context():
        db = get_db()
        e = db.execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone()
        female = db.execute("SELECT gender FROM patients WHERE id = ?", (e["patient_id"],)).fetchone()[0] == "Female"
        bed = db.execute("SELECT id FROM ip_beds WHERE bed_no = ?", ("F-01" if female else "M-01",)).fetchone()[0]
    t = token(client, f"/adt/admit?pid={e['patient_id']}")
    client.post("/adt/admit", data={"_csrf": t, "pid": e["patient_id"], "doctor_id": e["doctor_id"],
                                    "admission_type": "Emergency", "reason": "Cellulitis", "payer_type": "Self pay",
                                    "bed_id": bed, "deposit": "0", "mode": "Cash"})
    with app.app_context():
        a = get_db().execute("SELECT * FROM admissions WHERE patient_id = ?", (e["patient_id"],)).fetchone()
    assert a is not None
    client.post(f"/nursing/admission/{a['id']}/arrived", data={"_csrf": t})
    return e["patient_id"], a["encounter_id"], a


def test_inpatient_round_notes_and_medicine_orders_on_the_ip_account(client, app):
    login(client)
    pid, ipe, a = admit_for_test(client, app)
    st, tx, dolo = inv_ids(app)
    with app.app_context():
        db = get_db()
        para = db.execute("SELECT id FROM drug_generics WHERE name = 'Paracetamol'").fetchone()[0]
        d500 = db.execute("SELECT id FROM drug_doses WHERE generic_id = ? AND strength = '500 MG'", (para,)).fetchone()[0]
        nil = db.execute("SELECT id FROM tax_groups WHERE name LIKE 'Nil%'").fetchone()[0]
        rn = db.execute("SELECT * FROM form_templates WHERE name = 'Daily Round Note'").fetchone()
        rn_head = db.execute("SELECT layout FROM form_headings WHERE template_id = ? ORDER BY sort_order",
                             (rn["id"],)).fetchall()
    assert rn["visit_type"] == "IP" and rn["template_type"] == "doctor"
    req = {}
    for h in rn_head:
        for row in _json.loads(h["layout"]):
            for el in row.get("cols", []):
                if el.get("required"):
                    req[el["label"]] = f"v_{el['id']}"
    chart = f"/emr/patient/{pid}?eid={ipe}"
    # the round note: template only (no free text), the Daily Round Note preselected
    html = client.get(chart + "&tab=consultation").get_data(as_text=True)
    assert "Daily round" in html and "Round note" in html and 'name="notes"' not in html
    assert f'<option value="{rn["id"]}" selected>Daily Round Note' in html and "data-autoload" in html
    assert "Save &amp; complete today&#39;s round" in html or "Save &amp; complete today's round" in html
    t = token(client, chart)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE encounters SET notes = 'Admitted with cellulitis' WHERE id = ?", (ipe,))
        db.commit()
    r = client.post(f"/emr/encounter/{ipe}/notes", data={"_csrf": t, "entry": "1", "note_template_id": rn["id"],
                                                         req["Overnight events and complaints"]: "Afebrile, pain less",
                                                         req["Progress"]: "Improving"})
    assert r.headers["Location"].endswith("tab=orders")
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT notes FROM encounters WHERE id = ?", (ipe,)).fetchone()[0] == "Admitted with cellulitis"
        assert db.execute("SELECT template_name FROM clinical_notes WHERE encounter_id = ?", (ipe,)).fetchone()[0] == \
            "Daily Round Note"
    assert 'class="cn-chip"' in client.get(chart + "&tab=consultation").get_data(as_text=True)
    assert "Pending" in client.get("/emr/?view=ip").get_data(as_text=True)
    # the doctor prescribes: the order goes to the Inpatient Panel, not the OP panel
    t = token(client, chart + "&tab=medications")
    client.post(f"/emr/patient/{pid}/medications", data={"_csrf": t, "eid": ipe, "generic_id": para, "dose_id": d500,
                                                         "item_id": dolo, "dose": "1 tablet", "route": "Oral",
                                                         "frequency": "TDS (three times daily)", "duration": "2 days",
                                                         "complete": "1"})
    assert "Round ✓ today" in client.get(chart).get_data(as_text=True)
    assert "✓ " in client.get("/emr/?view=ip").get_data(as_text=True)
    with app.app_context():
        m = get_db().execute("SELECT * FROM medications WHERE encounter_id = ?", (ipe,)).fetchone()
    assert m["dispense_status"] == "Pending"
    assert f"/pharmacy/encounter/{ipe}" not in client.get("/pharmacy/?q=" + str(pid)).get_data(as_text=True)
    assert client.get(f"/pharmacy/encounter/{ipe}").headers["Location"].endswith(f"/pharmacy/ip/admission/{ipe}")
    panel = client.get("/pharmacy/ip/").get_data(as_text=True)
    assert "Medicine orders of admitted patients" in panel and f"/pharmacy/ip/admission/{ipe}" in panel and "M-01" in panel
    page = client.get(f"/pharmacy/ip/admission/{ipe}").get_data(as_text=True)
    assert "Issue &amp; charge to the IP account" in page and "Dolo 500 Tablet" in page
    # issued from the IP store onto the IP account (no pharmacy invoice)
    ips = st["Inpatient Pharmacy Store"]
    t = token(client, "/stock/entries/new")
    client.post("/stock/entries/new", data={"_csrf": t, "store_id": ips, "item_id": [dolo], "batch_no": ["W1"],
                                            "expiry_date": ["2032-01-31"], "qty": ["20"], "cost": ["0.5"],
                                            "sale_price": ["2"], "tax_group_id": [nil]})
    disp = f"/pharmacy/ip/admission/{ipe}"
    t = token(client, disp)
    r = client.post(disp, data={"_csrf": t, "med_id": m["id"], f"item_{m['id']}": dolo, f"qty_{m['id']}": "6"},
                    follow_redirects=True).get_data(as_text=True)
    assert "charged to the IP account IPB" in r and "Issued onto the IP account" in r
    with app.app_context():
        db = get_db()
        m2 = db.execute("SELECT * FROM medications WHERE id = ?", (m["id"],)).fetchone()
        line = db.execute("SELECT * FROM bill_items WHERE medication_id = ?", (m["id"],)).fetchone()
        assert m2["dispense_status"] == "Dispensed" and m2["bill_id"] == a["bill_id"] == line["bill_id"]
        assert line["amount"] == 12 and db.execute("SELECT net FROM bills WHERE id = ?", (a["bill_id"],)).fetchone()[0] == 12
        assert db.execute("SELECT qty FROM stock_batches WHERE store_id = ? AND batch_no = 'W1'", (ips,)).fetchone()[0] == 14
        assert db.execute("SELECT COUNT(*) FROM bills WHERE bill_type = 'Pharmacy'").fetchone()[0] == 0
    assert "Dolo 500 Tablet" in client.get(f"/ip-billing/{a['id']}").get_data(as_text=True)
    # returned from the ward: stock back, off the account, the order pending again
    r = client.post(f"/pharmacy/ip/line/{line['id']}/return", data={"_csrf": t, "reason": "Stopped by doctor"},
                    follow_redirects=True).get_data(as_text=True)
    assert "returned to stock" in r
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT qty FROM stock_batches WHERE store_id = ? AND batch_no = 'W1'", (ips,)).fetchone()[0] == 20
        assert db.execute("SELECT net FROM bills WHERE id = ?", (a["bill_id"],)).fetchone()[0] == 0
        assert db.execute("SELECT dispense_status FROM medications WHERE id = ?", (m["id"],)).fetchone()[0] == "Pending"
    # items issued by hand to an admitted patient also go onto the IP account
    r = client.post(f"/pharmacy/ip/patient/{pid}", data={"_csrf": t, "item_id": [dolo], "qty": ["2"]},
                    follow_redirects=True).get_data(as_text=True)
    assert "charged to the IP account" in r
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT net FROM bills WHERE id = ?", (a["bill_id"],)).fetchone()[0] == 4
        # after the final bill nothing more is issued
        db.execute("UPDATE admissions SET final_at = datetime('now') WHERE id = ?", (a["id"],))
        db.commit()
    r = client.post(disp, data={"_csrf": t, "med_id": m["id"], f"item_{m['id']}": dolo, f"qty_{m['id']}": "1"},
                    follow_redirects=True).get_data(as_text=True)
    assert "The final bill is prepared" in r
    with app.app_context():
        assert get_db().execute("SELECT dispense_status FROM medications WHERE id = ?", (m["id"],)).fetchone()[0] == "Pending"


def test_admission_request_with_admission_orders(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    st, tx, dolo = inv_ids(app)
    with app.app_context():
        db = get_db()
        e = db.execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone()
        pid, doc = e["patient_id"], e["doctor_id"]
        bed = db.execute("SELECT id FROM ip_beds WHERE bed_no = 'M-01'").fetchone()[0]
        cbc = db.execute("SELECT id FROM services WHERE code = 'L001'").fetchone()[0]
        xray = db.execute("SELECT id FROM services WHERE code = 'R001'").fetchone()[0]
        para = db.execute("SELECT id FROM drug_generics WHERE name = 'Paracetamol'").fetchone()[0]
        d500 = db.execute("SELECT id FROM drug_doses WHERE generic_id = ? AND strength = '500 MG'", (para,)).fetchone()[0]
    chart = f"/emr/patient/{pid}?eid={eid}"
    t = token(client, chart)
    r = client.post(f"/emr/ip/encounter/{eid}/request", data={"_csrf": t, "doctor_id": doc, "priority": "Routine",
                                                             "reason": "Cellulitis leg"})
    with app.app_context():
        rid = get_db().execute("SELECT id FROM admission_requests").fetchone()[0]
    page = f"/emr/ip/request/{rid}/orders"
    assert r.headers["Location"].endswith(page)
    html = client.get(page).get_data(as_text=True)
    assert "Services after admission" in html and "Medicines after admission" in html and "No admission orders yet" in html
    t = token(client, page)
    client.post(f"/emr/ip/request/{rid}/services", data={"_csrf": t, "svc_id": [cbc, xray], "svc_qty": ["1", "1"],
                                                       "svc_priority": ["Routine", "Urgent"], "svc_note": ["Baseline", ""]})
    # the same service again is not added twice
    client.post(f"/emr/ip/request/{rid}/services", data={"_csrf": t, "svc_id": [cbc], "svc_qty": ["1"],
                                                       "svc_priority": ["Routine"], "svc_note": [""]})
    rx = {"_csrf": t, "generic_id": para, "dose_id": d500, "item_id": dolo, "dose": "1 tablet", "route": "Oral",
          "frequency": "TDS (three times daily)", "duration": "3 days"}
    client.post(f"/emr/ip/request/{rid}/medicine", data=rx)
    client.post(f"/emr/ip/request/{rid}/medicine", data={**rx, "generic_id": para, "duration": "5 days"})
    with app.app_context():
        db = get_db()
        rows = db.execute("SELECT * FROM admission_request_orders WHERE request_id = ? ORDER BY id", (rid,)).fetchall()
    assert [r["kind"] for r in rows] == ["service", "service", "medicine", "medicine"]
    # one medicine removed again
    client.post(f"/emr/ip/request/order/{rows[3]['id']}/remove", data={"_csrf": t})
    html = client.get(page).get_data(as_text=True)
    assert "Complete Blood Count" in html and "Waiting to be placed <span class=\"count muted\">(3)" in html
    assert "admission orders: 2 services, 1 medicine" in client.get(chart).get_data(as_text=True)
    assert "Admission orders: 2 services, 1 medicine" in client.get("/adt/requests").get_data(as_text=True)
    # ADT admits directly (no request chosen): the waiting request is taken up with its orders
    admit_page = client.get(f"/adt/admit?pid={pid}").get_data(as_text=True)
    assert "Admission orders from" in admit_page and "Complete Blood Count" in admit_page
    t = token(client, f"/adt/admit?pid={pid}")
    r = client.post("/adt/admit", data={"_csrf": t, "pid": pid, "doctor_id": doc, "admission_type": "Emergency",
                                        "reason": "Cellulitis", "payer_type": "Self pay", "bed_id": bed,
                                        "deposit": "0", "mode": "Cash"}, follow_redirects=True).get_data(as_text=True)
    assert "3 admission orders wait for the ward nurse" in r
    with app.app_context():
        db = get_db()
        a = db.execute("SELECT a.*, w.station_id FROM admissions a JOIN bed_stays s ON s.admission_id = a.id "
                       "JOIN ip_beds b ON b.id = s.bed_id JOIN ip_wards w ON w.id = b.ward_id WHERE a.patient_id = ?",
                       (pid,)).fetchone()
        assert db.execute("SELECT status FROM admission_requests WHERE id = ?", (rid,)).fetchone()[0] == "Admitted"
        # nothing is placed before the nurse executes the orders
        assert db.execute("SELECT COUNT(*) FROM service_orders WHERE encounter_id = ?", (a["encounter_id"],)).fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM medications WHERE encounter_id = ?", (a["encounter_id"],)).fetchone()[0] == 0
    nurse = client.get(f"/nursing/?view=ip&station_id={a['station_id']}").get_data(as_text=True)
    assert "Mark arrived in bed" in nurse and "adm-orders-" not in nurse
    t = token(client, "/nursing/?view=ip")
    # orders can't be executed before the patient arrived
    r = client.post(f"/nursing/admission/{a['id']}/orders", data={"_csrf": t, "order_id": [rows[0]["id"]]},
                    follow_redirects=True).get_data(as_text=True)
    assert "Mark the patient arrived in the bed first" in r
    r = client.post(f"/nursing/admission/{a['id']}/arrived", data={"_csrf": t})
    assert r.headers["Location"].endswith(f"orders={a['id']}")
    nurse = client.get(r.headers["Location"]).get_data(as_text=True)
    assert f'id="adm-orders-{a["id"]}"' in nurse and "data-autoopen" in nurse and "Admission orders (3)" in nurse
    assert "Complete Blood Count" in nurse and "Mark executed" in nurse
    # the nurse executes the service first, the medicine later
    r = client.post(f"/nursing/admission/{a['id']}/orders", data={"_csrf": t, "order_id": [rows[0]["id"], rows[1]["id"]]},
                    follow_redirects=True).get_data(as_text=True)
    assert "2 services placed" in r and "Admission orders (1)" in r
    with app.app_context():
        db = get_db()
        so = db.execute("SELECT * FROM service_orders WHERE encounter_id = ?", (a["encounter_id"],)).fetchall()
        assert [o["service_id"] for o in so] == [cbc, xray] and {o["bill_id"] for o in so} == {a["bill_id"]}
        assert db.execute("SELECT net FROM bills WHERE id = ?", (a["bill_id"],)).fetchone()[0] == 600
        assert db.execute("SELECT executed_by FROM admission_request_orders WHERE id = ?", (rows[0]["id"],)).fetchone()[0]
    assert "Complete Blood Count" in client.get("/lab/collection").get_data(as_text=True)  # waiting for sample collection
    assert "X-Ray Chest PA" in client.get("/radiology/").get_data(as_text=True)  # to acknowledge
    client.post(f"/nursing/admission/{a['id']}/orders", data={"_csrf": t, "order_id": [rows[2]["id"]]})
    with app.app_context():
        db = get_db()
        m = db.execute("SELECT * FROM medications WHERE encounter_id = ?", (a["encounter_id"],)).fetchall()
        assert len(m) == 1 and m[0]["dispense_status"] == "Pending" and m[0]["duration"] == "3 days"
        st_ = {r["kind"]: r["status"] for r in db.execute(
            "SELECT kind, status FROM admission_request_orders WHERE request_id = ? AND status != 'Removed'", (rid,))}
        assert st_ == {"service": "Placed", "medicine": "Placed"}
    assert "Admission orders (" not in client.get("/nursing/?view=ip").get_data(as_text=True)
    assert f"/pharmacy/ip/admission/{a['encounter_id']}" in client.get("/pharmacy/ip/").get_data(as_text=True)
    assert "Executed by the nurse" in client.get(page).get_data(as_text=True)


def test_bed_master_hierarchy(client, app):
    login(client)
    with app.app_context():
        db = get_db()
        cat = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM ip_bed_categories")}
    page = client.get("/master/ip/").get_data(as_text=True)
    for text in ("Main Building", "2nd floor", "Nursing Station 3 – Rooms", "Room 201", "dual occupancy", "201-A", "ICU-1"):
        assert text in page, text
    t = token(client, "/master/ip/buildings")
    client.post("/master/ip/buildings", data={"_csrf": t, "what": "building", "name": "Block B", "active": "1"})
    with app.app_context():
        bid = get_db().execute("SELECT id FROM ip_buildings WHERE name = 'Block B'").fetchone()[0]
    client.post("/master/ip/buildings", data={"_csrf": t, "what": "floor", "building_id": bid, "name": "3rd floor",
                                              "sort_order": "3", "active": "1"})
    with app.app_context():
        fid = get_db().execute("SELECT id FROM ip_floors WHERE name = '3rd floor'").fetchone()[0]
    # a nursing station needs its floor
    r = client.post("/master/ip/stations", data={"_csrf": t, "name": "NS 4", "active": "1"}, follow_redirects=True)
    assert "Choose the building and floor" in r.get_data(as_text=True)
    client.post("/master/ip/stations", data={"_csrf": t, "name": "NS 4", "floor_id": fid, "active": "1"})
    with app.app_context():
        sid = get_db().execute("SELECT id FROM ip_stations WHERE name = 'NS 4'").fetchone()[0]
    # unit / ward: beds straight in it
    client.post("/master/ip/wards", data={"_csrf": t, "name": "HDU", "station_id": sid, "active": "1"})
    with app.app_context():
        wid = get_db().execute("SELECT id FROM ip_wards WHERE name = 'HDU'").fetchone()[0]
    client.post("/master/ip/beds", data={"_csrf": t, "loc": f"w{wid}", "bed_no": "H-1, H-2", "category_id": cat["ICU"],
                                         "active": "1"})
    # a triple room gets its three beds at once; no fourth bed fits
    client.post("/master/ip/rooms", data={"_csrf": t, "station_id": sid, "room_no": "301", "occupancy": "Triple",
                                          "category_id": cat["Semi-private Room"], "active": "1"})
    with app.app_context():
        db = get_db()
        room = db.execute("SELECT * FROM ip_rooms WHERE room_no = '301'").fetchone()
        assert room["capacity"] == 3
        assert [r[0] for r in db.execute("SELECT bed_no FROM ip_beds WHERE room_id = ? ORDER BY bed_no", (room["id"],))] == \
            ["301-A", "301-B", "301-C"]
    r = client.post("/master/ip/beds", data={"_csrf": t, "loc": f"r{room['id']}", "bed_no": "301-D",
                                             "category_id": cat["Semi-private Room"], "active": "1"}, follow_redirects=True)
    assert "triple occupancy (3 beds) and has 3 already" in r.get_data(as_text=True)
    # bed numbers are unique within the nursing station
    r = client.post("/master/ip/beds", data={"_csrf": t, "loc": f"w{wid}", "bed_no": "301-A", "category_id": cat["ICU"],
                                             "active": "1"}, follow_redirects=True)
    assert "Bed 301-A is already in this nursing station" in r.get_data(as_text=True)
    page = client.get("/master/ip/").get_data(as_text=True)
    assert "Block B" in page and "3rd floor" in page and "HDU" in page and "Room 301" in page and "301-C" in page
    board = client.get(f"/adt/beds?station_id={sid}").get_data(as_text=True)
    assert "HDU" in board and "Room 301" in board and "triple occupancy" in board and "Block B · 3rd floor" in board
    # the new beds can be admitted to, and the nurse of NS 4 sees the patient
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        db = get_db()
        e = db.execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone()
        bed = db.execute("SELECT id FROM ip_beds WHERE bed_no = '301-B'").fetchone()[0]
    t = token(client, f"/adt/admit?pid={e['patient_id']}")
    r = client.post("/adt/admit", data={"_csrf": t, "pid": e["patient_id"], "doctor_id": e["doctor_id"],
                                        "admission_type": "Planned", "reason": "Observation", "payer_type": "Self pay",
                                        "bed_id": bed, "deposit": "5000", "mode": "Cash"}, follow_redirects=True)
    assert "Room 301 · bed 301-B" in r.get_data(as_text=True)
    assert "301-B" in client.get(f"/nursing/?view=ip&station_id={sid}").get_data(as_text=True)
    # an occupied room can't be made inactive
    r = client.post(f"/master/ip/rooms/{room['id']}", data={"_csrf": t, "station_id": sid, "room_no": "301",
                                                            "occupancy": "Triple"}, follow_redirects=True)
    assert "Patients are admitted in this room" in r.get_data(as_text=True)


def test_bed_hierarchy_upgrade_of_old_setup(app):
    from hms.ipd import upgrade_bed_hierarchy
    with app.app_context():
        db = get_db()
        # the setup as it was: wards with a floor text, room numbers on beds, no buildings / rooms
        db.execute("UPDATE ip_stations SET floor_id = NULL")
        db.execute("DELETE FROM ip_floors")
        db.execute("DELETE FROM ip_buildings")
        st = db.execute("SELECT id FROM ip_stations WHERE code = 'NS1'").fetchone()[0]
        cat = db.execute("SELECT id FROM ip_bed_categories WHERE name = 'Semi-private Room'").fetchone()[0]
        db.execute("UPDATE ip_wards SET floor = '1st floor' WHERE station_id = ?", (st,))
        wid = db.execute("INSERT INTO ip_wards (name, station_id, floor) VALUES ('Old Rooms', ?, '1st floor')", (st,)).lastrowid
        for bed_no, room in (("501-A", "501"), ("501-B", "501"), ("502", "502")):
            db.execute("INSERT INTO ip_beds (ward_id, bed_no, room_no, category_id) VALUES (?, ?, ?, ?)", (wid, bed_no, room, cat))
        upgrade_bed_hierarchy(db)
        assert db.execute("SELECT name FROM ip_buildings").fetchall()[0][0] == "Main Building"
        fl = db.execute("SELECT f.name FROM ip_stations s JOIN ip_floors f ON f.id = s.floor_id WHERE s.id = ?", (st,)).fetchone()
        assert fl[0] == "1st floor"
        assert db.execute("SELECT COUNT(*) FROM ip_stations WHERE floor_id IS NULL").fetchone()[0] == 0
        rooms = {r["room_no"]: r for r in db.execute("SELECT * FROM ip_rooms WHERE station_id = ?", (st,))}
        assert rooms["501"]["occupancy"] == "Dual" and rooms["502"]["occupancy"] == "Single"
        b = db.execute("SELECT * FROM ip_beds WHERE bed_no = '501-B'").fetchone()
        assert b["room_id"] == rooms["501"]["id"] and b["ward_id"] is None and b["room_no"] is None
        assert db.execute("SELECT active FROM ip_wards WHERE id = ?", (wid,)).fetchone()[0] == 0


def test_admission_slip_and_patient_band(client, app):
    from hms.barcode import PATTERNS, code128_values, code128_svg
    # Code 128 B: start B, data, check symbol (weighted sum mod 103), stop
    assert code128_values("PJJ123C") == [104, 48, 42, 42, 17, 18, 19, 35, 55, 106]
    assert str(code128_svg("MRN1")).count("<rect") == 1 + 3 * 6 + 4  # background, 3 bars per symbol (start, 4 data, check), stop has 4
    assert all(sum(int(p[k]) for k in (0, 2, 4)) % 2 == 0 for p in PATTERNS[:106])
    login(client)
    pid, ipe, a = admit_for_test(client, app)
    t = token(client, f"/emr/patient/{pid}")
    client.post(f"/emr/allergies/patient/{pid}", data={"_csrf": t, "allergen_type": "Food", "allergen": "Peanuts",
                                                       "reaction": "Hives", "severity": "Severe"})
    view = client.get(f"/adt/admission/{a['id']}").get_data(as_text=True)
    assert "Admission slip" in view and "Patient band" in view
    slip = client.get(f"/adt/admission/{a['id']}/slip").get_data(as_text=True)
    with app.app_context():
        db = get_db()
        p = db.execute("SELECT * FROM patients WHERE id = ?", (pid,)).fetchone()
        enc = db.execute("SELECT encounter_no FROM encounters WHERE id = ?", (ipe,)).fetchone()[0]
    for text in (p["full_name"], p["mrn"], enc, "M-01", "Male Ward", "Nursing Station 1", "1st floor", "Cellulitis",
                 "ALLERGIES: Peanuts (food): Hives (Severe)", "Deposit received", "Admitting officer"):
        assert text in slip, text
    band = client.get(f"/adt/admission/{a['id']}/band?size=infant&copies=2").get_data(as_text=True)
    assert band.count('<div class="band">') == 2 and "152mm 19mm" in band
    assert f'aria-label="Barcode {p["mrn"]}"' in band and "ALLERGY: Peanuts" in band and "M-01" in band
    assert "254mm 25mm" in client.get(f"/adt/admission/{a['id']}/band").get_data(as_text=True)
    with app.app_context():
        acts = [r[0] for r in get_db().execute("SELECT action FROM audit_log WHERE entity = 'admission' AND entity_id = ?",
                                               (a["id"],))]
    assert "print_slip" in acts and acts.count("print_band") == 2
    # printing needs the print privilege
    make_user(client, app, "adtclerk", ["adt_inpatients:view"])
    relogin(client, "adtclerk")
    assert "Admission slip" not in client.get(f"/adt/admission/{a['id']}").get_data(as_text=True)
    assert client.get(f"/adt/admission/{a['id']}/slip").status_code in (302, 403)


def test_adt_dashboard_and_daily_census(client, app):
    from datetime import date, timedelta
    login(client)
    today = date.today().isoformat()
    yday = (date.today() - timedelta(days=1)).isoformat()
    # B: admitted yesterday to M-01 (station NS1), discharged today 00:30
    pid_b, ipe_b, b = admit_for_test(client, app, appt=2)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE bed_stays SET from_at = ?, to_at = ? WHERE admission_id = ?",
                   (f"{yday} 10:00:00", f"{today} 00:30:00", b["id"]))
        db.execute("UPDATE admissions SET admitted_at = ?, status = 'Discharged', discharged_at = ?, discharge_type = 'Normal' "
                   "WHERE id = ?", (f"{yday} 10:00:00", f"{today} 00:30:00", b["id"]))
        db.commit()
        icu = db.execute("SELECT id FROM ip_beds WHERE bed_no = 'ICU-1'").fetchone()[0]
        ns = {r["code"]: r["id"] for r in db.execute("SELECT id, code FROM ip_stations")}
    # A: admitted today to M-01, then moved to ICU-1 (station NS2)
    pid_a, ipe_a, a = admit_for_test(client, app, appt=1)
    t = token(client, f"/adt/admission/{a['id']}")
    client.post(f"/adt/admission/{a['id']}/transfer", data={"_csrf": t, "bed_id": icu, "reason": "Desaturation"})
    with app.app_context():
        from hms.ipd import census
        rows, events, totals = census(get_db(), today)
        by = {r["station"]["code"]: r for r in rows}
        assert (by["NS1"]["opening"], by["NS1"]["admissions"], by["NS1"]["transfers_out"], by["NS1"]["discharges"],
                by["NS1"]["closing"]) == (1, 1, 1, 1, 0)
        assert (by["NS2"]["transfers_in"], by["NS2"]["closing"], by["NS2"]["beds"]) == (1, 1, 4)
        assert by["NS2"]["occupancy"] == 25 and totals["closing"] == 1 and totals["beds"] == 18
        assert len(events["admissions"]) == 1 and len(events["discharges"]) == 1 and len(events["transfers"]) == 1
        rows, events, totals = census(get_db(), yday)
        by = {r["station"]["code"]: r for r in rows}
        assert (by["NS1"]["opening"], by["NS1"]["admissions"], by["NS1"]["closing"]) == (0, 1, 1)
    # the ADT module opens on its dashboard
    home = client.get("/").get_data(as_text=True)
    assert 'href="/adt/dashboard"' in home  # the module tile opens the first menu: the dashboard
    dash = client.get("/adt/").get_data(as_text=True)
    for text in ("ADT Dashboard", "Inpatients / beds", "Waiting for admission", "Discharged today", "Today by nursing station",
                 "Nursing Station 2 – ICU", "Desaturation"):
        assert text in dash, text
    page = client.get(f"/adt/census?date={yday}").get_data(as_text=True)
    assert "Daily Census" in page and "Closing" in page and "Admissions <span class=\"count muted\">(1)" in page
    page = client.get(f"/adt/census?station_id={ns['NS2']}").get_data(as_text=True)
    assert "within the station" not in page and "ICU-1" in page
    assert "Daily census" in client.get(f"/adt/census?date={today}&print=1").get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM audit_log WHERE action = 'print_census'").fetchone()[0] == 1
    # menus: the dashboard and the census need their own privileges
    make_user(client, app, "adtdesk", ["adt_requests:view", "adt_dashboard:view"])
    relogin(client, "adtdesk")
    assert "ADT Dashboard" in client.get("/adt/").get_data(as_text=True)
    assert client.get("/adt/census").status_code == 403


def test_database_uses_wal_and_busy_timeout(app):
    with app.app_context():
        assert get_db().execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert get_db().execute("PRAGMA busy_timeout").fetchone()[0] == 10000


def test_security_headers(client):
    r = client.get("/login")
    h = r.headers
    assert "frame-ancestors 'none'" in h["Content-Security-Policy"]
    assert "object-src 'none'" in h["Content-Security-Policy"]
    assert h["X-Content-Type-Options"] == "nosniff"
    assert h["X-Frame-Options"] == "DENY"
    assert h["Referrer-Policy"] == "same-origin"
    assert h["Cache-Control"] == "no-store"
    assert "Strict-Transport-Security" not in h  # plain HTTP in development
    assert "no-store" not in client.get("/static/style.css").headers.get("Cache-Control", "")


def test_https_mode_secure_cookie_and_hsts(tmp_path):
    app = create_app({"TESTING": True, "DATABASE": str(tmp_path / "s.sqlite"), "SECRET_KEY": "test",
                      "UPLOAD_DIR": str(tmp_path / "up"), "SESSION_COOKIE_SECURE": True})
    with app.app_context():
        init_db(admin_password="admin-pass-123")
    c = app.test_client()
    r = c.get("/login", base_url="https://localhost")
    assert r.headers["Strict-Transport-Security"].startswith("max-age=")
    t = re.search(r'name="_csrf" value="([^"]+)"', r.get_data(as_text=True)).group(1)
    r = c.post("/login", data={"_csrf": t, "username": "admin", "password": "admin-pass-123"},
               base_url="https://localhost")
    cookie = r.headers["Set-Cookie"]
    assert "Secure" in cookie and "HttpOnly" in cookie and "SameSite=Lax" in cookie


def test_login_lockout_after_repeated_failures(app, client):
    for _ in range(5):
        assert "Incorrect username or password" in login(client, pw="wrong").get_data(as_text=True)
    r = login(client)  # right password, but locked
    assert "Too many failed sign-in attempts. Try again in 15 minutes." in r.get_data(as_text=True)
    assert client.get("/patients/").status_code == 302  # still signed out
    # an unknown username locks the same way, so the message reveals nothing
    for _ in range(5):
        login(client, user="nobody", pw="x")
    assert "Too many failed" in login(client, user="nobody", pw="x").get_data(as_text=True)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'login_failed'").fetchone()[0] == 10
        assert db.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'login_failed' AND entity_id = 1"
                          ).fetchone()[0] == 5  # failures for a real account point at it
        # the lock ends 15 minutes after the last failure
        db.execute("UPDATE login_attempts SET at = datetime('now', 'localtime', '-16 minutes')")
        db.commit()
    r = login(client)
    assert r.status_code == 302
    assert client.get("/patients/").status_code == 200


def test_login_success_resets_failure_count(client):
    for _ in range(4):
        login(client, pw="wrong")
    assert login(client).status_code == 302
    client.post("/logout", data={"_csrf": token(client, "/account")})
    for _ in range(4):
        login(client, pw="wrong")
    assert login(client).status_code == 302  # 4 + 4 failures, but a success in between


def test_login_lockout_per_address_and_admin_unlock(app, client):
    app.config["LOGIN_MAX_IP_FAILURES"] = 3
    for name in ("a", "b", "c"):
        login(client, user=name, pw="x")
    assert "Too many failed" in login(client).get_data(as_text=True)
    app.config["LOGIN_MAX_IP_FAILURES"] = 20
    for _ in range(5):
        login(client, pw="wrong")
    assert "Too many failed" in login(client).get_data(as_text=True)
    from hms.auth import clear_failures
    with app.app_context():
        clear_failures(get_db(), "ADMIN")  # what saving a new password does; usernames match case-insensitively
        get_db().commit()
    assert login(client).status_code == 302


def test_server_error_page_and_log_file(tmp_path, monkeypatch):
    app = create_app({"TESTING": True, "PROPAGATE_EXCEPTIONS": False, "DATABASE": str(tmp_path / "l.sqlite"),
                      "SECRET_KEY": "test", "UPLOAD_DIR": str(tmp_path / "up"), "LOG_DIR": str(tmp_path / "logs")})
    with app.app_context():
        init_db(admin_password="admin-pass-123")

    def boom():
        raise RuntimeError("test failure 42")
    app.add_url_rule("/boom", "boom", boom)
    from hms import modules  # a test-only route: classified, or the fail-closed check refuses it
    monkeypatch.setitem(modules.SELF_CHECKED_ENDPOINTS, "boom", "test route")
    c = app.test_client()
    login(c)
    r = c.get("/boom")
    assert r.status_code == 500
    assert "Nothing was saved" in r.get_data(as_text=True)
    assert "RuntimeError" not in r.get_data(as_text=True)  # no technical details for the user
    for h in app.logger.handlers:
        h.flush()
    log = (tmp_path / "logs" / "hms.log").read_text(encoding="utf-8")
    assert "GET /boom user=1" in log and "RuntimeError: test failure 42" in log


def test_every_route_needs_sign_in(app):
    """Default deny: apart from the login page and static files, no URL answers without signing in
    (pages redirect to the sign-in page, script helpers answer 401 JSON)."""
    app.config.update(WTF_CSRF_DISABLED=True, PROPAGATE_EXCEPTIONS=False)
    c = app.test_client()
    reachable = []
    for rule in app.url_map.iter_rules():
        if rule.endpoint in ("static", "auth.login"):
            continue
        url = re.sub(r"<(?:\w+:)?\w+>", "1", rule.rule)
        for method in sorted(rule.methods - {"HEAD", "OPTIONS"}):
            r = c.open(url, method=method)
            if rule.endpoint == "bbeq.fill":  # public donor link: invalid/missing token must 404 (valid token tested below)
                ok = r.status_code == 404
            elif getattr(app.view_functions[rule.endpoint], "json_endpoint", False):  # script helpers: 401 JSON
                ok = r.status_code == 401 and r.is_json and r.json["ok"] is False
            else:
                ok = r.status_code == 302 and "/login" in r.headers.get("Location", "")
            if not ok:
                reachable.append(f"{method} {url} -> {r.status_code}")
    assert reachable == []


def test_backup_db_copy_is_complete_and_restorable(app, tmp_path):
    import os
    import sqlite3
    from hms.db import backup
    up = app.config["UPLOAD_DIR"]
    os.makedirs(up, exist_ok=True)
    with open(os.path.join(up, "scan.pdf"), "wb") as f:
        f.write(b"%PDF-1.4 test")
    with app.app_context():
        live = get_db()
        live.execute("UPDATE patients SET notes = 'written before the backup' WHERE id = 1")
        live.commit()  # sits in the WAL file, not yet in the main file: the backup must still include it
        folder, counts = backup(str(tmp_path / "backups"))
        assert counts["patients"] == live.execute("SELECT COUNT(*) FROM patients").fetchone()[0]
    names = sorted(os.listdir(folder))
    assert names == ["hms.sqlite", "manifest.txt", "uploads"]
    assert os.path.basename(folder).startswith("hms-") and not folder.endswith(".partial")
    assert open(os.path.join(folder, "uploads", "scan.pdf"), "rb").read() == b"%PDF-1.4 test"
    manifest = open(os.path.join(folder, "manifest.txt"), encoding="utf-8").read()
    assert "integrity_check: ok" in manifest and f"patients\t{counts['patients']}" in manifest
    copy = sqlite3.connect(os.path.join(folder, "hms.sqlite"))
    assert copy.execute("PRAGMA journal_mode").fetchone()[0] == "delete"  # one self-contained file
    assert copy.execute("SELECT notes FROM patients WHERE id = 1").fetchone()[0] == "written before the backup"
    copy.close()
    # restore: a new instance started on the copied file works and signs in
    restored = create_app({"TESTING": True, "DATABASE": os.path.join(folder, "hms.sqlite"), "SECRET_KEY": "test",
                           "UPLOAD_DIR": os.path.join(folder, "uploads")})
    c = restored.test_client()
    assert login(c).status_code == 302
    assert c.get("/patients/1").status_code == 200


def test_backup_db_keeps_newest_and_cleans_up_failures(app, tmp_path, monkeypatch):
    import os
    from hms import db as dbmod
    dest = tmp_path / "b"
    for stamp in ("hms-20260101-010101", "hms-20260102-010101", "hms-20260103-010101"):
        os.makedirs(dest / stamp)  # older backups
    os.makedirs(dest / "notes")  # anything else in the folder is left alone
    with app.app_context():
        folder, _ = dbmod.backup(str(dest), keep=2)
        left = sorted(os.listdir(dest))
        assert left == ["hms-20260103-010101", os.path.basename(folder), "notes"]
        # a failed run leaves no partial folder and keeps the existing backups
        import shutil

        def disk_full(*a, **k):
            raise OSError("disk full")
        os.makedirs(app.config["UPLOAD_DIR"], exist_ok=True)
        monkeypatch.setattr(shutil, "copytree", disk_full)  # fails after the database was copied
        with pytest.raises(OSError):
            dbmod.backup(str(dest), keep=2)
        assert sorted(os.listdir(dest)) == left
        monkeypatch.undo()
    # the command reports success
    r = app.test_cli_runner().invoke(args=["backup-db", "--to", str(tmp_path / "cli"), "--keep", "0"])
    assert r.exit_code == 0 and "integrity check ok" in r.output
    assert len(os.listdir(tmp_path / "cli")) == 1


def test_redirect_targets_stay_on_this_site(client):
    from hms.auth import safe_path
    for bad in ("https://evil.example", "//evil.example", "/" + chr(92) + "evil.example", "/" + chr(92) + "/evil.example", "javascript:alert(1)",
                "/ok\r\nLocation: x", "", None, "relative/path"):
        assert safe_path(bad, "/home") == "/home"
    assert safe_path("/patients/?q=a#x", "/home") == "/patients/?q=a#x"
    t = token(client)
    r = client.post("/login?next=/%5Cevil.example", data={"_csrf": t, "username": "admin", "password": "admin-pass-123"})
    assert r.status_code == 302 and r.headers["Location"] == "/"
    client.post("/logout", data={"_csrf": token(client, "/account")})
    t = token(client)
    r = client.post("/login?next=/patients/", data={"_csrf": t, "username": "admin", "password": "admin-pass-123"})
    assert r.headers["Location"] == "/patients/"


def test_password_change_ends_other_sessions(app):
    a, b = app.test_client(), app.test_client()
    login(a)
    login(b)
    assert b.get("/patients/").status_code == 200
    t = token(a, "/account")
    r = a.post("/account", data={"_csrf": t, "current_password": "admin-pass-123",
                                 "new_password": "another-pass-456", "confirm_password": "another-pass-456"})
    assert r.status_code == 302
    assert a.get("/patients/").status_code == 200  # the session that changed it continues
    r = b.get("/patients/")
    assert r.status_code == 302 and "/login" in r.headers["Location"]  # every other session ended


def test_password_rules(client, app):
    login(client)
    t = token(client, "/account")
    for new, msg in (("short-pw", "at least 10 characters"), ("my-admin-password", "must not contain the username")):
        r = client.post("/account", data={"_csrf": t, "current_password": "admin-pass-123", "new_password": new,
                                          "confirm_password": new}, follow_redirects=True)
        assert msg in r.get_data(as_text=True)
    eid = make_employee(client, app, "Rita Short")
    r = make_login(client, eid, "rita", pw="rita-pass-123")
    assert r.status_code == 200 and "must not contain the username" in r.get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT username FROM users WHERE id = ?", (eid,)).fetchone()[0] is None


def test_user_manager_cannot_take_over_more_privileged_logins(client, app):
    login(client)
    boss = make_user(client, app, "boss", privs=("users:view", "users:edit", "patients:view", "billing:view"))
    junior = make_user(client, app, "junior", privs=("patients:view",))
    manager = make_user(client, app, "manager", privs=("users:view", "users:edit", "patients:view"))
    relogin(client, "manager")

    def set_password(uid, username):
        t = token(client, f"/users/{uid}/edit")
        with app.app_context():
            privs = [f"p:{m}:{a}" for m, a in get_db().execute(
                "SELECT menu, action FROM user_privileges WHERE user_id = ?", (uid,))]
        return client.post(f"/users/{uid}/edit", data={"_csrf": t, "username": username, "can_login": "1",
                                                        "password": "taken-over-99", "confirm_password": "taken-over-99",
                                                        **{p: "1" for p in privs}}, follow_redirects=True)
    r = set_password(boss, "boss")
    assert "whose privileges you hold yourself" in r.get_data(as_text=True)
    other = app.test_client()
    assert login(other, "boss", "taken-over-99").status_code == 200  # still the old password: sign-in refused
    r = set_password(junior, "junior")
    assert "saved" in r.get_data(as_text=True)
    assert login(app.test_client(), "junior", "taken-over-99").status_code == 302


def test_csrf_token_with_unusual_characters_is_refused_cleanly(client):
    login(client)
    r = client.post("/patients/new", data={"_csrf": "ünïcode-tøken", "first_name": "A"})
    assert r.status_code == 400


def test_lockout_uses_client_address_behind_a_proxy(tmp_path):
    app = create_app({"TESTING": True, "DATABASE": str(tmp_path / "p.sqlite"), "SECRET_KEY": "test",
                      "UPLOAD_DIR": str(tmp_path / "up"), "PROXY_COUNT": 1, "LOGIN_MAX_IP_FAILURES": 3})
    with app.app_context():
        init_db(admin_password="admin-pass-123")
    c = app.test_client()
    for name in ("a", "b", "c"):  # three failures from one browser behind the proxy
        t = token(c)
        c.post("/login", data={"_csrf": t, "username": name, "password": "x"},
               headers={"X-Forwarded-For": "10.0.0.5"})
    t = token(c)
    r = c.post("/login", data={"_csrf": t, "username": "admin", "password": "admin-pass-123"},
               headers={"X-Forwarded-For": "10.0.0.6"})  # another browser, same proxy
    assert r.status_code == 302
    with app.app_context():
        assert {r[0] for r in get_db().execute("SELECT DISTINCT ip FROM login_attempts")} == {"10.0.0.5", "10.0.0.6"}


def test_init_db_command_never_writes_the_admin_password(tmp_path, monkeypatch):
    import os
    app = create_app({"TESTING": True, "DATABASE": str(tmp_path / "i.sqlite"), "SECRET_KEY": "test",
                      "UPLOAD_DIR": str(tmp_path / "up")})
    runner = app.test_cli_runner()
    monkeypatch.delenv("HMS_ADMIN_PASSWORD", raising=False)
    r = runner.invoke(args=["init-db"], input="short\nshort\n")
    assert r.exit_code != 0 and "at least 10 characters" in r.output
    before = set(os.listdir(app.instance_path))
    r = runner.invoke(args=["init-db"], input="first-setup-pass\nfirst-setup-pass\n")
    assert r.exit_code == 0 and "Admin account created" in r.output
    assert "first-setup-pass" not in r.output.replace("Password for the admin account", "")
    assert set(os.listdir(app.instance_path)) - before == set()  # no file written
    assert login(app.test_client(), "admin", "first-setup-pass").status_code == 302
    r = runner.invoke(args=["init-db"])  # admin exists: no prompt, nothing changes
    assert r.exit_code == 0 and "Admin account created" not in r.output


def test_post_requests_take_the_write_lock_before_reading(app):
    """Two saves must not both read the same 'last number' (MRN, bill no., PO no.) and collide."""
    import sqlite3
    from hms.db import next_mrn
    path = app.config["DATABASE"]
    with app.test_request_context("/patients/new", method="POST"):
        db = get_db()
        assert db.in_transaction  # BEGIN IMMEDIATE already ran
        mrn = next_mrn(db)
        other = sqlite3.connect(path, timeout=0)
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            other.execute("INSERT INTO departments (name) VALUES ('Racing write')")  # a second writer waits
        other.close()
        assert mrn.startswith("MRN")
    with app.test_request_context("/patients/", method="GET"):
        assert not get_db().in_transaction  # reads never lock


def test_non_finite_numbers_are_refused():
    from hms.db import finite_float
    from hms.inventory import num
    from hms.ipd import money
    for bad in ("nan", "NaN", "inf", "-Infinity", "1e999"):
        with pytest.raises(ValueError):
            finite_float(bad)
        assert num(bad) is False and money(bad) is None
    assert finite_float("12.5") == 12.5 and num("1,200") == 1200.0


def assert_bill_invariants(app):
    """Every bill: gross = its items, paid = its payments, net = gross - discount (not below 0), paid <= net."""
    with app.app_context():
        db = get_db()
        for b in db.execute("SELECT * FROM bills"):
            items = db.execute("SELECT COALESCE(SUM(amount), 0) FROM bill_items WHERE bill_id = ?", (b["id"],)).fetchone()[0]
            pays = db.execute("SELECT COALESCE(SUM(amount), 0) FROM payments WHERE bill_id = ?", (b["id"],)).fetchone()[0]
            assert abs(b["gross"] - items) < 0.01 and abs(b["paid"] - pays) < 0.01, dict(b)
            assert abs(b["net"] - max(b["gross"] - b["discount"], 0)) < 0.01, dict(b)
            if b["status"] != "Cancelled":
                assert b["paid"] <= b["net"] + 0.005, dict(b)


def test_bill_amounts_reject_bad_numbers_and_keep_totals_consistent(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    bid = bill_of(app, eid)["id"]
    t = token(client, f"/billing/{bid}")
    for bad in ("nan", "inf", "-5", "abc", ""):
        r = client.post(f"/billing/{bid}/pay", data={"_csrf": t, "amount": bad, "mode": "Cash"}, follow_redirects=True)
        assert r.status_code == 200
        client.post(f"/billing/{bid}/discount", data={"_csrf": t, "discount": bad})
    b = bill_of(app, eid)
    assert b["paid"] == 0 and b["discount"] == 0 and b["status"] == "Unpaid"
    client.post(f"/billing/{bid}/pay", data={"_csrf": t, "amount": "120.50", "mode": "Cash"})
    client.post(f"/billing/{bid}/discount", data={"_csrf": t, "discount": "20"})
    assert_bill_invariants(app)


def test_simultaneous_payments_cannot_overpay_a_bill(client, app):
    """Two cashiers submit the full balance at the same moment: one payment is taken, the other refused."""
    import threading
    login(client)
    eid = enc_id(check_in(client, 1))
    bill = bill_of(app, eid)
    tellers = [app.test_client(), app.test_client()]
    tokens = []
    for c in tellers:
        login(c)
        tokens.append(token(c, f"/billing/{bill['id']}"))
    start, results = threading.Barrier(2), []

    def pay(c, t):
        start.wait()
        results.append(c.post(f"/billing/{bill['id']}/pay",
                              data={"_csrf": t, "amount": str(bill["net"]), "mode": "Cash"}).status_code)
    threads = [threading.Thread(target=pay, args=(c, t)) for c, t in zip(tellers, tokens)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert results == [302, 302]
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM payments WHERE bill_id = ?", (bill["id"],)).fetchone()[0] == 1
    assert bill_of(app, eid)["status"] == "Paid"
    assert_bill_invariants(app)


def test_child_row_indexes_exist_after_migrate_and_are_used(app):
    from hms.db import EXTRA_INDEXES, index_name, migrate

    def indexes(db):
        return {r[0]: r[1] for r in db.execute("SELECT name, sql FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL")}
    with app.app_context():
        db = get_db()
        names = {index_name(t, c) for t, c in EXTRA_INDEXES}
        assert names <= set(indexes(db))  # fresh database
        for name in names:  # an older database without them is upgraded
            db.execute(f"DROP INDEX {name}")
        db.commit()
        migrate()
        before = indexes(db)
        assert names <= set(before)
        migrate()  # running again changes nothing
        assert indexes(db) == before
        plans = {
            "SELECT * FROM po_lines WHERE po_id = 1": "ix_po_lines_po_id",
            "SELECT * FROM service_orders WHERE bill_id = 1": "ix_service_orders_bill_id",
            "SELECT * FROM audit_log WHERE entity = 'bill' AND entity_id = 1": "ix_audit_log_entity_entity_id",
            "SELECT * FROM medications WHERE encounter_id = 1": "ix_medications_encounter_id",
        }
        for sql, name in plans.items():
            plan = " ".join(r[-1] for r in db.execute("EXPLAIN QUERY PLAN " + sql))
            assert name in plan, (sql, plan)


JSON_HELPERS = [  # (url, privilege it needs) for every @json_endpoint view
    ("/appointments/slots?doctor_id=1&date=2030-01-07", "appointments:view"),
    ("/appointments/patient-search?q=ab", "appointments:view"),
    ("/encounters/patient-search?q=ab", "encounters:create"),
    ("/emr/drugs/search?q=par", "emr_patients:view"),
    ("/emr/drugs/generic/1", "emr_patients:view"),
    ("/emr/allergies/patient/1/check?drug=x", "emr_patients:view"),
    ("/emr/icd10?q=a", "emr_patients:view"),
    ("/emr/orders/services?q=a", "emr_patients:view"),
    ("/inventory/api/items?q=pa", "inv_items:view"),
]


def test_json_helpers_answer_errors_with_json(client, app):
    marked = sorted(e for e, f in app.view_functions.items() if getattr(f, "json_endpoint", False))
    assert len(marked) == len(JSON_HELPERS) + 2  # + emr.note_form (fragment), mar.scan_check (POST)
    for url, _ in JSON_HELPERS:  # signed out: 401 JSON, not a redirect to the sign-in page
        r = client.get(url)
        assert r.status_code == 401 and r.is_json and r.json["ok"] is False and "Sign in" in r.json["error"], url
    t_anon = token(client, "/login")
    r_mar = client.post("/nursing/mar/1/scan-check", json={"stage": "Wristband", "wristband_code": "X"},
                        headers={"X-CSRF-Token": t_anon})
    assert r_mar.status_code == 401 and r_mar.is_json and r_mar.json["ok"] is False
    login(client)
    make_user(client, app, "nobody", privs=("patients:view",))  # none of the helpers accept this one
    relogin(client, "nobody")
    for url, _ in JSON_HELPERS:  # signed in without the privilege: 403 JSON
        r = client.get(url)
        assert r.status_code == 403 and r.is_json and r.json == {"ok": False, "error": "You don't have permission to do that."}, url
    t_nb = token(client, "/patients/new")
    r_mar_403 = client.post("/nursing/mar/1/scan-check", json={"stage": "Wristband", "wristband_code": "X"},
                            headers={"X-CSRF-Token": t_nb})
    assert r_mar_403.status_code == 403 and r_mar_403.is_json
    relogin(client, "admin", "admin-pass-123")
    for url, _ in JSON_HELPERS:  # allowed: the data as before
        r = client.get(url)
        assert r.status_code == 200 and r.is_json, url
    r = client.get("/emr/drugs/generic/999999")
    assert r.status_code == 404 and r.json["error"] == "That page or record doesn't exist."
    r = client.get("/emr/allergies/patient/999999/check?drug=x")
    assert r.status_code == 404 and r.is_json
    t_adm = token(client, "/patients/new")
    r_mar_404 = client.post("/nursing/mar/999999/scan-check", json={"stage": "Wristband", "wristband_code": "X"},
                            headers={"X-CSRF-Token": t_adm})
    assert r_mar_404.status_code == 404 and r_mar_404.is_json
    # pages keep their HTML error pages and the sign-in redirect
    assert client.get("/patients/999999").status_code == 404 and not client.get("/patients/999999").is_json
    assert app.test_client().get("/patients/").status_code == 302


def test_rule_error_rolls_back_and_explains(tmp_path, monkeypatch):
    from flask import Blueprint
    from hms.errors import RuleError, json_endpoint
    app = create_app({"TESTING": True, "DATABASE": str(tmp_path / "r.sqlite"), "SECRET_KEY": "test",
                      "UPLOAD_DIR": str(tmp_path / "up")})
    bp = Blueprint("ruletest", __name__)

    @bp.route("/_rule", methods=("POST",))
    def refuse():
        get_db().execute("INSERT INTO departments (name) VALUES ('Half-saved')")  # written, then refused
        raise RuleError("Not enough stock: cancel this return and make a new one.", back="/patients/")

    @bp.route("/_rule.json")
    @json_endpoint
    def refuse_json():
        get_db().execute("INSERT INTO departments (name) VALUES ('Half-saved')")
        raise RuleError("Not enough stock.")

    @bp.route("/_boom.json")
    @json_endpoint
    def boom_json():
        raise RuntimeError("bug")
    app.register_blueprint(bp)
    from hms import modules  # test-only routes: classified, or the fail-closed check refuses them
    for ep in ("ruletest.refuse", "ruletest.refuse_json", "ruletest.boom_json"):
        monkeypatch.setitem(modules.SELF_CHECKED_ENDPOINTS, ep, "test route")
    with app.app_context():
        init_db(admin_password="admin-pass-123")
    c = app.test_client()
    login(c)
    r = c.post("/_rule", data={"_csrf": token(c, "/account")})
    assert r.status_code == 302 and r.headers["Location"] == "/patients/"
    assert "Not enough stock: cancel this return" in c.get("/patients/").get_data(as_text=True)  # flashed
    r = c.get("/_rule.json")
    assert r.status_code == 409 and r.json == {"ok": False, "error": "Not enough stock."}
    with app.app_context():  # nothing of either request was saved
        assert get_db().execute("SELECT COUNT(*) FROM departments WHERE name = 'Half-saved'").fetchone()[0] == 0
    app.config["PROPAGATE_EXCEPTIONS"] = False
    r = c.get("/_boom.json")
    assert r.status_code == 500 and r.json == {"ok": False, "error": "Server error"}


def test_timestamps_are_local_and_old_utc_values_are_converted(app):
    """Plan 0.5: every stored time is local. A database from before the switch has its UTC values converted once."""
    from hms.db import LOCAL_DEFAULT, LOCAL_TIME_COLUMNS, UTC_DEFAULT, audit, migrate

    def schema(db, table):
        return db.execute("SELECT sql FROM sqlite_master WHERE name = ?", (table,)).fetchone()[0]

    def near_now(db, value):  # within two minutes of local now
        return abs(db.execute("SELECT (julianday(?) - julianday('now', 'localtime')) * 1440", (value,)).fetchone()[0]) < 2
    with app.app_context():
        db = get_db()
        for table, _ in LOCAL_TIME_COLUMNS:  # fresh install: local defaults
            assert LOCAL_DEFAULT in schema(db, table) and UTC_DEFAULT not in schema(db, table)
        audit("test", "patient", 1)
        db.commit()
        assert near_now(db, db.execute("SELECT at FROM audit_log ORDER BY id DESC").fetchone()[0])
        # turn this into an old database: UTC defaults and UTC values
        version = db.execute("PRAGMA schema_version").fetchone()[0]
        db.execute("PRAGMA writable_schema = ON")
        db.execute("UPDATE sqlite_master SET sql = replace(sql, ?, ?) WHERE type = 'table'", (LOCAL_DEFAULT, UTC_DEFAULT))
        db.execute(f"PRAGMA schema_version = {version + 1}")
        db.execute("PRAGMA writable_schema = OFF")
        db.commit()
        db.execute("UPDATE patients SET created_at = '2026-03-01 20:00:00', updated_at = '2026-03-02 01:00:00', "
                   "deleted = 1, deleted_at = '2026-03-03 23:30:00' WHERE id = 1")
        from hms.security import drop_triggers
        drop_triggers(db)  # an old database had no audit triggers (phase 46)
        db.execute("UPDATE audit_log SET at = '2026-03-01 08:00:00'")
        db.commit()
        counts = {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t, _ in LOCAL_TIME_COLUMNS}
        expect = {v: db.execute("SELECT datetime(?, 'localtime')", (v,)).fetchone()[0]
                  for v in ("2026-03-01 20:00:00", "2026-03-02 01:00:00", "2026-03-03 23:30:00", "2026-03-01 08:00:00")}
        migrate()
        p = db.execute("SELECT created_at, updated_at, deleted_at FROM patients WHERE id = 1").fetchone()
        assert tuple(p) == (expect["2026-03-01 20:00:00"], expect["2026-03-02 01:00:00"], expect["2026-03-03 23:30:00"])
        assert {r[0] for r in db.execute("SELECT DISTINCT at FROM audit_log")} == {expect["2026-03-01 08:00:00"]}
        for table, _ in LOCAL_TIME_COLUMNS:
            assert LOCAL_DEFAULT in schema(db, table)
            assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == counts[table]  # no rows lost
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        from hms.security import verify
        assert verify(db)["ok"]  # the audit chain was rebuilt over the converted times
        migrate()  # once only: values are not shifted again
        assert db.execute("SELECT created_at FROM patients WHERE id = 1").fetchone()[0] == expect["2026-03-01 20:00:00"]
        db.execute("INSERT INTO login_attempts (username, ok) VALUES ('x', 0)")  # new rows after the upgrade: local
        assert near_now(db, db.execute("SELECT at FROM login_attempts ORDER BY id DESC").fetchone()[0])


def test_no_code_stores_utc_times():
    """New code must use datetime('now', 'localtime') (CLAUDE.md conventions)."""
    import glob
    import os
    root = os.path.join(os.path.dirname(__file__), "..", "hms")
    bad = []
    for path in glob.glob(os.path.join(root, "*.py")) + [os.path.join(root, "schema.sql")]:
        for n, line in enumerate(open(path, encoding="utf8"), 1):
            if re.search(r"(date|datetime|julianday)\('now'\)|(date|datetime|julianday)\('now', *'[-+]", line) \
                    and "UTC_DEFAULT" not in line and "used to default" not in line:
                bad.append(f"{os.path.basename(path)}:{n}: {line.strip()}")
    assert bad == []


def test_route_catalogue_in_api_md_matches_the_app(app):
    """API.md lists every route (method, path, endpoint). Refactors such as splitting hms/ipd must not change
    the URL map; new routes must be added to the catalogue."""
    import os
    text = open(os.path.join(os.path.dirname(__file__), "..", "API.md"), encoding="utf8").read()
    documented = set()
    for m in re.finditer(r"^\| ([A-Z, ]+) \| `([^`]+)` \| `([\w.]+)` \|", text, re.M):
        for method in m.group(1).replace(" ", "").split(","):
            documented.add((method, m.group(2), m.group(3)))
    actual = {(method, r.rule, r.endpoint) for r in app.url_map.iter_rules() if r.endpoint != "static"
              for method in r.methods - {"HEAD", "OPTIONS"}}
    assert actual - documented == set(), "routes missing from API.md"
    assert documented - actual == set(), "API.md lists routes the app doesn't have"



def test_housekeeping_cleans_a_bed_before_it_is_used_again(client, app):
    from hms.ipd import available_beds, census
    login(client)
    pid, ipe, a = admit_for_test(client, app)  # in M-01, arrived
    with app.app_context():
        beds = {r["bed_no"]: r["id"] for r in get_db().execute("SELECT id, bed_no FROM ip_beds")}

    def state(no):
        with app.app_context():
            from hms.ipd import BED_SQL, bed_state
            return bed_state(get_db().execute(f"{BED_SQL} WHERE b.id = ?", (beds[no],)).fetchone())

    def free(no):
        with app.app_context():
            return no in [b["bed_no"] for b in available_beds(get_db())]
    t = token(client, f"/adt/admission/{a['id']}")
    r = client.post(f"/adt/admission/{a['id']}/transfer", data={"_csrf": t, "bed_id": beds["M-02"], "reason": "Nearer the station"},
                    follow_redirects=True).get_data(as_text=True)
    assert "M-01 goes to housekeeping for cleaning" in r
    assert state("M-01") == "Cleaning" and not free("M-01")
    # not offered for transfer or admission
    r = client.post(f"/adt/admission/{a['id']}/transfer", data={"_csrf": t, "bed_id": beds["M-01"], "reason": "Back"},
                    follow_redirects=True).get_data(as_text=True)
    assert "Choose an available bed" in r
    board = client.get("/adt/beds").get_data(as_text=True)
    assert "bed-cleaning" in board and "Cleaning · pending" in board
    with app.app_context():
        totals = census(get_db(), date.today().isoformat())[2]
        assert totals["cleaning"] == 1
        jid = get_db().execute("SELECT id FROM bed_cleaning WHERE bed_id = ?", (beds["M-01"],)).fetchone()[0]
    assert "1 waiting" in client.get("/housekeeping/").get_data(as_text=True)
    # housekeeping: start, then done
    make_user(client, app, "hana", ["housekeeping:view"])
    relogin(client, "hana")
    t = token(client, "/housekeeping/")
    assert "M-01" in client.get("/housekeeping/").get_data(as_text=True)
    assert client.post(f"/housekeeping/{jid}/start", data={"_csrf": t}).status_code == 403  # view only
    assert client.get("/adt/beds").status_code == 403
    home = client.get("/").get_data(as_text=True)
    assert "Housekeeping" in home and "ADT" not in home  # its own module: no ADT tile
    relogin(client, "admin", "admin-pass-123")
    t = token(client, "/housekeeping/")
    client.post(f"/housekeeping/{jid}/start", data={"_csrf": t})
    assert state("M-01") == "Cleaning"
    with app.app_context():
        assert get_db().execute("SELECT status FROM bed_cleaning WHERE id = ?", (jid,)).fetchone()[0] == "In progress"
    r = client.post(f"/housekeeping/{jid}/done", data={"_csrf": t, "note": "Linen changed"},
                    follow_redirects=True).get_data(as_text=True)
    assert "M-01 is clean and available again" in r and "Cleaned today" in r and "Linen changed" in r
    assert state("M-01") == "Available" and free("M-01")
    assert "already clean" in client.post(f"/housekeeping/{jid}/done", data={"_csrf": t},
                                          follow_redirects=True).get_data(as_text=True)
    # a cancelled admission after arrival: its bed is cleaned too
    t = token(client, f"/adt/admission/{a['id']}")
    r = client.post(f"/adt/admission/{a['id']}/cancel", data={"_csrf": t, "reason": "Admitted in error"},
                    follow_redirects=True).get_data(as_text=True)
    assert "the bed goes to housekeeping for cleaning" in r
    assert state("M-02") == "Cleaning"
    with app.app_context():
        db = get_db()
        job = db.execute("SELECT * FROM bed_cleaning WHERE bed_id = ? AND status = 'Pending'", (beds["M-02"],)).fetchone()
        assert job["reason"] == "Cancelled admission"
        # one open job per bed
        from hms.ipd import open_cleaning
        open_cleaning(db, beds["M-02"], a["id"], "Discharge")
        assert db.execute("SELECT COUNT(*) FROM bed_cleaning WHERE bed_id = ? AND status != 'Done'",
                          (beds["M-02"],)).fetchone()[0] == 1
    # a blocked bed stays blocked after cleaning
    t = token(client, "/adt/beds")
    client.post(f"/adt/beds/{beds['M-02']}/block", data={"_csrf": t, "reason": "Broken rail"})
    r = client.post(f"/housekeeping/{job['id']}/done", data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    assert "still blocked: Broken rail" in r and state("M-02") == "Blocked"


def test_housekeeping_menu_granted_to_bed_board_users_on_upgrade(app):
    from hms.db import migrate
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO users (username, full_name, role, user_type) VALUES ('bb', 'Bed Board', 'receptionist', 'Normal User')")
        uid = db.execute("SELECT id FROM users WHERE username = 'bb'").fetchone()[0]
        db.executemany("INSERT INTO user_privileges (user_id, menu, action) VALUES (?, 'adt_beds', ?)",
                       [(uid, "view"), (uid, "edit")])
        db.execute("DROP TABLE bed_cleaning")
        db.commit()
        migrate()
        assert {r[0] for r in db.execute("SELECT action FROM user_privileges WHERE user_id = ? AND menu = 'housekeeping'",
                                         (uid,))} == {"view", "edit"}
        # installs that had Housekeeping as an ADT menu keep their privileges under the new module
        db.execute("DELETE FROM user_privileges WHERE user_id = ? AND menu = 'housekeeping'", (uid,))
        db.execute("INSERT INTO user_privileges (user_id, menu, action) VALUES (?, 'adt_housekeeping', 'view')", (uid,))
        db.commit()
        migrate()
        assert [tuple(r) for r in db.execute("SELECT menu, action FROM user_privileges WHERE user_id = ? AND menu LIKE '%housekeeping'",
                                             (uid,))] == [("housekeeping", "view")]


def test_transfer_requests_from_the_ward_are_done_or_rejected_by_adt(client, app):
    login(client)
    pid, ipe, a = admit_for_test(client, app)  # M-01, arrived
    aid = a["id"]
    with app.app_context():
        db = get_db()
        beds = {r["bed_no"]: r["id"] for r in db.execute("SELECT id, bed_no FROM ip_beds")}
        icu = db.execute("SELECT id FROM ip_bed_categories WHERE name = 'ICU'").fetchone()[0]
        station = db.execute("""SELECT s.id FROM ip_beds b JOIN ip_wards w ON w.id = b.ward_id
                                JOIN ip_stations s ON s.id = w.station_id WHERE b.bed_no = 'M-01'""").fetchone()[0]
    chart = f"/emr/patient/{pid}?eid={ipe}"

    def tr_rows():
        with app.app_context():
            return get_db().execute("SELECT * FROM transfer_requests WHERE admission_id = ? ORDER BY id", (aid,)).fetchall()
    # the doctor asks from the IP chart
    t = token(client, chart)
    url = f"/emr/ip/admission/{aid}/transfer-request"
    assert "Enter the reason" in client.post(url, data={"_csrf": t, "priority": "Urgent"}, follow_redirects=True).get_data(as_text=True)
    r = client.post(url, data={"_csrf": t, "to_category_id": icu, "priority": "Urgent", "reason": "Needs ICU monitoring"},
                    follow_redirects=True).get_data(as_text=True)
    assert "Transfer requested for" in r and "Transfer requested: ICU · waiting for ADT" in r
    assert "already waiting for ADT" in client.post(url, data={"_csrf": t, "reason": "Again"}, follow_redirects=True).get_data(as_text=True)
    # ADT sees it on the dashboard and the list; Transfer opens the admission's form pre-filled, ICU beds first
    assert "Transfer requests" in client.get("/adt/dashboard").get_data(as_text=True)
    lst = client.get("/adt/transfers").get_data(as_text=True)
    assert "Waiting (1)" in lst and "Needs ICU monitoring" in lst
    page = client.get(f"/adt/admission/{aid}?tr={tr_rows()[0]['id']}").get_data(as_text=True)
    assert "Requested by" in page and "★ ICU ICU-1" in page and 'value="Needs ICU monitoring"' in page
    t = token(client, f"/adt/admission/{aid}")
    r = client.post(f"/adt/admission/{aid}/transfer", data={"_csrf": t, "bed_id": beds["ICU-1"], "reason": "Needs ICU monitoring"},
                    follow_redirects=True).get_data(as_text=True)
    assert "The transfer request from the ward is done" in r and "Requested by System Administrator" in r
    with app.app_context():
        db = get_db()
        done = db.execute("SELECT * FROM transfer_requests WHERE admission_id = ?", (aid,)).fetchone()
        stay = db.execute("SELECT id FROM bed_stays WHERE admission_id = ? AND to_at IS NULL", (aid,)).fetchone()[0]
        assert done["status"] == "Done" and done["bed_stay_id"] == stay and done["decided_by"] is not None
        assert done["from_bed_id"] == beds["M-01"]
        assert db.execute("SELECT reason FROM bed_cleaning WHERE bed_id = ?", (beds["M-01"],)).fetchone()[0] == "Transfer"
    # a nurse asks from the Nursing IP list, then cancels; she can't open ADT
    make_user(client, app, "nina", ["nursing_triage:view", "nursing_triage:create"])
    relogin(client, "nina")
    t = token(client, "/nursing/?view=ip")
    client.post(f"/nursing/admission/{aid}/transfer-request", data={"_csrf": t, "to_station_id": station, "reason": "Step down to ward"})
    nid = tr_rows()[-1]["id"]
    r = client.post(f"/nursing/transfer-request/{nid}/cancel", data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    assert "Transfer request cancelled" in r and tr_rows()[-1]["status"] == "Cancelled"
    assert client.get("/adt/transfers").status_code == 403
    client.post(f"/nursing/admission/{aid}/transfer-request", data={"_csrf": t, "reason": "Patient request"})
    # ADT rejects with a reason; the chart shows it
    relogin(client, "admin", "admin-pass-123")
    make_user(client, app, "vic", ["adt_transfers:view"])
    relogin(client, "vic")
    rid = tr_rows()[-1]["id"]
    t = token(client, "/adt/transfers")
    assert client.post(f"/adt/transfers/{rid}/reject", data={"_csrf": t, "note": "No bed"}).status_code == 403  # view only
    relogin(client, "admin", "admin-pass-123")
    t = token(client, "/adt/transfers")
    assert "Enter why" in client.post(f"/adt/transfers/{rid}/reject", data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    client.post(f"/adt/transfers/{rid}/reject", data={"_csrf": t, "note": "No ward bed free today"})
    assert tr_rows()[-1]["status"] == "Rejected"
    assert "Transfer rejected: No ward bed free today" in client.get(chart).get_data(as_text=True)
    assert "No ward bed free today" in client.get("/adt/transfers?tab=done").get_data(as_text=True)
    # a request still open when the admission is cancelled is cancelled with it
    t = token(client, chart)
    client.post(url, data={"_csrf": t, "reason": "Isolation room"})
    t = token(client, f"/adt/admission/{aid}")
    client.post(f"/adt/admission/{aid}/cancel", data={"_csrf": t, "reason": "Admitted in error"})
    last = tr_rows()[-1]
    assert (last["status"], last["decision_note"]) == ("Cancelled", "Admission cancelled")


def test_transfer_requests_shown_on_the_nursing_list(client, app):
    login(client)
    pid, ipe, a = admit_for_test(client, app)
    with app.app_context():
        station = get_db().execute("""SELECT s.id FROM ip_beds b JOIN ip_wards w ON w.id = b.ward_id
                                      JOIN ip_stations s ON s.id = w.station_id WHERE b.bed_no = 'M-01'""").fetchone()[0]
    page = client.get(f"/nursing/?view=ip&station_id={station}").get_data(as_text=True)
    assert "Request transfer" in page
    t = token(client, "/nursing/?view=ip")
    client.post(f"/nursing/admission/{a['id']}/transfer-request", data={"_csrf": t, "priority": "Emergency", "reason": "Deteriorating"})
    page = client.get("/nursing/?view=ip").get_data(as_text=True)
    assert "Transfer requested" in page and "Cancel request" in page and "Request transfer" not in page


def test_transfer_requests_menu_granted_to_adt_inpatient_users_on_upgrade(app):
    from hms.db import migrate
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO users (username, full_name, role, user_type) VALUES ('ai', 'ADT', 'receptionist', 'Normal User')")
        uid = db.execute("SELECT id FROM users WHERE username = 'ai'").fetchone()[0]
        db.executemany("INSERT INTO user_privileges (user_id, menu, action) VALUES (?, 'adt_inpatients', ?)",
                       [(uid, "view"), (uid, "edit"), (uid, "discharge")])
        db.execute("DROP TABLE transfer_requests")
        db.commit()
        migrate()
        assert {r[0] for r in db.execute("SELECT action FROM user_privileges WHERE user_id = ? AND menu = 'adt_transfers'",
                                         (uid,))} == {"view", "edit"}



def test_transfer_types_permanent_hold_and_temporary(client, app):
    from hms.ipd import BED_SQL, bed_charges, bed_state, census, get_admission
    login(client)
    pid, ipe, a = admit_for_test(client, app)  # M-01, General Ward per day
    aid = a["id"]
    with app.app_context():
        beds = {r["bed_no"]: r["id"] for r in get_db().execute("SELECT id, bed_no FROM ip_beds")}

    def bed(no):
        with app.app_context():
            b = get_db().execute(f"{BED_SQL} WHERE b.id = ?", (beds[no],)).fetchone()
            return bed_state(b), b["occ_type"]

    def adm():
        with app.app_context():
            return get_admission(aid)

    def charges():
        with app.app_context():
            return bed_charges(get_db(), get_admission(aid))
    page = f"/adt/admission/{aid}"
    t = token(client, page)
    move = lambda no, kind, **kw: client.post(f"{page}/transfer", data={"_csrf": t, "bed_id": beds[no], "transfer_type": kind,
                                                                         "reason": "Test", **kw}, follow_redirects=True).get_data(as_text=True)
    # Hold: to the ICU, M-01 kept for the patient and charged too
    r = move("ICU-1", "Hold")
    assert "M-01 is held (charged)" in r and "Return to held bed M-01" in r and "Release held bed" in r
    assert adm()["bed_no"] == "ICU-1" and bed("M-01") == ("Occupied", "Held") and bed("ICU-1") == ("Occupied", "Hold")
    lines = charges()
    assert any("(held)" in x["description"] and "M-01" in x["description"] for x in lines)
    assert any("ICU-1" in x["description"] for x in lines)
    with app.app_context():
        totals = census(get_db(), date.today().isoformat())[2]
        assert totals["closing"] == 1  # one patient, though two beds
    assert "already held" in move("ICU-2", "Hold") and "already held" in move("M-03", "Temporary")
    board = client.get("/adt/beds").get_data(as_text=True)
    assert "🔒 Held" in board
    # back to the held bed: the ICU bed goes to cleaning, the patient is in M-01 again
    r = client.post(f"{page}/return", data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    assert "back in Male Ward · M-01" in r and "ICU-1 goes to housekeeping" in r
    assert adm()["bed_no"] == "M-01" and bed("M-01") == ("Occupied", "Return") and bed("ICU-1")[0] == "Cleaning"
    # Hold again, then release: M-01 stops being charged and is cleaned
    move("ICU-2", "Hold")
    r = client.post(f"{page}/release-hold", data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    assert "M-01 released" in r and bed("M-01")[0] == "Cleaning" and adm()["bed_no"] == "ICU-2"
    assert "No bed is held" in client.post(f"{page}/release-hold", data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    # Temporary: to a procedure bed, the patient keeps (and pays for) ICU-2 and shows in both beds
    r = move("M-03", "Temporary")
    assert "temporarily in Male Ward · M-03" in r and "Return to ICU-2" in r
    assert adm()["bed_no"] == "ICU-2" and bed("M-03") == ("Occupied", "Temporary") and bed("ICU-2")[0] == "Occupied"
    assert not any("M-03" in x["description"] for x in charges())
    assert "temporary transfer to M-03" in move("ICU-3", "Permanent")
    r = client.post(f"{page}/return", data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    assert "back in ICU · ICU-2" in r and bed("M-03")[0] == "Cleaning"
    assert "no temporary or held bed" in client.post(f"{page}/return", data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    # Permanent: moves bed and charges, as before
    r = move("ICU-4", "Permanent")
    assert "ICU-2 goes to housekeeping" in r and adm()["bed_no"] == "ICU-4" and bed("ICU-2")[0] == "Cleaning"
    with app.app_context():
        kinds = [r[0] for r in get_db().execute("SELECT transfer_type FROM bed_stays WHERE admission_id = ? ORDER BY id", (aid,))]
    assert kinds == [None, "Held", "Hold", "Return", "Held", "Hold", "Temporary", "Permanent"]
    # a held bed is cleaned too when the admission is cancelled
    with app.app_context():
        get_db().execute("UPDATE bed_cleaning SET status = 'Done'")
        get_db().commit()
    move("M-02", "Hold")
    client.post(f"{page}/cancel", data={"_csrf": t, "reason": "Admitted in error"})
    assert bed("M-02")[0] == "Cleaning" and bed("ICU-4")[0] == "Cleaning"


def test_held_bed_is_charged_beside_the_new_bed(client, app):
    from hms.ipd import bed_charges, get_admission
    from datetime import datetime
    login(client)
    pid, ipe, a = admit_for_test(client, app)
    with app.app_context():
        beds = {r["bed_no"]: r["id"] for r in get_db().execute("SELECT id, bed_no FROM ip_beds")}
    t = token(client, f"/adt/admission/{a['id']}")
    client.post(f"/adt/admission/{a['id']}/transfer", data={"_csrf": t, "bed_id": beds["M-03"], "transfer_type": "Hold",
                                                            "reason": "Isolation"})
    d0 = (datetime.now() - timedelta(days=3)).replace(hour=10, minute=0, second=0, microsecond=0)
    d1 = d0 + timedelta(days=1)
    with app.app_context():
        db = get_db()
        s = db.execute("SELECT id FROM bed_stays WHERE admission_id = ? ORDER BY id", (a["id"],)).fetchall()
        db.execute("UPDATE bed_stays SET from_at = ?, to_at = ? WHERE id = ?", (str(d0), str(d1), s[0]["id"]))
        db.execute("UPDATE bed_stays SET from_at = ? WHERE id IN (?, ?)", (str(d1), s[1]["id"], s[2]["id"]))
        db.commit()
        lines = {x["description"].split(" (")[0] if "(held)" not in x["description"] else "held": x
                 for x in bed_charges(db, get_admission(a["id"]))}
    # own beds: day 0 in M-01, days 1 and 2 in M-03 (one bed a day); held M-01: days 1 and 2 as well
    assert lines["held"]["qty"] == 2 and lines["held"]["amount"] == 3000
    assert sum(x["qty"] for k, x in lines.items() if k != "held") == 3


def test_nursing_shift_follows_the_shift_times(app):
    from datetime import datetime
    from hms.nursing_shift import current_shift
    with app.app_context():
        db = get_db()
        at = lambda h, m=0: datetime(2026, 12, 9, h, m)
        assert current_shift(db, at(8)) == ("Morning", "2026-12-09")
        assert current_shift(db, at(14)) == ("Evening", "2026-12-09")
        assert current_shift(db, at(23, 30)) == ("Night", "2026-12-09")
        assert current_shift(db, at(3)) == ("Night", "2026-12-08")  # after midnight: the night that began yesterday


def test_staff_nurses_get_assigned_patients_write_shift_notes_and_hand_over(client, app):
    login(client)
    pid, ipe, a1 = admit_for_test(client, app)  # M-01
    eid = enc_id(check_in(client, 2))
    with app.app_context():
        db = get_db()
        e = db.execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone()
        m02 = db.execute("SELECT id FROM ip_beds WHERE bed_no = 'F-02'").fetchone()[0]  # the second patient is a woman
        station = db.execute("""SELECT s.id FROM ip_beds b JOIN ip_wards w ON w.id = b.ward_id
                                JOIN ip_stations s ON s.id = w.station_id WHERE b.bed_no = 'M-01'""").fetchone()[0]
    t = token(client, f"/adt/admit?pid={e['patient_id']}")
    client.post("/adt/admit", data={"_csrf": t, "pid": e["patient_id"], "doctor_id": e["doctor_id"], "admission_type": "Emergency",
                                    "reason": "Fever", "payer_type": "Self pay", "bed_id": m02, "deposit": "0", "mode": "Cash"})
    with app.app_context():
        a2 = get_db().execute("SELECT * FROM admissions WHERE patient_id = ?", (e["patient_id"],)).fetchone()
    nurse_privs = ["nursing_my:view", "nursing_my:create", "nursing_triage:view", "nursing_triage:create",
                   "nursing_handover:view"]
    make_user(client, app, "nora", nurse_privs, user_type="Nurse")
    make_user(client, app, "nell", nurse_privs, user_type="Nurse")
    with app.app_context():
        ids = {r["username"]: r["id"] for r in get_db().execute("SELECT id, username FROM users")}
    # the charge nurse (here the admin) assigns the station's patients to Nora
    page = client.get(f"/nursing/assign?station_id={station}").get_data(as_text=True)
    assert "Not assigned" in page and "Nora" in page
    t = token(client, "/nursing/assign")
    assert "Choose the staff nurse" in client.post("/nursing/assign", data={"_csrf": t, "admission_id": [a1["id"], a2["id"]]},
                                                   follow_redirects=True).get_data(as_text=True)
    r = client.post("/nursing/assign", data={"_csrf": t, "admission_id": [a1["id"], a2["id"]], "nurse_id": ids["nora"]},
                    follow_redirects=True).get_data(as_text=True)
    assert "2 patients assigned to Nora" in r
    # Nora signs in: My Patients first; she can't assign
    client.post("/logout", data={"_csrf": token(client, "/account")})
    r = login(client, "nora", "secret-pass-1")
    assert r.headers["Location"].endswith("/nursing/my-patients")
    page = client.get("/nursing/my-patients").get_data(as_text=True)
    assert "2 patients assigned to you" in page and "M-01" in page and "F-02" in page
    assert "My patient" in client.get(f"/nursing/?view=ip&station_id={station}").get_data(as_text=True)
    t = token(client, "/nursing/my-patients")
    assert client.post("/nursing/assign", data={"_csrf": t, "admission_id": a1["id"], "nurse_id": ids["nell"]}).status_code == 403
    # handing over needs this shift's note
    r = client.post("/nursing/my-patients/handover", data={"_csrf": t, "admission_id": [a1["id"], a2["id"]],
                                                           "to_nurse_id": ids["nell"]}, follow_redirects=True).get_data(as_text=True)
    assert "Write this shift" in r and "bed M-01, F-02" in r
    r = client.post("/nursing/my-patients/notes", data={"_csrf": t, f"condition_{a1['id']}": "Afebrile, comfortable",
                                                        f"pending_{a1['id']}": "Repeat CBC at 6 AM"},
                    follow_redirects=True).get_data(as_text=True)
    assert "shift notes saved for 1 patient" in r and "Afebrile, comfortable" in r
    client.post("/nursing/my-patients/notes", data={"_csrf": t, f"condition_{a1['id']}": "Afebrile, comfortable, ate well"})
    with app.app_context():
        notes = get_db().execute("SELECT * FROM nursing_shift_notes WHERE admission_id = ?", (a1["id"],)).fetchall()
        assert len(notes) == 1 and notes[0]["condition"] == "Afebrile, comfortable, ate well" and notes[0]["updated_at"]
    r = client.post("/nursing/my-patients/handover", data={"_csrf": t, "admission_id": [a1["id"]], "to_nurse_id": ids["nell"],
                                                           "note": "Quiet shift"}, follow_redirects=True).get_data(as_text=True)
    assert "1 patient handed over to Nell" in r and "1 patient assigned to you" in r
    assert "Choose the staff nurse" in client.post("/nursing/my-patients/handover", data={"_csrf": t, "admission_id": [a2["id"]],
                                                   "to_nurse_id": ids["nora"]}, follow_redirects=True).get_data(as_text=True)
    with app.app_context():
        db = get_db()
        cur = db.execute("SELECT * FROM nurse_assignments WHERE admission_id = ? AND ended_at IS NULL", (a1["id"],)).fetchone()
        assert cur["nurse_id"] == ids["nell"] and cur["handover_id"]
        assert db.execute("SELECT end_reason FROM nurse_assignments WHERE admission_id = ? AND ended_at IS NOT NULL",
                          (a1["id"],)).fetchone()[0] == "Handover"
    # Nell signs in to the handover and acknowledges it
    client.post("/logout", data={"_csrf": token(client, "/account")})
    assert login(client, "nell", "secret-pass-1").headers["Location"].endswith("/nursing/my-patients")
    page = client.get("/nursing/my-patients").get_data(as_text=True)
    assert "Handover from Nora" in page and "Quiet shift" in page and "Repeat CBC at 6 AM" in page
    with app.app_context():
        hid = get_db().execute("SELECT id FROM nursing_handovers").fetchone()[0]
    t = token(client, "/nursing/my-patients")
    assert "Handover acknowledged" in client.post(f"/nursing/handover/{hid}/receive", data={"_csrf": t},
                                                  follow_redirects=True).get_data(as_text=True)
    assert "Acknowledge handover" not in client.get("/nursing/my-patients").get_data(as_text=True)
    # the station handover shows each patient's nurse and last note; printing is audited
    page = client.get(f"/nursing/handover?station_id={station}").get_data(as_text=True)
    assert "Nell" in page and "Nora" in page and "ate well" in page
    assert client.get("/nursing/handover/print").status_code == 403
    relogin(client, "admin", "admin-pass-123")
    assert "Outgoing nurse" in client.get(f"/nursing/handover/print?station_id={station}").get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM audit_log WHERE action = 'print_handover'").fetchone()[0] == 1
    # the admission ends: so does the assignment
    t = token(client, f"/adt/admission/{a2['id']}")
    client.post(f"/adt/admission/{a2['id']}/cancel", data={"_csrf": t, "reason": "Admitted in error"})
    with app.app_context():
        assert get_db().execute("SELECT end_reason FROM nurse_assignments WHERE admission_id = ?",
                                (a2["id"],)).fetchone()[0] == "Cancelled"


def test_ward_nursing_menus_granted_on_upgrade(app):
    from hms.db import migrate
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO users (username, full_name, role, user_type) VALUES ('nv', 'Nurse V', 'receptionist', 'Nurse')")
        uid = db.execute("SELECT id FROM users WHERE username = 'nv'").fetchone()[0]
        db.executemany("INSERT INTO user_privileges (user_id, menu, action) VALUES (?, 'nursing_triage', ?)",
                       [(uid, "view"), (uid, "create")])
        db.execute("DROP TABLE nursing_shift_notes")
        db.commit()
        migrate()
        got = {tuple(r) for r in db.execute("""SELECT menu, action FROM user_privileges WHERE user_id = ?
                                               AND menu IN ('nursing_my', 'nursing_handover', 'nursing_assign')""", (uid,))}
        assert got == {("nursing_my", "view"), ("nursing_my", "create"), ("nursing_handover", "view"),
                       ("nursing_handover", "print")}


def test_mar_schedule_from_frequency_duration_and_stop():
    from datetime import datetime as dt
    from hms import mar
    adm = {"discharged_at": None}
    tds = {"kind": "Scheduled", "times": "08:00|14:00|20:00", "every_days": 1}
    med = {"created_at": "2026-03-01 10:00:00", "duration": "2 days", "status": "Active", "stopped_at": None}
    got = mar.slots(med, tds, adm, dt(2026, 3, 1), dt(2026, 3, 5))
    # from prescribing (10:00, 30 min grace) for 2 days: 1 Mar 14:00, 20:00 and all of 2 Mar
    assert [d.strftime("%d %H") for d in got] == ["01 14", "01 20", "02 08", "02 14", "02 20"]
    assert mar.duration_days("1 week") == 7 and mar.duration_days("until review") is None
    stopped = dict(med, duration=None, status="Stopped", stopped_at="2026-03-02 12:00:00")
    assert [d.strftime("%d %H") for d in mar.slots(stopped, tds, adm, dt(2026, 3, 1), dt(2026, 3, 5))] == ["01 14", "01 20", "02 08"]
    assert mar.slots(med, {"kind": "STAT", "times": None, "every_days": 1}, adm, dt(2026, 3, 1), dt(2026, 3, 2)) == [dt(2026, 3, 1, 10)]
    assert mar.slots(med, {"kind": "PRN", "times": None, "every_days": 1}, adm, dt(2026, 3, 1), dt(2026, 3, 5)) == []
    weekly = {"kind": "Scheduled", "times": "08:00", "every_days": 7}
    assert len(mar.slots(dict(med, created_at="2026-03-01 07:00:00", duration=None), weekly, adm,
                         dt(2026, 3, 1), dt(2026, 3, 20))) == 3   # 1, 8 and 15 Mar
    discharged = {"discharged_at": "2026-03-01 15:00:00"}
    assert len(mar.slots(dict(med, duration=None), tds, discharged, dt(2026, 3, 1), dt(2026, 3, 5))) == 1
    specs = {"TDS (three times daily)": tds}
    assert mar.spec_for(specs, "TDS") is tds and mar.spec_for(specs, "Q2H") is None


def test_mar_nurse_records_doses_with_checks(client, app):
    from datetime import datetime as dt
    login(client)
    pid, ipe, a = admit_for_test(client, app)
    y = date.today() - timedelta(days=1)
    start = f"{date.today() - timedelta(days=2)} 07:00:00"
    with app.app_context():
        db = get_db()
        para = db.execute("SELECT id FROM drug_generics WHERE name = 'Paracetamol'").fetchone()[0]
        def med(drug, freq, **kw):
            cols = {"patient_id": pid, "encounter_id": ipe, "drug": drug, "dose": "1 tab", "route": "Oral",
                    "frequency": freq, "created_at": start, **kw}
            return db.execute(f"INSERT INTO medications ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                              list(cols.values())).lastrowid
        tds = med("Paracetamol 500 MG", "TDS (three times daily)", generic_id=para, duration="5 days")
        bd = med("Amoxicillin 500 MG", "BD (twice daily)", status="Stopped", stopped_at=f"{y} 12:00:00")
        prn = med("Ondansetron 4 MG", "SOS (as needed)", dispense_status="Dispensed")
        db.commit()
    page = client.get(f"/nursing/mar/{a['id']}?date={y}").get_data(as_text=True)
    assert "Paracetamol 500 MG" in page and "Overdue" in page and "Give a dose" in page and "Stopped" in page
    t = token(client, f"/nursing/mar/{a['id']}")
    url = f"/nursing/mar/{a['id']}/record"
    rec = lambda **kw: client.post(url, data={"_csrf": t, **kw}, follow_redirects=True).get_data(as_text=True)
    r = rec(medication_id=tds, scheduled_at=f"{y} 08:00:00", status="Given", given_time="08:10")
    assert "Paracetamol 500 MG 08:00: given." in r and "has not issued" in r
    assert "already recorded" in rec(medication_id=tds, scheduled_at=f"{y} 08:00:00", status="Given")
    assert "Enter why the dose was held" in rec(medication_id=tds, scheduled_at=f"{y} 14:00:00", status="Held")
    assert "14:00: held." in rec(medication_id=tds, scheduled_at=f"{y} 14:00:00", status="Held", reason="NPO for scan")
    assert "has no dose at" in rec(medication_id=tds, scheduled_at=f"{y} 09:00:00", status="Given")
    # stopped at 12:00: the morning dose counts, the evening one is gone
    assert "08:00: missed." in rec(medication_id=bd, scheduled_at=f"{y} 08:00:00", status="Missed")
    assert "has no dose at" in rec(medication_id=bd, scheduled_at=f"{y} 20:00:00", status="Given")
    # as needed: recorded when given
    assert "recorded when it is given" in rec(medication_id=prn, day=str(y), status="Held")
    r = rec(medication_id=prn, day=str(y), status="Given", given_time="10:30", dose="4 mg", route="IV")
    assert "10:30: given." in r and "has not issued" not in r
    # allergy re-check before Given
    with app.app_context():
        db = get_db()
        db.execute("""INSERT INTO patient_allergies (patient_id, allergen_type, allergen, generic_id, severity)
                      VALUES (?, 'Drug', 'Paracetamol', ?, 'Moderate')""", (pid, para))
        db.commit()
    assert "matches the patient" in rec(medication_id=tds, scheduled_at=f"{y} 20:00:00", status="Given", given_time="20:00")
    assert "20:00: given." in rec(medication_id=tds, scheduled_at=f"{y} 20:00:00", status="Given", given_time="20:00",
                                  allergy_reason="Doctor confirmed: intolerance only")
    with app.app_context():
        db = get_db()
        x = db.execute("SELECT * FROM med_administrations WHERE medication_id = ? AND scheduled_at = ?",
                       (tds, f"{y} 20:00:00")).fetchone()
        given = db.execute("SELECT * FROM med_administrations WHERE medication_id = ? AND scheduled_at = ?",
                           (tds, f"{y} 08:00:00")).fetchone()
        p = db.execute("SELECT * FROM med_administrations WHERE medication_id = ?", (prn,)).fetchone()
    assert "Doctor confirmed" in x["allergy_note"] and given["given_at"] == f"{y} 08:10:00" and given["dose"] == "1 tab"
    assert p["scheduled_at"] == f"{y} 10:30:00" and p["route"] == "IV"
    # entered in error: removed (soft) and the dose can be recorded again
    client.post(f"/nursing/mar/entry/{given['id']}/delete", data={"_csrf": t})
    assert "08:00: given." in rec(medication_id=tds, scheduled_at=f"{y} 08:00:00", status="Given", given_time="08:00",
                                  allergy_reason="Doctor confirmed")
    # a dose far ahead isn't due yet
    later = dt.combine(date.today() + timedelta(days=1), dt.min.time()).replace(hour=20)
    assert "not due yet" in rec(medication_id=tds, scheduled_at=later.strftime("%Y-%m-%d %H:%M:%S"), status="Given")
    # station: doses due / overdue; print audited
    with app.app_context():
        station = get_db().execute("SELECT station_id FROM ip_wards w JOIN ip_beds b ON b.ward_id = w.id WHERE b.bed_no = 'M-01'").fetchone()[0]
    st = client.get(f"/nursing/mar/?station_id={station}").get_data(as_text=True)
    assert "M-01" in st and "Open MAR" in st
    pr = client.get(f"/nursing/mar/{a['id']}/print?date={y}").get_data(as_text=True)
    assert "Medication Administration Record" in pr and "NPO for scan" in pr and "Ondansetron" in pr
    with app.app_context():
        assert get_db().execute("SELECT 1 FROM audit_log WHERE action = 'print_mar' AND entity_id = ?", (a["id"],)).fetchone()
    # without the MAR privilege
    make_user(client, app, "frontdesk2")
    relogin(client, "frontdesk2")
    assert client.get(f"/nursing/mar/{a['id']}").status_code == 403


def test_mar_dose_times_master(client, app):
    login(client)
    page = client.get("/master/dose-times/").get_data(as_text=True)
    assert "TDS (three times daily)" in page and "08:00, 14:00, 20:00" in page
    with app.app_context():
        freqs = [r["frequency"] for r in get_db().execute("SELECT frequency FROM med_frequency_times ORDER BY id")]
    t = token(client, "/master/dose-times/")
    data = {"_csrf": t, "frequency": freqs}
    for i, f in enumerate(freqs):
        data[f"kind_{i}"] = "PRN" if f.startswith("SOS") else "STAT" if f.startswith("Stat") else "Scheduled"
        data[f"times_{i}"] = "08:00"
        data[f"every_{i}"] = "1"
    i = freqs.index("TDS (three times daily)")
    data[f"times_{i}"] = "9am"
    assert "write times as HH:MM" in client.post("/master/dose-times/", data=data, follow_redirects=True).get_data(as_text=True)
    data[f"times_{i}"] = "21:00, 9:00 15:00"
    assert "Dose times saved" in client.post("/master/dose-times/", data=data, follow_redirects=True).get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT times FROM med_frequency_times WHERE frequency = 'TDS (three times daily)'"
                                ).fetchone()[0] == "09:00|15:00|21:00"


def test_mar_menus_granted_on_upgrade(app):
    from hms.db import migrate
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO users (username, full_name, role, user_type) VALUES ('nm', 'Nurse M', 'receptionist', 'Nurse')")
        uid = db.execute("SELECT id FROM users WHERE username = 'nm'").fetchone()[0]
        db.executemany("INSERT INTO user_privileges (user_id, menu, action) VALUES (?, ?, ?)",
                       [(uid, "nursing_triage", "view"), (uid, "nursing_triage", "create"), (uid, "drug_generics", "view")])
        db.execute("DROP TABLE med_administrations")
        db.commit()
        migrate()
        got = {tuple(r) for r in db.execute("""SELECT menu, action FROM user_privileges WHERE user_id = ?
                                               AND menu IN ('nursing_mar', 'mar_times')""", (uid,))}
        assert got == {("nursing_mar", "view"), ("nursing_mar", "print"), ("nursing_mar", "create"), ("mar_times", "view")}



def verify_summary_for_test(client, aid):
    """Complete and verify the admission's discharge summary (the draft opened on discharge advice)."""
    url = f"/emr/ip/admission/{aid}/discharge-summary"
    t = token(client, url)
    r = client.post(url, data={"_csrf": t, "action": "verify", "diagnoses": "Cellulitis", "presenting": "Fever",
                               "course": "IV antibiotics, improved", "condition": "Stable", "follow_up": "OPD in 1 week"},
                    follow_redirects=True).get_data(as_text=True)
    assert "Discharge summary verified" in r


def test_discharge_summary_prefilled_verified_and_required(client, app):
    login(client)
    pid, ipe, a = admit_for_test(client, app)
    aid = a["id"]
    with app.app_context():
        db = get_db()
        db.execute("""INSERT INTO encounter_diagnoses (encounter_id, patient_id, code, description, dx_type, certainty)
                      VALUES (?, ?, 'L03.116', 'Cellulitis of left lower limb', 'Primary', 'Final')""", (ipe, pid))
        db.execute("""INSERT INTO medications (patient_id, encounter_id, drug, dose, route, frequency, duration)
                      VALUES (?, ?, 'Amoxicillin 500 MG', '1 cap', 'Oral', 'TDS (three times daily)', '5 days')""", (pid, ipe))
        db.execute("""INSERT INTO medications (patient_id, encounter_id, drug, dose, route, frequency, status)
                      VALUES (?, ?, 'Ceftriaxone 1 G', '1 g', 'IV', 'OD (once daily)', 'Stopped')""", (pid, ipe))
        db.commit()
    url = f"/emr/ip/admission/{aid}/discharge-summary"
    page = client.get(url).get_data(as_text=True)
    assert "No discharge summary yet" in page and "Start discharge summary" in page
    # advising discharge opens the draft, pre-filled from the chart
    chart = f"/emr/patient/{pid}?eid={ipe}"
    t = token(client, chart)
    r = client.post(f"/emr/ip/admission/{aid}/advise", data={"_csrf": t, "discharge_type": "Normal"}, follow_redirects=True)
    assert "discharge summary draft is ready" in r.get_data(as_text=True)
    assert "Discharge summary · Draft" in client.get(chart).get_data(as_text=True)
    with app.app_context():
        s = get_db().execute("SELECT * FROM discharge_summaries WHERE admission_id = ?", (aid,)).fetchone()
    assert "Primary: L03.116 Cellulitis of left lower limb (Final)" in s["diagnoses"]
    assert "Emergency admission: Cellulitis" in s["presenting"]
    assert "Amoxicillin 500 MG 1 cap Oral TDS (three times daily) for 5 days" in s["medications"]
    assert "Ceftriaxone" not in s["medications"] and s["status"] == "Draft"
    # the copy doesn't follow later chart changes (until refreshed)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE encounter_diagnoses SET description = 'Changed later' WHERE encounter_id = ?", (ipe,))
        db.commit()
        assert "Cellulitis of left" in db.execute("SELECT diagnoses FROM discharge_summaries WHERE admission_id = ?", (aid,)).fetchone()[0]
    t = token(client, url)
    r = client.post(url, data={"_csrf": t, "action": "verify", "diagnoses": s["diagnoses"], "presenting": s["presenting"],
                               "course": "", "condition": "", "follow_up": ""}, follow_redirects=True).get_data(as_text=True)
    assert "to verify fill in: Course in hospital, Condition at discharge, Follow-up" in r
    assert "Saved draft" not in r and "Draft" in r
    r = client.post(url, data={"_csrf": t, "action": "refresh"}, follow_redirects=True).get_data(as_text=True)
    assert "copied again from the chart" in r and "Changed later" in r
    # ADT can't discharge until it is verified
    with app.app_context():
        db = get_db()
        db.execute("UPDATE admissions SET final_at = datetime('now', 'localtime'), cleared_at = datetime('now', 'localtime') WHERE id = ?", (aid,))
        db.commit()
    assert "discharge summary is not verified" in client.post(f"/adt/admission/{aid}/discharge", data={"_csrf": t},
                                                              follow_redirects=True).get_data(as_text=True)
    assert "Waiting for the doctor" in client.get(f"/adt/admission/{aid}").get_data(as_text=True)
    verify_summary_for_test(client, aid)
    page = client.get(url).get_data(as_text=True)
    assert "Verified" in page and "Reopen" in page and "<textarea" not in page
    assert "reopen it to make changes" in client.post(url, data={"_csrf": t, "action": "save", "course": "x"},
                                                      follow_redirects=True).get_data(as_text=True)
    assert "Enter why" in client.post(url, data={"_csrf": t, "action": "reopen"}, follow_redirects=True).get_data(as_text=True)
    assert "Summary reopened" in client.post(url, data={"_csrf": t, "action": "reopen", "reason": "Add culture result"},
                                             follow_redirects=True).get_data(as_text=True)
    assert "discharge summary is not verified" in client.post(f"/adt/admission/{aid}/discharge", data={"_csrf": t},
                                                              follow_redirects=True).get_data(as_text=True)
    verify_summary_for_test(client, aid)
    assert "discharged" in client.post(f"/adt/admission/{aid}/discharge", data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    # after discharge: read-only, printable (audited)
    assert "no longer admitted" in client.post(url, data={"_csrf": t, "action": "reopen", "reason": "x"},
                                               follow_redirects=True).get_data(as_text=True)
    pr = client.get(url + "/print").get_data(as_text=True)
    assert "Discharge Summary" in pr and "DRAFT" not in pr and "IV antibiotics, improved" in pr and "OPD in 1 week" in pr
    with app.app_context():
        assert get_db().execute("SELECT 1 FROM audit_log WHERE action = 'print_discharge_summary' AND entity_id = ?", (aid,)).fetchone()
    # a user without the EMR can't open it
    make_user(client, app, "fd6")
    relogin(client, "fd6")
    assert client.get(url).status_code == 403



def test_lab_sample_labels_with_barcode_reprint_and_scan(client, app):
    from markupsafe import Markup
    from hms.barcode import code128_svg
    login(client)
    eid, pid, orders = order_and_bill(client, app, ["L001"])
    bill_orders(client, pid, [orders["L001"]])
    t = token(client, "/lab/collection")
    r = client.post("/lab/collection", data={"_csrf": t, "order_id": [orders["L001"]["id"]]}, follow_redirects=True)
    assert "🏷️ Print labels" in r.get_data(as_text=True) and 'name="copies"' in r.get_data(as_text=True)
    with app.app_context():
        s = get_db().execute("SELECT * FROM lab_samples").fetchone()
    page = client.get(f"/lab/sample/{s['id']}/label?copies=2&preview=1").get_data(as_text=True)
    bar = str(code128_svg(s["sample_no"], height=28, module=1.0))
    assert bar in page and page.count('<div class="sample-label">') == 2
    assert "50mm 25mm" in page and "L001" in page and "setTimeout" not in page
    assert "<body data-autoprint>" in client.get(f"/lab/labels?ids={s['id']}").get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM audit_log WHERE action = 'print_label' AND entity_id = ?",
                                (s["id"],)).fetchone()[0] == 2
    # label size from Diagnostics Setup (Laboratory)
    t = token(client, "/master/diagnostics/settings")
    client.post("/master/diagnostics/settings", data={"_csrf": t, "section": "Laboratory", "auth_levels": "1",
                                                      "crit_escalate_min": "30", "label_size": "38x25"})
    assert "38mm 25mm" in client.get(f"/lab/sample/{s['id']}/label?preview=1").get_data(as_text=True)
    # a scanned sample number in the Sample Log opens the sample, with the reprint link
    r = client.get(f"/lab/samples?q={s['sample_no'].lower()}")
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/lab/samples/{s['id']}")
    assert f"/lab/sample/{s['id']}/label" in client.get(f"/lab/samples/{s['id']}").get_data(as_text=True)
    disp = client.get("/lab/dispatch").get_data(as_text=True)
    assert f'data-sample-no="{s["sample_no"]}"' in disp and "lab_scan.js" in disp and "Scan a sample label" in disp
    # printing labels needs lab_collection print
    make_user(client, app, "labtech", ["lab_samplelog:view", "lab_collection:view"])
    relogin(client, "labtech")
    assert client.get(f"/lab/sample/{s['id']}/label").status_code == 403
    assert "Reprint label" not in client.get(f"/lab/samples?status=Collected&from=&to=").get_data(as_text=True)



def test_lab_rejection_statistics(client, app):
    login(client)
    eid, pid, orders = order_and_bill(client, app, ["L001"])
    today = date.today()
    old = today - timedelta(days=80)
    with app.app_context():
        db = get_db()
        nurse = db.execute("SELECT id FROM users WHERE username = 'admin'").fetchone()[0]
        n = 0
        def sample(stype, when, status="Accepted", code=None, stage=None):
            nonlocal n
            n += 1
            db.execute("""INSERT INTO lab_samples (sample_no, patient_id, encounter_id, sample_type, status, collected_by,
                          collected_at, rejected_at, reject_reason, reject_code, rejected_stage)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                       (f"SMPT{n:04d}", pid, eid, stype, status, nurse, f"{when} 09:00:00",
                        f"{when} 11:00:00" if code else None, code, code, stage))
        for _ in range(6):
            sample("Blood – EDTA (purple)", today)
        sample("Blood – EDTA (purple)", today, "Rejected", "Haemolysed", "Acceptance")
        sample("Blood – EDTA (purple)", today, "Rejected", "Clotted", "Acceptance")
        sample("Urine", today)
        sample("Urine", today, "Rejected", "Haemolysed", "Result entry")
        sample("Urine", old, "Rejected", "Leaked / broken", "Acceptance")   # outside the default period
        db.commit()
    page = client.get(f"/lab/rejections?from={today}&to={today}").get_data(as_text=True)
    assert "Sample Rejection Statistics" in page and "SMPT0010" in page and "SMPT0011" not in page
    with app.app_context():
        from hms.lab_rejections import _filters, statistics
        from werkzeug.datastructures import MultiDict
        st = statistics(get_db(), _filters(MultiDict({"from": str(today), "to": str(today)})))
        assert (st["collected"], st["rejected"], st["rate"]) == (10, 3, 30.0)
        assert [(r["label"], r["rejected"]) for r in st["reasons"]] == [("Haemolysed", 2), ("Clotted", 1)]
        types = {r["label"]: (r["collected"], r["rejected"], r["rate"]) for r in st["types"]}
        assert types == {"Blood – EDTA (purple)": (8, 2, 25.0), "Urine": (2, 1, 50.0)}
        assert {r["label"]: r["rejected"] for r in st["stages"]} == {"Acceptance": 2, "Result entry": 1}
        # reason filter narrows the rejections, not the base
        st = statistics(get_db(), _filters(MultiDict({"from": str(today), "to": str(today), "reason": "Haemolysed"})))
        assert (st["collected"], st["rejected"]) == (10, 2)
        # sample type filter narrows the base
        st = statistics(get_db(), _filters(MultiDict({"from": str(today), "to": str(today), "sample_type": "Urine"})))
        assert (st["collected"], st["rejected"], st["rate"]) == (2, 1, 50.0)
        # a long period goes by month and includes the old sample; the sample log agrees for the same period
        st = statistics(get_db(), _filters(MultiDict({"from": str(old), "to": str(today)})))
        assert st["monthly"] and (st["collected"], st["rejected"]) == (11, 4)
    log = client.get(f"/lab/samples?status=Rejected&from={old}&to={today}").get_data(as_text=True)
    assert log.count("SMPT00") == 4
    csv_text = client.get(f"/lab/rejections?from={today}&to={today}&format=csv").get_data(as_text=True)
    assert len(csv_text.strip().splitlines()) == 4 and "Clotted" in csv_text and "SMPT0011" not in csv_text
    pr = client.get(f"/lab/rejections/print?from={today}&to={today}").get_data(as_text=True)
    assert "30.0%" in pr
    with app.app_context():
        assert get_db().execute("SELECT 1 FROM audit_log WHERE action = 'print_rejections'").fetchone()
    make_user(client, app, "labview", ["lab_samplelog:view"])
    relogin(client, "labview")
    assert client.get("/lab/rejections").status_code == 403


def test_rejection_statistics_granted_on_upgrade(app):
    from hms.db import migrate
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO users (username, full_name, role, user_type) VALUES ('lt', 'Lab T', 'receptionist', 'Normal User')")
        uid = db.execute("SELECT id FROM users WHERE username = 'lt'").fetchone()[0]
        db.execute("INSERT INTO user_privileges (user_id, menu, action) VALUES (?, 'lab_samplelog', 'view')", (uid,))
        db.execute("DROP INDEX ix_lab_samples_collected_at")
        db.commit()
        migrate()
        got = {tuple(r) for r in db.execute("SELECT menu, action FROM user_privileges WHERE user_id = ? AND menu = 'lab_rejections'", (uid,))}
    assert got == {("lab_rejections", "view"), ("lab_rejections", "print")}


# ---------------- price lists per payer (plan phase 9) ----------------
def new_price_list(client, **data):
    t = token(client, "/master/price-lists/new")
    return client.post("/master/price-lists/new", data={"_csrf": t, "active": "1", **data})


def set_prices(client, lid, tab, prices):
    t = token(client, f"/master/price-lists/{lid}")
    return client.post(f"/master/price-lists/{lid}/prices",
                       data={"_csrf": t, "tab": tab, **{f"price_{k}": v for k, v in prices.items()}})


def order_services(client, pid, eid, sids):
    t = token(client, f"/emr/patient/{pid}?eid={eid}&tab=orders")
    return client.post(f"/emr/orders/encounter/{eid}", data={"_csrf": t, "svc_id": sids, "svc_qty": ["1"] * len(sids),
                                                             "svc_priority": ["Routine"] * len(sids), "svc_note": [""] * len(sids)})


def test_price_lists_price_orders_bills_and_pharmacy(client, app):
    import json
    from datetime import date, timedelta
    from flask import g
    from hms import price_lists
    from hms.billing import new_bill
    from hms.drugs import ITEM_SQL
    from hms.inventory import stock_in
    from hms.pharmacy import issue_line, price_now
    login(client)
    today = date.today()
    st, tx, dolo = inv_ids(app)
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO lookups (category, value) VALUES ('insurance_company', 'Star Health')")
        db.commit()
        svc = {r["code"]: r for r in db.execute("SELECT id, code, price FROM services")}
    # the master: a list for one insurance company, service and item prices
    r = new_price_list(client, name="Star Health 2026", payer_type="Insurance", insurance_company="Star Health",
                       valid_from=str(today - timedelta(days=30)))
    lid = int(r.headers["Location"].rstrip("/").rsplit("/", 1)[1])
    set_prices(client, lid, "services", {svc["L001"]["id"]: "111", svc["L003"]["id"]: ""})
    set_prices(client, lid, "items", {dolo: "4.5"})
    page = client.get(f"/master/price-lists/{lid}?only=1").get_data(as_text=True)
    assert "Complete Blood Count" in page and "111.00" in page and "Fasting Blood Sugar" not in page
    assert "In force" in client.get("/master/price-lists/").get_data(as_text=True)
    bad = set_prices(client, lid, "services", {svc["L003"]["id"]: "abc"})
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM price_list_items WHERE list_id = ?", (lid,)).fetchone()[0] == 2
    # a second list in force for the same company and dates is refused; a copy (inactive) gets the prices ± %
    r = new_price_list(client, name="Star Health dup", payer_type="Insurance", insurance_company="Star Health")
    assert "already in force" in r.get_data(as_text=True)
    r = new_price_list(client, name="Star Health 2027", payer_type="Insurance", insurance_company="Star Health",
                       copy_from=lid, adjust="10", active="")
    copy = int(r.headers["Location"].rstrip("/").rsplit("/", 1)[1])
    with app.app_context():
        assert price_lists.list_price(get_db(), copy, service_id=svc["L001"]["id"]) == 122.1
    # an insured visit: ordered services take the list price where it has one
    t = token(client, "/patients/1/edit")
    ins = [{"ins_company": "Star Health", "ins_policy_number": "POL-9", "ins_valid_to": "2099-12-31"}]
    client.post("/patients/1/edit", data={"_csrf": t, **BASIC, "first_name": "Arun", "phone": "9800000001",
                                          "insurance_json": json.dumps(ins)})
    with app.app_context():
        iid = get_db().execute("SELECT id FROM patient_insurance WHERE patient_id = 1").fetchone()["id"]
    eid = enc_id(walk_in(client, 1, payer_type="Insurance", insurance_id=iid))
    picked = client.get(f"/emr/orders/services?q=Complete&eid={eid}").get_json()["results"]
    assert picked[0]["price"] == 111
    assert client.get("/emr/orders/services?q=Complete").get_json()["results"][0]["price"] == svc["L001"]["price"]
    order_services(client, 1, eid, [svc["L001"]["id"], svc["L003"]["id"]])
    with app.app_context():
        orders = {o["service_code"]: o for o in get_db().execute("SELECT * FROM service_orders WHERE encounter_id = ?", (eid,))}
    assert (orders["L001"]["rate"], orders["L001"]["price_list_id"]) == (111, lid)
    assert (orders["L003"]["rate"], orders["L003"]["price_list_id"]) == (svc["L003"]["price"], None)
    bill_orders(client, 1, [orders["L001"], orders["L003"]])
    with app.app_context():
        db = get_db()
        b = db.execute("SELECT * FROM bills WHERE encounter_id = ? AND bill_type = 'Services'", (eid,)).fetchone()
        assert b["price_list_id"] == lid and b["gross"] == 111 + svc["L003"]["price"]
        consult = db.execute("SELECT price_list_id FROM bills WHERE encounter_id = ? AND bill_type = 'Consultation'", (eid,)).fetchone()
        assert consult[0] == lid
    assert "Star Health 2026" in client.get(f"/billing/{b['id']}").get_data(as_text=True)
    assert "Star Health 2026" in client.get(f"/billing/{b['id']}/print").get_data(as_text=True)
    # pharmacy: the list's item price, else the batch selling price
    with app.test_request_context():
        db = get_db()
        g.user = db.execute("SELECT * FROM users WHERE username = 'admin'").fetchone()
        store = db.execute("SELECT id FROM inv_stores WHERE pharmacy_panel = 'OP'").fetchone()[0]
        stock_in(db, store, dolo, 50, "Opening", batch_no="B1", expiry="2099-01-01", cost=1, sale_price=3)
        item = db.execute(f"{ITEM_SQL} WHERE i.id = ?", (dolo,)).fetchone()
        e = db.execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone()
        insured, plain = new_bill(db, 1, e, "Pharmacy"), new_bill(db, 1, None, "Pharmacy")
        assert issue_line(db, insured, "X1", store, item, 10, "Dolo", "MRN") and issue_line(db, plain, "X2", store, item, 10, "Dolo", "MRN")
        rates = [db.execute("SELECT rate, amount FROM bill_items WHERE bill_id = ?", (b_,)).fetchone()[:] for b_ in (insured, plain)]
        assert rates == [(4.5, 45), (3, 30)]
        assert price_now(db, store, item, lid) == 4.5 and price_now(db, store, item) == 3
        db.rollback()
    # changing the list leaves orders and bills alone; once it has expired, the master price applies again
    set_prices(client, lid, "services", {svc["L001"]["id"]: "200"})
    t = token(client, f"/master/price-lists/{lid}/edit")
    client.post(f"/master/price-lists/{lid}/edit", data={"_csrf": t, "name": "Star Health 2026", "payer_type": "Insurance",
                "insurance_company": "Star Health", "valid_from": str(today - timedelta(days=30)),
                "valid_to": str(today - timedelta(days=1)), "active": "1"})
    order_services(client, 1, eid, [svc["R001"]["id"]])
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT rate FROM service_orders WHERE id = ?", (orders["L001"]["id"],)).fetchone()[0] == 111
        assert db.execute("SELECT gross FROM bills WHERE id = ?", (b["id"],)).fetchone()[0] == b["gross"]
        r001 = db.execute("SELECT rate, price_list_id FROM service_orders WHERE encounter_id = ? AND service_code = 'R001'", (eid,)).fetchone()
        assert tuple(r001) == (svc["R001"]["price"], None)
        assert price_lists.resolve(db, "Insurance", iid) is None
        assert db.execute("SELECT COUNT(*) FROM audit_log WHERE entity = 'price_list' AND action = 'prices'").fetchone()[0] >= 3
    # privileges: no menu, no access
    make_user(client, app, "fdnine")
    relogin(client, "fdnine")
    assert client.get("/master/price-lists/").status_code == 403


def test_price_list_for_payer_type_prices_ip_orders(client, app):
    login(client)
    with app.app_context():
        l001 = get_db().execute("SELECT id FROM services WHERE code = 'L001'").fetchone()[0]
    r = new_price_list(client, name="Self pay package", payer_type="Self pay")
    lid = int(r.headers["Location"].rstrip("/").rsplit("/", 1)[1])
    set_prices(client, lid, "services", {l001: "77"})
    pid, ipe, a = admit_for_test(client, app)
    order_services(client, pid, ipe, [l001])
    with app.app_context():
        line = get_db().execute("SELECT rate, amount FROM bill_items WHERE bill_id = ? AND service = 'order'", (a["bill_id"],)).fetchone()
    assert tuple(line) == (77, 77)
    assert "Self pay package" in client.get(f"/ip-billing/{a['id']}").get_data(as_text=True)


def test_price_lists_granted_on_upgrade(app):
    from hms.db import migrate
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO users (username, full_name, role, user_type) VALUES ('sm', 'Svc M', 'receptionist', 'Normal User')")
        uid = db.execute("SELECT id FROM users WHERE username = 'sm'").fetchone()[0]
        db.executemany("INSERT INTO user_privileges (user_id, menu, action) VALUES (?, 'services', ?)", [(uid, "view"), (uid, "edit")])
        db.execute("DROP TABLE price_list_items")
        db.execute("DROP TABLE price_lists")
        db.commit()
        migrate()
        got = {tuple(r) for r in db.execute("SELECT menu, action FROM user_privileges WHERE user_id = ? AND menu = 'price_lists'", (uid,))}
    assert got == {("price_lists", "view"), ("price_lists", "edit")}


# --- Phase 11: strict Content-Security-Policy (scripts only from static/*.js) -------------------------------

INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)(?![^>]*type=\"application/json\")[^>]*>", re.I)
INLINE_HANDLER = re.compile(r"<[a-z][^>]*\son[a-z]+\s*=", re.I)
# also handlers written inside a Jinja string, e.g. {{ 'onchange=…' if x }}, or right after a tag: {% if x %}onsubmit=…
JINJA_HANDLER = re.compile(r"""\{\{[^}]*['"]\s*on[a-z]+\s*=|(?:%\}|\}\})\s*on[a-z]+\s*=""", re.I)


def test_csp_allows_scripts_from_self_only(client):
    csp = client.get("/login").headers["Content-Security-Policy"]
    script_src = re.search(r"script-src ([^;]+)", csp).group(1).split()
    assert script_src == ["'self'"]


def test_templates_and_scripts_have_no_inline_code():
    """Every template keeps code in static/*.js: no inline <script> bodies, no on…= handlers, no javascript: links,
    and no script builds markup with handlers (the CSP would block them)."""
    import glob
    import os
    root = os.path.join(os.path.dirname(__file__), "..", "hms")
    problems = []
    for path in glob.glob(os.path.join(root, "templates", "**", "*.html"), recursive=True):
        text = open(path, encoding="utf8").read()
        for rx in (INLINE_SCRIPT, INLINE_HANDLER, JINJA_HANDLER, re.compile(r"javascript:", re.I)):
            for m in rx.finditer(text):
                problems.append(f"{os.path.relpath(path, root)}: {m.group(0)[:60]}")
    for path in glob.glob(os.path.join(root, "static", "*.js")) + glob.glob(os.path.join(root, "**", "*.py"), recursive=True):
        text = open(path, encoding="utf8").read()
        for m in re.finditer(r"""<[a-z][^>'"`]*\son(click|change|input|submit|load|error)=""", text):
            problems.append(f"{os.path.relpath(path, root)}: {m.group(0)[:60]}")
    assert not problems, "\n".join(problems)


def test_every_page_renders_without_inline_scripts(app, client):
    """Smoke test: every GET page without URL parameters renders for the admin, with no inline script code."""
    login(client)
    skip = {"auth.logout"}
    checked = 0
    for rule in app.url_map.iter_rules():
        if "GET" not in rule.methods or rule.arguments or rule.endpoint in skip or rule.endpoint == "static":
            continue
        r = client.get(rule.rule)
        assert r.status_code < 500, (rule.rule, r.status_code)  # some pages need a query (404 / redirect)
        if r.status_code == 200 and r.mimetype == "text/html":
            html = r.get_data(as_text=True)
            assert not INLINE_SCRIPT.search(html), rule.rule
            assert not INLINE_HANDLER.search(html), rule.rule
            assert "common.js" in html or "<script" not in html, rule.rule
            checked += 1
    assert checked > 50


# --- Phase 10: consignment stock (vendor-owned, invoiced only when used) -------------------------------------

def test_consignment_receipt_use_invoice_once_and_return(client, app):
    login(client)
    st, tx, dolo = inv_ids(app)
    main, ip = st["Pharmacy Main Store"], st["Inpatient Pharmacy Store"]
    t = token(client, "/vendors/new")
    client.post("/vendors/new", data={"_csrf": t, "code": "CV", "name": "Consign Pharma", "payment_terms_days": "15", "active": "1"})
    with app.app_context():
        db = get_db()
        vid = db.execute("SELECT id FROM vendors WHERE code = 'CV'").fetchone()[0]
        p = db.execute("SELECT * FROM patients WHERE deleted = 0 ORDER BY id LIMIT 1").fetchone()
        nil = db.execute("SELECT id FROM tax_groups WHERE name LIKE 'Nil%'").fetchone()[0]
    # a consignment GRN: 100 at 2.00, its batch flagged; not offered for a supplier invoice
    assert "Consignment (vendor-owned" in client.get("/purchase/grn/new?consignment=1").get_data(as_text=True)
    r = client.post("/purchase/grn/new", data={
        "_csrf": t, "vendor_id": vid, "store_id": main, "supplier_doc_no": "DC-1", "received_date": date.today().isoformat(),
        "consignment": "1", "item_id": [dolo], "po_line_id": [""], "batch_no": ["CB1"], "expiry_date": ["2032-12-31"],
        "qty": ["100"], "free_qty": [""], "rejected_qty": [""], "rate": ["2"], "discount_pct": [""], "tax_group_id": [nil],
        "mrp": ["5"], "action": "submit"}, follow_redirects=True).get_data(as_text=True)
    assert "submitted for approval" in r
    gid = last_id(app, "grns")
    assert "consignment stock added" in client.post(f"/purchase/grn/{gid}/decide", data={"_csrf": t, "action": "approve"},
                                                     follow_redirects=True).get_data(as_text=True)
    with app.app_context():
        db = get_db()
        b = db.execute("SELECT * FROM stock_batches WHERE batch_no = 'CB1'").fetchone()
        assert b["consignment"] == 1 and b["qty"] == 100 and b["vendor_id"] == vid
    html = client.get(f"/payables/invoices/new?vendor_id={vid}").get_data(as_text=True)
    assert "DC-1" not in html and "No approved goods receipts" in html
    # owned stock value leaves it out; the stock page shows it as consignment
    with app.app_context():
        from hms.inventory import stock_levels
        row = [x for x in stock_levels(get_db(), main) if x["id"] == dolo][0]
        assert row["consign_qty"] == 100 and row["value"] == 0
    # transfer 30 to the IP store keeps the flag; issue 12 to a patient, then the invoice returns 2 of them
    client.post("/stock/transfers/new", data={"_csrf": t, "from_store_id": main, "to_store_id": ip, "item_id": [dolo], "qty": ["30"]})
    with app.app_context():
        assert get_db().execute("SELECT consignment FROM stock_batches WHERE store_id = ? AND batch_no = 'CB1'", (ip,)).fetchone()[0] == 1
    client.post("/pharmacy/ip/store", data={"_csrf": t, "store_id": ip})
    r = client.post(f"/pharmacy/ip/patient/{p['id']}", data={"_csrf": t, "item_id": [dolo], "qty": ["12"]},
                    follow_redirects=True).get_data(as_text=True)
    assert "Pharmacy invoice PHM" in r
    # use so far: 12 × 2.00 (transfers are not use)
    html = client.get(f"/payables/consignment/?vendor_id={vid}").get_data(as_text=True)
    assert "Consign Pharma" in html and "24.00" in html and "Book supplier invoice" in html
    inv = {"_csrf": t, "vendor_id": vid, "supplier_invoice_no": "CINV-1", "invoice_date": date.today().isoformat(),
           "invoice_amount": "30"}
    assert "explain the difference" in client.post("/payables/consignment/invoice", data=inv,
                                                   follow_redirects=True).get_data(as_text=True)
    r = client.post("/payables/consignment/invoice", data={**inv, "invoice_amount": "24"}, follow_redirects=True).get_data(as_text=True)
    assert "booked for the consignment stock used" in r and "Consignment used" in r
    iid = last_id(app, "supplier_invoices")
    with app.app_context():
        db = get_db()
        x = db.execute("SELECT * FROM supplier_invoices WHERE id = ?", (iid,)).fetchone()
        assert x["consignment"] == 1 and x["grn_total"] == 24 and x["payable"] == 24
        assert db.execute("SELECT COUNT(*) FROM stock_moves WHERE invoice_id = ?", (iid,)).fetchone()[0] == 1
    # invoiced exactly once: nothing left to invoice
    assert "is waiting for an invoice" in client.post("/payables/consignment/invoice", data={**inv, "supplier_invoice_no": "CINV-2"},
                                                      follow_redirects=True).get_data(as_text=True)
    assert "CINV-1" not in client.get(f"/payables/consignment/?vendor_id={vid}").get_data(as_text=True)
    assert x["doc_no"] in client.get(f"/payables/consignment/?vendor_id={vid}&state=invoiced").get_data(as_text=True)
    # rejecting the invoice frees the use again
    client.post(f"/payables/invoices/{iid}/decide", data={"_csrf": t, "action": "reject", "note": "Wrong rate"})
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM stock_moves WHERE invoice_id = ?", (iid,)).fetchone()[0] == 0
    assert "Book supplier invoice" in client.get(f"/payables/consignment/?vendor_id={vid}").get_data(as_text=True)
    # unused stock goes back on a consignment return: no debit note to set off
    with app.app_context():
        bid = get_db().execute("SELECT id FROM stock_batches WHERE store_id = ? AND batch_no = 'CB1'", (main,)).fetchone()[0]
    r = client.post("/purchase/returns/new", data={"_csrf": t, "vendor_id": vid, "store_id": main, f"qty_{bid}": "70",
                                                   "reason": "Unused consignment", "action": "save"}, follow_redirects=True).get_data(as_text=True)
    assert "Consignment return" in r
    retid = last_id(app, "purchase_returns")
    r = client.post(f"/purchase/returns/{retid}/approve", data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    assert "taken out of Pharmacy Main Store" in r
    assert "set off on the next supplier invoice" not in r
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT consignment FROM purchase_returns WHERE id = ?", (retid,)).fetchone()[0] == 1
        assert db.execute("SELECT qty FROM stock_batches WHERE id = ?", (bid,)).fetchone()[0] == 0
    # a return is not use; still only the 12 issued are waiting
    html = client.get(f"/payables/consignment/?vendor_id={vid}").get_data(as_text=True)
    assert "24.00" in html and "Unused consignment" not in client.get(f"/payables/invoices/new?vendor_id={vid}").get_data(as_text=True)


def test_consignment_stock_never_merges_with_owned_stock(app):
    from hms.inventory import stock_in
    with app.app_context():
        db = get_db()
        st, _, dolo = inv_ids(app)
        a = stock_in(db, st["Pharmacy Main Store"], dolo, 5, "Stock entry", batch_no="M1", expiry="2031-01-01", cost=1)
        b = stock_in(db, st["Pharmacy Main Store"], dolo, 5, "GRN", batch_no="M1", expiry="2031-01-01", cost=1, consignment=1)
        assert a != b
        assert db.execute("SELECT consignment FROM stock_batches WHERE id = ?", (b,)).fetchone()[0] == 1


def test_consignment_granted_on_upgrade(app):
    from hms.db import migrate
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO users (username, full_name, role, user_type) VALUES ('ap', 'Acc P', 'receptionist', 'Normal User')")
        uid = db.execute("SELECT id FROM users WHERE username = 'ap'").fetchone()[0]
        db.executemany("INSERT INTO user_privileges (user_id, menu, action) VALUES (?, 'inv_invoices', ?)",
                       [(uid, "view"), (uid, "create"), (uid, "approve")])
        db.execute("ALTER TABLE grns DROP COLUMN consignment")
        db.commit()
        migrate()
        got = {tuple(r) for r in db.execute("SELECT menu, action FROM user_privileges WHERE user_id = ? AND menu = 'inv_consignment'", (uid,))}
    assert got == {("inv_consignment", "view"), ("inv_consignment", "create")}


# --- Phase 14: intake / output chart ------------------------------------------------------------------------

def test_io_fluid_day_and_shift_totals(app):
    from datetime import datetime as dt
    from hms import intake_output as io
    with app.app_context():
        db = get_db()
        assert io.day_start(db) == 7 * 60   # first nursing shift: Morning (07:00-14:00)
        assert io.fluid_day(db, dt(2026, 3, 2, 6, 59)) == date(2026, 3, 1)
        assert io.fluid_day(db, dt(2026, 3, 2, 7, 0)) == date(2026, 3, 2)
        assert io.bounds(db, date(2026, 3, 1)) == (dt(2026, 3, 1, 7), dt(2026, 3, 2, 7))
        rows = [{"direction": d, "volume_ml": v, "measured_at": at, "category": c} for d, v, at, c in (
            ("Intake", 500, "2026-03-01 08:00:00", "Oral"), ("Intake", 1000, "2026-03-01 15:00:00", "IV fluids"),
            ("Output", 600, "2026-03-01 22:00:00", "Urine"), ("Output", 400, "2026-03-02 06:00:00", "Urine"))]
        assert io.totals(rows) == {"intake": 1500, "output": 1000, "balance": 500, "count": 4}
        got = {n: t["balance"] for n, t, _ in io.by_shift(db, rows)}
        assert got == {"Morning": 500, "Evening": 1000, "Night": -1000}
        assert io.by_category(rows)["Output"] == {"Urine": 1000}


def test_io_nurse_charts_intake_and_output(client, app):
    login(client)
    pid, ipe, a = admit_for_test(client, app)
    aid = a["id"]
    today = date.today()
    y, d1 = today - timedelta(days=2), today - timedelta(days=1)  # whole days in the past: any time of day
    with app.app_context():
        db = get_db()
        db.execute("UPDATE admissions SET arrived_at = ? WHERE id = ?", (f"{today - timedelta(days=3)} 10:00:00", aid))
        db.commit()
    t = token(client, f"/nursing/io/{aid}")
    url = f"/nursing/io/{aid}/record"
    def rec(day, hm, direction, category, ml, **kw):
        return client.post(url, data={"_csrf": t, "measured_day": str(day), "measured_time": hm, "direction": direction,
                                      "category": category, "volume_ml": str(ml), **kw}, follow_redirects=True).get_data(as_text=True)
    assert "recorded" in rec(y, "08:00", "Intake", "Oral", 500)
    assert "recorded" in rec(y, "15:00", "Intake", "IV fluids", 1000, detail="NS 0.9%")
    assert "recorded" in rec(y, "22:00", "Output", "Urine", 600)
    assert "recorded" in rec(d1, "06:00", "Output", "Urine", 400)       # night shift: still yesterday's fluid day
    # rules
    assert "in the future" in rec(today + timedelta(days=1), "08:00", "Intake", "Oral", 100)
    assert "before the patient arrived" in rec(today - timedelta(days=4), "08:00", "Intake", "Oral", 100)
    assert "Other: describe it in Detail" in rec(y, "09:00", "Output", "Other", 50)
    assert "Enter the volume in mL" in rec(y, "09:00", "Output", "Urine", 20000)
    assert "Choose the kind of output" in rec(y, "09:00", "Output", "Oral", 100)
    page = client.get(f"/nursing/io/{aid}?date={y}").get_data(as_text=True)
    assert "1500 mL" in page and "1000 mL" in page and "+500 mL" in page and "NS 0.9%" in page
    assert "-1000" in page    # night shift: output only
    # the station list shows the balance since admission
    with app.app_context():
        from hms import intake_output as io
        db = get_db()
        b = io.balances(db, [aid], y)[aid]
        assert (b["intake"], b["output"], b["balance"], b["cumulative"]) == (1500, 1000, 500, 500)
        st = db.execute("""SELECT sn.id FROM ip_beds bd JOIN ip_wards w ON w.id = bd.ward_id
                           JOIN ip_stations sn ON sn.id = w.station_id WHERE bd.bed_no = 'M-01'""").fetchone()
    html = client.get(f"/nursing/io/?station_id={st[0]}").get_data(as_text=True)
    assert a["id"] and "Open chart" in html and "+500" in html
    # entered in error: removed, restorable
    with app.app_context():
        xid = get_db().execute("SELECT id FROM io_entries WHERE category = 'Oral'").fetchone()[0]
    assert "Entry removed" in client.post(f"/nursing/io/entry/{xid}/delete", data={"_csrf": t},
                                          follow_redirects=True).get_data(as_text=True)
    assert "+0 mL" not in client.get(f"/nursing/io/{aid}?date={y}").get_data(as_text=True)
    with app.app_context():
        from hms import intake_output as io
        assert io.balances(get_db(), [aid], y)[aid]["balance"] == 0
    assert "Intake / output entry" in client.get("/master/deleted/").get_data(as_text=True)
    # print is audited
    assert "Intake / Output Chart" in client.get(f"/nursing/io/{aid}/print?date={y}").get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM audit_log WHERE action = 'print_io'").fetchone()[0] == 1
    # nothing before arrival or after discharge
    with app.app_context():
        db = get_db()
        db.execute("UPDATE admissions SET arrived_at = NULL WHERE id = ?", (aid,))
        db.commit()
    assert "Mark the patient arrived" in rec(d1, "08:00", "Intake", "Oral", 100)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE admissions SET status = 'Discharged' WHERE id = ?", (aid,))
        db.commit()
    assert "not admitted" in rec(d1, "08:00", "Intake", "Oral", 100)


def test_io_menu_granted_on_upgrade(app):
    from hms.db import migrate
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO users (username, full_name, role, user_type) VALUES ('nu', 'Nurse U', 'receptionist', 'Nurse')")
        uid = db.execute("SELECT id FROM users WHERE username = 'nu'").fetchone()[0]
        db.executemany("INSERT INTO user_privileges (user_id, menu, action) VALUES (?, 'nursing_mar', ?)",
                       [(uid, "view"), (uid, "create"), (uid, "print")])
        db.execute("DROP TABLE io_entries")
        db.commit()
        migrate()
        got = {tuple(r) for r in db.execute("SELECT menu, action FROM user_privileges WHERE user_id = ? AND menu = 'nursing_io'", (uid,))}
    assert got == {("nursing_io", "view"), ("nursing_io", "create"), ("nursing_io", "print")}


# --- Phase 15: verbal orders taken by nurses, verified by the doctor --------------------------------------------

def test_verbal_orders_by_nurse_and_doctor_verification(client, app):
    from hms import verbal_orders as vo
    login(client)
    pid, ipe, a = admit_for_test(client, app)      # Dr. Asha (doctor 1)
    aid = a["id"]
    with app.app_context():
        db = get_db()
        svc = db.execute("SELECT id, name FROM services WHERE active = 1 ORDER BY id LIMIT 1").fetchone()
    # a nurse with only the verbal-order menu uses the EMR's lookups, not the EMR
    make_user(client, app, "vnurse", ["nursing_verbal:view", "nursing_verbal:create"])
    relogin(client, "vnurse")
    assert client.get("/emr/").status_code == 403
    assert client.get("/emr/orders/services?q=a").status_code == 200
    assert client.get("/emr/drugs/search?q=para").status_code == 200
    assert client.get(f"/emr/allergies/patient/{pid}/check?drug=X").status_code == 200
    page = client.get(f"/nursing/verbal/{aid}").get_data(as_text=True)
    assert "Read back to the doctor" in page and "Place verbal order" in page
    t = token(client, f"/nursing/verbal/{aid}")
    svc_data = {"_csrf": t, "svc_id": [svc["id"]], "svc_qty": ["1"], "svc_priority": ["Urgent"], "svc_note": ["fever"]}
    assert "Choose the doctor who gave the order" in client.post(f"/nursing/verbal/{aid}/services", data=svc_data,
                                                                 follow_redirects=True).get_data(as_text=True)
    assert "Read the order back" in client.post(f"/nursing/verbal/{aid}/services", data={**svc_data, "doctor_id": 1},
                                                follow_redirects=True).get_data(as_text=True)
    r = client.post(f"/nursing/verbal/{aid}/services", data={**svc_data, "doctor_id": 1, "read_back": "1"},
                    follow_redirects=True).get_data(as_text=True)
    assert "charged to the IP account" in r and "Awaiting verification" in r
    med = {"_csrf": t, "drug": "ORS sachet", "dose": "1 sachet", "route": "Oral", "frequency": "OD (once daily)",
           "duration": "2 days", "doctor_id": 1, "read_back": "1"}
    assert "added (to the Inpatient Panel)" in client.post(f"/nursing/verbal/{aid}/medicine", data=med,
                                                           follow_redirects=True).get_data(as_text=True)
    with app.app_context():
        db = get_db()
        rows = db.execute("SELECT * FROM verbal_orders WHERE admission_id = ? ORDER BY id", (aid,)).fetchall()
        assert [(r["kind"], r["doctor_id"], r["status"]) for r in rows] == [("Service", 1, "Pending"), ("Medicine", 1, "Pending")]
        o = db.execute("SELECT * FROM service_orders WHERE id = ?", (rows[0]["service_order_id"],)).fetchone()
        assert o["encounter_id"] == ipe and o["bill_id"] == a["bill_id"] and o["priority"] == "Urgent"
        m = db.execute("SELECT * FROM medications WHERE id = ?", (rows[1]["medication_id"],)).fetchone()
        assert m["encounter_id"] == ipe and m["dispense_status"] == "Pending"
        assert not vo.overdue(rows[0])
        assert vo.overdue({**dict(rows[0]), "ordered_at": "2020-01-01 08:00:00"})
    # the IP chart flags them
    client.post("/logout", data={"_csrf": token(client, "/account")})
    login(client)
    assert "2 verbal orders to verify" in client.get(f"/emr/patient/{pid}?eid={ipe}").get_data(as_text=True)
    # another doctor can't verify them; Dr. Asha can
    for name, did in (("rahul", 2), ("asha", 1)):
        eid = make_employee(client, app, f"Dr {name}", "Doctor")
        make_login(client, eid, name, ["emr_verbal:view", "emr_verbal:verify", "emr_patients:view"])
        with app.app_context():
            db = get_db()
            db.execute("UPDATE users SET role = 'doctor', doctor_id = ? WHERE id = ?", (did, eid))
            db.commit()
    relogin(client, "rahul")
    assert "ORS sachet" not in client.get("/emr/verbal-orders/").get_data(as_text=True)
    t = token(client, "/emr/verbal-orders/")
    assert "Only the doctor who gave" in client.post("/emr/verbal-orders/verify", data={"_csrf": t, "ids": [rows[0]["id"]]},
                                                     follow_redirects=True).get_data(as_text=True)
    relogin(client, "asha")
    html = client.get("/emr/verbal-orders/").get_data(as_text=True)
    assert "ORS sachet" in html and "Awaiting verification" in html
    t = token(client, "/emr/verbal-orders/")
    assert "2 verbal orders verified" in client.post("/emr/verbal-orders/verify", data={
        "_csrf": t, "ids": [r["id"] for r in rows], "note": "Confirmed"}, follow_redirects=True).get_data(as_text=True)
    with app.app_context():
        assert {r[0] for r in get_db().execute("SELECT status FROM verbal_orders")} == {"Verified"}
    # no orders before the patient is in bed
    relogin(client, "vnurse")
    with app.app_context():
        db = get_db()
        db.execute("UPDATE admissions SET arrived_at = NULL WHERE id = ?", (aid,))
        db.commit()
    assert "Mark the patient arrived" in client.post(f"/nursing/verbal/{aid}/medicine", data={**med, "_csrf": token(client, "/account")},
                                                     follow_redirects=True).get_data(as_text=True)


def test_verbal_menus_granted_on_upgrade(app):
    from hms.db import migrate
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO users (username, full_name, role, user_type) VALUES ('vu', 'V U', 'receptionist', 'Nurse')")
        db.execute("INSERT INTO users (username, full_name, role, user_type) VALUES ('du', 'D U', 'doctor', 'Doctor')")
        nu, du = [db.execute("SELECT id FROM users WHERE username = ?", (n,)).fetchone()[0] for n in ("vu", "du")]
        db.executemany("INSERT INTO user_privileges (user_id, menu, action) VALUES (?, ?, ?)",
                       [(nu, "nursing_mar", "view"), (nu, "nursing_mar", "create"), (du, "emr_patients", "consult")])
        db.execute("DROP TABLE verbal_orders")
        db.commit()
        migrate()
        got = {tuple(r) for r in db.execute("""SELECT user_id, menu, action FROM user_privileges
                                               WHERE menu IN ('nursing_verbal', 'emr_verbal')""")}
    assert got == {(nu, "nursing_verbal", "view"), (nu, "nursing_verbal", "create"),
                   (du, "emr_verbal", "view"), (du, "emr_verbal", "verify")}


# --- Phase 16: patient indent (consumables from the station's sub-store, replaced from the main store) -----------

def test_patient_indent_issue_charge_and_replacement_request(client, app):
    login(client)
    st, tx, dolo = inv_ids(app)
    pid, ipe, a = admit_for_test(client, app)
    aid = a["id"]
    t = token(client, "/master/drugs/items")
    client.post("/master/drugs/items", data={"_csrf": t, "item_type": "Consumable", "brand_name": "Surgical gloves 7.0",
                                             "code": "GLV7", "uom": "Pair", "price": "15", "tax_group_id": tx["GST 12%"], "active": "1"})
    client.post("/master/inventory/stores", data={"_csrf": t, "name": "Ward 1 Store", "store_type": "Sub",
                                                  "main_store_id": st["General Main Store"], "active": "1"})
    with app.app_context():
        db = get_db()
        glv = db.execute("SELECT id FROM drug_items WHERE code = 'GLV7'").fetchone()[0]
        sub = db.execute("SELECT id FROM inv_stores WHERE name = 'Ward 1 Store'").fetchone()[0]
        nil = db.execute("SELECT id FROM tax_groups WHERE name LIKE 'Nil%'").fetchone()[0]
        stn = db.execute("""SELECT sn.* FROM ip_beds b JOIN ip_wards w ON w.id = b.ward_id
                            JOIN ip_stations sn ON sn.id = w.station_id WHERE b.bed_no = 'M-01'""").fetchone()  # bed of admit_for_test
    # no sub-store on the station yet
    assert "has no sub-store" in client.get(f"/nursing/indent/new?aid={aid}", follow_redirects=True).get_data(as_text=True)
    # Bed Master: only a sub-store can be the station's store
    form = {"_csrf": t, "name": stn["name"], "code": stn["code"] or "", "floor_id": stn["floor_id"], "active": "1"}
    assert "Choose an active sub-store" in client.post(f"/master/ip/stations/{stn['id']}", data={**form, "store_id": st["General Main Store"]},
                                                       follow_redirects=True).get_data(as_text=True)
    assert "saved" in client.post(f"/master/ip/stations/{stn['id']}", data={**form, "store_id": sub},
                                  follow_redirects=True).get_data(as_text=True)
    # first stock: into the main store, then issued to the station's store
    client.post("/stock/entries/new", data={"_csrf": t, "store_id": st["General Main Store"], "item_id": [glv], "batch_no": ["G1"],
                                            "expiry_date": ["2031-01-31"], "qty": ["50"], "cost": ["10"], "sale_price": ["15"],
                                            "tax_group_id": [nil]})
    client.post("/stock/transfers/new", data={"_csrf": t, "from_store_id": st["General Main Store"], "to_store_id": sub,
                                              "item_id": [glv], "qty": ["20"]})
    html = client.get(f"/nursing/indent/?station_id={stn['id']}").get_data(as_text=True)
    assert "Ward 1 Store" in html and "New indent" in html
    assert "In the station store" in client.get(f"/nursing/indent/new?aid={aid}").get_data(as_text=True)
    url = f"/nursing/indent/new?aid={aid}"
    post = lambda items, qtys: client.post(url, data={"_csrf": t, "aid": aid, "item_id": items, "qty": qtys, "action": "save"},
                                           follow_redirects=True).get_data(as_text=True)
    assert "only 20 usable in Ward 1 Store" in post([glv], ["25"])
    assert "is a medicine" in post([dolo], ["2"])
    r = post([glv], ["4"])
    assert "issued from Ward 1 Store and charged to the IP account" in r and "replacement request SR" in r
    with app.app_context():
        db = get_db()
        x = db.execute("SELECT * FROM patient_indents").fetchone()
        ln = db.execute("SELECT * FROM patient_indent_lines WHERE indent_id = ?", (x["id"],)).fetchone()
        bi = db.execute("SELECT * FROM bill_items WHERE id = ?", (ln["bill_item_id"],)).fetchone()
        assert bi["bill_id"] == a["bill_id"] and bi["qty"] == 4 and bi["amount"] == 60 and x["store_id"] == sub
        assert db.execute("SELECT SUM(qty) FROM stock_batches WHERE store_id = ? AND item_id = ?", (sub, glv)).fetchone()[0] == 16
        req = db.execute("SELECT * FROM store_requests WHERE id = ?", (x["request_id"],)).fetchone()
        assert (req["from_store_id"], req["to_store_id"], req["status"]) == (sub, st["General Main Store"], "Pending")
        rl = db.execute("SELECT * FROM store_request_lines WHERE request_id = ?", (req["id"],)).fetchall()
        assert [(l["item_id"], l["qty"]) for l in rl] == [(glv, 4)]
        assert db.execute("SELECT net FROM bills WHERE id = ?", (a["bill_id"],)).fetchone()[0] >= 60
    # the main store replaces what was used
    r = client.post(f"/stock/requests/{req['id']}/issue", data={"_csrf": t, f"issue_{rl[0]['id']}": "4"},
                    follow_redirects=True).get_data(as_text=True)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT SUM(qty) FROM stock_batches WHERE store_id = ? AND item_id = ?", (sub, glv)).fetchone()[0] == 20
        assert db.execute("SELECT status FROM store_requests WHERE id = ?", (req["id"],)).fetchone()[0] == "Issued"
    html = client.get(f"/nursing/indent/{x['id']}").get_data(as_text=True)
    assert x["indent_no"] in html and req["req_no"] in html and "60.00" in html
    assert "Patient Indent" in client.get(f"/nursing/indent/{x['id']}/print").get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM audit_log WHERE entity = 'patient_indent' AND action = 'print'").fetchone()[0] == 1
    # not before arrival
    with app.app_context():
        db = get_db()
        db.execute("UPDATE admissions SET arrived_at = NULL WHERE id = ?", (aid,))
        db.commit()
    assert "Mark the patient arrived" in client.get(url, follow_redirects=True).get_data(as_text=True)


def test_patient_indent_menu_granted_on_upgrade(app):
    from hms.db import migrate
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO users (username, full_name, role, user_type) VALUES ('iu', 'I U', 'receptionist', 'Nurse')")
        uid = db.execute("SELECT id FROM users WHERE username = 'iu'").fetchone()[0]
        db.executemany("INSERT INTO user_privileges (user_id, menu, action) VALUES (?, 'nursing_mar', ?)",
                       [(uid, "view"), (uid, "create"), (uid, "print"), (uid, "delete")])
        db.execute("DROP TABLE patient_indent_lines")
        db.execute("DROP TABLE patient_indents")
        db.commit()
        migrate()
        got = {tuple(r) for r in db.execute("SELECT menu, action FROM user_privileges WHERE user_id = ? AND menu = 'nursing_indent'", (uid,))}
    assert got == {("nursing_indent", "view"), ("nursing_indent", "create"), ("nursing_indent", "print")}


# ---------------- encounter types and doctor fees ----------------

def doctor_fees_post(client, did, fees, name="Dr. Asha Menon"):
    """Edit doctor `did` with {encounter_type_id: fee} ticked."""
    t = token(client, f"/doctors/{did}/edit")
    data = {"_csrf": t, "full_name": name, "clinic_id": "1", "active": "1", **PROFILE}
    data.pop("et_1"), data.pop("fee_1")
    for tid, fee in fees.items():
        data[f"et_{tid}"], data[f"fee_{tid}"] = "1", str(fee)
    return client.post(f"/doctors/{did}/edit", data=data, follow_redirects=True).get_data(as_text=True)


def test_encounter_types_master_and_doctor_fees(client, app):
    login(client)
    page = client.get("/master/encounter-types/").get_data(as_text=True)
    for name in ("Normal", "Emergency", "Follow Up", "Dental", "Ophthalmology"):
        assert name in page
    t = token(client, "/master/encounter-types/")
    r = client.post("/master/encounter-types/", data={"_csrf": t, "name": "physiotherapy", "base_type": "OP",
                                                     "active": "1"}, follow_redirects=True).get_data(as_text=True)
    assert "Encounter type saved" in r
    r = client.post("/master/encounter-types/", data={"_csrf": t, "name": "Physiotherapy", "base_type": "OP"},
                    follow_redirects=True).get_data(as_text=True)
    assert "already exists" in r
    # doctor 1 sees Normal (350) and Dental (600) only; at least one type is needed
    assert "Tick at least one encounter type" in doctor_fees_post(client, 1, {})
    assert "Doctor saved" in doctor_fees_post(client, 1, {1: 350, 4: 600})
    assert "Dental 600.00" in client.get("/doctors/").get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT consultation_fee FROM doctors WHERE id = 1").fetchone()[0] == 350
    form = client.get("/encounters/new?patient_id=3&doctor_id=1").get_data(as_text=True)
    assert "Dental — 600.00" in form and "Emergency — " not in form
    assert '"follow_up"' in form  # the doctors' types for the script
    # a type the doctor doesn't see is refused
    r = walk_in(client, 3, encounter_type_id="2")
    assert r.status_code == 200 and "Choose an encounter type this doctor sees" in r.get_data(as_text=True)
    r = walk_in(client, 3, encounter_type_id="4")
    eid = int(r.headers["Location"].split("?")[0].rsplit("/", 1)[1])
    year = date.today().year
    with app.app_context():
        db = get_db()
        e = db.execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone()
        line = db.execute("""SELECT i.* FROM bill_items i JOIN bills b ON b.id = i.bill_id
                             WHERE b.encounter_id = ? AND i.service = 'consultation'""", (eid,)).fetchone()
    assert e["encounter_type"] == "OP" and e["encounter_type_name"] == "Dental" and e["encounter_no"] == f"OP{year}000001"
    assert line["description"] == "Consultation (Dental) – Dr. Asha Menon" and line["amount"] == 600
    assert "Dental" in client.get(f"/encounters/{eid}").get_data(as_text=True)
    assert "Dental" in client.get("/encounters/").get_data(as_text=True)
    # edit: Dental → Normal follows the fee (nothing paid yet); OP can't become ER
    t = token(client, f"/encounters/{eid}/edit")
    base = {"_csrf": t, "doctor_id": "1", "payer_type": "Self pay"}
    assert client.post(f"/encounters/{eid}/edit", data={**base, "encounter_type_id": "1"}).status_code == 302
    with app.app_context():
        db = get_db()
        assert db.execute("""SELECT i.amount FROM bill_items i JOIN bills b ON b.id = i.bill_id
                             WHERE b.encounter_id = ? AND i.service = 'consultation'""", (eid,)).fetchone()[0] == 350
        assert db.execute("SELECT encounter_type_name FROM encounters WHERE id = ?", (eid,)).fetchone()[0] == "Normal"
    # doctor 2 does emergencies at 1000: an ER number and the ER fee
    assert "Doctor saved" in doctor_fees_post(client, 2, {1: 800, 2: 1000}, name="Dr. Rahul Varma")
    r = walk_in(client, 4, doctor_id=2, encounter_type_id="2")
    er = int(r.headers["Location"].split("?")[0].rsplit("/", 1)[1])
    with app.app_context():
        db = get_db()
        e = db.execute("SELECT * FROM encounters WHERE id = ?", (er,)).fetchone()
        b = db.execute("SELECT net FROM bills WHERE encounter_id = ?", (er,)).fetchone()
    assert e["encounter_no"] == f"ER{year}000001" and e["encounter_type"] == "ER" and b["net"] == 1000
    t = token(client, f"/encounters/{er}/edit")
    r = client.post(f"/encounters/{er}/edit", data={"_csrf": t, "doctor_id": "2", "payer_type": "Self pay",
                                                    "encounter_type_id": "1"}, follow_redirects=True)
    assert "choose a type that runs as ER" in r.get_data(as_text=True)
    # a used type can't switch between OP and ER; an inactive type isn't offered
    t = token(client, "/master/encounter-types/2")
    r = client.post("/master/encounter-types/2", data={"_csrf": t, "name": "Emergency", "base_type": "OP", "active": "1"},
                    follow_redirects=True).get_data(as_text=True)
    assert "cannot change between OP and ER" in r
    client.post("/master/encounter-types/4", data={"_csrf": t, "name": "Dental", "base_type": "OP"})
    assert "Dental — " not in client.get("/encounters/new?patient_id=3&doctor_id=1").get_data(as_text=True)


def test_encounter_types_on_upgrade(app):
    from hms.db import migrate
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO users (username, full_name, role, user_type) VALUES ('cu', 'C U', 'receptionist', 'Normal User')")
        uid = db.execute("SELECT id FROM users WHERE username = 'cu'").fetchone()[0]
        db.executemany("INSERT INTO user_privileges (user_id, menu, action) VALUES (?, 'clinics', ?)",
                       [(uid, "view"), (uid, "edit")])
        did = db.execute("SELECT id FROM doctors ORDER BY id").fetchone()[0]
        pid = db.execute("SELECT id FROM patients ORDER BY id").fetchone()[0]
        db.execute("UPDATE doctors SET consultation_fee = 450 WHERE id = ?", (did,))
        for no, typ, visit in (("OP1", "OP", "New"), ("OP2", "OP", "Follow-up"), ("ER1", "ER", "New")):
            db.execute("""INSERT INTO encounters (encounter_no, encounter_type, patient_id, doctor_id, visit_type)
                          VALUES (?, ?, ?, ?, ?)""", (no, typ, pid, did, visit))
        db.execute("UPDATE encounters SET encounter_type_id = NULL, encounter_type_name = NULL")
        db.execute("DROP TABLE doctor_fees")
        db.execute("DROP TABLE encounter_types")
        db.commit()
        migrate()
        fees = {r["name"]: r["fee"] for r in db.execute(
            """SELECT t.name, f.fee FROM doctor_fees f JOIN encounter_types t ON t.id = f.encounter_type_id
               WHERE f.doctor_id = ?""", (did,))}
        names = dict(db.execute("SELECT encounter_no, encounter_type_name FROM encounters WHERE encounter_no IN ('OP1', 'OP2', 'ER1')").fetchall())
        got = {tuple(r) for r in db.execute("SELECT menu, action FROM user_privileges WHERE user_id = ? AND menu = 'encounter_types'", (uid,))}
    assert fees == {"Normal": 450, "Emergency": 450, "Follow Up": 450}
    assert names == {"OP1": "Normal", "OP2": "Follow Up", "ER1": "Emergency"}
    assert got == {("encounter_types", "view"), ("encounter_types", "edit")}


def ivf_setup(app):
    """A female and a male patient, and the IVF couple-visit type's id."""
    with app.app_context():
        db = get_db()
        pats = db.execute("SELECT id, full_name FROM patients ORDER BY id").fetchall()
        f, m = pats[0], pats[1]
        db.execute("UPDATE patients SET gender = 'Female' WHERE id = ?", (f["id"],))
        db.execute("UPDATE patients SET gender = 'Male' WHERE id = ?", (m["id"],))
        db.commit()
        ivf = db.execute("SELECT id FROM encounter_types WHERE couple_visit = 1").fetchone()[0]
    return f, m, ivf


def test_ivf_couple_link_and_couple_visit(client, app):
    login(client)
    f, m, ivf = ivf_setup(app)
    assert "Both partners" in client.get("/master/encounter-types/").get_data(as_text=True)
    # link: start from the female partner, search the male partner
    page = client.get(f"/ivf/couples/new?patient_id={f['id']}&q={m['full_name'][:4]}").get_data(as_text=True)
    assert "Find the male partner" in page and m["full_name"] in page and "Choose" in page
    t = token(client, f"/ivf/couples/new?female_id={f['id']}&male_id={m['id']}")
    r = client.post("/ivf/couples/new", data={"_csrf": t, "female_id": m["id"], "male_id": f["id"]},
                    follow_redirects=True).get_data(as_text=True)
    assert "the female partner must be Female" in r and "the male partner must be Male" in r
    r = client.post("/ivf/couples/new", data={"_csrf": t, "female_id": f["id"], "male_id": m["id"],
                                             "married_since": "2018-02-14", "notes": "Trying 4 years"})
    assert r.status_code == 302
    cid = int(r.headers["Location"].rsplit("/", 1)[1])
    year = date.today().year
    page = client.get(f"/ivf/couples/{cid}").get_data(as_text=True)
    assert f"CPL{year}000001" in page and f["full_name"] in page and m["full_name"] in page
    assert "already linked in couple" in client.post(
        "/ivf/couples/new", data={"_csrf": t, "female_id": f["id"], "male_id": m["id"]},
        follow_redirects=True).get_data(as_text=True)
    assert f"CPL{year}000001" in client.get(f"/patients/{m['id']}").get_data(as_text=True)
    assert f"CPL{year}000001" in client.get("/ivf/couples").get_data(as_text=True)
    # doctor 1 sees Normal (300) and IVF (2000); a couple visit asked for the male partner opens both
    assert "Doctor saved" in doctor_fees_post(client, 1, {1: 300, ivf: 2000})
    form = client.get(f"/encounters/new?patient_id={m['id']}&doctor_id=1").get_data(as_text=True)
    assert "IVF — 2000.00 (couple visit)" in form and "Couple CPL" in form
    r = walk_in(client, m["id"], encounter_type_id=str(ivf))
    assert r.status_code == 302
    eid_m = int(r.headers["Location"].split("?")[0].rsplit("/", 1)[1])
    with app.app_context():
        db = get_db()
        em = db.execute("SELECT * FROM encounters WHERE id = ?", (eid_m,)).fetchone()
        ef = db.execute("SELECT * FROM encounters WHERE id = ?", (em["partner_encounter_id"],)).fetchone()
        bills = {r["encounter_id"]: r for r in db.execute(
            "SELECT b.*, i.description FROM bills b JOIN bill_items i ON i.bill_id = b.id WHERE b.encounter_id IN (?, ?)",
            (em["id"], ef["id"]))}
    assert ef["patient_id"] == f["id"] and ef["partner_encounter_id"] == em["id"]
    assert em["couple_id"] == ef["couple_id"] == cid and em["token_no"] == ef["token_no"]
    assert em["encounter_type_name"] == ef["encounter_type_name"] == "IVF" and ef["doctor_id"] == em["doctor_id"] == 1
    assert list(bills) == [ef["id"]] and bills[ef["id"]]["net"] == 2000
    assert bills[ef["id"]]["description"] == "Consultation (IVF) – Dr. Asha Menon"
    page = client.get(f"/encounters/{eid_m}").get_data(as_text=True)
    assert "Couple visit" in page and ef["encounter_no"] in page and "billed on the female partner" in page
    chart = client.get(f"/emr/patient/{f['id']}?eid={ef['id']}").get_data(as_text=True)
    assert "Couple visit" in chart and em["encounter_no"] in chart
    assert ef["encounter_no"] in client.get(f"/ivf/couples/{cid}").get_data(as_text=True)
    # an unlinked patient can't have a couple visit
    with app.app_context():
        other = get_db().execute("SELECT id FROM patients WHERE id NOT IN (?, ?) ORDER BY id", (f["id"], m["id"])).fetchone()[0]
    r = walk_in(client, other, encounter_type_id=str(ivf))
    assert r.status_code == 200 and "not linked to a partner" in r.get_data(as_text=True)
    # edit: a couple visit stays a couple visit; a new doctor moves both partners
    t = token(client, f"/encounters/{ef['id']}/edit")
    base = {"_csrf": t, "payer_type": "Self pay"}
    r = client.post(f"/encounters/{ef['id']}/edit", data={**base, "doctor_id": "1", "encounter_type_id": "1"},
                    follow_redirects=True)
    assert "is a couple visit" in r.get_data(as_text=True)
    assert "Doctor saved" in doctor_fees_post(client, 2, {1: 800, ivf: 2500}, name="Dr. Rahul Varma")
    assert client.post(f"/encounters/{ef['id']}/edit",
                       data={**base, "doctor_id": "2", "encounter_type_id": str(ivf)}).status_code == 302
    with app.app_context():
        db = get_db()
        em2 = db.execute("SELECT * FROM encounters WHERE id = ?", (em["id"],)).fetchone()
        ef2 = db.execute("SELECT * FROM encounters WHERE id = ?", (ef["id"],)).fetchone()
        fee = db.execute("SELECT net FROM bills WHERE encounter_id = ?", (ef["id"],)).fetchone()[0]
    assert em2["doctor_id"] == ef2["doctor_id"] == 2 and em2["token_no"] == ef2["token_no"] and fee == 2500
    # unlinking waits for the open visit; cancelling one partner's encounter cancels both
    t = token(client, f"/ivf/couples/{cid}")
    r = client.post(f"/ivf/couples/{cid}/unlink", data={"_csrf": t, "reason": "Separated"}, follow_redirects=True)
    assert "open couple visit" in r.get_data(as_text=True)
    t = token(client, f"/encounters/{em['id']}")
    r = client.post(f"/encounters/{em['id']}/cancel", data={"_csrf": t, "reason": "Wrong day"},
                    follow_redirects=True).get_data(as_text=True)
    assert "cancelled too" in r
    with app.app_context():
        db = get_db()
        assert {r[0] for r in db.execute("SELECT status FROM encounters WHERE couple_id = ?", (cid,))} == {"Cancelled"}
        assert db.execute("SELECT status FROM bills WHERE encounter_id = ?", (ef["id"],)).fetchone()[0] == "Cancelled"
    r = client.post(f"/ivf/couples/{cid}/unlink", data={"_csrf": t, "reason": "Separated"},
                    follow_redirects=True).get_data(as_text=True)
    assert "unlinked" in r and "Separated" in r
    assert "Link partner (IVF couple)" in client.get(f"/patients/{f['id']}").get_data(as_text=True)
    # either partner can be linked again
    r = client.post("/ivf/couples/new", data={"_csrf": t, "female_id": f["id"], "male_id": m["id"]})
    assert r.status_code == 302


def test_ivf_couples_on_upgrade(app):
    from hms.db import migrate
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO users (username, full_name, role, user_type) VALUES ('fo', 'F O', 'receptionist', 'Normal User')")
        uid = db.execute("SELECT id FROM users WHERE username = 'fo'").fetchone()[0]
        db.executemany("INSERT INTO user_privileges (user_id, menu, action) VALUES (?, 'patients', ?)",
                       [(uid, "view"), (uid, "create"), (uid, "delete")])
        db.execute("DROP TABLE ivf_couples")
        db.execute("DELETE FROM encounter_types WHERE couple_visit = 1")
        db.commit()
        migrate()
        acts = {r[0] for r in db.execute("SELECT action FROM user_privileges WHERE user_id = ? AND menu = 'ivf_couples'",
                                          (uid,))}
        t = db.execute("SELECT * FROM encounter_types WHERE couple_visit = 1").fetchall()
    assert acts == {"view", "create"} and len(t) == 1 and t[0]["name"] == "IVF" and t[0]["base_type"] == "OP"


IVF_WITNESS = {}


def ivf_witness(app):
    """A second login that witnesses lab steps (freezing, thawing); cyc_post sends it by default."""
    with app.app_context():
        db = get_db()
        row = db.execute("SELECT id FROM users WHERE username = 'ivfwitness'").fetchone()
        if row is None:
            db.execute("INSERT INTO users (username, full_name, role, user_type, password_hash) SELECT 'ivfwitness', "
                       "'Ivy Witness', 'receptionist', 'Normal User', password_hash FROM users WHERE username = 'admin'")
            db.commit()
            row = db.execute("SELECT id FROM users WHERE username = 'ivfwitness'").fetchone()
    IVF_WITNESS["id"] = row["id"]
    return row["id"]


def ivf_couple(client, app):
    """Linked couple (female, male) → couple id."""
    ivf_witness(app)
    f, m, _ivf = ivf_setup(app)
    t = token(client, "/ivf/couples/new")
    r = client.post("/ivf/couples/new", data={"_csrf": t, "female_id": f["id"], "male_id": m["id"]})
    return int(r.headers["Location"].rsplit("/", 1)[1])


def cyc_post(client, path, cid, **data):
    t = token(client, f"/ivf/cycles/{cid}")
    data.setdefault("witness_id", str(IVF_WITNESS.get("id", "")))
    return client.post(path, data={"_csrf": t, "back": f"/ivf/cycles/{cid}", **data},
                       follow_redirects=True).get_data(as_text=True)


def sign_consents(client, app, cid=None, did=None, embryos_max="2", storage_years="5", only=None):
    """Prepare and record as signed every consent the cycle (or donor) needs."""
    from hms.ivf_consents import KINDS, cycle_kinds
    with app.app_context():
        db = get_db()
        kinds = cycle_kinds(db.execute("SELECT * FROM ivf_cycles WHERE id = ?", (cid,)).fetchone()) if cid else ["donor"]
    page = f"/ivf/cycles/{cid}" if cid else f"/ivf/donors/{did}"
    t = token(client, page)
    for kind in only or kinds:
        url = f"/ivf/consents/cycle/{cid}/{kind}" if cid else f"/ivf/consents/donor/{did}"
        client.post(url, data={"_csrf": t, "embryos_max": embryos_max, "storage_years": storage_years})
        with app.app_context():
            xid = get_db().execute("SELECT MAX(id) FROM ivf_consents WHERE kind = ?", (kind,)).fetchone()[0]
        client.post(f"/ivf/consents/{xid}/sign", data={"_csrf": t, "signed_on": date.today().isoformat(), "witness": "W. Ness",
                                                     "doctor_id": "1", **{f"signed_{s}": "1" for s in KINDS[kind][1]}})


def start_cycle(client, couple, ctype, **extra):
    t = token(client, f"/ivf/cycles/new?couple_id={couple}")
    return client.post("/ivf/cycles/new", data={"_csrf": t, "couple_id": couple, "cycle_type": ctype, "doctor_id": "1",
                                                "protocol": "Antagonist", **extra})


def test_ivf_cycle_stimulation_retrieval_embryos_transfer(client, app):
    login(client)
    couple = ivf_couple(client, app)
    year = date.today().year
    assert "no frozen embryos" in client.post(
        "/ivf/cycles/new", data={"_csrf": token(client, f"/ivf/cycles/new?couple_id={couple}"), "couple_id": couple,
                                 "cycle_type": "FET", "doctor_id": "1"}, follow_redirects=True).get_data(as_text=True)
    start = (date.today() - timedelta(days=9)).isoformat()
    r = start_cycle(client, couple, "IVF + ICSI", start_date=start, lmp_date=(date.today() - timedelta(days=11)).isoformat())
    cid = int(r.headers["Location"].split("#")[0].rsplit("/", 1)[1])
    page = client.get(f"/ivf/cycles/{cid}").get_data(as_text=True)
    assert f"IVF{year}000001" in page and "Planned" in page
    sign_consents(client, app, cid)
    assert start_cycle(client, couple, "IUI").status_code == 302
    assert "already has an open cycle" in client.get(f"/ivf/cycles/{cid}").get_data(as_text=True)
    # retrieval needs stimulation first; monitoring moves the cycle on and counts follicles
    assert "egg retrieval follows stimulation" in cyc_post(client, f"/ivf/cycles/{cid}/retrieval", cid, oocytes="5")
    assert "Follicles: enter the sizes" in cyc_post(client, f"/ivf/cycles/{cid}/scan", cid, scan_date=date.today().isoformat(),
                                                    follicles_right="18, big")
    page = cyc_post(client, f"/ivf/cycles/{cid}/scan", cid, scan_date=date.today().isoformat(), e2="1850",
                    endometrium_mm="9.5", follicles_right="19, 18, 14", follicles_left="17, 12", medication="rFSH 225 IU")
    assert "Monitoring visit recorded" in page and "5 · lead 19 mm" in page and "3 ≥17 mm" in page
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT stim_day FROM ivf_scans WHERE cycle_id = ?", (cid,)).fetchone()[0] == 10
        assert db.execute("SELECT status FROM ivf_cycles WHERE id = ?", (cid,)).fetchone()[0] == "Stimulation"
    trig = (datetime.now() - timedelta(hours=36)).strftime("%Y-%m-%dT%H:%M")
    assert "Trigger recorded" in cyc_post(client, f"/ivf/cycles/{cid}/trigger", cid, trigger_at=trig, trigger_drug="hCG 10,000 IU")
    opu = (datetime.now() - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    base = {"opu_at": opu, "opu_doctor_id": "1", "sperm_source": "Partner – fresh"}
    assert "more than the 6 eggs" in cyc_post(client, f"/ivf/cycles/{cid}/retrieval", cid, **base, oocytes="6", mii="5", gv="2")
    assert "6 eggs" in cyc_post(client, f"/ivf/cycles/{cid}/retrieval", cid, **base, oocytes="6", mii="4", mi="1", gv="1",
                                sperm_count="45", sperm_motility="52")
    # embryology: limits by eggs and MII; grading; end states
    assert "ICSI needs mature (MII) eggs" in cyc_post(client, f"/ivf/embryology/cycle/{cid}/embryos", cid, count="5",
                                                      insemination="ICSI")
    assert "4 embryo(s) added (ICSI)" in cyc_post(client, f"/ivf/embryology/cycle/{cid}/embryos", cid, count="4",
                                                  insemination="ICSI", day1="2PN")
    assert "at most 2 more" in cyc_post(client, f"/ivf/embryology/cycle/{cid}/embryos", cid, count="3", insemination="IVF")
    assert "1 embryo(s) added (IVF)" in cyc_post(client, f"/ivf/embryology/cycle/{cid}/embryos", cid, count="1",
                                                 insemination="IVF", day1="3PN")
    with app.app_context():
        ids = [r[0] for r in get_db().execute("SELECT id FROM ivf_embryos WHERE cycle_id = ? ORDER BY embryo_no", (cid,))]
    assert len(ids) == 5
    assert "Embryo E1 saved" in cyc_post(client, f"/ivf/embryology/embryo/{ids[0]}", cid, day1="2PN", day3="8-cell G1",
                                         day5="4AA")
    assert "enter the device label" in cyc_post(client, f"/ivf/embryology/embryo/{ids[1]}", cid, day5="4AB", end="Frozen")
    assert "frozen (tank T1" in cyc_post(client, f"/ivf/embryology/embryo/{ids[1]}", cid, day5="4AB", end="Frozen",
                                         device_label="CT-001", tank="T1", canister="C2", position="G3")
    assert "frozen (tank T1" in cyc_post(client, f"/ivf/embryology/embryo/{ids[2]}", cid, day5="3BB", end="Frozen",
                                         device_label="CT-002", tank="T1", canister="C2", position="G3")
    assert "Give the reason for discarding" in cyc_post(client, f"/ivf/embryology/embryo/{ids[4]}", cid, end="Discarded")
    assert "marked discarded" in cyc_post(client, f"/ivf/embryology/embryo/{ids[4]}", cid, end="Discarded",
                                          discard_reason="Abnormal fertilisation (3PN)")
    assert "only embryos in culture" in cyc_post(client, f"/ivf/embryology/embryo/{ids[1]}", cid, day5="5AA")
    # transfer: culture embryos only
    et = (datetime.now() - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M")
    assert "Only embryos of this cycle that are in culture" in cyc_post(
        client, f"/ivf/cycles/{cid}/transfer", cid, embryo_id=[str(ids[1])], et_at=et, et_doctor_id="1")
    page = cyc_post(client, f"/ivf/cycles/{cid}/transfer", cid, embryo_id=[str(ids[0])], et_at=et, et_doctor_id="1",
                    et_difficulty="Easy")
    assert "Transfer of 1 embryo(s) recorded" in page and "1 embryo(s) still in culture" in page
    # outcome: completing needs the result, the scan for a positive test, and no embryo left in culture
    assert "Enter the pregnancy test result" in cyc_post(client, f"/ivf/cycles/{cid}/outcome", cid, complete="1")
    today = date.today().isoformat()
    assert "Outcome saved" in cyc_post(client, f"/ivf/cycles/{cid}/outcome", cid, beta_date=today, beta_value="412",
                                       beta_result="Positive")
    assert "clinical pregnancy before completing" in cyc_post(client, f"/ivf/cycles/{cid}/outcome", cid, beta_date=today,
                                                              beta_result="Positive", complete="1")
    assert "still in culture" in cyc_post(client, f"/ivf/cycles/{cid}/outcome", cid, beta_date=today, beta_result="Positive",
                                          clinical_pregnancy="Yes", sacs="1", complete="1")
    cyc_post(client, f"/ivf/embryology/embryo/{ids[3]}", cid, end="Arrested")
    assert "Cycle completed" in cyc_post(client, f"/ivf/cycles/{cid}/outcome", cid, beta_date=today, beta_value="412",
                                         beta_result="Positive", clinical_pregnancy="Yes", sacs="1", complete="1")
    with app.app_context():
        db = get_db()
        c = db.execute("SELECT * FROM ivf_cycles WHERE id = ?", (cid,)).fetchone()
        st = [r[0] for r in db.execute("SELECT status FROM ivf_embryos WHERE cycle_id = ? ORDER BY embryo_no", (cid,))]
    assert c["status"] == "Completed" and c["et_count"] == 1 and c["oocytes"] == 6 and c["clinical_pregnancy"] == "Yes"
    assert st == ["Transferred", "Frozen", "Frozen", "Arrested", "Discarded"]
    # cryo storage, couple page, print
    cryo = client.get("/ivf/embryology/").get_data(as_text=True)
    assert "CT-001" in cryo and "CT-002" in cryo and "2 frozen embryo(s)" in cryo
    assert f"IVF{year}000001" in client.get(f"/ivf/couples/{couple}").get_data(as_text=True)
    pr = client.get(f"/ivf/cycles/{cid}/print").get_data(as_text=True)
    assert "IVF treatment cycle summary" in pr and "4AA" in pr and "clinical pregnancy yes" in pr

    # FET: thaw one frozen embryo, one did not survive → the other is transferred
    r = start_cycle(client, couple, "FET", protocol="HRT (frozen transfer)")
    fet = int(r.headers["Location"].split("#")[0].rsplit("/", 1)[1])
    sign_consents(client, app, fet)
    assert "embryos are added after an egg retrieval" in cyc_post(client, f"/ivf/embryology/cycle/{fet}/embryos", fet,
                                                                  count="1", insemination="IVF").lower()
    assert "2 embryo(s) thawed" in cyc_post(client, f"/ivf/embryology/cycle/{fet}/thaw", fet, embryo_id=[str(ids[1]), str(ids[2])])
    assert "marked discarded" in cyc_post(client, f"/ivf/embryology/embryo/{ids[2]}", fet, end="Discarded",
                                          discard_reason="Did not survive thaw")
    assert "Transfer of 1 embryo(s)" in cyc_post(client, f"/ivf/cycles/{fet}/transfer", fet, embryo_id=[str(ids[1])],
                                                 et_at=et, et_doctor_id="1")
    assert "Cycle completed" in cyc_post(client, f"/ivf/cycles/{fet}/outcome", fet, beta_date=today, beta_result="Negative",
                                         complete="1")
    with app.app_context():
        e = get_db().execute("SELECT * FROM ivf_embryos WHERE id = ?", (ids[1],)).fetchone()
    assert e["status"] == "Transferred" and e["current_cycle_id"] == fet and e["cycle_id"] == cid and e["thawed_at"]
    assert "No frozen embryos" in client.get("/ivf/embryology/").get_data(as_text=True)

    # IUI: monitoring, insemination without embryos; cancel only before retrieval
    r = start_cycle(client, couple, "IUI")
    iui = int(r.headers["Location"].split("#")[0].rsplit("/", 1)[1])
    sign_consents(client, app, iui)
    cyc_post(client, f"/ivf/cycles/{iui}/scan", iui, scan_date=today, follicles_right="19")
    assert "Insemination recorded" in cyc_post(client, f"/ivf/cycles/{iui}/transfer", iui, et_at=et, et_doctor_id="1")
    assert "only a cycle before retrieval" in cyc_post(client, f"/ivf/cycles/{iui}/cancel", iui, reason="x")
    t = token(client, f"/ivf/couples/{couple}")
    r = client.post(f"/ivf/couples/{couple}/unlink", data={"_csrf": t, "reason": "Separated"}, follow_redirects=True)
    assert "open treatment cycle" in r.get_data(as_text=True)
    assert "Cycle completed" in cyc_post(client, f"/ivf/cycles/{iui}/outcome", iui, beta_date=today, beta_result="Negative",
                                         complete="1")
    r = start_cycle(client, couple, "ICSI")
    nxt = int(r.headers["Location"].split("#")[0].rsplit("/", 1)[1])
    assert "cancelled" in cyc_post(client, f"/ivf/cycles/{nxt}/cancel", nxt, reason="Poor ovarian reserve")
    assert "Cancelled" in client.get("/ivf/cycles/?status=all").get_data(as_text=True)


def test_ivf_embryology_privileges(client, app):
    login(client)
    couple = ivf_couple(client, app)
    cid = int(start_cycle(client, couple, "IVF").headers["Location"].split("#")[0].rsplit("/", 1)[1])
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO users (username, full_name, role, user_type, password_hash) "
                   "SELECT 'ivfdoc', 'IVF Doc', 'receptionist', 'Normal User', password_hash FROM users WHERE username = 'admin'")
        uid = db.execute("SELECT id FROM users WHERE username = 'ivfdoc'").fetchone()[0]
        db.executemany("INSERT INTO user_privileges (user_id, menu, action) VALUES (?, ?, ?)",
                       [(uid, "ivf_cycles", "view"), (uid, "ivf_cycles", "edit")])
        db.commit()
    c2 = app.test_client()
    login(c2, "ivfdoc")
    page = c2.get(f"/ivf/cycles/{cid}").get_data(as_text=True)
    assert "Add monitoring visit" in page and "Add embryos" not in page
    assert c2.get("/ivf/embryology/").status_code == 403
    t = token(c2, f"/ivf/cycles/{cid}")
    assert c2.post(f"/ivf/embryology/cycle/{cid}/embryos", data={"_csrf": t, "count": "1"}).status_code == 403
    assert c2.post(f"/ivf/cycles/{cid}/cancel", data={"_csrf": t, "reason": "x"}).status_code == 403


def ivf_package(client, name="ICSI standard", ctype="ICSI", **amounts):
    t = token(client, "/ivf/packages/")
    data = {"_csrf": t, "name": name, "cycle_type": ctype, "active": "1"}
    for st, amt in (amounts or {"Start": 50000, "Retrieval": 30000, "Transfer": 20000, "Freezing": 5000}).items():
        data[f"amount_{st}"] = str(amt)
    data["per_Freezing"] = "1"
    return client.post("/ivf/packages/", data=data, follow_redirects=True).get_data(as_text=True)


def test_ivf_package_billing(client, app):
    login(client)
    couple = ivf_couple(client, app)
    t = token(client, "/ivf/packages/")
    assert "at least one stage" in client.post("/ivf/packages/", data={"_csrf": t, "name": "X", "cycle_type": "ICSI"},
                                               follow_redirects=True).get_data(as_text=True)
    assert "Package saved" in ivf_package(client)
    assert "Package saved" in ivf_package(client, "IUI basic", "IUI", Start=8000, Transfer=4000)
    with app.app_context():
        db = get_db()
        pk = db.execute("SELECT id FROM ivf_packages WHERE name = 'ICSI standard'").fetchone()[0]
        iui_pk = db.execute("SELECT id FROM ivf_packages WHERE name = 'IUI basic'").fetchone()[0]
    # a package must match the cycle type; the start charge goes on a new IVB bill for the female partner
    r = start_cycle(client, couple, "ICSI", package_id=str(iui_pk))
    assert "Choose an active ICSI package" in client.get(r.headers["Location"]).get_data(as_text=True)
    r = start_cycle(client, couple, "ICSI", package_id=str(pk))
    cid = int(r.headers["Location"].split("#")[0].rsplit("/", 1)[1])
    sign_consents(client, app, cid)
    year = date.today().year
    with app.app_context():
        db = get_db()
        c = db.execute("SELECT * FROM ivf_cycles WHERE id = ?", (cid,)).fetchone()
        b = db.execute("SELECT * FROM bills WHERE id = ?", (c["bill_id"],)).fetchone()
    assert b["bill_no"] == f"IVB{year}000001" and b["bill_type"] == "IVF" and b["net"] == 50000
    assert b["patient_id"] == c["female_id"]
    # each step posts its charge once; freezing per embryo
    today = date.today().isoformat()
    cyc_post(client, f"/ivf/cycles/{cid}/scan", cid, scan_date=today, follicles_right="18")
    opu = (datetime.now() - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
    assert "30000.00 charged" in cyc_post(client, f"/ivf/cycles/{cid}/retrieval", cid, opu_at=opu, opu_doctor_id="1",
                                          oocytes="4", mii="4", sperm_source="Partner – fresh")
    cyc_post(client, f"/ivf/embryology/cycle/{cid}/embryos", cid, count="3", insemination="ICSI")
    with app.app_context():
        ids = [r[0] for r in get_db().execute("SELECT id FROM ivf_embryos WHERE cycle_id = ? ORDER BY embryo_no", (cid,))]
    for i, eid in enumerate(ids[1:], 1):
        assert "5000.00 charged" in cyc_post(client, f"/ivf/embryology/embryo/{eid}", cid, end="Frozen", device_label=f"D{i}",
                                             tank="T1", canister="C1", position=f"P{i}")
    et = (datetime.now() - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M")
    assert "20000.00 charged" in cyc_post(client, f"/ivf/cycles/{cid}/transfer", cid, embryo_id=[str(ids[0])], et_at=et,
                                          et_doctor_id="1")
    page = client.get(f"/ivf/cycles/{cid}").get_data(as_text=True)
    assert "ICSI standard" in page and "110000.00" in page and "5000.00 per embryo" in page
    with app.app_context():
        db = get_db()
        b = db.execute("SELECT * FROM bills WHERE id = ?", (c["bill_id"],)).fetchone()
        n = db.execute("SELECT COUNT(*) FROM ivf_charges WHERE cycle_id = ?", (cid,)).fetchone()[0]
        lines = [r[0] for r in db.execute("SELECT description FROM bill_items WHERE bill_id = ? ORDER BY id", (b["id"],))]
    assert b["net"] == 110000 and n == 5 and f"IVF{year}000001-E2" in lines[2]
    assert "Embryo freezing" in client.get(f"/billing/{b['id']}").get_data(as_text=True)
    assert "IVB" in client.get(f"/billing/?type=IVF&q=IVB").get_data(as_text=True)
    # the package can't change once charged; cancelling the IVF bill frees the charges, which are posted again
    assert "already on the bill" in cyc_post(client, f"/ivf/cycles/{cid}/package", cid, package_id=str(pk))
    t = token(client, f"/billing/{b['id']}")
    r = client.post(f"/billing/{b['id']}/cancel", data={"_csrf": t, "reason": "Wrong package"}, follow_redirects=True)
    assert "go on a new bill" in r.get_data(as_text=True)
    assert "110000.00 charged" in cyc_post(client, f"/ivf/cycles/{cid}/package", cid, package_id=str(pk))
    with app.app_context():
        db = get_db()
        c2 = db.execute("SELECT * FROM ivf_cycles WHERE id = ?", (cid,)).fetchone()
        b2 = db.execute("SELECT * FROM bills WHERE id = ?", (c2["bill_id"],)).fetchone()
    assert b2["bill_no"] == f"IVB{year}000002" and b2["net"] == 110000


def ivf_donor(client, dtype, name, **extra):
    t = token(client, "/ivf/donors/new")
    data = {"_csrf": t, "donor_type": dtype, "full_name": name, "date_of_birth": "1998-04-02", "blood_group": "O+",
            "height_cm": "168", "ethnicity": "South Asian", "education": "Graduate", "use_limit": "1", **extra}
    return client.post("/ivf/donors/new", data=data)


def screen_donor(client, did, abnormal=None, app=None):
    from hms.fields import LOOKUP_CATEGORIES
    if app:
        sign_consents(client, app, did=did)
    t = token(client, f"/ivf/donors/{did}")
    for test in LOOKUP_CATEGORIES["ivf_donor_test"][1]:
        client.post(f"/ivf/donors/{did}/test", data={"_csrf": t, "test": test, "tested_on": date.today().isoformat(),
                                                     "outcome": "abnormal" if test == abnormal else "normal"})
    return client.post(f"/ivf/donors/{did}/status", data={"_csrf": t, "status": "Eligible",
                                                          "back": f"/ivf/donors/{did}"}, follow_redirects=True).get_data(as_text=True)


def test_ivf_donors_screening_and_donor_cycles(client, app):
    login(client)
    couple = ivf_couple(client, app)
    year = date.today().year
    r = ivf_donor(client, "Oocyte", "Anita Secret", date_of_birth="2015-01-01")
    assert "between 18 and 55" in r.get_data(as_text=True)
    egg = int(ivf_donor(client, "Oocyte", "Anita Secret").headers["Location"].rsplit("/", 1)[1])
    sperm = int(ivf_donor(client, "Sperm", "Rahul Secret", use_limit="3").headers["Location"].rsplit("/", 1)[1])
    t = token(client, f"/ivf/donors/{egg}")
    r = client.post(f"/ivf/donors/{egg}/status", data={"_csrf": t, "status": "Eligible", "back": f"/ivf/donors/{egg}"},
                    follow_redirects=True).get_data(as_text=True)
    assert "screening is not complete" in r and "HIV 1 &amp; 2: not recorded" in r
    assert "Signed consent needed first: Donor" in screen_donor(client, egg)
    assert "now eligible (screening valid until" in screen_donor(client, egg, app=app)
    assert "now eligible" in screen_donor(client, sperm, app=app)
    with app.app_context():
        d = get_db().execute("SELECT * FROM ivf_donors WHERE id = ?", (egg,)).fetchone()
    assert d["donor_code"] == f"DNR{year}000001" and d["screening_valid_until"] == (date.today() + timedelta(days=180)).isoformat()
    # a sperm donor needs vials to be offered; egg donors keep none
    assert "Frozen vials are kept for sperm donors" in client.post(
        f"/ivf/donors/{egg}/samples", data={"_csrf": t, "count": "2", "collected_on": date.today().isoformat(), "tank": "S1",
                                            "canister": "A", "position": "1", "back": f"/ivf/donors/{egg}"},
        follow_redirects=True).get_data(as_text=True)
    page = client.get(f"/ivf/cycles/new?couple_id={couple}").get_data(as_text=True)
    assert f"DNR{year}000001" in page and f"DNR{year}000002" not in page
    # vials collected 200 days ago: past the 180-day quarantine, released after the (today's) retests
    old = (date.today() - timedelta(days=200)).isoformat()
    client.post(f"/ivf/donors/{sperm}/samples", data={"_csrf": t, "count": "2", "collected_on": old,
                                                      "tank": "S1", "canister": "A", "position": "1", "motility": "45"})
    assert "Released 2 vial(s)" in client.post(f"/ivf/donors/{sperm}/release", data={"_csrf": t},
                                               follow_redirects=True).get_data(as_text=True)
    # donor egg + donor sperm ICSI cycle; the cycle shows codes, never names
    r = start_cycle(client, couple, "ICSI", egg_donor_id=str(egg), sperm_donor_id=str(sperm))
    cid = int(r.headers["Location"].split("#")[0].rsplit("/", 1)[1])
    sign_consents(client, app, cid)
    page = client.get(f"/ivf/cycles/{cid}").get_data(as_text=True)
    assert "Donor eggs" in page and f"DNR{year}000001" in page and "South Asian" in page
    assert "Anita Secret" not in page and "Rahul Secret" not in page
    # use limit 1: another couple can't use the egg donor
    with app.app_context():
        db = get_db()
        p3, p4 = [r[0] for r in db.execute("SELECT id FROM patients ORDER BY id LIMIT 2 OFFSET 2")]
        db.execute("UPDATE patients SET gender = 'Female' WHERE id = ?", (p3,))
        db.execute("UPDATE patients SET gender = 'Male' WHERE id = ?", (p4,))
        db.commit()
    t2 = token(client, "/ivf/couples/new")
    c2 = int(client.post("/ivf/couples/new", data={"_csrf": t2, "female_id": p3, "male_id": p4}).headers["Location"].rsplit("/", 1)[1])
    start_cycle(client, c2, "ICSI", egg_donor_id=str(egg))
    assert "reached the use limit" in client.get("/").get_data(as_text=True)
    start_cycle(client, c2, "IUI", egg_donor_id=str(sperm))
    assert "IUI cycle has no egg donor" in client.get("/").get_data(as_text=True)
    # retrieval with donor sperm thaws a vial
    today = date.today().isoformat()
    cyc_post(client, f"/ivf/cycles/{cid}/scan", cid, scan_date=today, follicles_right="18")
    opu = (datetime.now() - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    base = {"opu_at": opu, "opu_doctor_id": "1", "oocytes": "8", "mii": "7"}
    assert "the sperm source is Donor" in cyc_post(client, f"/ivf/cycles/{cid}/retrieval", cid, **base, sperm_source="Partner – fresh")
    assert "Choose the donor sperm vial" in cyc_post(client, f"/ivf/cycles/{cid}/retrieval", cid, **base, sperm_source="Donor")
    with app.app_context():
        vial = get_db().execute("SELECT id, label FROM ivf_donor_samples WHERE donor_id = ? ORDER BY id", (sperm,)).fetchone()
    assert "8 eggs" in cyc_post(client, f"/ivf/cycles/{cid}/retrieval", cid, **base, sperm_source="Donor",
                                sperm_sample_id=str(vial["id"]))
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status, used_cycle_id FROM ivf_donor_samples WHERE id = ?", (vial["id"],)).fetchone()[:] == ("Used", cid)
        assert db.execute("SELECT sperm_sample_id FROM ivf_cycles WHERE id = ?", (cid,)).fetchone()[0] == vial["id"]
    assert vial["label"] in client.get(f"/ivf/cycles/{cid}").get_data(as_text=True)
    # an abnormal result makes a donor not eligible at once; expired screening blocks use
    with app.app_context():
        db = get_db()
        db.execute("UPDATE ivf_donors SET screening_valid_until = ? WHERE id = ?",
                   ((date.today() - timedelta(days=1)).isoformat(), sperm))
        db.commit()
    start_cycle(client, c2, "IUI", sperm_donor_id=str(sperm))
    assert "screening has expired" in client.get("/").get_data(as_text=True)
    t = token(client, f"/ivf/donors/{sperm}")
    r = client.post(f"/ivf/donors/{sperm}/test", data={"_csrf": t, "test": "HBsAg", "tested_on": today, "outcome": "abnormal"},
                    follow_redirects=True).get_data(as_text=True)
    assert "now not eligible" in r
    # donors stay hidden from users without the Donors menu
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO users (username, full_name, role, user_type, password_hash) "
                   "SELECT 'ivfnur', 'IVF Nurse', 'receptionist', 'Normal User', password_hash FROM users WHERE username = 'admin'")
        uid = db.execute("SELECT id FROM users WHERE username = 'ivfnur'").fetchone()[0]
        db.execute("INSERT INTO user_privileges (user_id, menu, action) VALUES (?, 'ivf_cycles', 'view')", (uid,))
        db.commit()
    c3 = app.test_client()
    login(c3, "ivfnur")
    assert c3.get(f"/ivf/donors/{egg}").status_code == 403
    assert "Anita Secret" not in c3.get(f"/ivf/cycles/{cid}").get_data(as_text=True)


def test_ivf_consents_gate_steps(client, app):
    login(client)
    couple = ivf_couple(client, app)
    cid = int(start_cycle(client, couple, "IVF").headers["Location"].split("#")[0].rsplit("/", 1)[1])
    page = client.get(f"/ivf/cycles/{cid}").get_data(as_text=True)
    assert "Consent for IVF / ICSI treatment" in page and "Not prepared" in page
    today = date.today().isoformat()
    cyc_post(client, f"/ivf/cycles/{cid}/scan", cid, scan_date=today, follicles_right="18")
    opu = (datetime.now() - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    base = {"opu_at": opu, "opu_doctor_id": "1", "oocytes": "6", "sperm_source": "Partner – fresh"}
    r = cyc_post(client, f"/ivf/cycles/{cid}/retrieval", cid, **base)
    assert "Signed consent needed first: Consent for IVF / ICSI treatment; Consent for egg retrieval" in r
    # prepare: names filled in; signing needs every signer, a witness and the doctor
    t = token(client, f"/ivf/cycles/{cid}")
    r = client.post(f"/ivf/consents/cycle/{cid}/treatment", data={"_csrf": t}, follow_redirects=True)
    assert "Consent prepared" in r.get_data(as_text=True) and r.status_code == 200
    assert "already prepared or signed" in client.post(f"/ivf/consents/cycle/{cid}/treatment", data={"_csrf": t},
                                                       follow_redirects=True).get_data(as_text=True)
    with app.app_context():
        x = get_db().execute("SELECT * FROM ivf_consents WHERE cycle_id = ? AND kind = 'treatment'", (cid,)).fetchone()
        names = get_db().execute("SELECT f.full_name, m.full_name FROM ivf_couples c JOIN patients f ON f.id = c.female_id "
                                 "JOIN patients m ON m.id = c.male_id WHERE c.id = ?", (couple,)).fetchone()
    assert names[0] in x["body"] and names[1] in x["body"] and "{" not in x["body"] and x["status"] == "Pending"
    pr = client.get(f"/ivf/consents/{x['id']}/print").get_data(as_text=True)
    assert "Female partner" in pr and "Male partner" in pr and "Witness" in pr
    sign = {"_csrf": t, "signed_on": today, "witness": "Staff Nurse", "doctor_id": "1", "signed_female": "1"}
    assert "Male partner" in client.post(f"/ivf/consents/{x['id']}/sign", data=sign, follow_redirects=True).get_data(as_text=True)
    from io import BytesIO
    r = client.post(f"/ivf/consents/{x['id']}/sign", data={**sign, "signed_male": "1",
                                                          "file": (BytesIO(b"%PDF-1.4 scan"), "signed.pdf")},
                    content_type="multipart/form-data", follow_redirects=True).get_data(as_text=True)
    assert "recorded as signed" in r
    assert client.get(f"/ivf/consents/{x['id']}/file").data == b"%PDF-1.4 scan"
    sign_consents(client, app, cid, only=["retrieval"])
    assert "6 eggs" in cyc_post(client, f"/ivf/cycles/{cid}/retrieval", cid, **base)
    # transfer: no more embryos than agreed; freezing needs its consent
    cyc_post(client, f"/ivf/embryology/cycle/{cid}/embryos", cid, count="3", insemination="IVF")
    with app.app_context():
        ids = [r[0] for r in get_db().execute("SELECT id FROM ivf_embryos WHERE cycle_id = ? ORDER BY embryo_no", (cid,))]
    assert "Consent for embryo freezing" in cyc_post(client, f"/ivf/embryology/embryo/{ids[2]}", cid, end="Frozen",
                                                     device_label="X1", tank="T", canister="C", position="P")
    et = (datetime.now() - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M")
    assert "Consent for embryo transfer" in cyc_post(client, f"/ivf/cycles/{cid}/transfer", cid, embryo_id=[str(ids[0])],
                                                    et_at=et, et_doctor_id="1")
    sign_consents(client, app, cid, embryos_max="1", only=["transfer", "cryo"])
    assert "at most 1 embryo(s)" in cyc_post(client, f"/ivf/cycles/{cid}/transfer", cid,
                                             embryo_id=[str(ids[0]), str(ids[1])], et_at=et, et_doctor_id="1")
    assert "frozen (tank T" in cyc_post(client, f"/ivf/embryology/embryo/{ids[2]}", cid, end="Frozen",
                                        device_label="X1", tank="T", canister="C", position="P")
    # withdrawing a consent blocks its step again; a new one can then be prepared
    with app.app_context():
        xt = get_db().execute("SELECT id FROM ivf_consents WHERE cycle_id = ? AND kind = 'transfer' AND status = 'Signed'",
                              (cid,)).fetchone()[0]
    r = client.post(f"/ivf/consents/{xt}/withdraw", data={"_csrf": t, "reason": "Couple asked to wait"},
                    follow_redirects=True).get_data(as_text=True)
    assert "withdrawn" in r
    assert "Consent for embryo transfer" in cyc_post(client, f"/ivf/cycles/{cid}/transfer", cid, embryo_id=[str(ids[0])],
                                                    et_at=et, et_doctor_id="1")
    # the form text is editable and versioned; a non-required form doesn't block
    t2 = token(client, "/ivf/consent-forms/transfer")
    r = client.post("/ivf/consent-forms/transfer", data={"_csrf": t2, "title": "Consent for embryo transfer",
                                                        "body": "We agree to {embryos_max} embryo(s).", "active": "1"},
                    follow_redirects=True).get_data(as_text=True)
    assert "version 2" in r
    assert "Transfer of 1 embryo(s)" in cyc_post(client, f"/ivf/cycles/{cid}/transfer", cid, embryo_id=[str(ids[0])],
                                                 et_at=et, et_doctor_id="1")


def dental_visit(client, app, pid=3, fee=600):
    """A Dental visit for patient `pid` with doctor 1 (Dental at `fee`)."""
    with app.app_context():
        dental = get_db().execute("SELECT id FROM encounter_types WHERE name = 'Dental'").fetchone()[0]
    doctor_fees_post(client, 1, {1: 300, dental: fee})
    r = walk_in(client, pid, encounter_type_id=str(dental))
    return int(r.headers["Location"].split("?")[0].rsplit("/", 1)[1])


def test_dental_chart_teeth_diagnosis_treatment(client, app):
    login(client)
    eid = dental_visit(client, app)
    with app.app_context():
        db = get_db()
        pid = db.execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
        dx = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM dental_diagnoses")}
        tx = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM dental_treatments")}
        assert db.execute("SELECT COUNT(*) FROM services s JOIN service_categories c ON c.id = s.category_id "
                          "WHERE c.name = 'Dental'").fetchone()[0] >= 10
    assert "Dental chart" in client.get(f"/emr/patient/{pid}?eid={eid}").get_data(as_text=True)  # rail button
    page = client.get(f"/dental/patient/{pid}?eid={eid}").get_data(as_text=True)
    assert 'value="18"' in page and 'value="38"' in page and "Full mouth" in page and 'value="55"' not in page
    assert 'value="55"' in client.get(f"/dental/patient/{pid}?eid={eid}&primary=1").get_data(as_text=True)
    t = token(client, f"/dental/patient/{pid}?eid={eid}")

    def add(teeth, **data):
        return client.post(f"/dental/patient/{pid}/entry", data={"_csrf": t, "eid": eid, "tooth": [str(x) for x in teeth],
                                                                 **data}, follow_redirects=True).get_data(as_text=True)
    assert "not a tooth number" in add([19], diagnosis_id=dx["Dental caries"])
    assert "Select the teeth" in add([], diagnosis_id=dx["Dental caries"])
    assert "Choose a diagnosis, a treatment" in add([16])
    r = add([17, 16], diagnosis_id=dx["Dental caries"], treatment_id=tx["Composite filling"], surface=["O", "M"])
    assert "Dental caries and Composite filling (planned) recorded for teeth 16, 17" in r
    from hms.dental import UPPER, LOWER
    assert "recorded for Full mouth" in add(UPPER + LOWER, treatment_id=tx["Oral prophylaxis (scaling & polishing)"])
    add([38], diagnosis_id=dx["Impacted tooth"], treatment_id=tx["Surgical extraction"])
    add([26], treatment_id=tx["Composite filling"])
    with app.app_context():
        rows = {(r["kind"], r["treatment_name"] or r["diagnosis_name"], r["teeth"]): r for r in
                get_db().execute("SELECT * FROM dental_entries WHERE patient_id = ?", (pid,))}
    fill = rows[("Treatment", "Composite filling", "16,17")]
    assert fill["qty"] == 2 and fill["estimate"] == 2400 and fill["surfaces"] == "MO" and fill["diagnosis_entry_id"]
    scale = rows[("Treatment", "Oral prophylaxis (scaling & polishing)", ",".join(map(str, sorted(UPPER + LOWER))))]
    assert scale["scope"] == "Full mouth" and scale["qty"] == 1 and scale["estimate"] == 1500
    page = client.get(f"/dental/patient/{pid}?eid={eid}").get_data(as_text=True)
    assert "Estimated total" in page and "8100.00" in page  # 2400 + 1500 + 3000 + 1200
    # done: ordered for billing on the visit (the same service twice in a visit is allowed)
    for key in (("Treatment", "Composite filling", "16,17"), ("Treatment", "Composite filling", "26"),
                ("Treatment", "Surgical extraction", "38")):
        assert "ordered for billing" in client.post(f"/dental/entry/{rows[key]['id']}/done", data={"_csrf": t, "eid": eid},
                                                    follow_redirects=True).get_data(as_text=True)
    with app.app_context():
        orders = get_db().execute("SELECT service_name, qty, amount, note FROM service_orders WHERE encounter_id = ? "
                                  "ORDER BY id", (eid,)).fetchall()
    assert [(o["service_name"], o["qty"]) for o in orders] == [("Composite filling", 2), ("Composite filling", 1),
                                                               ("Surgical extraction", 1)]
    assert orders[0]["amount"] == 2400 and orders[0]["note"] == "Teeth: 16, 17 (MO)"
    assert "only a planned treatment" in client.post(f"/dental/entry/{fill['id']}/done", data={"_csrf": t, "eid": eid},
                                                     follow_redirects=True).get_data(as_text=True).lower()
    page = client.get(f"/dental/patient/{pid}?eid={eid}").get_data(as_text=True)
    assert 'class="tooth missing' in page and "to bill" in page
    # cancel needs a reason; a diagnosis is resolved
    assert "Give the reason" in client.post(f"/dental/entry/{scale['id']}/close", data={"_csrf": t, "eid": eid},
                                            follow_redirects=True).get_data(as_text=True)
    assert "cancelled" in client.post(f"/dental/entry/{scale['id']}/close", data={"_csrf": t, "eid": eid, "reason": "Next visit"},
                                      follow_redirects=True).get_data(as_text=True)
    caries = rows[("Diagnosis", "Dental caries", "16,17")]
    assert "resolved" in client.post(f"/dental/entry/{caries['id']}/close", data={"_csrf": t, "eid": eid},
                                     follow_redirects=True).get_data(as_text=True)
    # the billed orders reach the front office; the plan prints
    assert "Composite filling" in client.get(f"/billing/new?pid={pid}").get_data(as_text=True)
    add([11], treatment_id=tx["Crown – zirconia"])
    pr = client.get(f"/dental/patient/{pid}/plan").get_data(as_text=True)
    assert "Crown – zirconia" in pr and "12000.00" in pr
    # master: add, no duplicates
    t2 = token(client, "/master/dental/")
    assert "Saved" in client.post("/master/dental/", data={"_csrf": t2, "kind": "diagnosis", "name": "Dentinal hypersensitivity",
                                                           "active": "1"}, follow_redirects=True).get_data(as_text=True)
    assert "already exists" in client.post("/master/dental/", data={"_csrf": t2, "kind": "treatment", "name": "Extraction",
                                                                   "active": "1"}, follow_redirects=True).get_data(as_text=True)


def lab_login(app, username, privileges, full_name=None):
    """A login with the admin's password and the given (menu, action) privileges; returns its id."""
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO users (username, full_name, role, user_type, password_hash) SELECT ?, ?, 'receptionist', "
                   "'Normal User', password_hash FROM users WHERE username = 'admin'", (username, full_name or username.title()))
        uid = db.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()[0]
        db.executemany("INSERT INTO user_privileges (user_id, menu, action) VALUES (?, ?, ?)",
                       [(uid, m, a) for m, a in privileges])
        db.commit()
    return uid


def test_dental_lab_case_workflow(client, app):
    login(client)
    eid = dental_visit(client, app)
    with app.app_context():
        db = get_db()
        pid = db.execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
        crown = db.execute("SELECT id FROM dental_treatments WHERE name = 'Crown – zirconia'").fetchone()[0]
    t = token(client, f"/dental/patient/{pid}?eid={eid}")
    client.post(f"/dental/patient/{pid}/entry", data={"_csrf": t, "eid": eid, "tooth": ["11"], "treatment_id": crown})
    with app.app_context():
        entry = get_db().execute("SELECT id FROM dental_entries WHERE treatment_id = ?", (crown,)).fetchone()[0]
    order = {"_csrf": t, "eid": eid, "entry_id": entry, "work_type": "Crown", "material": "Zirconia", "shade": "A2",
             "impression": "Physical impression", "priority": "Urgent", "instructions": "Shoulder margin"}
    assert "Tick what is sent" in client.post(f"/dental/lab/new/{pid}", data=order, follow_redirects=True).get_data(as_text=True)
    r = client.post(f"/dental/lab/new/{pid}", data={**order, "items": ["Upper impression", "Lower impression", "Bite registration"]},
                    follow_redirects=True).get_data(as_text=True)
    year = date.today().year
    assert f"Lab order DLO{year}000001 sent" in r and "Shoulder margin" in r
    with app.app_context():
        oid = get_db().execute("SELECT id FROM dental_lab_orders").fetchone()[0]
        assert get_db().execute("SELECT teeth FROM dental_lab_orders WHERE id = ?", (oid,)).fetchone()[0] == "11"
    tech1 = lab_login(app, "tech1", [("dlab_work", "view"), ("dlab_work", "edit")], "Tech One")
    tech2 = lab_login(app, "tech2", [("dlab_work", "view"), ("dlab_work", "edit")], "Tech Two")
    # lab: receive → acknowledge → assign → try-in → (doctor) → dispatch → (doctor) fitted
    assert f"DLO{year}000001" in client.get("/service/dental-lab/").get_data(as_text=True)
    lt = token(client, f"/service/dental-lab/{oid}")

    def lab(step, **data):
        return client.post(f"/service/dental-lab/{oid}/{step}", data={"_csrf": lt, "back": f"/service/dental-lab/{oid}", **data},
                           follow_redirects=True).get_data(as_text=True)
    assert "Missing: Bite registration" in lab("receive", items=["Upper impression", "Lower impression"])
    assert "promised date must be today or later" in lab("acknowledge", promised_date="2020-01-01")
    promised = (date.today() + timedelta(days=5)).isoformat()
    assert "Acknowledged" in lab("acknowledge", promised_date=promised)
    assert "only work in progress" in lab("dispatch")
    assert "assigned to Tech One, Tech Two" in lab("assign", technician_id=[str(tech1), str(tech2)], task="Model & die")
    assert "Try-in 1 sent" in lab("tryin", stage="Framework try-in")
    # the doctor records the try-in on the chart
    with app.app_context():
        tid = get_db().execute("SELECT id FROM dental_lab_tryins WHERE order_id = ?", (oid,)).fetchone()[0]
    page = client.get(f"/dental/patient/{pid}?eid={eid}").get_data(as_text=True)
    assert "Try-in 1 (Framework try-in)" in page
    assert "Tell the lab what to change" in client.post(f"/dental/lab/{oid}/tryin/{tid}", data={"_csrf": t, "result": "Adjust"},
                                                        follow_redirects=True).get_data(as_text=True)
    client.post(f"/dental/lab/{oid}/tryin/{tid}", data={"_csrf": t, "result": "Adjust", "note": "Open contact 11-21"})
    assert "last try-in asked for changes" in lab("dispatch")
    lab("tryin", stage="Bisque try-in")
    with app.app_context():
        tid2 = get_db().execute("SELECT MAX(id) FROM dental_lab_tryins WHERE order_id = ?", (oid,)).fetchone()[0]
    client.post(f"/dental/lab/{oid}/tryin/{tid2}", data={"_csrf": t, "result": "Approved"})
    assert "Every assigned task must be done" in lab("dispatch")
    # technicians see and finish only their own tasks; they can't open the lab cases list
    c1 = app.test_client()
    login(c1, "tech1")
    assert c1.get("/service/dental-lab/").status_code == 403
    mine = c1.get("/service/dental-lab/my-work").get_data(as_text=True)
    assert "Model &amp; die" in mine and f"DLO{year}000001" in mine
    with app.app_context():
        tasks = {r["technician_id"]: r["id"] for r in get_db().execute("SELECT * FROM dental_lab_assignments")}
    t1 = token(c1, "/service/dental-lab/my-work")
    assert c1.post(f"/service/dental-lab/task/{tasks[tech2]}/done", data={"_csrf": t1}).status_code == 403
    assert "Model &amp; die done" in c1.post(f"/service/dental-lab/task/{tasks[tech1]}/done", data={"_csrf": t1, "note": "Dies trimmed"},
                                             follow_redirects=True).get_data(as_text=True)
    client.post(f"/service/dental-lab/task/{tasks[tech2]}/done", data={"_csrf": lt})
    assert "Finished work sent" in lab("dispatch", note="Box 12")
    assert "Tell the lab why" in client.post(f"/dental/lab/{oid}/fitted", data={"_csrf": t, "outcome": "back"},
                                             follow_redirects=True).get_data(as_text=True)
    assert "case is closed" in client.post(f"/dental/lab/{oid}/fitted", data={"_csrf": t, "outcome": "fitted"},
                                           follow_redirects=True).get_data(as_text=True)
    with app.app_context():
        o = get_db().execute("SELECT * FROM dental_lab_orders WHERE id = ?", (oid,)).fetchone()
        events = [r[0] for r in get_db().execute("SELECT event FROM dental_lab_events WHERE order_id = ? ORDER BY id", (oid,))]
    assert o["status"] == "Fitted" and o["promised_date"] == promised
    assert events[:4] == ["Ordered", "Received", "Acknowledged", "Assigned: Model & die"] and events[-1] == "Fitted"
    assert "Try-in 1: Adjust" in events and "Dispatched to the doctor" in events
    pr = client.get(f"/service/dental-lab/{oid}/print").get_data(as_text=True)
    assert "Dental laboratory prescription" in pr and "Zirconia" in pr
    assert c1.get(f"/service/dental-lab/{oid}/print").status_code == 403
    # returned for a new impression, sent again, then cancelled by the doctor
    client.post(f"/dental/lab/new/{pid}", data={**order, "entry_id": "", "teeth": "36, 37", "work_type": "Bridge",
                                                "items": ["Scan files"], "impression": "Digital scan"})
    with app.app_context():
        oid2 = get_db().execute("SELECT MAX(id) FROM dental_lab_orders").fetchone()[0]
    lt = token(client, f"/service/dental-lab/{oid2}")
    r = client.post(f"/service/dental-lab/{oid2}/return", data={"_csrf": lt, "reason": "Scan missing margins"},
                    follow_redirects=True).get_data(as_text=True)
    assert "returned to the doctor" in r
    assert "Returned by the lab: Scan missing margins" in client.get(f"/dental/patient/{pid}?eid={eid}").get_data(as_text=True)
    assert "sent to the lab again" in client.post(f"/dental/lab/{oid2}/resend", data={"_csrf": t, "note": "New scan"},
                                                  follow_redirects=True).get_data(as_text=True)
    assert "cancelled" in client.post(f"/dental/lab/{oid2}/cancel", data={"_csrf": t, "reason": "Patient chose implant"},
                                      follow_redirects=True).get_data(as_text=True)


def test_ivf_lab_witnessed_workflow(client, app):
    login(client)
    couple = ivf_couple(client, app)
    cid = int(start_cycle(client, couple, "IVF + ICSI").headers["Location"].split("#")[0].rsplit("/", 1)[1])
    sign_consents(client, app, cid)
    wit = lab_login(app, "embryo2", [("ivflab", "view")], "Second Embryologist")
    today = date.today().isoformat()
    cyc_post(client, f"/ivf/cycles/{cid}/scan", cid, scan_date=today, follicles_right="19, 18")
    trig = (datetime.now() - timedelta(hours=35)).strftime("%Y-%m-%dT%H:%M")
    cyc_post(client, f"/ivf/cycles/{cid}/trigger", cid, trigger_at=trig, trigger_drug="hCG 10,000 IU")
    board = client.get("/service/ivf-lab/").get_data(as_text=True)
    assert "Egg collections due (1)" in board and "Sperm samples to prepare (1)" in board
    t = token(client, f"/service/ivf-lab/{cid}")

    def lab(step, **data):
        return client.post(f"/service/ivf-lab/{cid}/{step}", data={"_csrf": t, "back": f"/service/ivf-lab/{cid}", **data},
                           follow_redirects=True).get_data(as_text=True)
    now = (datetime.now() - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M")
    sample = {"source": "Fresh ejaculate", "collected_at": now, "abstinence_days": "3", "volume_ml": "2.5", "conc_m": "40",
              "motility_pre": "45", "prep_method": "Density gradient", "conc_post": "20", "motility_post": "90"}
    assert "Choose the witness" in lab("sperm", **sample)
    with app.app_context():
        me = get_db().execute("SELECT id FROM users WHERE username = 'admin'").fetchone()[0]
    assert "someone other than the person" in lab("sperm", **sample, witness_id=str(me))
    year = date.today().year
    assert f"Sperm sample SPM{year}000001 recorded and prepared" in lab("sperm", **sample, witness_id=str(wit))
    # egg collection in a procedure room, then insemination from the prepared sample
    opu = {"opu_at": now, "opu_doctor_id": "1", "oocytes": "6", "mii": "4", "mi": "1", "gv": "1",
           "sperm_source": "Partner – fresh", "witness_id": str(wit)}
    assert "Choose the procedure room" in lab("collection", **opu)
    assert "6 eggs" in lab("collection", **opu, room="Procedure Room 1")
    with app.app_context():
        c = get_db().execute("SELECT * FROM ivf_cycles WHERE id = ?", (cid,)).fetchone()
        sid = get_db().execute("SELECT id FROM ivf_sperm_samples WHERE cycle_id = ?", (cid,)).fetchone()[0]
    assert c["opu_room"] == "Procedure Room 1" and c["opu_witness_id"] == wit and c["opu_embryologist_id"] == me
    assert "Eggs to inseminate (1)" in client.get("/service/ivf-lab/").get_data(as_text=True)
    ins = {"inseminated_at": datetime.now().strftime("%Y-%m-%dT%H:%M"), "witness_id": str(wit)}
    assert "Choose the prepared sperm sample" in lab("insemination", **ins, icsi_count="2")
    assert "ICSI needs mature (MII) eggs" in lab("insemination", **ins, sperm_sample_id=str(sid), icsi_count="5")
    r = lab("insemination", **ins, sperm_sample_id=str(sid), ivf_count="2", icsi_count="4")
    assert "6 egg(s) inseminated (2 IVF, 4 ICSI)" in r and "Fertilisation check due" in r
    with app.app_context():
        db = get_db()
        embs = db.execute("SELECT insemination, insemination_id FROM ivf_embryos WHERE cycle_id = ? ORDER BY embryo_no", (cid,)).fetchall()
        assert db.execute("SELECT status FROM ivf_sperm_samples WHERE id = ?", (sid,)).fetchone()[0] == "Used"
        ids = [r[0] for r in db.execute("SELECT id FROM ivf_embryos WHERE cycle_id = ? ORDER BY embryo_no", (cid,))]
    assert [e["insemination"] for e in embs] == ["IVF", "IVF", "ICSI", "ICSI", "ICSI", "ICSI"] and all(e["insemination_id"] for e in embs)
    board = client.get("/service/ivf-lab/").get_data(as_text=True)
    assert "In culture / transfer (1)" in board and "Fertilisation check (2PN)" in board
    # transfer in a procedure room; the rest are frozen or discarded on the cycle's embryology
    tr = {"et_at": datetime.now().strftime("%Y-%m-%dT%H:%M"), "et_doctor_id": "1", "embryo_id": [str(ids[0])],
          "witness_id": str(wit)}
    assert "Choose the procedure room" in lab("transfer", **tr)
    assert "Transfer of 1 embryo(s) recorded" in lab("transfer", **tr, room="Procedure Room 2")
    with app.app_context():
        c = get_db().execute("SELECT * FROM ivf_cycles WHERE id = ?", (cid,)).fetchone()
    assert c["status"] == "Transferred" and c["et_room"] == "Procedure Room 2" and c["et_witness_id"] == wit
    sheet = client.get(f"/service/ivf-lab/{cid}").get_data(as_text=True)
    assert "Second Embryologist" in sheet and "Density gradient" in sheet and "Procedure Room 2" in sheet
    # the witness's own login can view the lab but not record steps
    c2 = app.test_client()
    login(c2, "embryo2")
    assert c2.get(f"/service/ivf-lab/{cid}").status_code == 200
    assert c2.post(f"/service/ivf-lab/{cid}/sperm", data={"_csrf": token(c2, f"/service/ivf-lab/{cid}")}).status_code == 403


def test_ivf_freezing_witness_and_room_booking(client, app):
    login(client)
    couple = ivf_couple(client, app)
    wid = IVF_WITNESS["id"]
    cid = int(start_cycle(client, couple, "IVF").headers["Location"].split("#")[0].rsplit("/", 1)[1])
    sign_consents(client, app, cid)
    today = date.today().isoformat()
    cyc_post(client, f"/ivf/cycles/{cid}/scan", cid, scan_date=today, follicles_right="19")
    t = token(client, f"/service/ivf-lab/{cid}")

    def lab(step, **data):
        return client.post(f"/service/ivf-lab/{step}", data={"_csrf": t, "back": f"/service/ivf-lab/{cid}", **data},
                           follow_redirects=True).get_data(as_text=True)
    # booking: valid kinds, no past, no overlaps in a room, one open booking per step
    tomorrow = date.today() + timedelta(days=1)
    at = f"{tomorrow.isoformat()}T09:00"
    assert "Choose a procedure this IVF cycle needs" in lab(f"{cid}/book", kind="IUI", room="Procedure Room 1", start_at=at, minutes="30")
    assert "cannot be in the past" in lab(f"{cid}/book", kind="Egg collection", room="Procedure Room 1",
                                         start_at="2020-01-01T09:00", minutes="30")
    r = lab(f"{cid}/book", kind="Egg collection", room="Procedure Room 1", start_at=at, minutes="45")
    assert "Egg collection booked in Procedure Room 1" in r
    assert "already booked for this cycle" in lab(f"{cid}/book", kind="Egg collection", room="Procedure Room 2",
                                                  start_at=at, minutes="30")
    # another couple's cycle can't take the same room at an overlapping time
    with app.app_context():
        db = get_db()
        p3, p4 = [r[0] for r in db.execute("SELECT id FROM patients ORDER BY id LIMIT 2 OFFSET 2")]
        db.execute("UPDATE patients SET gender = 'Female' WHERE id = ?", (p3,))
        db.execute("UPDATE patients SET gender = 'Male' WHERE id = ?", (p4,))
        db.commit()
    t2 = token(client, "/ivf/couples/new")
    c2 = int(client.post("/ivf/couples/new", data={"_csrf": t2, "female_id": p3, "male_id": p4}).headers["Location"].rsplit("/", 1)[1])
    cid2 = int(start_cycle(client, c2, "IVF").headers["Location"].split("#")[0].rsplit("/", 1)[1])
    r = lab(f"{cid2}/book", kind="Egg collection", room="Procedure Room 1", start_at=f"{tomorrow.isoformat()}T09:30", minutes="30")
    assert "Procedure Room 1 is booked 09:00" in r
    assert "booked in Procedure Room 1" in lab(f"{cid2}/book", kind="Egg collection", room="Procedure Room 1",
                                               start_at=f"{tomorrow.isoformat()}T09:45", minutes="30")
    rooms = client.get(f"/service/ivf-lab/rooms?date={tomorrow.isoformat()}").get_data(as_text=True)
    assert "09:00–09:45" in rooms and "09:45–10:15" in rooms
    # the lab sheet prefills the booked room; recording the step closes the booking
    sheet = client.get(f"/service/ivf-lab/{cid}").get_data(as_text=True)
    assert "<option selected>Procedure Room 1</option>" in sheet
    now = (datetime.now() - timedelta(minutes=20)).strftime("%Y-%m-%dT%H:%M")
    assert "6 eggs" in lab(f"{cid}/collection", opu_at=now, opu_doctor_id="1", oocytes="6", sperm_source="Partner – fresh",
                           room="Procedure Room 1", witness_id=str(wid))
    with app.app_context():
        assert get_db().execute("SELECT status FROM ivf_room_bookings WHERE cycle_id = ?", (cid,)).fetchone()[0] == "Done"
        bid2 = get_db().execute("SELECT id FROM ivf_room_bookings WHERE cycle_id = ?", (cid2,)).fetchone()[0]
    assert "Give the reason" in lab(f"booking/{bid2}/cancel")
    assert "Booking cancelled" in lab(f"booking/{bid2}/cancel", reason="Cycle postponed")
    # freezing and thawing need a witness other than the embryologist
    cyc_post(client, f"/ivf/embryology/cycle/{cid}/embryos", cid, count="2", insemination="IVF")
    with app.app_context():
        ids = [r[0] for r in get_db().execute("SELECT id FROM ivf_embryos WHERE cycle_id = ? ORDER BY embryo_no", (cid,))]
        me = get_db().execute("SELECT id FROM users WHERE username = 'admin'").fetchone()[0]
    place = {"end": "Frozen", "device_label": "W1", "tank": "T1", "canister": "C1", "position": "P1"}
    assert "Choose the witness" in cyc_post(client, f"/ivf/embryology/embryo/{ids[0]}", cid, **place, witness_id="")
    assert "someone other than" in cyc_post(client, f"/ivf/embryology/embryo/{ids[0]}", cid, **place, witness_id=str(me))
    assert "frozen (tank T1" in cyc_post(client, f"/ivf/embryology/embryo/{ids[0]}", cid, **place)
    with app.app_context():
        e = get_db().execute("SELECT * FROM ivf_embryos WHERE id = ?", (ids[0],)).fetchone()
    assert e["frozen_by"] == me and e["frozen_witness_id"] == wid
    assert "witness Ivy Witness" in client.get(f"/ivf/cycles/{cid}").get_data(as_text=True)


def test_ivf_sperm_quarantine_and_expiry_reminders(client, app):
    login(client)
    couple = ivf_couple(client, app)
    sperm = int(ivf_donor(client, "Sperm", "Q Donor", use_limit="3").headers["Location"].rsplit("/", 1)[1])
    assert "now eligible" in screen_donor(client, sperm, app=app)
    t = token(client, f"/ivf/donors/{sperm}")
    today = date.today()
    r = client.post(f"/ivf/donors/{sperm}/samples", data={"_csrf": t, "count": "2", "collected_on": today.isoformat(),
                                                          "tank": "S1", "canister": "A", "position": "1"},
                    follow_redirects=True).get_data(as_text=True)
    assert "in quarantine until" in r
    # a quarantined vial isn't offered and can't be released before the quarantine ends
    assert "Q Donor" not in client.get(f"/ivf/cycles/new?couple_id={couple}").get_data(as_text=True)
    with app.app_context():
        code = get_db().execute("SELECT donor_code FROM ivf_donors WHERE id = ?", (sperm,)).fetchone()[0]
    assert code not in client.get(f"/ivf/cycles/new?couple_id={couple}").get_data(as_text=True)
    assert "No vial can be released yet: quarantine until" in client.post(
        f"/ivf/donors/{sperm}/release", data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    # once the quarantine is over, the old tests are not enough: every test must be repeated after it
    with app.app_context():
        db = get_db()
        db.execute("UPDATE ivf_donor_samples SET quarantine_until = ? WHERE donor_id = ?",
                   ((today + timedelta(days=-1)).isoformat(), sperm))
        db.execute("UPDATE ivf_donor_tests SET tested_on = ? WHERE donor_id = ?", ((today - timedelta(days=5)).isoformat(), sperm))
        db.commit()
    r = client.post(f"/ivf/donors/{sperm}/release", data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    assert "retest after" in r
    assert "Sperm vials due for retest (2)" in client.get("/ivf/cycles/expiring").get_data(as_text=True)
    screen_donor(client, sperm)  # today's retests
    assert "Released 2 vial(s)" in client.post(f"/ivf/donors/{sperm}/release", data={"_csrf": t},
                                               follow_redirects=True).get_data(as_text=True)
    assert code in client.get(f"/ivf/cycles/new?couple_id={couple}").get_data(as_text=True)
    # consent validity: a form with a validity period expires; an expired consent no longer allows its step
    t2 = token(client, "/ivf/consent-forms/treatment")
    with app.app_context():
        body = get_db().execute("SELECT body, title FROM ivf_consent_templates WHERE kind = 'treatment'").fetchone()
    client.post("/ivf/consent-forms/treatment", data={"_csrf": t2, "title": body["title"], "body": body["body"],
                                                     "valid_days": "90", "required": "1", "active": "1"})
    cid = int(start_cycle(client, couple, "IVF").headers["Location"].split("#")[0].rsplit("/", 1)[1])
    sign_consents(client, app, cid, storage_years="2")
    with app.app_context():
        db = get_db()
        x = {r["kind"]: r for r in db.execute("SELECT * FROM ivf_consents WHERE cycle_id = ?", (cid,))}
    assert x["treatment"]["valid_until"] == (today + timedelta(days=90)).isoformat()
    assert x["cryo"]["valid_until"] == today.replace(year=today.year + 2).isoformat()
    assert x["retrieval"]["valid_until"] is None
    with app.app_context():
        db = get_db()
        db.execute("UPDATE ivf_consents SET valid_until = ? WHERE id = ?", ((today - timedelta(days=1)).isoformat(),
                                                                            x["treatment"]["id"]))
        db.commit()
    cyc_post(client, f"/ivf/cycles/{cid}/scan", cid, scan_date=today.isoformat(), follicles_right="19")
    opu = (datetime.now() - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    r = cyc_post(client, f"/ivf/cycles/{cid}/retrieval", cid, opu_at=opu, opu_doctor_id="1", oocytes="3",
                 sperm_source="Partner – fresh")
    assert "the signed one expired on" in r
    assert "Expired" in client.get(f"/ivf/cycles/{cid}").get_data(as_text=True)
    rem = client.get("/ivf/cycles/expiring").get_data(as_text=True)
    assert "Consent for IVF / ICSI treatment" in rem and "expired" in rem
    assert "Expiry reminders (" in client.get("/ivf/cycles/").get_data(as_text=True)
    sign_consents(client, app, cid, only=["treatment"])  # a new one replaces the expired consent
    assert "3 eggs" in cyc_post(client, f"/ivf/cycles/{cid}/retrieval", cid, opu_at=opu, opu_doctor_id="1", oocytes="3",
                                sperm_source="Partner – fresh")


def test_ivf_vials_released_on_upgrade(app):
    from hms.db import migrate
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO ivf_donors (donor_code, donor_type, full_name, date_of_birth) VALUES ('DNRX', 'Sperm', 'X', '1990-01-01')")
        did = db.execute("SELECT id FROM ivf_donors WHERE donor_code = 'DNRX'").fetchone()[0]
        db.execute("INSERT INTO ivf_donor_samples (donor_id, label, collected_on) VALUES (?, 'DNRX-V1', '2026-01-01')", (did,))
        db.execute("ALTER TABLE ivf_donor_samples DROP COLUMN release_note")
        db.execute("ALTER TABLE ivf_donor_samples DROP COLUMN released_by")
        db.execute("ALTER TABLE ivf_donor_samples DROP COLUMN released_at")
        db.execute("ALTER TABLE ivf_donor_samples DROP COLUMN quarantine_until")
        db.commit()
        migrate()
        v = db.execute("SELECT * FROM ivf_donor_samples WHERE label = 'DNRX-V1'").fetchone()
    assert v["released_at"] and "upgrade" in v["release_note"]


def test_ivf_package_prices_per_payer(client, app):
    login(client)
    couple = ivf_couple(client, app)
    assert "Package saved" in ivf_package(client)  # ICSI standard: start 50000, retrieval 30000, transfer 20000, freeze 5000
    with app.app_context():
        db = get_db()
        pk = db.execute("SELECT id FROM ivf_packages WHERE name = 'ICSI standard'").fetchone()[0]
        start = db.execute("SELECT id FROM ivf_package_items WHERE package_id = ? AND stage = 'Start'", (pk,)).fetchone()[0]
    # a corporate price list prices the start stage at 40000 (other stages keep the package amount)
    r = new_price_list(client, name="Corporate IVF", payer_type="Corporate")
    lid = int(r.headers["Location"].rstrip("/").rsplit("/", 1)[1])
    set_prices(client, lid, "packages", {start: "40000"})
    page = client.get(f"/master/price-lists/{lid}?tab=packages").get_data(as_text=True)
    assert "IVF packages (1)" in page and "ICSI standard" in page and "40000.00" in page
    # insurance needs the female partner's policy
    r = start_cycle(client, couple, "ICSI", payer_type="Insurance", package_id=str(pk))
    assert "female partner" in client.get(r.headers["Location"]).get_data(as_text=True)
    cid = int(start_cycle(client, couple, "ICSI", payer_type="Corporate", package_id=str(pk)).headers["Location"]
              .split("#")[0].rsplit("/", 1)[1])
    with app.app_context():
        db = get_db()
        c = db.execute("SELECT * FROM ivf_cycles WHERE id = ?", (cid,)).fetchone()
        b = db.execute("SELECT * FROM bills WHERE id = ?", (c["bill_id"],)).fetchone()
    assert c["payer_type"] == "Corporate" and b["payer_type"] == "Corporate" and b["price_list_id"] == lid
    assert b["net"] == 40000
    page = client.get(f"/ivf/cycles/{cid}").get_data(as_text=True)
    assert "Corporate IVF" in page and "(package 50000.00)" in page
    # the payer is locked once something is charged
    assert "Charges are already on the IVF bill" in cyc_post(client, f"/ivf/cycles/{cid}/payer", cid, payer_type="Self pay")
    # copying the list with -10 % copies the package prices too
    t = token(client, "/master/price-lists/new")
    r = client.post("/master/price-lists/new", data={"_csrf": t, "name": "Corporate IVF 2027",
                                                     "payer_type": "Corporate", "copy_from": str(lid), "adjust": "-10"})
    with app.app_context():
        lid2 = get_db().execute("SELECT id FROM price_lists WHERE name = 'Corporate IVF 2027'").fetchone()[0]
        assert get_db().execute("SELECT price FROM price_list_packages WHERE list_id = ?", (lid2,)).fetchone()[0] == 36000


def test_dental_periodontal_chart(client, app):
    login(client)
    eid = dental_visit(client, app)
    with app.app_context():
        db = get_db()
        pid = db.execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
        ext = db.execute("SELECT id FROM dental_treatments WHERE name = 'Extraction'").fetchone()[0]
    t = token(client, f"/dental/patient/{pid}?eid={eid}")
    # 38 extracted: the perio chart greys it out and ignores it
    client.post(f"/dental/patient/{pid}/entry", data={"_csrf": t, "eid": eid, "tooth": ["38"], "treatment_id": ext})
    with app.app_context():
        xid = get_db().execute("SELECT id FROM dental_entries WHERE treatment_id = ?", (ext,)).fetchone()[0]
    client.post(f"/dental/entry/{xid}/done", data={"_csrf": t, "eid": eid})
    page = client.get(f"/dental/patient/{pid}/perio?eid={eid}").get_data(as_text=True)
    assert 'name="pd_16_1"' in page and 'name="pd_38_1"' not in page and 'name="mob_47"' in page

    def save(**data):
        return client.post(f"/dental/patient/{pid}/perio", data={"_csrf": t, "eid": eid, **data},
                           follow_redirects=True).get_data(as_text=True)
    assert "at least one tooth" in save()
    assert "Tooth 16 MB probing depth: enter a whole number from 0 to 15" in save(pd_16_1="20")
    first = {"pd_16_1": "3", "pd_16_2": "4", "pd_16_3": "6", "gm_16_1": "1", "gm_16_3": "2", "bop_16_2": "1", "bop_16_3": "1",
             "pl_16_1": "1", "pd_11_1": "2", "pd_11_2": "2", "pd_11_3": "2", "pd_11_4": "2", "pd_11_5": "2", "pd_11_6": "2",
             "mob_16": "1", "fur_16": "2", "pd_38_1": "9"}
    r = save(**first)
    assert "Periodontal chart saved: 2 teeth, mean PD 2.8 mm, bleeding 22 %" in r
    with app.app_context():
        db = get_db()
        ex = db.execute("SELECT id FROM perio_exams WHERE patient_id = ?", (pid,)).fetchone()[0]
        t16 = db.execute("SELECT * FROM perio_teeth WHERE exam_id = ? AND tooth = 16", (ex,)).fetchone()
        assert db.execute("SELECT COUNT(*) FROM perio_teeth WHERE exam_id = ? AND tooth = 38", (ex,)).fetchone()[0] == 0
    assert (t16["pd1"], t16["pd3"], t16["gm3"], t16["bop"], t16["plaque"], t16["mobility"], t16["furcation"]) == \
        (3, 6, 2, "011000", "100000", 1, 2)
    # a second exam is compared with the first
    r = save(**{**first, "pd_16_3": "4", "bop_16_3": ""})
    assert "Compared with" in r and "mean PD -0.2 mm" in r and "bleeding -11 points" in r
    assert "Periodontal chart" in client.get(f"/dental/patient/{pid}?eid={eid}").get_data(as_text=True)


def test_dental_images_external_labs_and_costs(client, app):
    from io import BytesIO
    login(client)
    eid = dental_visit(client, app)
    with app.app_context():
        db = get_db()
        pid = db.execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
        db.execute("INSERT INTO vendors (code, name) VALUES ('SMILE', 'Smile Dental Lab')")
        vid = db.execute("SELECT id FROM vendors WHERE code = 'SMILE'").fetchone()[0]
        db.commit()
    t = token(client, f"/dental/patient/{pid}?eid={eid}")
    # images: type and file checked, shown on the chart, served, soft-deleted
    up = lambda name, **d: client.post(f"/dental/patient/{pid}/images",
                                       data={"_csrf": t, "eid": eid, "file": (BytesIO(b"\x89PNG fake"), name), **d},
                                       content_type="multipart/form-data", follow_redirects=True).get_data(as_text=True)
    assert "Choose the image type" in up("x.png")
    assert "DICOM files need a PACS" in up("study.dcm", kind="OPG")
    assert "IOPA X-ray added for teeth 36" in up("iopa.png", kind="IOPA X-ray", teeth="36", notes="Periapical lesion")
    with app.app_context():
        iid = get_db().execute("SELECT id FROM dental_images WHERE patient_id = ?", (pid,)).fetchone()[0]
    page = client.get(f"/dental/patient/{pid}?eid={eid}").get_data(as_text=True)
    assert "IOPA X-ray" in page and f"/dental/image/{iid}" in page
    assert client.get(f"/dental/image/{iid}").data == b"\x89PNG fake"
    r = client.post(f"/dental/image/{iid}/delete", data={"_csrf": t, "eid": eid}, follow_redirects=True).get_data(as_text=True)
    assert "can be restored from Deleted Records" in r
    assert client.get(f"/dental/image/{iid}").status_code == 404
    assert "Dental image" in client.get("/master/deleted/").get_data(as_text=True)
    # rate card: the external lab per tooth for zirconia crowns, in-house for any crown
    rt = token(client, "/service/dental-lab/rates")
    client.post("/service/dental-lab/rates", data={"_csrf": rt, "vendor_id": str(vid), "work_type": "Crown", "material": "Zirconia",
                                                   "rate": "3000", "per_unit": "1", "active": "1"})
    client.post("/service/dental-lab/rates", data={"_csrf": rt, "work_type": "Crown", "rate": "1500", "per_unit": "1", "active": "1"})
    assert "already has a rate" in client.post("/service/dental-lab/rates", data={
        "_csrf": rt, "work_type": "Crown", "rate": "1", "active": "1"}, follow_redirects=True).get_data(as_text=True)
    order = {"_csrf": t, "eid": eid, "teeth": "11, 21", "work_type": "Crown", "material": "Zirconia",
             "impression": "Digital scan", "items": ["Scan files"]}
    client.post(f"/dental/lab/new/{pid}", data=order)
    client.post(f"/dental/lab/new/{pid}", data={**order, "teeth": "36", "material": "PFM (porcelain fused to metal)"})
    with app.app_context():
        ext, inh = [r[0] for r in get_db().execute("SELECT id FROM dental_lab_orders ORDER BY id")]
    lt = token(client, f"/service/dental-lab/{ext}")

    def lab(oid, step, **d):
        return client.post(f"/service/dental-lab/{oid}/{step}", data={"_csrf": lt, "back": f"/service/dental-lab/{oid}", **d},
                           follow_redirects=True).get_data(as_text=True)
    promised = (date.today() + timedelta(days=7)).isoformat()
    for oid in (ext, inh):
        lab(oid, "receive", items=["Scan files"])
    assert "Send the case out to Smile Dental Lab" in lab(ext, "acknowledge", promised_date=promised, lab=str(vid))
    lab(inh, "acknowledge", promised_date=promised, lab="in-house")
    with app.app_context():
        db = get_db()
        e1 = db.execute("SELECT * FROM dental_lab_orders WHERE id = ?", (ext,)).fetchone()
        e2 = db.execute("SELECT * FROM dental_lab_orders WHERE id = ?", (inh,)).fetchone()
    assert (e1["lab_type"], e1["units"], e1["expected_cost"]) == ("External", 2, 6000)
    assert (e2["lab_type"], e2["expected_cost"]) == ("In-house", 1500)
    # the external case: no technicians; sent out, try-in, back with the lab's charge, then to the doctor
    assert "no technician tasks" in lab(ext, "assign", technician_id=["1"], task="Model & die")
    assert "Sent to Smile Dental Lab" in lab(ext, "send-out", note="Courier 123")
    assert "Record the finished work received back" in lab(ext, "dispatch")
    lab(ext, "tryin", stage="Framework try-in")
    with app.app_context():
        tid = get_db().execute("SELECT id FROM dental_lab_tryins WHERE order_id = ?", (ext,)).fetchone()[0]
    client.post(f"/dental/lab/{ext}/tryin/{tid}", data={"_csrf": t, "result": "Approved"})
    assert "Received back" in lab(ext, "receive-back", actual_cost="5800", note="INV-77")
    assert "Finished work sent" in lab(ext, "dispatch")
    # the in-house case keeps the technician rule; its actual cost is entered at dispatch
    with app.app_context():
        me = get_db().execute("SELECT id FROM users WHERE username = 'admin'").fetchone()[0]
    tech = lab_login(app, "dtech", [("dlab_work", "view"), ("dlab_work", "edit")], "Den Tech")
    lab(inh, "assign", technician_id=[str(tech)], task="Ceramic layering")
    with app.app_context():
        aid = get_db().execute("SELECT id FROM dental_lab_assignments WHERE order_id = ?", (inh,)).fetchone()[0]
    client.post(f"/service/dental-lab/task/{aid}/done", data={"_csrf": lt})
    assert "Finished work sent" in lab(inh, "dispatch", actual_cost="1400")
    rep = client.get("/service/dental-lab/costs").get_data(as_text=True)
    assert "Smile Dental Lab" in rep and "6000.00" in rep and "5800.00" in rep and "-200.00" in rep
    assert "In-house" in rep and "1400.00" in rep and "7200.00" in rep  # actual total


def test_er_quick_registration_board_and_identify(client, app):
    login(client)
    t = token(client, "/er/quick")

    def quick(**d):
        return client.post("/er/quick", data={"_csrf": t, "arrival_mode": "Ambulance", "doctor_id": "1", **d},
                           follow_redirects=True).get_data(as_text=True)
    assert "Choose the gender" in quick()
    assert "estimated age is 0 to 120" in quick(gender="Male", age="150")
    # an unknown patient: placeholder name, normal MRN, ER visit with the doctor's Emergency type, self pay
    r = quick(gender="Male", age="30", chief_complaint="Road traffic accident, unconscious", er_bay="Resus 1")
    assert "Unknown Male ~30 registered as an unknown patient" in r
    with app.app_context():
        db = get_db()
        p = db.execute("SELECT * FROM patients WHERE full_name = 'Unknown Male ~30'").fetchone()
        e = db.execute("SELECT * FROM encounters WHERE patient_id = ?", (p["id"],)).fetchone()
        bill = db.execute("SELECT * FROM bills WHERE encounter_id = ?", (e["id"],)).fetchone()
    assert p["unidentified"] == 1 and p["estimated_age"] == 1 and p["mrn"].startswith("MRN")
    assert (e["encounter_type"], e["er_bay"], e["er_arrival_mode"], e["payer_type"]) == ("ER", "Resus 1", "Ambulance", "Self pay")
    assert e["encounter_no"].startswith("ER") and bill is not None
    # a bay holds one open ER visit
    assert "Resus 1 is taken by Unknown Male ~30" in quick(first_name="Anu", last_name="Joseph", gender="Female",
                                                         age="25", er_bay="Resus 1")
    quick(first_name="Anu", last_name="Joseph", gender="Female", age="25", phone="9000011111", er_bay="Bay 2",
          chief_complaint="Chest pain")
    # the board: not triaged first, then by triage level; a triaged patient who waits too long is late
    with app.app_context():
        db = get_db()
        anu = db.execute("SELECT e.id FROM encounters e JOIN patients p ON p.id = e.patient_id WHERE p.last_name = 'Joseph'").fetchone()[0]
        db.execute("INSERT INTO vitals (patient_id, encounter_id, triage_level) SELECT patient_id, id, 2 FROM encounters WHERE id = ?", (anu,))
        db.execute("UPDATE encounters SET encounter_at = datetime('now', 'localtime', '-45 minutes') WHERE id = ?", (anu,))
        db.commit()
    board = client.get("/er/").get_data(as_text=True)
    assert "Unidentified" in board and "Chest pain" in board
    assert board.index("Unknown Male ~30") < board.index("Anu Joseph")  # not triaged first
    assert 'class="late"' in board and "45 min" in board
    assert "Not triaged <b>1</b>" in board and "2 – Emergent <b>1</b>" in board
    # move a bay; the taken bay is refused
    bt = token(client, "/er/")
    r = client.post(f"/er/{anu}/bay", data={"_csrf": bt, "er_bay": "Resus 1"}, follow_redirects=True).get_data(as_text=True)
    assert "Resus 1 is taken" in r
    assert "moved to Bay 3" in client.post(f"/er/{anu}/bay", data={"_csrf": bt, "er_bay": "Bay 3"},
                                           follow_redirects=True).get_data(as_text=True)
    # identify the unknown patient later: MRN and visit stay
    it = token(client, f"/er/patient/{p['id']}/identify")
    assert "Enter the first and last name" in client.post(f"/er/patient/{p['id']}/identify", data={
        "_csrf": it, "gender": "Male"}, follow_redirects=True).get_data(as_text=True)
    r = client.post(f"/er/patient/{p['id']}/identify", data={"_csrf": it, "first_name": "Ravi", "last_name": "Kumar",
                                                           "gender": "Male", "date_of_birth": "1994-03-02"},
                    follow_redirects=True).get_data(as_text=True)
    assert "identified as Ravi Kumar" in r and p["mrn"] in r
    with app.app_context():
        q = get_db().execute("SELECT * FROM patients WHERE id = ?", (p["id"],)).fetchone()
    assert (q["full_name"], q["unidentified"], q["estimated_age"], q["date_of_birth"]) == ("Ravi Kumar", 0, 0, "1994-03-02")
    assert "already identified" in client.get(f"/er/patient/{p['id']}/identify", follow_redirects=True).get_data(as_text=True)
    # the board needs its own menu: a nurse with only Vitals doesn't see it
    lab_login(app, "ernurse", [("nursing_triage", "view")], "Erin Nurse")
    client.post("/logout", data={"_csrf": token(client, "/account")})
    login(client, "ernurse")
    assert client.get("/er/").status_code in (302, 403)


def test_er_board_granted_on_upgrade(app):
    from hms.db import migrate
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO users (username, full_name, role, user_type, password_hash) SELECT 'fodesk', 'Fo Desk', "
                   "'receptionist', 'Normal User', password_hash FROM users WHERE username = 'admin'")
        uid = db.execute("SELECT id FROM users WHERE username = 'fodesk'").fetchone()[0]
        db.executemany("INSERT INTO user_privileges (user_id, menu, action) VALUES (?, 'encounters', ?)",
                       [(uid, "view"), (uid, "create")])
        db.execute("DELETE FROM user_privileges WHERE menu = 'er_board'")
        db.execute("ALTER TABLE encounters DROP COLUMN er_arrival_mode")
        db.execute("ALTER TABLE encounters DROP COLUMN er_bay")
        db.commit()
        migrate()
        got = {r[0] for r in db.execute("SELECT action FROM user_privileges WHERE user_id = ? AND menu = 'er_board'", (uid,))}
    assert got == {"view", "register"}


def test_er_disposition_and_admission(client, app):
    login(client)
    t = token(client, "/er/quick")
    for first, last, bay in (("Mini", "Thomas", "Bay 1"), ("Joby", "Paul", "Bay 2"), ("Sara", "Ali", "Bay 3")):
        client.post("/er/quick", data={"_csrf": t, "first_name": first, "last_name": last, "gender": "Female", "age": "40",
                                       "doctor_id": "1", "arrival_mode": "Walk-in", "er_bay": bay})
    with app.app_context():
        db = get_db()
        ids = {r["last_name"]: (r["eid"], r["pid"]) for r in db.execute(
            "SELECT p.last_name, e.id AS eid, p.id AS pid FROM encounters e JOIN patients p ON p.id = e.patient_id "
            "WHERE e.encounter_type = 'ER'")}
        bed = db.execute("SELECT id FROM ip_beds WHERE bed_no = 'F-01'").fetchone()[0]
    (e1, p1), (e2, p2), (e3, p3) = ids["Thomas"], ids["Paul"], ids["Ali"]
    dt = token(client, f"/er/{e1}/disposition")

    def dispose(eid, **d):
        return client.post(f"/er/{eid}/disposition", data={"_csrf": dt, **d}, follow_redirects=True).get_data(as_text=True)
    assert "Choose how the patient leaves" in dispose(e1, disposition="Admitted", note="x")
    assert "enter it in the note" in dispose(e1, disposition="LAMA")
    r = dispose(e1, disposition="LAMA", note="Risks explained; husband signed the LAMA form")
    assert "Mini Thomas: lama" in r and "Bay 1 is free" in r
    with app.app_context():
        x = get_db().execute("SELECT * FROM encounters WHERE id = ?", (e1,)).fetchone()
    assert (x["status"], x["er_disposition"], x["er_bay"]) == ("Closed", "LAMA", "Bay 1")
    board = client.get("/er/").get_data(as_text=True)
    assert "Left the ER today (1)" in board and "Mini Thomas" in board
    assert "already recorded" in dispose(e1, disposition="Discharged", note="again")
    # deceased sets the patient's status
    dispose(e3, disposition="Deceased", note="Declared dead 14:20, cardiac arrest")
    with app.app_context():
        assert get_db().execute("SELECT patient_status FROM patients WHERE id = ?", (p3,)).fetchone()[0] == "Deceased"
    # ER → admission: the chart offers Emergency priority; a waiting request blocks other dispositions
    chart = client.get(f"/emr/patient/{p2}?eid={e2}").get_data(as_text=True)
    assert '<option value="Emergency" selected>Emergency</option>' in chart
    ct = token(client, f"/emr/patient/{p2}?eid={e2}")
    client.post(f"/emr/ip/encounter/{e2}/request", data={"_csrf": ct, "doctor_id": "1", "priority": "Emergency",
                                                        "reason": "Acute abdomen"})
    assert "Admission requested" in client.get("/er/").get_data(as_text=True)
    assert "waiting for ADT" in dispose(e2, disposition="Discharged", note="home")
    at = token(client, f"/adt/admit?pid={p2}")
    client.post("/adt/admit", data={"_csrf": at, "pid": p2, "doctor_id": "1", "admission_type": "Emergency",
                                    "reason": "Acute abdomen", "payer_type": "Self pay", "bed_id": bed,
                                    "deposit": "0", "mode": "Cash"})
    with app.app_context():
        x = get_db().execute("SELECT * FROM encounters WHERE id = ?", (e2,)).fetchone()
    assert (x["status"], x["er_disposition"]) == ("Closed", "Admitted")
    board = client.get("/er/").get_data(as_text=True)
    assert "No patients in the emergency department" in board and "Admitted" in board


def test_er_to_ip_acknowledge_charges_and_bed_move(client, app):
    from hms.billing import recalc
    login(client)
    t = token(client, "/er/quick")
    client.post("/er/quick", data={"_csrf": t, "first_name": "Lal", "last_name": "Varghese", "gender": "Male", "age": "60",
                                   "doctor_id": "1", "arrival_mode": "Ambulance", "er_bay": "Resus 2"})
    with app.app_context():
        db = get_db()
        e = db.execute("SELECT * FROM encounters WHERE encounter_type = 'ER'").fetchone()
        eid, pid = e["id"], e["patient_id"]
        svc = {r["code"]: r["id"] for r in db.execute("SELECT id, code FROM services")}
        bed = db.execute("SELECT id FROM ip_beds WHERE bed_no = 'M-01'").fetchone()[0]
    # ER charges: consultation bill (unpaid), a services invoice (unpaid), a paid invoice, an unbilled order,
    # and a pharmacy invoice
    order_services(client, pid, eid, [svc["L001"], svc["L003"], svc["R001"]])
    with app.app_context():
        o = {r["service_code"]: r["id"] for r in get_db().execute("SELECT id, service_code FROM service_orders WHERE encounter_id = ?", (eid,))}
    bt = token(client, f"/billing/new?pid={pid}")
    client.post("/billing/new", data={"_csrf": bt, "pid": pid, "order_id": [o["L001"]]})
    client.post("/billing/new", data={"_csrf": bt, "pid": pid, "order_id": [o["L003"]]})
    with app.app_context():
        db = get_db()
        cons = db.execute("SELECT * FROM bills WHERE encounter_id = ? AND bill_type = 'Consultation'", (eid,)).fetchone()
        s1, s2 = db.execute("SELECT * FROM bills WHERE encounter_id = ? AND bill_type = 'Services' ORDER BY id", (eid,)).fetchall()
        db.execute("INSERT INTO payments (bill_id, amount, mode) VALUES (?, ?, 'Cash')", (s2["id"], s2["net"]))
        recalc(db, s2["id"])
        phm = db.execute("INSERT INTO bills (bill_no, patient_id, encounter_id, payer_type, bill_type) "
                         "VALUES ('PHMTEST1', ?, ?, 'Self pay', 'Pharmacy')", (pid, eid)).lastrowid
        db.execute("INSERT INTO bill_items (bill_id, service, description, qty, rate, amount) "
                   "VALUES (?, 'medicine', 'Dolo 500 Tablet', 10, 2, 20)", (phm,))
        recalc(db, phm)
        db.commit()
        er_total = sum(db.execute("SELECT net FROM bills WHERE id = ?", (b,)).fetchone()[0] for b in (cons["id"], s1["id"], phm))
        xray_amt = db.execute("SELECT amount FROM service_orders WHERE id = ?", (o["R001"],)).fetchone()[0]
    # the ER doctor requests admission: ADT is notified, acknowledging is information only
    ct = token(client, f"/emr/patient/{pid}?eid={eid}")
    client.post(f"/emr/ip/encounter/{eid}/request", data={"_csrf": ct, "doctor_id": "1", "priority": "Emergency",
                                                         "reason": "Stroke"})
    assert "ER admissions to acknowledge: 1" in client.get("/adt/requests").get_data(as_text=True)
    assert "Waiting for ADT" in client.get("/er/").get_data(as_text=True)
    with app.app_context():
        rid = get_db().execute("SELECT id FROM admission_requests").fetchone()[0]
    rt = token(client, "/adt/requests")
    client.post(f"/adt/requests/{rid}/acknowledge", data={"_csrf": rt})
    assert "ER admissions to acknowledge" not in client.get("/adt/requests").get_data(as_text=True)
    assert "ADT acknowledged" in client.get("/er/").get_data(as_text=True)

    def admit():
        at = token(client, f"/adt/admit?pid={pid}")
        return client.post("/adt/admit", data={"_csrf": at, "pid": pid, "doctor_id": "1", "admission_type": "Emergency",
                                               "reason": "Stroke", "payer_type": "Self pay", "bed_id": bed,
                                               "deposit": "0", "mode": "Cash"}, follow_redirects=True).get_data(as_text=True)
    r = admit()
    assert "3 bills moved, 1 unbilled service posted; 1 paid / discounted ER bill kept as issued" in r
    with app.app_context():
        db = get_db()
        a = db.execute("SELECT * FROM admissions WHERE patient_id = ?", (pid,)).fetchone()
        ip = db.execute("SELECT * FROM bills WHERE id = ?", (a["bill_id"],)).fetchone()
        moved = {b["id"]: b for b in db.execute("SELECT * FROM bills WHERE encounter_id = ?", (eid,))}
        xo = db.execute("SELECT bill_id FROM service_orders WHERE id = ?", (o["R001"],)).fetchone()[0]
    assert round(ip["net"], 2) == round(er_total + xray_amt, 2) and xo == a["bill_id"]
    for b in (cons["id"], s1["id"], phm):
        assert moved[b]["status"] == "Cancelled" and moved[b]["transferred_to_bill_id"] == a["bill_id"] and moved[b]["net"] == 0
    assert moved[s2["id"]]["status"] == "Paid"
    acct = client.get(f"/ip-billing/{a['id']}").get_data(as_text=True)
    assert "from ER" in acct and "ER invoices kept as issued" in acct and s2["bill_no"] in acct
    # the patient is still in the ER bay until the ward nurse marks the arrival
    board = client.get("/er/").get_data(as_text=True)
    assert "Admitted, waiting to move to the ward (1)" in board
    t = token(client, "/er/quick")
    assert "Resus 2 is held by Lal Varghese" in client.post("/er/quick", data={
        "_csrf": t, "gender": "Female", "age": "20", "doctor_id": "1", "arrival_mode": "Walk-in", "er_bay": "Resus 2"},
        follow_redirects=True).get_data(as_text=True)
    # the admitted ER visit is no longer open to OP charges
    with app.app_context():
        from hms.encounters import editable
        assert not editable(get_db().execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone())
    # cancelling the admission before arrival undoes the transfer and the patient is back on the ER board
    ct = token(client, f"/adt/admission/{a['id']}")
    r = client.post(f"/adt/admission/{a['id']}/cancel", data={"_csrf": ct, "reason": "Wrong patient"},
                    follow_redirects=True).get_data(as_text=True)
    assert "cancelled" in r
    with app.app_context():
        db = get_db()
        back = {b["id"]: b for b in db.execute("SELECT * FROM bills WHERE encounter_id = ?", (eid,))}
        er = db.execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone()
        xo = db.execute("SELECT bill_id FROM service_orders WHERE id = ?", (o["R001"],)).fetchone()[0]
    assert back[cons["id"]]["status"] == "Unpaid" and back[cons["id"]]["net"] == cons["net"] and back[phm]["net"] == 20
    assert xo is None and er["status"] == "Open" and er["er_disposition"] is None
    assert "Lal Varghese" in client.get("/er/").get_data(as_text=True)
    # admitted again without anyone acknowledging: admitting acknowledges it
    with app.app_context():
        get_db().execute("UPDATE admission_requests SET acknowledged_at = NULL, acknowledged_by = NULL")
        get_db().commit()
    assert "ER admissions to acknowledge: 1" in client.get("/adt/requests").get_data(as_text=True)
    admit()
    assert "ER admissions to acknowledge" not in client.get("/adt/requests").get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT acknowledged_at FROM admission_requests").fetchone()[0]
    # the OP pharmacy won't dispense on the admitted ER visit
    pt = token(client, f"/pharmacy/encounter/{eid}")
    r = client.post(f"/pharmacy/encounter/{eid}", data={"_csrf": pt}, follow_redirects=True).get_data(as_text=True)
    assert "continue the medicine on the IP chart" in r
    # the ward nurse marks the arrival and the bay is free
    with app.app_context():
        aid = get_db().execute("SELECT id FROM admissions WHERE patient_id = ? AND status != 'Cancelled'", (pid,)).fetchone()[0]
    client.post(f"/nursing/admission/{aid}/arrived", data={"_csrf": token(client, "/nursing/?view=ip")})
    board = client.get("/er/").get_data(as_text=True)
    assert "waiting to move to the ward" not in board
    t = token(client, "/er/quick")
    assert "registered" in client.post("/er/quick", data={"_csrf": t, "gender": "Female", "age": "20", "doctor_id": "1",
                                                          "arrival_mode": "Walk-in", "er_bay": "Resus 2"},
                                       follow_redirects=True).get_data(as_text=True)
    # an open ER visit still goes through the OP pharmacy as before
    with app.app_context():
        e2 = get_db().execute("SELECT id FROM encounters WHERE encounter_type = 'ER' AND status = 'Open'").fetchone()[0]
    pt = token(client, f"/pharmacy/encounter/{e2}")
    assert "Tick the medicines" in client.post(f"/pharmacy/encounter/{e2}", data={"_csrf": pt},
                                               follow_redirects=True).get_data(as_text=True)


def test_er_verbal_orders_flags_and_code_blue(client, app):
    login(client)
    t = token(client, "/er/quick")
    client.post("/er/quick", data={"_csrf": t, "first_name": "Rex", "last_name": "Mathai", "gender": "Male", "age": "35",
                                   "doctor_id": "1", "arrival_mode": "Police", "er_bay": "Bay 4"})
    with app.app_context():
        db = get_db()
        e = db.execute("SELECT * FROM encounters WHERE encounter_type = 'ER'").fetchone()
        eid, pid = e["id"], e["patient_id"]
        cbc = db.execute("SELECT id FROM services WHERE code = 'L001'").fetchone()[0]
        bed = db.execute("SELECT id FROM ip_beds WHERE bed_no = 'M-01'").fetchone()[0]
    # verbal orders on the ER visit: services stay on the visit (unbilled), medicines go Pending to the OP panel
    page = client.get(f"/nursing/verbal/er/{eid}").get_data(as_text=True)
    assert "Verbal orders of this ER visit" in page and "Bay 4" in page
    vt = token(client, f"/nursing/verbal/er/{eid}")
    assert "Read the order back" in client.post(f"/nursing/verbal/er/{eid}/services", data={
        "_csrf": vt, "doctor_id": "1", "svc_id": [cbc], "svc_qty": ["1"], "svc_priority": ["STAT"], "svc_note": [""]},
        follow_redirects=True).get_data(as_text=True)
    r = client.post(f"/nursing/verbal/er/{eid}/services", data={"_csrf": vt, "doctor_id": "1", "read_back": "1",
                                                              "svc_id": [cbc], "svc_qty": ["1"], "svc_priority": ["STAT"],
                                                              "svc_note": [""]}, follow_redirects=True).get_data(as_text=True)
    assert "1 service on the ER visit; waiting for the doctor" in r
    r = client.post(f"/nursing/verbal/er/{eid}/medicine", data={
        "_csrf": vt, "doctor_id": "1", "read_back": "1", "drug": "Inj Tetanus toxoid", "dose": "0.5 mL", "route": "IM",
        "frequency": "Stat (once now)", "duration": "1 day"}, follow_redirects=True).get_data(as_text=True)
    assert "to the Outpatient Panel" in r, re.findall(r'class="flash[^"]*">([^<]+)', r)
    with app.app_context():
        db = get_db()
        v = db.execute("SELECT * FROM verbal_orders WHERE encounter_id = ?", (eid,)).fetchall()
        so = db.execute("SELECT * FROM service_orders WHERE encounter_id = ?", (eid,)).fetchone()
        med = db.execute("SELECT * FROM medications WHERE encounter_id = ?", (eid,)).fetchone()
    assert len(v) == 2 and all(x["admission_id"] is None and x["status"] == "Pending" for x in v)
    assert so["bill_id"] is None and med["dispense_status"] == "Pending"
    # flags: an MLC needs the police intimation and can't be unmarked
    dt = token(client, f"/er/{eid}/details")
    det = lambda **d: client.post(f"/er/{eid}/details", data={"_csrf": dt, **d}, follow_redirects=True).get_data(as_text=True)
    assert "enter the police station" in det(er_mlc="1")
    assert "ER flags saved" in det(er_trauma="1", er_mlc="1", er_mlc_no="MLC-77", er_mlc_note="Kochi central PS, SI Ravi, 10:15")
    assert "be unmarked; correct the note" in det(er_trauma="1")
    board = client.get("/er/").get_data(as_text=True)
    assert "Trauma</span>" in board and "MLC</span>" in board
    # Code Blue: called, one at a time, ended with outcome and team leader; on the board
    assert "Code Blue called" in client.post(f"/er/{eid}/code-blue", data={"_csrf": dt}, follow_redirects=True).get_data(as_text=True)
    assert "already running" in client.post(f"/er/{eid}/code-blue", data={"_csrf": dt}, follow_redirects=True).get_data(as_text=True)
    assert "CODE BLUE" in client.get("/er/").get_data(as_text=True)
    with app.app_context():
        cid = get_db().execute("SELECT id FROM er_code_blue").fetchone()[0]
    end = lambda **d: client.post(f"/er/code-blue/{cid}/end", data={"_csrf": dt, **d}, follow_redirects=True).get_data(as_text=True)
    assert "Choose the outcome" in end(team_leader="Dr X")
    assert "Enter the team leader" in end(outcome="ROSC / stabilised")
    assert "Code Blue ended: ROSC / stabilised" in end(outcome="ROSC / stabilised", team_leader="Dr. Asha Menon", team="RN Anu")
    board = client.get("/er/").get_data(as_text=True)
    assert "CODE BLUE" not in board and "Code Blue today (1)" in board
    # admitted: the unbilled verbal order goes to the IP account and no more ER verbal orders are taken
    ct = token(client, f"/emr/patient/{pid}?eid={eid}")
    client.post(f"/emr/ip/encounter/{eid}/request", data={"_csrf": ct, "doctor_id": "1", "priority": "Emergency", "reason": "Head injury"})
    at = token(client, f"/adt/admit?pid={pid}")
    r = client.post("/adt/admit", data={"_csrf": at, "pid": pid, "doctor_id": "1", "admission_type": "Emergency",
                                        "reason": "Head injury", "payer_type": "Self pay", "bed_id": bed, "deposit": "0",
                                        "mode": "Cash"}, follow_redirects=True).get_data(as_text=True)
    assert "1 unbilled service posted" in r
    assert "admitted: give orders on the IP chart" in client.post(f"/nursing/verbal/er/{eid}/medicine", data={
        "_csrf": vt, "doctor_id": "1", "read_back": "1", "drug": "x"}, follow_redirects=True).get_data(as_text=True)


def test_adt_ward_gender_check(client, app):
    login(client)
    t = token(client, "/er/quick")
    for first, last, gender in (("Arun", "Das", "Male"), ("Beena", "Roy", "Female"), ("Chris", "Lal", "Male")):
        client.post("/er/quick", data={"_csrf": t, "first_name": first, "last_name": last, "gender": gender, "age": "40",
                                       "doctor_id": "1", "arrival_mode": "Walk-in"})
    with app.app_context():
        db = get_db()
        pids = {r["last_name"]: r["id"] for r in db.execute("SELECT id, last_name FROM patients WHERE last_name IN ('Das', 'Roy', 'Lal')")}
        bed = {r["bed_no"]: r["id"] for r in db.execute("SELECT id, bed_no FROM ip_beds")}
        assert db.execute("SELECT gender FROM ip_wards WHERE name = 'Female Ward'").fetchone()[0] == "Female"

    def admit(pid, bed_no):
        at = token(client, f"/adt/admit?pid={pid}")
        return client.post("/adt/admit", data={"_csrf": at, "pid": pid, "doctor_id": "1", "admission_type": "Emergency",
                                               "reason": "Observation", "payer_type": "Corporate", "bed_id": bed[bed_no],
                                               "deposit": "0", "mode": "Cash"}, follow_redirects=True).get_data(as_text=True)
    # the admit page disables the Female Ward beds for a man; the server refuses them too
    page = client.get(f"/adt/admit?pid={pids['Das']}").get_data(as_text=True)
    assert f'value="{bed["F-01"]}"  disabled' in page and "Female only" in page
    assert "Female Ward · F-01 takes female patients only" in admit(pids["Das"], "F-01")
    # a shared room set to Any prefers one gender: the other gender's bed is offered last, with a note, and can
    # still be chosen (e.g. when nothing else is free)
    assert "admitted" in admit(pids["Roy"], "201-A")
    page = client.get(f"/adt/admit?pid={pids['Das']}").get_data(as_text=True)
    assert "Other gender in the room" in page and page.index(">M-01<") < page.index(">201-B<")
    r = admit(pids["Das"], "201-B")
    assert "admitted" in r and "Note: Room 201 is shared with a female patient (201-A)" in r
    # the hard rule stays for units set to one gender, also on transfer
    with app.app_context():
        aid = get_db().execute("SELECT id FROM admissions WHERE patient_id = ?", (pids["Das"],)).fetchone()[0]
    page = client.get(f"/adt/admission/{aid}").get_data(as_text=True)
    assert "takes female patients only" in page
    tt = token(client, f"/adt/admission/{aid}")
    r = client.post(f"/adt/admission/{aid}/transfer", data={"_csrf": tt, "bed_id": bed["F-02"], "transfer_type": "Permanent",
                                                           "reason": "Ward change"}, follow_redirects=True).get_data(as_text=True)
    assert "takes female patients only" in r
    r = client.post(f"/adt/admission/{aid}/transfer", data={"_csrf": tt, "bed_id": bed["M-01"], "transfer_type": "Permanent",
                                                           "reason": "Same-gender bed free"}, follow_redirects=True).get_data(as_text=True)
    assert "transferred" in r and "Note:" not in r
    # Bed Master: a unit / room can't be made one gender while the other is admitted in it
    with app.app_context():
        w = get_db().execute("SELECT * FROM ip_wards WHERE name = 'Male Ward'").fetchone()
    st = token(client, "/master/ip/wards")
    r = client.post(f"/master/ip/wards/{w['id']}", data={"_csrf": st, "name": "Male Ward", "station_id": w["station_id"],
                                                         "gender": "Female", "active": "1"}, follow_redirects=True).get_data(as_text=True)
    assert "Arun Das is admitted here" in r


def test_ward_gender_set_on_upgrade(app):
    from hms.db import migrate
    with app.app_context():
        db = get_db()
        db.execute("ALTER TABLE ip_wards DROP COLUMN gender")
        db.execute("ALTER TABLE ip_rooms DROP COLUMN gender")
        db.execute("INSERT INTO ip_wards (name, station_id) SELECT 'Women''s Surgical', station_id FROM ip_wards LIMIT 1")
        db.commit()
        migrate()
        got = {r["name"]: r["gender"] for r in db.execute("SELECT name, gender FROM ip_wards")}
    assert got["Male Ward"] == "Male" and got["Female Ward"] == "Female" and got["ICU"] == "Any"
    assert got["Women's Surgical"] == "Female"


def test_merge_covers_every_patient_column(app):
    """Every column pointing at a patient is either moved by the merge or is the patient record's own."""
    from hms.merge import MOVE, NOT_MOVED
    with app.app_context():
        db = get_db()
        found = set()
        for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"):
            for fk in db.execute(f"PRAGMA foreign_key_list({t})"):
                if fk["table"] == "patients":
                    found.add((t, fk["from"]))
            for c in db.execute(f"PRAGMA table_info({t})"):
                if c["name"] in ("patient_id", "female_id", "male_id"):
                    found.add((t, c["name"]))
    handled = {(t, c) for t, c, _ in MOVE} | NOT_MOVED
    assert found - handled == set(), "decide how these merge and add them to merge.MOVE"


def test_merge_unknown_er_patient_into_registered_record(client, app):
    login(client)
    with app.app_context():
        db = get_db()
        reg = db.execute("SELECT * FROM patients WHERE gender = 'Male' AND deleted = 0 ORDER BY id LIMIT 1").fetchone()
        para = db.execute("SELECT id FROM drug_generics WHERE name = 'Paracetamol'").fetchone()[0]
        d500 = db.execute("SELECT id FROM drug_doses WHERE generic_id = ? AND strength = '500 MG'", (para,)).fetchone()[0]
        cbc = db.execute("SELECT id FROM services WHERE code = 'L001'").fetchone()[0]
        db.execute("INSERT INTO patient_allergies (patient_id, allergen_type, allergen, generic_id, severity) "
                   "VALUES (?, 'Drug', 'Paracetamol', ?, 'Severe')", (reg["id"], para))
        db.execute("UPDATE patients SET phone = NULL WHERE id = ?", (reg["id"],))
        db.commit()
    # an unknown man in the ER: visit, order, medicine (checked against no allergies), vitals, a document
    t = token(client, "/er/quick")
    client.post("/er/quick", data={"_csrf": t, "gender": "Male", "age": "50", "doctor_id": "1", "arrival_mode": "Ambulance",
                                   "phone": "9888877777", "er_bay": "Bay 5", "chief_complaint": "Fever"})
    with app.app_context():
        db = get_db()
        unk = db.execute("SELECT * FROM patients WHERE unidentified = 1").fetchone()
        eid = db.execute("SELECT id FROM encounters WHERE patient_id = ?", (unk["id"],)).fetchone()[0]
        db.execute("INSERT INTO vitals (patient_id, encounter_id, triage_level) VALUES (?, ?, 3)", (unk["id"], eid))
        db.execute("INSERT INTO patient_documents (patient_id, doc_type, doc_value) VALUES (?, 'Aadhaar', '1234')", (unk["id"],))
        db.commit()
    order_services(client, unk["id"], eid, [cbc])
    mt = token(client, f"/emr/patient/{unk['id']}?eid={eid}&tab=medications")
    client.post(f"/emr/patient/{unk['id']}/medications", data={"_csrf": mt, "eid": eid, "generic_id": para, "dose_id": d500, "dose": "1 tablet",
                                                              "route": "Oral", "frequency": "TDS (three times daily)", "duration": "3 days"})
    # without the menu: refused; admin has it
    page = client.get(f"/patients/merge/?keep={reg['id']}&dup={unk['id']}").get_data(as_text=True)
    assert "Merge " + unk["mrn"] + " into " + reg["mrn"] in page and "Visits" in page
    # the wrong way round is refused
    assert "keep the registered record" in client.get(f"/patients/merge/?keep={unk['id']}&dup={reg['id']}").get_data(as_text=True)
    mt2 = token(client, "/patients/merge/")
    post = lambda **d: client.post("/patients/merge/", data={"_csrf": mt2, "keep": reg["id"], "dup": unk["id"], **d},
                                   follow_redirects=True).get_data(as_text=True)
    assert "Enter why the records are the same patient" in post(confirm="1")
    assert "Tick that you checked" in post(reason="Identified by son")
    r = post(reason="Identified by son with Aadhaar", confirm="1")
    assert f"{unk['mrn']} (Unknown Male ~50) merged into {reg['mrn']}" in r
    assert "Check: Paracetamol" in r and "allergy to Paracetamol" in r, re.findall(r'class="flash[^"]*">([^<]+)', r)
    with app.app_context():
        db = get_db()
        from hms.merge import MOVE
        for tbl, col, _ in MOVE:
            assert db.execute(f"SELECT COUNT(*) FROM {tbl} WHERE {col} = ?", (unk["id"],)).fetchone()[0] == 0, (tbl, col)
        k = db.execute("SELECT * FROM patients WHERE id = ?", (reg["id"],)).fetchone()
        d = db.execute("SELECT * FROM patients WHERE id = ?", (unk["id"],)).fetchone()
        log = db.execute("SELECT * FROM patient_merges").fetchone()
    assert k["phone"] == "9888877777" and k["full_name"] == reg["full_name"] and k["unidentified"] == 0
    assert d["deleted"] == 1 and d["merged_into_id"] == reg["id"] and '"encounters.patient_id"' in log["moved"]
    # the ER board shows the real name; the old record and MRN lead to the kept one
    assert reg["full_name"] in client.get("/er/").get_data(as_text=True)
    r = client.get(f"/patients/{unk['id']}", follow_redirects=True).get_data(as_text=True)
    assert "was merged into this record" in r and reg["mrn"] in r
    assert reg["mrn"] in client.get(f"/patients/?q={unk['mrn']}").get_data(as_text=True)
    # the merged duplicate can't be restored
    rt = token(client, "/master/deleted/")
    assert "merged into another patient" in client.post("/master/deleted/restore", data={"_csrf": rt, "kind": "patient", "id": unk["id"]},
                                               follow_redirects=True).get_data(as_text=True)
    assert "already merged" in client.get(f"/patients/merge/?keep={reg['id']}&dup={unk['id']}").get_data(as_text=True)


def test_merge_refusals(client, app):
    login(client)
    with app.app_context():
        db = get_db()
        men = [r["id"] for r in db.execute("SELECT id FROM patients WHERE gender = 'Male' AND deleted = 0 ORDER BY id LIMIT 2")]
        woman = db.execute("SELECT id FROM patients WHERE gender = 'Female' AND deleted = 0 LIMIT 1").fetchone()[0]
    page = lambda k, d: client.get(f"/patients/merge/?keep={k}&dup={d}").get_data(as_text=True)
    assert "The genders differ" in page(men[0], woman)
    assert "Choose two different records" in page(men[0], men[0])
    with app.app_context():
        db = get_db()
        for pid in men:
            db.execute("INSERT INTO admission_requests (patient_id, doctor_id, reason) VALUES (?, 1, 'x')", (pid,))
        db.commit()
    assert "Both records have an admission request waiting" in page(*men)
    # the menu is needed
    lab_login(app, "fodesk2", [("patients", "view")], "Fo Desk")
    client.post("/logout", data={"_csrf": token(client, "/account")})
    login(client, "fodesk2")
    assert client.get(f"/patients/merge/?keep={men[0]}&dup={men[1]}").status_code in (302, 403)


def test_ot_tariff_worked_example(app):
    """Hand-calculated: hernia bilateral 40000 × 150% = 60000 (highest, 100%) + appendectomy 45000 × 50% = 22500 →
    surgeon 82500; assistant 20% = 16500; GA 40% = 33000 + 20% ASA III = 39600; OT 1 150 min = 6000 + 3 × 2000 = 12000;
    recovery 1500; private room +20% on 150600 = 30120; emergency +25% on 138600 = 34650; total 216870."""
    from hms.ot_tariff import compute
    with app.app_context():
        db = get_db()
        svc = {r["code"]: r for r in db.execute("SELECT * FROM services WHERE code IN ('S001', 'S002')")}
        ga = db.execute("SELECT * FROM ot_anaesthesia_types WHERE name = 'General anaesthesia'").fetchone()
        ot1 = db.execute("SELECT * FROM ot_theatres WHERE name = 'OT 1'").fetchone()
        room = db.execute("SELECT * FROM ip_bed_categories WHERE name = 'Private Room'").fetchone()
        r = compute(db, [(svc["S001"], "N/A"), (svc["S002"], "Bilateral")], anaesthesia=ga, theatre=ot1, minutes=150,
                    assistant=True, recovery=True, emergency=True, asa=3, room_category=room)
        amounts = [(x["part"], x["amount"]) for x in r["lines"]]
        assert amounts == [("surgeon", 60000), ("surgeon", 22500), ("assistant", 16500), ("anaesthesia", 39600),
                           ("ot", 12000), ("recovery", 1500), ("room", 30120), ("emergency", 34650)]
        assert r["total"] == 216870
        assert "40000.00 × 150% bilateral" in r["lines"][0]["description"] and "× 50% (2nd procedure)" in r["lines"][1]["description"]
        assert "first hour 6000.00 + 3 × 30 min at 2000.00" in r["lines"][4]["description"]
        # a local anaesthetic day case: no anaesthesia fee, no room %, no emergency
        la = db.execute("SELECT * FROM ot_anaesthesia_types WHERE name = 'Local anaesthesia'").fetchone()
        minor = db.execute("SELECT * FROM ot_theatres WHERE name = 'Minor OT'").fetchone()
        r = compute(db, [(svc["S001"], "N/A")], anaesthesia=la, theatre=minor, minutes=45, recovery=False)
        assert [(x["part"], x["amount"]) for x in r["lines"]] == [("surgeon", 45000), ("anaesthesia", 0), ("ot", 2500)]


def test_ot_surgery_request_and_estimate(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        db = get_db()
        pid = db.execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
        svc = {r["code"]: r["id"] for r in db.execute("SELECT id, code FROM services WHERE code LIKE 'S00%'")}
        ga = db.execute("SELECT id FROM ot_anaesthesia_types WHERE name = 'General anaesthesia'").fetchone()[0]
        ot1 = db.execute("SELECT id FROM ot_theatres WHERE name = 'OT 1'").fetchone()[0]
        semi = db.execute("SELECT id FROM ip_bed_categories WHERE name = 'Semi-private Room'").fetchone()[0]
    chart = client.get(f"/emr/patient/{pid}?eid={eid}").get_data(as_text=True)
    assert "Request surgery" in chart and "No surgery planned" in chart
    t = token(client, f"/emr/ot/request/new?eid={eid}")
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    base = {"_csrf": t, "eid": eid, "diagnosis": "Acute appendicitis", "surgeon_id": "1", "urgency": "Elective",
            "planned_date": tomorrow, "planned_minutes": "90", "anaesthesia_type_id": ga, "theatre_id": ot1,
            "room_category_id": semi, "primary": "0"}
    post = lambda url, **d: client.post(url, data={**base, **d}, follow_redirects=True).get_data(as_text=True)
    assert "Add at least one procedure" in post("/emr/ot/request/new", service_id=[""], side=["N/A"])
    assert "planned date can" in post("/emr/ot/request/new", service_id=[svc["S001"]], side=["N/A"], planned_date="2020-01-01")
    assert "assistant surgeon must be another" in post("/emr/ot/request/new", service_id=[svc["S001"]], side=["N/A"], assistant_id="1")
    r = post("/emr/ot/request/new", service_id=[svc["S001"], ""], side=["N/A", "N/A"])
    # surgeon 45000; GA 40% 18000; OT 1 90 min 6000 + 2000; recovery 1500; semi-private +10% on 71000 = 7100 → 79600
    assert "Surgery requested; estimated charge 79600.00" in r and "SRQ" in r
    with app.app_context():
        db = get_db()
        req = db.execute("SELECT * FROM ot_requests").fetchone()
        assert db.execute("SELECT COUNT(*) FROM ot_request_procedures WHERE request_id = ?", (req["id"],)).fetchone()[0] == 1
        # nothing billed: the estimate is not a charge
        assert db.execute("SELECT COUNT(*) FROM service_orders WHERE encounter_id = ? AND service_code = 'S001'", (eid,)).fetchone()[0] == 0
    assert req["status"] == "Requested" and req["estimate_total"] == 79600
    # the tariff changes: the estimate keeps its figures until recalculated
    tt = token(client, "/master/ot-tariff/")
    client.post("/master/ot-tariff/", data={"_csrf": tt, "what": "settings", "assistant_pct": "20", "bilateral_pct": "150",
                                            "multi_second_pct": "50", "multi_other_pct": "25", "emergency_pct": "25",
                                            "asa_high_pct": "20", "recovery_rate": "2500", "room_surgeon": "1",
                                            "room_assistant": "1", "room_anaesthesia": "1", "room_ot": "1",
                                            "emergency_surgeon": "1", "emergency_assistant": "1", "emergency_anaesthesia": "1"})
    page = client.get(f"/emr/ot/request/{req['id']}").get_data(as_text=True)
    assert "79600.00" in page and "Recovery room" in page
    rt = token(client, f"/emr/ot/request/{req['id']}")
    assert "tariff: 80600.00" in client.post(f"/emr/ot/request/{req['id']}/estimate", data={"_csrf": rt},
                                                     follow_redirects=True).get_data(as_text=True)
    # edit: add a second procedure (50%) and an assistant
    et = token(client, f"/emr/ot/request/{req['id']}/edit")
    r = client.post(f"/emr/ot/request/{req['id']}/edit", data={**base, "_csrf": et, "service_id": [svc["S001"], svc["S002"]],
                                                               "side": ["N/A", "Right"], "assistant_id": "2"},
                    follow_redirects=True).get_data(as_text=True)
    assert "Surgery request saved" in r and "Assistant surgeon: 20% of 65000.00" in r
    # the OT list, the estimate print and the chart bar
    lst = client.get("/ot/").get_data(as_text=True)
    assert req["request_no"] in lst and "Appendectomy" in lst and "Inguinal Hernia Repair (Right)" in lst
    assert "Surgery estimate" in client.get(f"/emr/ot/request/{req['id']}/estimate/print").get_data(as_text=True)
    assert req["request_no"] in client.get(f"/emr/patient/{pid}?eid={eid}").get_data(as_text=True)
    # cancel needs a reason; a cancelled request can't be edited
    assert "Give the reason" in client.post(f"/emr/ot/request/{req['id']}/cancel", data={"_csrf": rt}, follow_redirects=True).get_data(as_text=True)
    client.post(f"/emr/ot/request/{req['id']}/cancel", data={"_csrf": rt, "reason": "Patient chose another hospital"})
    assert "can no longer be changed" in client.get(f"/emr/ot/request/{req['id']}/edit", follow_redirects=True).get_data(as_text=True)


def ot_make_request(client, app, **extra):
    """A checked-in OP visit (appointment 1, reused for further requests) with a surgery request for appendectomy
    (GA, OT 1, 90 min); returns (request row, eid)."""
    with app.app_context():
        open_ = get_db().execute("SELECT id FROM encounters WHERE status = 'Open' AND encounter_type = 'OP' "
                                 "AND appointment_id = 1").fetchone()
    eid = open_[0] if open_ else enc_id(check_in(client, 1))
    with app.app_context():
        db = get_db()
        s001 = db.execute("SELECT id FROM services WHERE code = 'S001'").fetchone()[0]
        ga = db.execute("SELECT id FROM ot_anaesthesia_types WHERE name = 'General anaesthesia'").fetchone()[0]
        ot1 = db.execute("SELECT id FROM ot_theatres WHERE name = 'OT 1'").fetchone()[0]
    t = token(client, f"/emr/ot/request/new?eid={eid}")
    data = {"_csrf": t, "eid": eid, "service_id": [s001], "side": ["N/A"], "primary": "0", "diagnosis": "Appendicitis",
            "surgeon_id": "1", "urgency": "Elective", "planned_date": (date.today() + timedelta(days=1)).isoformat(),
            "planned_minutes": "90", "anaesthesia_type_id": ga, "theatre_id": ot1, **extra}
    client.post("/emr/ot/request/new", data=data)
    with app.app_context():
        return get_db().execute("SELECT * FROM ot_requests ORDER BY id DESC LIMIT 1").fetchone(), eid


def test_ot_pre_anaesthesia_check_and_consents(client, app):
    login(client)
    req, eid = ot_make_request(client, app, blood_units="2")
    rid = req["id"]
    # 45000 + GA 18000 + OT 8000 + recovery 1500 = 72500 (day case)
    assert req["estimate_total"] == 72500
    view = client.get(f"/emr/ot/request/{rid}").get_data(as_text=True)
    assert "Before scheduling: Pre-anaesthesia check-up · Signed consent for surgery · Signed consent for anaesthesia · Signed consent for blood transfusion" in view
    assert "Needs: Pre-anaesthesia check-up" in client.get("/ot/").get_data(as_text=True)
    with app.app_context():
        ga = get_db().execute("SELECT id FROM ot_anaesthesia_types WHERE name = 'General anaesthesia'").fetchone()[0]
    pt = token(client, f"/ot/pac/request/{rid}")
    pac = lambda **d: client.post(f"/ot/pac/request/{rid}", data={"_csrf": pt, "anaesthetist_id": "2", "mallampati": "II",
                                                                 "asa": "3", **d}, follow_redirects=True).get_data(as_text=True)
    assert "Choose the planned anaesthesia" in pac(decision="Fit")
    assert "Enter the fasting" in pac(decision="Fit", anaesthesia_type_id=ga)
    assert "give the reason" in pac(decision="Deferred")
    assert "deferred – review again" in pac(decision="Deferred", decision_reason="HbA1c 10.2 – control sugar first")
    assert "Needs: Pre-anaesthesia check-up: deferred" in client.get("/ot/").get_data(as_text=True)
    r = pac(decision="Fit with high risk", decision_reason="Diabetic, controlled", anaesthesia_type_id=ga,
            npo="Nil by mouth from midnight", cm_1="1")
    # ASA III adds 20% to anaesthesia: 18000 → 21600; total 76100
    assert "fit with high risk, ASA 3" in r and "Estimate now 76100.00" in r
    with app.app_context():
        q = get_db().execute("SELECT status, asa FROM ot_requests WHERE id = ?", (rid,)).fetchone()
    assert (q["status"], q["asa"]) == ("PAC done", 3)
    # consents: the surgeon prepares surgery and blood, the anaesthetist the anaesthesia one
    vt = token(client, f"/emr/ot/request/{rid}")
    assert client.post(f"/emr/ot/request/{rid}/consent/anaesthesia", data={"_csrf": vt}).status_code == 404
    client.post(f"/emr/ot/request/{rid}/consent/surgery", data={"_csrf": vt})
    assert "already prepared or signed" in client.post(f"/emr/ot/request/{rid}/consent/surgery", data={"_csrf": vt},
                                                       follow_redirects=True).get_data(as_text=True)
    client.post(f"/emr/ot/request/{rid}/consent/blood", data={"_csrf": vt})
    client.post(f"/ot/pac/request/{rid}/consent", data={"_csrf": pt})
    with app.app_context():
        cs = {c["kind"]: c for c in get_db().execute("SELECT * FROM ot_consents WHERE request_id = ?", (rid,))}
    assert "Arun Kumar" in cs["surgery"]["body"] and "Appendectomy" in cs["surgery"]["body"] and "general anaesthesia" in cs["anaesthesia"]["body"]
    assert "Consent for surgery" in client.get(f"/emr/ot/consent/{cs['surgery']['id']}/print").get_data(as_text=True)
    sign = {"_csrf": vt, "signer_name": "Arun Kumar", "signer_relation": "Self", "witness": "Staff nurse Anu", "doctor_id": "1"}
    assert "Enter the witness" in client.post(f"/emr/ot/consent/{cs['surgery']['id']}/sign", data={**sign, "witness": ""},
                                              follow_redirects=True).get_data(as_text=True)
    # the surgeon can't record the anaesthesia consent
    assert client.post(f"/emr/ot/consent/{cs['anaesthesia']['id']}/sign", data=sign).status_code == 403
    for k in ("surgery", "blood"):
        client.post(f"/emr/ot/consent/{cs[k]['id']}/sign", data=sign)
    client.post(f"/ot/pac/consent/{cs['anaesthesia']['id']}/sign", data={**sign, "_csrf": pt, "doctor_id": "2"})
    assert "Ready to be scheduled" in client.get(f"/emr/ot/request/{rid}").get_data(as_text=True)
    # withdrawing a consent makes it missing again
    client.post(f"/emr/ot/consent/{cs['blood']['id']}/withdraw", data={"_csrf": vt, "reason": "Family refused blood"})
    assert "Before scheduling: Signed consent for blood transfusion" in client.get(f"/emr/ot/request/{rid}").get_data(as_text=True)
    # unfit postpones
    assert "unfit – the operation is postponed" in pac(decision="Unfit", decision_reason="Recent MI")
    with app.app_context():
        assert get_db().execute("SELECT status FROM ot_requests WHERE id = ?", (rid,)).fetchone()[0] == "Postponed"


def test_ot_local_anaesthesia_needs_no_separate_consent(client, app):
    login(client)
    with app.app_context():
        la = get_db().execute("SELECT id, consent_needed FROM ot_anaesthesia_types WHERE name = 'Local anaesthesia'").fetchone()
    assert la["consent_needed"] == 0
    req, _ = ot_make_request(client, app, anaesthesia_type_id=str(la["id"]))
    page = client.get(f"/emr/ot/request/{req['id']}").get_data(as_text=True)
    assert "Signed consent for surgery" in page and "Signed consent for anaesthesia" not in page


def ot_ready_request(client, app, **extra):
    """A surgery request that passed the pre-anaesthesia check (fit) with its consents signed; returns its id."""
    req, _ = ot_make_request(client, app, **extra)
    rid = req["id"]
    with app.app_context():
        ga = get_db().execute("SELECT id FROM ot_anaesthesia_types WHERE name = 'General anaesthesia'").fetchone()[0]
    pt = token(client, f"/ot/pac/request/{rid}")
    client.post(f"/ot/pac/request/{rid}", data={"_csrf": pt, "anaesthetist_id": "2", "mallampati": "I", "asa": "1",
                                               "decision": "Fit", "anaesthesia_type_id": ga, "npo": "NBM from midnight"})
    vt = token(client, f"/emr/ot/request/{rid}")
    client.post(f"/emr/ot/request/{rid}/consent/surgery", data={"_csrf": vt})
    client.post(f"/ot/pac/request/{rid}/consent", data={"_csrf": pt})
    sign = {"_csrf": vt, "signer_name": "Arun Kumar", "signer_relation": "Self", "witness": "Nurse Anu", "doctor_id": "1"}
    with app.app_context():
        cs = {c["kind"]: c["id"] for c in get_db().execute("SELECT * FROM ot_consents WHERE request_id = ?", (rid,))}
    client.post(f"/emr/ot/consent/{cs['surgery']}/sign", data=sign)
    client.post(f"/ot/pac/consent/{cs['anaesthesia']}/sign", data={**sign, "_csrf": pt})
    return rid


def test_ot_scheduling_and_preop_checklist(client, app):
    login(client)
    not_ready, _ = ot_make_request(client, app)
    rid = ot_ready_request(client, app)
    with app.app_context():
        db = get_db()
        ot1 = db.execute("SELECT id FROM ot_theatres WHERE name = 'OT 1'").fetchone()[0]
        ot2 = db.execute("SELECT id FROM ot_theatres WHERE name = 'OT 2'").fetchone()[0]
    day = (date.today() + timedelta(days=1)).isoformat()
    bt = token(client, f"/ot/schedule/request/{rid}")
    book = lambda r, **d: client.post(f"/ot/schedule/request/{r}", data={"_csrf": bt, "theatre_id": ot1, "start": f"{day}T09:00",
                                                                         "minutes": "90", "anaesthetist_id": "2", **d},
                                      follow_redirects=True).get_data(as_text=True)
    assert "Not ready to schedule: Pre-anaesthesia check-up" in book(not_ready["id"])
    assert "Choose the anaesthetist" in book(rid, anaesthetist_id="")
    r = book(rid, scrub_nurse="Sr. Mary")
    assert "booked in OT 1" in r and "09:00–10:30" in r
    # another operation of the same surgeon at an overlapping time, even in another theatre, is refused
    rid2 = ot_ready_request(client, app)
    assert "The surgeon is operating 09:00–10:30" in book(rid2, theatre_id=ot2, start=f"{day}T10:00")
    # the same theatre is refused for another surgeon too
    with app.app_context():
        db = get_db()
        db.execute("UPDATE ot_requests SET surgeon_id = 2, assistant_id = NULL WHERE id = ?", (rid2,))
        db.commit()
    assert "OT 1 is booked 09:00–10:30" in book(rid2, start=f"{day}T10:15", anaesthetist_id="1")
    # the IVF Lab books OT 1 too
    with app.app_context():
        db = get_db()
        db.execute("PRAGMA foreign_keys = OFF")
        db.execute("INSERT INTO ivf_room_bookings (cycle_id, room, kind, start_at, end_at) VALUES (999, 'OT 1', 'Egg collection', ?, ?)",
                   (f"{day} 11:00:00", f"{day} 11:30:00"))
        db.commit()
        db.execute("PRAGMA foreign_keys = ON")
    assert "booked by the IVF Lab 11:00–11:30" in book(rid2, start=f"{day}T11:15", anaesthetist_id="1")
    assert "booked in OT 1" in book(rid2, start=f"{day}T12:00", anaesthetist_id="1")
    sched = client.get(f"/ot/schedule/?date={day}").get_data(as_text=True)
    assert "09:00–10:30" in sched and "12:00–13:30" in sched and "Ward pre-op pending" in sched
    # an emergency may be booked before it is ready, with the reason recorded
    em, _ = ot_make_request(client, app, urgency="Emergency")
    assert "record why it can" in book(em["id"], theatre_id=ot2, start=f"{day}T14:00")
    assert "booked in OT 2" in book(em["id"], theatre_id=ot2, start=f"{day}T14:00", override_reason="Perforated appendix")
    # ward pre-op checklist: every item, vitals and signed consents before sending to OT
    assert "Not started" in client.get(f"/nursing/preop/?date={day}").get_data(as_text=True)
    ct = token(client, f"/nursing/preop/request/{rid}")
    pre = lambda r, **d: client.post(f"/nursing/preop/request/{r}", data={"_csrf": ct, **d}, follow_redirects=True).get_data(as_text=True)
    assert "Pre-op checklist saved" in pre(rid, id_band="1", send="0")
    r = pre(rid, id_band="1", send="1")
    assert "Before sending to OT: Operation site marked" in r and "Pre-op vitals" in r
    ticks = {k: "1" for k in ("id_band", "site_marked", "npo", "jewellery", "investigations", "premedication", "bladder", "gown")}
    assert "Patient sent to OT" in pre(rid, **ticks, vitals="BP 120/80, P 76", send="1")
    assert "already sent to OT" in pre(rid, **ticks, vitals="x", send="1")
    # the emergency booking: missing consents must be noted when sending
    assert "note what is missing" in pre(em["id"], **ticks, vitals="BP 100/60", send="1")
    assert "Patient sent to OT" in pre(em["id"], **ticks, vitals="BP 100/60", send="1", note="Consent by 2 doctors, relatives informed")
    # postpone clears the booking
    pt = token(client, f"/ot/schedule/request/{rid2}")
    client.post(f"/ot/schedule/request/{rid2}/postpone", data={"_csrf": pt, "reason": "Patient had breakfast"})
    with app.app_context():
        x = get_db().execute("SELECT status, scheduled_start, postpone_reason FROM ot_requests WHERE id = ?", (rid2,)).fetchone()
    assert (x["status"], x["scheduled_start"], x["postpone_reason"]) == ("Postponed", None, "Patient had breakfast")


def test_ot_theatre_case_who_checklist_anaesthesia_note_recovery(client, app):
    login(client)
    rid = ot_ready_request(client, app)
    with app.app_context():
        ot1 = get_db().execute("SELECT id FROM ot_theatres WHERE name = 'OT 1'").fetchone()[0]
        svc = {r["code"]: r["id"] for r in get_db().execute("SELECT id, code FROM services WHERE code LIKE 'S00%'")}
        ga = get_db().execute("SELECT id FROM ot_anaesthesia_types WHERE name = 'General anaesthesia'").fetchone()[0]
    start = (datetime.now() + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M")
    bt = token(client, f"/ot/schedule/request/{rid}")
    client.post(f"/ot/schedule/request/{rid}", data={"_csrf": bt, "theatre_id": ot1, "start": start, "minutes": "90",
                                                    "anaesthetist_id": "2"})
    ct = token(client, f"/ot/case/{rid}")
    step = lambda s, **d: client.post(f"/ot/case/{rid}/{s}", data={"_csrf": ct, **d}, follow_redirects=True).get_data(as_text=True)
    sign_in = {k: "1" for k in ("identity", "site", "machine", "oximeter", "allergy", "airway", "blood_loss")}
    # the ward must send the patient first
    assert "hasn" in step("sign_in", **sign_in) and "sent the patient yet" in step("sign_in", **sign_in)
    pt = token(client, f"/nursing/preop/request/{rid}")
    ticks = {k: "1" for k in ("id_band", "site_marked", "npo", "jewellery", "investigations", "premedication", "bladder", "gown")}
    client.post(f"/nursing/preop/request/{rid}", data={"_csrf": pt, **ticks, "vitals": "BP 120/80", "send": "1"})
    # times are charted in order, an hour back from now
    base = datetime.now().replace(second=0, microsecond=0) - timedelta(minutes=150)
    at = lambda m: (base + timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M")
    assert "Sign in: confirm every item" in step("sign_in", identity="1")
    assert "Signed in at" in step("sign_in", **sign_in, in_room_at=at(0))
    assert "sign in is done once" in step("sign_in", **sign_in)
    assert "Do the time out before the operation note" in step("op_note", service_id=[svc["S001"]], side=["N/A"], details="x")
    to = {"team": "1", "confirm": "1", "critical": "1", "imaging": "1"}
    assert "Antibiotic prophylaxis" in step("time_out", **to, incision_at=at(20))
    assert "Enter the antibiotic" in step("time_out", **to, antibiotic="given", incision_at=at(20))
    assert "Time out done; incision at" in step("time_out", **to, antibiotic="given", antibiotic_detail="Cefazolin 2 g 09:10",
                                                incision_at=at(20))
    assert "Anaesthesia record saved" in step("anaesthesia", anaesthesia_type_id=ga, airway="Endotracheal tube",
                                              agents="Propofol, fentanyl", anaesthesia_start=at(5), blood_loss_ml="150")
    assert "Intra-op vitals" in step("vitals", at=at(30), bp="118/76", pulse="82", spo2="99", etco2="35")
    # the operation note records what was actually done (an extra procedure here)
    assert "end of surgery can" in step("op_note", service_id=[svc["S001"]], side=["N/A"], details="Open appendicectomy", surgery_end_at=at(10))
    # an unknown side is refused (not turned into N/A) and nothing is saved
    r = step("op_note", service_id=[svc["S001"], svc["S002"]], side=["N/A", "Rihgt"], details="Appendicectomy",
             surgery_end_at=at(100))
    assert "Side of" in r and "choose N/A, Left, Right, Bilateral" in r
    with app.app_context():
        db = get_db()
        cid = db.execute("SELECT id FROM ot_cases WHERE request_id = ?", (rid,)).fetchone()[0]
        assert db.execute("SELECT COUNT(*) FROM ot_case_procedures WHERE case_id = ?", (cid,)).fetchone()[0] == 0
        assert db.execute("SELECT op_note_at FROM ot_cases WHERE id = ?", (cid,)).fetchone()[0] is None
    r = step("op_note", service_id=[svc["S001"], svc["S002"]], side=["N/A", "Right"], details="Appendicectomy; right hernia repaired",
             findings="Inflamed appendix; right inguinal hernia", specimens="Appendix", surgery_end_at=at(100))
    assert "Operation note saved (2 procedures)" in r
    so = {"recorded": "1", "specimens": "1", "equipment": "1", "recovery": "1"}
    assert "counts: correct, or record the discrepancy" in step("sign_out", **so, out_of_room_at=at(110))
    assert "Signed out at" in step("sign_out", **so, counts="correct", out_of_room_at=at(110))
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status FROM ot_requests WHERE id = ?", (rid,)).fetchone()[0] == "Recovery"
        c = db.execute("SELECT * FROM ot_cases WHERE request_id = ?", (rid,)).fetchone()
        done = [x["code"] for x in db.execute("SELECT code FROM ot_case_procedures WHERE case_id = ? ORDER BY id", (c["id"],))]
    assert done == ["S001", "S002"] and c["anaesthesia_end"] == c["out_of_room_at"]
    page = client.get(f"/ot/case/{rid}").get_data(as_text=True)
    assert "110 min in theatre" in page
    # recovery: Aldrete with each entry, ≥ 9 to go to the ward
    assert "score the Aldrete" in step("vitals", at=at(115), bp="120/80")
    step("vitals", at=at(115), bp="120/80", pulse="88", spo2="96", pain="4", aldrete="7")
    assert "last Aldrete score is 7" in step("recovery", destination="Ward", recovery_out_at=at(140))
    step("vitals", at=at(135), bp="122/78", pulse="80", spo2="98", pain="2", aldrete="9")
    assert "Discharged from recovery to ward" in step("recovery", destination="Ward", recovery_out_at=at(140))
    with app.app_context():
        assert get_db().execute("SELECT status FROM ot_requests WHERE id = ?", (rid,)).fetchone()[0] == "Completed"
    assert "Completed" in client.get(f"/ot/case/{rid}").get_data(as_text=True)


def ot_through_theatre(client, app, rid, procedures, minutes=110):
    """Book the ready request, send it from the ward and record sign in → sign out with `procedures` [(code, side)]
    done, `minutes` in theatre (charted in the past)."""
    with app.app_context():
        db = get_db()
        ot1 = db.execute("SELECT id FROM ot_theatres WHERE name = 'OT 1'").fetchone()[0]
        svc = {r["code"]: r["id"] for r in db.execute("SELECT id, code FROM services WHERE code LIKE 'S00%'")}
        ga = db.execute("SELECT id FROM ot_anaesthesia_types WHERE name = 'General anaesthesia'").fetchone()[0]
    bt = token(client, f"/ot/schedule/request/{rid}")
    client.post(f"/ot/schedule/request/{rid}", data={"_csrf": bt, "theatre_id": ot1, "minutes": "90", "anaesthetist_id": "2",
                                                    "start": (datetime.now() + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M")})
    pt = token(client, f"/nursing/preop/request/{rid}")
    client.post(f"/nursing/preop/request/{rid}", data={"_csrf": pt, "vitals": "BP 120/80", "send": "1", **{k: "1" for k in (
        "id_band", "site_marked", "npo", "jewellery", "investigations", "premedication", "bladder", "gown")}})
    base = datetime.now().replace(second=0, microsecond=0) - timedelta(minutes=minutes + 30)
    at = lambda m: (base + timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M")
    ct = token(client, f"/ot/case/{rid}")
    post = lambda s, **d: client.post(f"/ot/case/{rid}/{s}", data={"_csrf": ct, **d})
    post("sign_in", in_room_at=at(0), **{k: "1" for k in ("identity", "site", "machine", "oximeter", "allergy", "airway", "blood_loss")})
    post("time_out", incision_at=at(15), antibiotic="na", **{k: "1" for k in ("team", "confirm", "critical", "imaging")})
    post("anaesthesia", anaesthesia_type_id=ga, anaesthesia_start=at(5))
    post("op_note", service_id=[svc[c] for c, _ in procedures], side=[s for _, s in procedures], details="Done as planned",
         surgery_end_at=at(minutes - 5))
    post("sign_out", counts="correct", out_of_room_at=at(minutes), **{k: "1" for k in ("recorded", "specimens", "equipment", "recovery")})


def test_ot_final_charge_items_and_reports(client, app):
    login(client)
    rid = ot_ready_request(client, app)
    with app.app_context():
        pid = get_db().execute("SELECT patient_id, encounter_id FROM ot_requests WHERE id = ?", (rid,)).fetchone()
    assert "charged after the sign out" in client.get(f"/ot/billing/{rid}", follow_redirects=True).get_data(as_text=True)
    ot_through_theatre(client, app, rid, [("S001", "N/A"), ("S002", "Right")], minutes=110)
    # day case: appendectomy 45000 + hernia 40000 × 50% = 20000 → 65000; GA 40% 26000; OT 1 110 min 6000 + 2 × 2000;
    # recovery 1500 → 102500
    page = client.get(f"/ot/billing/{rid}").get_data(as_text=True)
    assert "102500.00" in page and "110 min in theatre" in page and "Day case" in page
    assert "To charge (1)" in client.get("/ot/billing/").get_data(as_text=True)
    bt = token(client, f"/ot/billing/{rid}")
    amounts = {f"amount_{i}": v for i, v in enumerate(["45000", "20000", "26000", "10000", "1000"])}
    assert "give the reason" in client.post(f"/ot/billing/{rid}", data={"_csrf": bt, **amounts}, follow_redirects=True).get_data(as_text=True)
    r = client.post(f"/ot/billing/{rid}", data={"_csrf": bt, **amounts, "reason": "Recovery waived to 1000 by the surgeon"},
                    follow_redirects=True).get_data(as_text=True)
    assert "Surgery charged 102000.00 on day-case bill" in r
    with app.app_context():
        db = get_db()
        ch = db.execute("SELECT * FROM ot_charges WHERE request_id = ?", (rid,)).fetchone()
        b = db.execute("SELECT * FROM bills WHERE id = ?", (ch["bill_id"],)).fetchone()
        n = db.execute("SELECT COUNT(*) FROM bill_items WHERE bill_id = ? AND service = 'surgery'", (b["id"],)).fetchone()[0]
    assert (b["bill_type"], b["net"], b["encounter_id"], n) == ("Services", 102000, pid["encounter_id"], 5)
    assert ch["computed_total"] == 102500 and ch["adjust_reason"]
    assert "already charged" in client.post(f"/ot/billing/{rid}", data={"_csrf": bt}, follow_redirects=True).get_data(as_text=True)
    # an implant from a store onto the same bill, first expiry first
    st, tx, dolo = inv_ids(app)
    with app.app_context():
        db = get_db()
        imp = db.execute("INSERT INTO drug_items (brand_name, item_type, price, active) VALUES ('Prolene mesh 15x15', 'Implant', 4500, 1)").lastrowid
        store = list(st.values())[0]
        db.execute("INSERT INTO stock_batches (store_id, item_id, batch_no, expiry_date, qty, cost_rate) VALUES (?, ?, 'M1', '2030-12-31', 3, 3000)",
                   (store, imp))
        db.commit()
    assert "Not enough" in client.post(f"/ot/billing/{rid}/item", data={"_csrf": bt, "store_id": store, "item_id": imp, "qty": "5"},
                                       follow_redirects=True).get_data(as_text=True)
    assert "1 × Prolene mesh 15x15 issued" in client.post(f"/ot/billing/{rid}/item", data={"_csrf": bt, "store_id": store, "item_id": imp,
                                                                                          "qty": "1", "note": "Batch M1"},
                                                          follow_redirects=True).get_data(as_text=True)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT net FROM bills WHERE id = ?", (ch["bill_id"],)).fetchone()[0] == 106500
        assert db.execute("SELECT qty FROM stock_batches WHERE item_id = ?", (imp,)).fetchone()[0] == 2
    # reports (a window around today: the times were charted up to two hours back)
    frm, to = (date.today() - timedelta(days=2)).isoformat(), (date.today() + timedelta(days=1)).isoformat()
    rep = client.get(f"/ot/reports/?from={frm}&to={to}").get_data(as_text=True)
    assert "1</strong> operation" in rep and "OT 1" in rep and "102000.00" in rep
    # surgery is no longer ordered as a plain service
    with app.app_context():
        s001 = get_db().execute("SELECT id FROM services WHERE code = 'S001'").fetchone()[0]
    r = order_services(client, pid["patient_id"], pid["encounter_id"], [s001])
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM service_orders WHERE service_code = 'S001'").fetchone()[0] == 0
    found = client.get(f"/emr/orders/services?q=Appendectomy&eid={pid['encounter_id']}").get_data(as_text=True)
    assert "Appendectomy" not in found
    # cancelling the day-case bill releases the charge (to charge again) and returns the implant to stock
    with app.app_context():
        bno = get_db().execute("SELECT bill_no FROM bills WHERE id = ?", (ch["bill_id"],)).fetchone()[0]
    ct = token(client, f"/billing/{ch['bill_id']}")
    client.post(f"/billing/{ch['bill_id']}/cancel", data={"_csrf": ct, "reason": "Wrong payer", "refund_mode": "Cash"})
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status FROM bills WHERE id = ?", (ch["bill_id"],)).fetchone()[0] == "Cancelled"
        assert db.execute("SELECT COUNT(*) FROM ot_charges WHERE request_id = ?", (rid,)).fetchone()[0] == 0
        assert db.execute("SELECT qty FROM stock_batches WHERE item_id = ?", (imp,)).fetchone()[0] == 3
    assert "To charge (1)" in client.get("/ot/billing/").get_data(as_text=True)


def test_ot_charge_for_an_inpatient_goes_on_the_ip_account(client, app):
    login(client)
    rid = ot_ready_request(client, app)
    with app.app_context():
        db = get_db()
        bed = db.execute("SELECT id FROM ip_beds WHERE bed_no = 'M-01'").fetchone()[0]
        db.execute("UPDATE ip_bed_categories SET surgery_pct = 10 WHERE name = 'General Ward'")
        db.commit()
        pid = db.execute("SELECT patient_id FROM ot_requests WHERE id = ?", (rid,)).fetchone()[0]
    at = token(client, f"/adt/admit?pid={pid}")
    client.post("/adt/admit", data={"_csrf": at, "pid": pid, "doctor_id": "1", "admission_type": "Planned", "reason": "Surgery",
                                    "payer_type": "Self pay", "bed_id": bed, "deposit": "0", "mode": "Cash"})
    ot_through_theatre(client, app, rid, [("S001", "N/A")], minutes=60)
    # 45000 + GA 18000 + OT 6000 + recovery 1500 + general ward 10% on 69000 = 6900 → 77400
    bt = token(client, f"/ot/billing/{rid}")
    r = client.post(f"/ot/billing/{rid}", data={"_csrf": bt}, follow_redirects=True).get_data(as_text=True)
    assert "Surgery charged 77400.00 on the IP account IPB" in r
    with app.app_context():
        db = get_db()
        a = db.execute("SELECT * FROM admissions WHERE patient_id = ?", (pid,)).fetchone()
        ch = db.execute("SELECT * FROM ot_charges WHERE request_id = ?", (rid,)).fetchone()
    assert ch["bill_id"] == a["bill_id"]
    assert "Room category General Ward: +10%" in client.get(f"/ip-billing/{a['id']}").get_data(as_text=True)


def test_every_route_is_classified_for_access(app):
    """Each endpoint is public, a shared lookup, a signed-in page, self-checked, or in a menu – exactly one class
    besides a shared lookup's own menu; no stale names."""
    from hms import modules
    eps = {r.endpoint for r in app.url_map.iter_rules()}
    sets = {"public": modules.PUBLIC_ENDPOINTS, "shared": modules.SHARED_ENDPOINTS,
            "signed_in": modules.SIGNED_IN_ENDPOINTS, "self_checked": set(modules.SELF_CHECKED_ENDPOINTS)}
    for name, s in sets.items():
        assert not (s - eps), f"{name}: no such endpoint {sorted(s - eps)}"
    names = list(sets)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            assert not (sets[a] & sets[b]), f"{a} and {b} overlap: {sorted(sets[a] & sets[b])}"
    for ep in modules.SIGNED_IN_ENDPOINTS | set(modules.SELF_CHECKED_ENDPOINTS):
        assert modules.menu_for(ep) is None, f"{ep} belongs to menu {modules.menu_for(ep)}: don't classify it"
    classified = set().union(*sets.values())
    unmapped = sorted(ep for ep in eps if ep not in classified and modules.menu_for(ep) is None)
    assert not unmapped, f"endpoints with no menu and no access class (refused with 403): {unmapped}"
    assert all(v.strip() for v in modules.SELF_CHECKED_ENDPOINTS.values())


def test_unclassified_route_is_refused_even_for_admin(app):
    app.add_url_rule("/zz-unmapped", "zz_unmapped", lambda: "wide open")
    client = app.test_client()
    r = client.get("/zz-unmapped")
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    login(client)
    r = client.get("/zz-unmapped")
    assert r.status_code == 403 and "wide open" not in r.get_data(as_text=True)
    # the classified ones still work
    assert client.get("/").status_code == 200 and client.get("/account").status_code == 200


def ins_policy(app, pid, company="Bupa", policy_no="POL-1001", plan="Gold"):
    """Add an active insurance policy to a patient for testing."""
    with app.app_context():
        db = get_db()
        ins_id = db.execute(
            """INSERT INTO patient_insurance (patient_id, ins_company, ins_policy_number, ins_plan, ins_valid_to)
               VALUES (?, ?, ?, ?, '2030-12-31')""",
            (pid, company, policy_no, plan)).lastrowid
        db.commit()
        return ins_id


def test_insurance_preauth_from_ot_and_ivf_estimates(client, app):
    login(client)
    ins_id = ins_policy(app, 1, "Bupa", "BUP-9001", "Gold")
    req, eid = ot_make_request(client, app)
    rid = req["id"]
    with app.app_context():
        db = get_db()
        db.execute("UPDATE encounters SET payer_type = 'Insurance', insurance_id = ? WHERE id = ?", (ins_id, eid))
        db.commit()
    # OT estimate is 72500 (Appendectomy 45000 + GA 18000 + OT 8000 + recovery 1500)
    page = client.get(f"/insurance/preauth/new?ot_id={rid}").get_data(as_text=True)
    assert "72500.00" in page and "Bupa" in page and "Appendicitis" in page
    pt = token(client, f"/insurance/preauth/new?ot_id={rid}")
    r = client.post(f"/insurance/preauth/new?ot_id={rid}",
                    data={"_csrf": pt, "insurance_id": str(ins_id), "diagnosis": "Acute appendicitis",
                          "requested_amount": "72500.00", "action": "draft"},
                    follow_redirects=True)
    assert "Pre-authorisation saved as draft" in r.get_data(as_text=True)
    with app.app_context():
        pa = get_db().execute("SELECT * FROM insurance_preauths ORDER BY id DESC LIMIT 1").fetchone()
    assert pa["source_type"] == "OT" and pa["ot_request_id"] == rid and pa["requested_amount"] == 72500
    assert pa["ins_company"] == "Bupa" and pa["ins_policy_number"] == "BUP-9001"
    # OT request shows the pre-auth
    assert pa["preauth_no"] in client.get(f"/emr/ot/request/{rid}").get_data(as_text=True)
    # cannot decide before submitting
    vt = token(client, f"/insurance/preauth/{pa['id']}")
    assert "after submitting" in client.post(f"/insurance/preauth/{pa['id']}/decide",
                                             data={"_csrf": vt, "decision": "Approved", "approval_no": "AP1"},
                                             follow_redirects=True).get_data(as_text=True)
    # submit -> insurer asks for info -> refresh estimate after tariff change -> resubmit -> partly approve
    assert "submitted to Bupa" in client.post(f"/insurance/preauth/{pa['id']}/submit",
                                               data={"_csrf": vt, "payer_ref": "PORTAL-11"},
                                               follow_redirects=True).get_data(as_text=True)
    assert "Specify what information" in client.post(f"/insurance/preauth/{pa['id']}/decide",
                                                     data={"_csrf": vt, "decision": "Info requested"},
                                                     follow_redirects=True).get_data(as_text=True)
    client.post(f"/insurance/preauth/{pa['id']}/decide",
                data={"_csrf": vt, "decision": "Info requested", "decision_note": "Send USG report"})
    # change OT tariff recovery rate and recalculate OT estimate, then refresh pre-auth
    with app.app_context():
        db = get_db()
        db.execute("UPDATE ot_tariff SET recovery_rate = 2500")
        db.commit()
    client.post(f"/emr/ot/request/{rid}/estimate", data={"_csrf": token(client, f"/emr/ot/request/{rid}")})
    r = client.post(f"/insurance/preauth/{pa['id']}/refresh", data={"_csrf": vt}, follow_redirects=True).get_data(as_text=True)
    assert "Estimate refreshed: 73500.00" in r
    client.post(f"/insurance/preauth/{pa['id']}/submit", data={"_csrf": vt, "payer_ref": "PORTAL-12"})
    assert "approval number" in client.post(f"/insurance/preauth/{pa['id']}/decide",
                                             data={"_csrf": vt, "decision": "Approved"},
                                             follow_redirects=True).get_data(as_text=True)
    assert "reason for partial approval" in client.post(f"/insurance/preauth/{pa['id']}/decide",
                                                        data={"_csrf": vt, "decision": "Partly approved", "approval_no": "AP-77",
                                                              "approved_amount": "65000"},
                                                        follow_redirects=True).get_data(as_text=True)
    res = client.post(f"/insurance/preauth/{pa['id']}/decide",
                      data={"_csrf": vt, "decision": "Partly approved", "approval_no": "AP-77",
                            "approved_amount": "65000", "valid_from": date.today().isoformat(),
                            "valid_to": "2030-12-31", "decision_note": "Room capped at semi-private"},
                      follow_redirects=True).get_data(as_text=True)
    assert "marked Partly approved" in res and "AP-77" in res and "65000.00" in res

    # IVF cycle package estimate -> pre-authorisation using payer price list
    couple = ivf_couple(client, app)
    assert "Package saved" in ivf_package(client)  # Start 50000 + Retrieval 30000 + Transfer 20000 + Freezing 5000 = 105000
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO lookups (category, value) VALUES ('insurance_company', 'AXA')")
        f_id = db.execute("SELECT female_id FROM ivf_couples WHERE id = ?", (couple,)).fetchone()[0]
        pk = db.execute("SELECT id FROM ivf_packages WHERE name = 'ICSI standard'").fetchone()[0]
        start_item = db.execute("SELECT id FROM ivf_package_items WHERE package_id = ? AND stage = 'Start'", (pk,)).fetchone()[0]
        db.commit()
    f_ins = ins_policy(app, f_id, "AXA", "AXA-55", "Silver")
    r_pl = new_price_list(client, name="AXA IVF", payer_type="Insurance", insurance_company="AXA")
    lid = int(r_pl.headers["Location"].rstrip("/").rsplit("/", 1)[1])
    set_prices(client, lid, "packages", {start_item: "40000"})  # total for AXA: 40000+30000+20000+5000 = 95000
    start_cycle(client, couple, "ICSI", payer_type="Insurance", insurance_id=str(f_ins), package_id=str(pk))
    with app.app_context():
        cid = get_db().execute("SELECT id FROM ivf_cycles ORDER BY id DESC LIMIT 1").fetchone()[0]
    ivf_page = client.get(f"/insurance/preauth/new?ivf_id={cid}").get_data(as_text=True)
    assert "95000.00" in ivf_page and "ICSI standard" in ivf_page
    it = token(client, f"/insurance/preauth/new?ivf_id={cid}")
    r_ivf = client.post(f"/insurance/preauth/new?ivf_id={cid}",
                        data={"_csrf": it, "insurance_id": str(f_ins), "diagnosis": "Primary infertility – ICSI",
                              "requested_amount": "95000.00", "action": "submit", "payer_ref": "AXA-PR1"},
                        follow_redirects=True).get_data(as_text=True)
    assert "Pre-authorisation submitted" in r_ivf and "95000.00" in r_ivf
    assert "Submitted" in client.get(f"/ivf/cycles/{cid}").get_data(as_text=True)


def test_insurance_claims_submission_reconciliation_and_guards(client, app):
    login(client)
    ins_id = ins_policy(app, 1, "Bupa", "BUP-2002", "Platinum")
    # create an Insurance encounter (consultation bill) + an ordered service bill
    t = token(client, "/encounters/new?patient_id=1")
    r = client.post("/encounters/new", data={"_csrf": t, "patient_id": "1", "doctor_id": "1", "encounter_type": "OP",
                                             "visit_type": "New", "payer_type": "Insurance", "insurance_id": str(ins_id)})
    eid = enc_id(r)
    with app.app_context():
        db = get_db()
        svc = db.execute("SELECT id, price FROM services WHERE code = 'LAB001'").fetchone()
        if svc is None:
            svc = db.execute("SELECT id, price FROM services WHERE category_id IN (SELECT id FROM service_categories WHERE name != 'Surgery') LIMIT 1").fetchone()
        b_cons = db.execute("SELECT * FROM bills WHERE encounter_id = ? AND bill_type = 'Consultation'", (eid,)).fetchone()
        # patient pays 100 co-pay on consultation bill
        db.execute("INSERT INTO payments (bill_id, amount, mode, reference, received_by) VALUES (?, 100, 'Cash', 'Co-pay', 1)",
                   (b_cons["id"],))
        from hms.billing import recalc
        recalc(db, b_cons["id"])
        db.commit()
    order_services(client, 1, eid, [svc["id"]])
    bt = token(client, f"/billing/new?pid=1")
    client.post("/billing/new?pid=1", data={"_csrf": bt, "pid": "1",
                                            "order_id": str(get_db_val(app, "SELECT id FROM service_orders WHERE encounter_id = ? ORDER BY id DESC LIMIT 1", (eid,)))})
    with app.app_context():
        db = get_db()
        b_cons = db.execute("SELECT * FROM bills WHERE id = ?", (b_cons["id"],)).fetchone()
        b_svc = db.execute("SELECT * FROM bills WHERE encounter_id = ? AND bill_type = 'Services'", (eid,)).fetchone()
        # also create an unfinalised IP admission for patient 1: unfinalised IP bill cannot be claimed yet
        bed = db.execute("SELECT id FROM ip_beds WHERE bed_no = 'M-01'").fetchone()[0]
    at = token(client, "/adt/admit?pid=1")
    client.post("/adt/admit", data={"_csrf": at, "pid": "1", "doctor_id": "1", "admission_type": "Planned",
                                    "reason": "Observation", "payer_type": "Insurance", "insurance_id": str(ins_id),
                                    "bed_id": bed, "deposit": "0", "mode": "Cash"})
    with app.app_context():
        ip_bill_id = get_db().execute("SELECT bill_id FROM admissions WHERE patient_id = 1 ORDER BY id DESC LIMIT 1").fetchone()[0]
    # unfinalised IP bill is not in claimable list and rejected if posted directly
    claim_page = client.get("/insurance/claims/new?pid=1").get_data(as_text=True)
    assert b_cons["bill_no"] in claim_page and b_svc["bill_no"] in claim_page
    ct = token(client, "/insurance/claims/new?pid=1")
    assert "Prepare the final bill" in client.post("/insurance/claims/new?pid=1",
                                                   data={"_csrf": ct, "insurance_id": str(ins_id), "bill_id": str(ip_bill_id)},
                                                   follow_redirects=True).get_data(as_text=True)

    # create pre-auth and approve it, then create & submit claim for Consultation (remaining net-100) + Services
    pa_t = token(client, f"/insurance/preauth/new?eid={eid}")
    client.post(f"/insurance/preauth/new?eid={eid}",
                data={"_csrf": pa_t, "insurance_id": str(ins_id), "diagnosis": "E11.9 Diabetes",
                      "requested_amount": "1000", "action": "submit"})
    with app.app_context():
        pa_id = get_db().execute("SELECT id FROM insurance_preauths ORDER BY id DESC LIMIT 1").fetchone()[0]
    client.post(f"/insurance/preauth/{pa_id}/decide",
                data={"_csrf": token(client, f"/insurance/preauth/{pa_id}"), "decision": "Approved",
                      "approval_no": "APP-500", "approved_amount": "1000"})

    cons_rem = round(b_cons["net"] - 100, 2)
    svc_rem = round(b_svc["net"], 2)
    r_clm = client.post("/insurance/claims/new?pid=1",
                        data={"_csrf": ct, "insurance_id": str(ins_id), "preauth_id": str(pa_id),
                              "diagnosis_codes": "E11.9 Type 2 diabetes", "bill_id": [str(b_cons["id"]), str(b_svc["id"])],
                              f"claimed_{b_cons['id']}": f"{cons_rem:.2f}",
                              f"claimed_{b_svc['id']}": f"{svc_rem:.2f}",
                              "action": "submit", "submission_ref": "BATCH-01",
                              "submitted_on": date.today().isoformat()},
                        follow_redirects=True)
    assert "Claim submitted with 2 bill(s)" in r_clm.get_data(as_text=True)
    with app.app_context():
        clm = get_db().execute("SELECT * FROM insurance_claims ORDER BY id DESC LIMIT 1").fetchone()
        cb_map = {x["bill_id"]: x for x in get_db().execute("SELECT * FROM insurance_claim_bills WHERE claim_id = ?", (clm["id"],))}
    assert clm["status"] == "Submitted" and clm["approval_no"] == "APP-500"
    assert abs(clm["total_claimed"] - (cons_rem + svc_rem)) < 0.01

    # guard: cannot put the same bill on a second active claim, and cannot cancel a claimed bill
    assert "already on active claim" in client.post("/insurance/claims/new?pid=1",
                                                    data={"_csrf": ct, "insurance_id": str(ins_id), "bill_id": str(b_svc["id"])},
                                                    follow_redirects=True).get_data(as_text=True)
    assert "on insurance claim" in client.post(f"/billing/{b_svc['id']}/cancel",
                                               data={"_csrf": token(client, f"/billing/{b_svc['id']}"), "reason": "Test"},
                                               follow_redirects=True).get_data(as_text=True)

    # partial remittance: pay Consultation in full, pay half of Services and disallow the other half
    svc_paid = round(svc_rem / 2, 2)
    svc_dis = round(svc_rem - svc_paid, 2)
    vt = token(client, f"/insurance/claims/{clm['id']}")
    r_rec = client.post(f"/insurance/claims/{clm['id']}/reconcile",
                        data={"_csrf": vt, "remittance_no": "ERA-901", "received_on": date.today().isoformat(),
                              "mode": "Bank transfer", "is_final": "1",
                              f"paid_{cb_map[b_cons['id']]['id']}": f"{cons_rem:.2f}",
                              f"disallowed_{cb_map[b_cons['id']]['id']}": "0",
                              f"paid_{cb_map[b_svc['id']]['id']}": f"{svc_paid:.2f}",
                              f"disallowed_{cb_map[b_svc['id']]['id']}": f"{svc_dis:.2f}",
                              f"reason_{cb_map[b_svc['id']]['id']}": "Non-covered lab panel"},
                        follow_redirects=True).get_data(as_text=True)
    assert "Claim is Settled" in r_rec and "ERA-901" in r_rec
    assert_bill_invariants(app)
    with app.app_context():
        db = get_db()
        b_cons_after = db.execute("SELECT * FROM bills WHERE id = ?", (b_cons["id"],)).fetchone()
        b_svc_after = db.execute("SELECT * FROM bills WHERE id = ?", (b_svc["id"],)).fetchone()
        clm_after = db.execute("SELECT * FROM insurance_claims WHERE id = ?", (clm["id"],)).fetchone()
    assert b_cons_after["status"] == "Paid"
    assert b_svc_after["status"] == "Partly paid" and abs(b_svc_after["paid"] - svc_paid) < 0.01
    assert clm_after["status"] == "Settled" and abs(clm_after["total_disallowed"] - svc_dis) < 0.01

    # write off disallowed amount on Services bill -> becomes Paid via discount
    r_wo = client.post(f"/insurance/claims/{clm['id']}/writeoff/{cb_map[b_svc['id']]['id']}",
                       data={"_csrf": vt}, follow_redirects=True).get_data(as_text=True)
    assert "Wrote off" in r_wo
    assert_bill_invariants(app)
    with app.app_context():
        b_svc_wo = get_db().execute("SELECT * FROM bills WHERE id = ?", (b_svc["id"],)).fetchone()
    assert b_svc_wo["status"] == "Paid" and abs(b_svc_wo["discount"] - svc_dis) < 0.01

    # print claim and check reconciliation page
    pr = client.get(f"/insurance/claims/{clm['id']}/print").get_data(as_text=True)
    assert clm["claim_no"] in pr and "ERA-901" in pr
    rec_page = client.get("/insurance/claims/reconciliation").get_data(as_text=True)
    assert "Bupa" in rec_page

    # denied claim releases its bill so it can be claimed again
    t2 = token(client, "/encounters/new?patient_id=1")
    r2 = client.post("/encounters/new", data={"_csrf": t2, "patient_id": "1", "doctor_id": "1", "encounter_type": "OP",
                                              "visit_type": "Follow-up", "payer_type": "Insurance", "insurance_id": str(ins_id),
                                              "confirm_open": "1"})
    eid2 = enc_id(r2)
    with app.app_context():
        b2 = get_db().execute("SELECT * FROM bills WHERE encounter_id = ?", (eid2,)).fetchone()
    ct2 = token(client, "/insurance/claims/new?pid=1")
    client.post("/insurance/claims/new?pid=1",
                data={"_csrf": ct2, "insurance_id": str(ins_id), "bill_id": str(b2["id"]), "action": "submit"})
    with app.app_context():
        clm2 = get_db().execute("SELECT * FROM insurance_claims ORDER BY id DESC LIMIT 1").fetchone()
    client.post(f"/insurance/claims/{clm2['id']}/deny",
                data={"_csrf": token(client, f"/insurance/claims/{clm2['id']}"), "denial_reason": "Missing referral"})
    assert b2["bill_no"] in client.get("/insurance/claims/new?pid=1").get_data(as_text=True)


def get_db_val(app, sql, params=()):
    with app.app_context():
        return get_db().execute(sql, params).fetchone()[0]


def test_insurance_access_and_upgrade(client, app):
    # user without insurance privileges is refused
    lab_login(app, "noinsuser", [("billing", "view")])
    login(client, "noinsuser")
    assert client.get("/insurance/preauth/").status_code == 403
    assert client.get("/insurance/claims/").status_code == 403
    # view-only insurance user cannot approve or reconcile
    client.post("/logout", data={"_csrf": token(client, "/account")})
    lab_login(app, "insviewer", [("ins_preauth", "view"), ("ins_claims", "view")])
    login(client, "insviewer")
    assert client.get("/insurance/preauth/").status_code == 200
    assert client.get("/insurance/claims/").status_code == 200
    assert client.get("/insurance/preauth/new").status_code == 403
    assert client.get("/insurance/claims/new").status_code == 403

    # upgrade grant: an older database without insurance_claims grants ins_preauth / ins_claims to billing holders
    import sqlite3
    from hms.db import migrate
    with app.app_context():
        db = get_db()
        uid = db.execute("SELECT id FROM users WHERE username = 'noinsuser'").fetchone()[0]
        db.execute("DELETE FROM user_privileges WHERE user_id = ? AND menu IN ('ins_preauth', 'ins_claims')", (uid,))
        db.execute("DROP TABLE insurance_remittance_lines")
        db.execute("DROP TABLE insurance_remittances")
        db.execute("DROP TABLE insurance_claim_bills")
        db.execute("DROP TABLE insurance_claims")
        db.commit()
        migrate()
        granted = {(r["menu"], r["action"]) for r in db.execute(
            "SELECT menu, action FROM user_privileges WHERE user_id = ?", (uid,))}
    assert ("ins_preauth", "view") in granted and ("ins_claims", "view") in granted


def test_reports_occupancy_alos_readmission_and_mortality(client, app):
    from hms.reports import occupancy_metrics
    login(client)
    d0 = date.today() - timedelta(days=20)
    d1 = d0 + timedelta(days=1)
    d2 = d0 + timedelta(days=2)
    d3 = d0 + timedelta(days=3)
    with app.app_context():
        db = get_db()
        beds = {r["bed_no"]: r["id"] for r in db.execute("SELECT id, bed_no FROM ip_beds")}
        # Two discharged admissions inside [d0..d3] (4 days):
        # 1) Patient 1 admitted d0 00:00, discharged d2 00:00 (2.0 days, Normal), then readmitted d0+7 (within 30d!)
        #    also give admission 1 a Held stay (must NOT double-count bed days)
        e1 = db.execute("INSERT INTO encounters (encounter_no, patient_id, doctor_id, encounter_type, status, encounter_at) VALUES ('IP2026900001', 1, 1, 'IP', 'Closed', ?)", (f"{d0} 00:00:00",)).lastrowid
        b1 = db.execute("INSERT INTO bills (bill_no, patient_id, encounter_id, bill_type) VALUES ('IPB2026900001', 1, ?, 'IP')", (e1,)).lastrowid
        a1 = db.execute("""INSERT INTO admissions (encounter_id, patient_id, bill_id, status, admitted_at, discharged_at, discharge_type)
                           VALUES (?, 1, ?, 'Discharged', ?, ?, 'Normal')""",
                        (e1, b1, f"{d0} 00:00:00", f"{d2} 00:00:00")).lastrowid
        db.execute("INSERT INTO bed_stays (admission_id, bed_id, category, charge_basis, rate, from_at, to_at) VALUES (?, ?, 'General Ward', 'Per day', 1000, ?, ?)",
                   (a1, beds["M-01"], f"{d0} 00:00:00", f"{d2} 00:00:00"))
        db.execute("INSERT INTO bed_stays (admission_id, bed_id, category, charge_basis, rate, from_at, to_at, transfer_type) VALUES (?, ?, 'General Ward', 'Per day', 1000, ?, ?, 'Held')",
                   (a1, beds["M-02"], f"{d0} 00:00:00", f"{d2} 00:00:00"))
        # Readmission 5 days after d2 discharge
        d_readm = d2 + timedelta(days=5)
        e1b = db.execute("INSERT INTO encounters (encounter_no, patient_id, doctor_id, encounter_type, status, encounter_at) VALUES ('IP2026900002', 1, 1, 'IP', 'Open', ?)", (f"{d_readm} 10:00:00",)).lastrowid
        b1b = db.execute("INSERT INTO bills (bill_no, patient_id, encounter_id, bill_type) VALUES ('IPB2026900002', 1, ?, 'IP')", (e1b,)).lastrowid
        db.execute("""INSERT INTO admissions (encounter_id, patient_id, bill_id, status, admitted_at)
                      VALUES (?, 1, ?, 'Admitted', ?)""", (e1b, b1b, f"{d_readm} 10:00:00"))
        # 2) Patient 2 admitted d1 00:00, discharged d2 00:00 (1.0 day, Death)
        e2 = db.execute("INSERT INTO encounters (encounter_no, patient_id, doctor_id, encounter_type, status, encounter_at) VALUES ('IP2026900003', 2, 1, 'IP', 'Closed', ?)", (f"{d1} 00:00:00",)).lastrowid
        b2 = db.execute("INSERT INTO bills (bill_no, patient_id, encounter_id, bill_type) VALUES ('IPB2026900003', 2, ?, 'IP')", (e2,)).lastrowid
        a2 = db.execute("""INSERT INTO admissions (encounter_id, patient_id, bill_id, status, admitted_at, discharged_at, discharge_type)
                           VALUES (?, 2, ?, 'Discharged', ?, ?, 'Death')""",
                        (e2, b2, f"{d1} 00:00:00", f"{d2} 00:00:00")).lastrowid
        db.execute("INSERT INTO bed_stays (admission_id, bed_id, category, charge_basis, rate, from_at, to_at) VALUES (?, ?, 'General Ward', 'Per day', 1000, ?, ?)",
                   (a2, beds["F-01"], f"{d1} 00:00:00", f"{d2} 00:00:00"))
        db.commit()
        m = occupancy_metrics(db, d0, d3)
    # 2.0 + 1.0 = 3.0 patient-days; ALOS = (2 + 1) / 2 = 1.5; 1 readmission (50%); 1 death (50%)
    assert abs(m["patient_days"] - 3.0) < 0.01
    assert abs(m["alos"] - 1.5) < 0.01
    assert (m["discharged"], m["readmissions"], m["readmission_rate"]) == (2, 1, 50.0)
    assert (m["deaths"], m["mortality_rate"]) == (1, 50.0)
    assert m["avail_days"] == m["beds"] * 4
    page = client.get(f"/reports/occupancy?from={d0}&to={d3}").get_data(as_text=True)
    assert "1.50 d" in page and "50.0%" in page
    csv_r = client.get(f"/reports/occupancy?from={d0}&to={d3}&format=csv")
    assert csv_r.status_code == 200 and "Station,Beds,Available bed-days" in csv_r.get_data(as_text=True)
    pr = client.get(f"/reports/occupancy/print?from={d0}&to={d3}")
    assert pr.status_code == 200 and "ALOS 1.50 days" in pr.get_data(as_text=True)


def test_reports_er_wait_revenue_ivf_and_overview(client, app):
    from hms.reports import er_metrics, ivf_metrics, revenue_metrics
    login(client)
    d = date.today() - timedelta(days=10)
    with app.app_context():
        db = get_db()
        # ER visits: 1) Level 2, vitals +5m, EMR done +8m (within 10m target)
        #            2) Level 3, vitals +10m, EMR done +45m (misses 30m target), disposition Admitted
        e1 = db.execute("""INSERT INTO encounters (encounter_no, patient_id, doctor_id, encounter_type, status, encounter_at, emr_completed_at, er_disposition, er_disposition_at)
                           VALUES ('ER2026900001', 1, 1, 'ER', 'Closed', ?, ?, 'Discharged', ?)""",
                        (f"{d} 10:00:00", f"{d} 10:08:00", f"{d} 10:40:00")).lastrowid
        db.execute("INSERT INTO vitals (patient_id, encounter_id, triage_level, recorded_at) VALUES (1, ?, 2, ?)",
                   (e1, f"{d} 10:05:00"))
        e2 = db.execute("""INSERT INTO encounters (encounter_no, patient_id, doctor_id, encounter_type, status, encounter_at, emr_completed_at, er_disposition, er_disposition_at, er_trauma)
                           VALUES ('ER2026900002', 2, 1, 'ER', 'Closed', ?, ?, 'Admitted', ?, 1)""",
                        (f"{d} 11:00:00", f"{d} 11:45:00", f"{d} 12:00:00")).lastrowid
        db.execute("INSERT INTO vitals (patient_id, encounter_id, triage_level, recorded_at) VALUES (2, ?, 3, ?)",
                   (e2, f"{d} 11:10:00"))
        # Revenue: one Paid bill 500 + one Partly paid 1000 (paid 400 after 100 refund -> net cash 800)
        b1 = db.execute("""INSERT INTO bills (bill_no, patient_id, encounter_id, bill_type, payer_type, gross, discount, net, paid, status, bill_at)
                           VALUES ('INV2026900001', 1, ?, 'Consultation', 'Self pay', 500, 0, 500, 500, 'Paid', ?)""",
                        (e1, f"{d} 10:00:00")).lastrowid
        db.execute("INSERT INTO payments (bill_id, amount, mode, paid_at) VALUES (?, 500, 'Cash', ?)", (b1, f"{d} 10:02:00"))
        b2 = db.execute("""INSERT INTO bills (bill_no, patient_id, encounter_id, bill_type, payer_type, gross, discount, net, paid, status, bill_at)
                           VALUES ('INV2026900002', 2, ?, 'Services', 'Corporate', 1100, 100, 1000, 300, 'Partly paid', ?)""",
                        (e2, f"{d} 11:05:00")).lastrowid
        db.execute("INSERT INTO payments (bill_id, amount, mode, paid_at) VALUES (?, 400, 'Card', ?)", (b2, f"{d} 11:10:00"))
        db.execute("INSERT INTO payments (bill_id, amount, mode, paid_at) VALUES (?, -100, 'Card', ?)", (b2, f"{d} 11:20:00"))
        db.commit()
        er_m = er_metrics(db, d, d)
        rev_m = revenue_metrics(db, d, d)

    assert (er_m["visits"], er_m["triaged"], er_m["admitted"], er_m["admission_rate"], er_m["trauma"]) == (2, 2, 1, 50.0, 1)
    assert (er_m["avg_triage_wait"], er_m["avg_doc_wait"], er_m["within_target_pct"]) == (7.5, 26.5, 50.0)
    assert (rev_m["totals"]["gross"], rev_m["totals"]["discount"], rev_m["totals"]["net"], rev_m["totals"]["paid"]) == (1600.0, 100.0, 1500.0, 800.0)
    assert (rev_m["cash_receipts"], rev_m["cash_refunds"], rev_m["cash_collected"]) == (900.0, 100.0, 800.0)

    # IVF outcomes: 2 ICSI cycles in the window, both transferred, 1 positive & clinical pregnancy
    couple = ivf_couple(client, app)
    with app.app_context():
        db = get_db()
        db.execute("""INSERT INTO ivf_cycles (cycle_no, couple_id, female_id, male_id, doctor_id, cycle_type, start_date, status, oocytes, et_at, beta_result, clinical_pregnancy)
                      VALUES ('IVF2026900001', ?, 1, 2, 1, 'ICSI', ?, 'Completed', 10, ?, 'Positive', 'Yes')""",
                   (couple, d.isoformat(), f"{d} 10:00:00"))
        db.execute("""INSERT INTO ivf_cycles (cycle_no, couple_id, female_id, male_id, doctor_id, cycle_type, start_date, status, oocytes, et_at, beta_result, clinical_pregnancy)
                      VALUES ('IVF2026900002', ?, 1, 2, 1, 'ICSI', ?, 'Completed', 8, ?, 'Negative', 'No')""",
                   (couple, d.isoformat(), f"{d} 10:00:00"))
        db.commit()
        ivf_m = ivf_metrics(db, d, d)
    assert (ivf_m["totals"]["cycles"], ivf_m["totals"]["transferred"], ivf_m["totals"]["beta_pct"], ivf_m["totals"]["preg_pct"]) == (2, 2, 50.0, 50.0)
    assert ivf_m["totals"]["avg_oocytes"] == 9.0

    # All BI pages, CSVs and print views render cleanly
    for path in (f"/reports/?from={d}&to={d}", f"/reports/print?from={d}&to={d}",
                 f"/reports/er?from={d}&to={d}", f"/reports/er/print?from={d}&to={d}",
                 f"/reports/revenue?from={d}&to={d}", f"/reports/revenue/print?from={d}&to={d}",
                 f"/reports/ivf?from={d}&to={d}", f"/reports/ivf/print?from={d}&to={d}"):
        assert client.get(path).status_code == 200
    assert "Triage level,Visits" in client.get(f"/reports/er?from={d}&to={d}&format=csv").get_data(as_text=True)
    assert "Bill type,Bills" in client.get(f"/reports/revenue?from={d}&to={d}&format=csv").get_data(as_text=True)
    assert "Cycle type,Cycles" in client.get(f"/reports/ivf?from={d}&to={d}&format=csv").get_data(as_text=True)

    # Access control: granted by hand; view-only user on bi_occupancy cannot print or open other BI pages
    lab_login(app, "occviewer", [("bi_occupancy", "view")])
    client.post("/logout", data={"_csrf": token(client, "/account")})
    login(client, "occviewer")
    assert client.get("/reports/occupancy").status_code == 200
    assert client.get("/reports/occupancy/print").status_code == 403
    assert client.get("/reports/").status_code == 403
    assert client.get("/reports/revenue").status_code == 403




# ---------------- surgery packages per payer (plan phase 44) ----------------
def ot_corporate_request(client, app, lid_name="ACME Corporate 2026"):
    """A ready surgery request (appendectomy) whose visit is paid by Corporate; returns rid. The Corporate list named
    `lid_name` must exist."""
    rid = ot_ready_request(client, app)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE encounters SET payer_type = 'Corporate' WHERE id = (SELECT encounter_id FROM ot_requests WHERE id = ?)",
                   (rid,))
        db.commit()
    t = token(client, f"/emr/ot/request/{rid}")
    client.post(f"/emr/ot/request/{rid}/estimate", data={"_csrf": t})
    return rid


def test_ot_surgery_package_per_payer(client, app):
    import json
    login(client)
    with app.app_context():
        db = get_db()
        svc = {r["code"]: r["id"] for r in db.execute("SELECT id, code FROM services WHERE code IN ('S001', 'S002', 'L001')")}
    r = new_price_list(client, name="ACME Corporate 2026", payer_type="Corporate")
    lid = int(r.headers["Location"].rstrip("/").rsplit("/", 1)[1])
    page = client.get(f"/master/price-lists/{lid}?tab=surgery").get_data(as_text=True)
    assert "Surgery packages (0)" in page and "Appendectomy" in page and "Inguinal Hernia Repair" in page
    # only Surgery services take a package price (a lab test id is ignored)
    set_prices(client, lid, "surgery", {svc["S001"]: "55000", svc["L001"]: "10"})
    with app.app_context():
        rows = get_db().execute("SELECT service_id, price FROM price_list_surgery_packages WHERE list_id = ?", (lid,)).fetchall()
    assert [tuple(x) for x in rows] == [(svc["S001"], 55000)]
    assert "Surgery packages (1)" in client.get(f"/master/price-lists/{lid}?tab=surgery").get_data(as_text=True)
    # the estimate of a Corporate patient's appendectomy is the flat package
    rid = ot_corporate_request(client, app)
    with app.app_context():
        q = get_db().execute("SELECT estimate_total, estimate_json FROM ot_requests WHERE id = ?", (rid,)).fetchone()
    est = json.loads(q["estimate_json"])
    assert q["estimate_total"] == 55000 and len(est["lines"]) == 1 and est["lines"][0]["part"] == "package"
    assert est["snapshot"]["tariff_total"] == 72500  # itemised: 45000 + GA 18000 + OT 90 min 8000 + recovery 1500
    view = client.get(f"/emr/ot/request/{rid}").get_data(as_text=True)
    assert "Surgery package – Appendectomy (S001)" in view and "itemised tariff would be 72500.00" in view
    # the final charge: the package, whatever the minutes in theatre; an implant still goes on top
    ot_through_theatre(client, app, rid, [("S001", "N/A")], minutes=170)
    page = client.get(f"/ot/billing/{rid}").get_data(as_text=True)
    assert "Flat package of ACME Corporate 2026" in page and "55000.00" in page
    bt = token(client, f"/ot/billing/{rid}")
    assert "Surgery charged 55000.00 on day-case bill" in client.post(f"/ot/billing/{rid}", data={"_csrf": bt},
                                                                       follow_redirects=True).get_data(as_text=True)
    st, tx, dolo = inv_ids(app)
    with app.app_context():
        db = get_db()
        ch = db.execute("SELECT * FROM ot_charges WHERE request_id = ?", (rid,)).fetchone()
        imp = db.execute("INSERT INTO drug_items (brand_name, item_type, price, active) VALUES ('Clip applier', 'Surgical', 900, 1)").lastrowid
        store = list(st.values())[0]
        db.execute("INSERT INTO stock_batches (store_id, item_id, batch_no, expiry_date, qty, cost_rate) VALUES (?, ?, 'C1', '2030-12-31', 2, 500)",
                   (store, imp))
        db.commit()
    client.post(f"/ot/billing/{rid}/item", data={"_csrf": bt, "store_id": store, "item_id": imp, "qty": "1"})
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT net FROM bills WHERE id = ?", (ch["bill_id"],)).fetchone()[0] == 55900
    assert json.loads(ch["snapshot"])["package"]["price"] == 55000
    # changing the package afterwards leaves the posted charge as it was
    set_prices(client, lid, "surgery", {svc["S001"]: "60000"})
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT total FROM ot_charges WHERE request_id = ?", (rid,)).fetchone()[0] == 55000
        assert db.execute("SELECT net FROM bills WHERE id = ?", (ch["bill_id"],)).fetchone()[0] == 55900
    # copying the list with +10 % copies the package
    r = new_price_list(client, name="ACME Corporate 2027", payer_type="Corporate", copy_from=lid, adjust="10",
                       active="")  # a draft for next year (one active list per payer)
    lid2 = int(r.headers["Location"].rstrip("/").rsplit("/", 1)[1])
    with app.app_context():
        assert get_db().execute("SELECT price FROM price_list_surgery_packages WHERE list_id = ?", (lid2,)).fetchone()[0] == 66000


def test_ot_surgery_package_not_used_for_several_or_bilateral(client, app):
    import json
    login(client)
    with app.app_context():
        svc = {r["code"]: r["id"] for r in get_db().execute("SELECT id, code FROM services WHERE code IN ('S001', 'S002')")}
    r = new_price_list(client, name="ACME Corporate 2026", payer_type="Corporate")
    lid = int(r.headers["Location"].rstrip("/").rsplit("/", 1)[1])
    set_prices(client, lid, "surgery", {svc["S001"]: "55000", svc["S002"]: "48000"})
    rid = ot_corporate_request(client, app)
    # two procedures done: the itemised tariff, with the reason shown
    ot_through_theatre(client, app, rid, [("S001", "N/A"), ("S002", "Right")], minutes=110)
    page = client.get(f"/ot/billing/{rid}").get_data(as_text=True)
    assert "not used: 2 procedures" in page and "102500.00" in page
    # bilateral: the itemised tariff
    from hms.ot_tariff import compute
    from hms.price_lists import surgery_package  # noqa: F401 (the rule lives in compute)
    with app.app_context():
        db = get_db()
        pl = db.execute("SELECT * FROM price_lists WHERE id = ?", (lid,)).fetchone()
        s2 = db.execute("SELECT * FROM services WHERE id = ?", (svc["S002"],)).fetchone()
        res = compute(db, [(s2, "Bilateral")], price_list=pl)
        one = compute(db, [(s2, "Left")], price_list=pl)
    assert "bilateral" in res["snapshot"]["package_note"] and res["lines"][0]["part"] == "surgeon"
    assert one["total"] == 48000 and one["lines"][0]["part"] == "package" and "Left" in one["lines"][0]["description"]


# ---------------- patient identifiers and practitioner licences (plan phase 45) ----------------
def mpi_iqama(body8):
    """A valid Iqama number: 2 + eight digits + the Luhn check digit."""
    from hms.identity import luhn_ok
    return next(f"2{body8}{d}" for d in "0123456789" if luhn_ok(f"2{body8}{d}"))


def mpi_register(client, phone, docs, first="Test", **extra):
    import json
    t = token(client, "/patients/new")
    return client.post("/patients/new", data={"_csrf": t, **BASIC, "first_name": first, "phone": phone,
                                               "documents_json": json.dumps(docs), **extra}, follow_redirects=True)


def test_patient_identifiers_saudi_rules_and_matching(client, app):
    import json
    from hms.identity import format_problem, luhn_ok
    login(client)
    # the check digit: the two published examples pass, a changed last digit fails
    assert luhn_ok("1058529940") and luhn_ok("1001244019") and not luhn_ok("1058529941")
    assert format_problem("Iqama", "1058529940") and format_problem("Saudi National ID", mpi_iqama("12345678"))
    assert format_problem("National ID", "12") is None  # generic types carry no Saudi rule
    r = mpi_register(client, "9811110001", [{"doc_type": "Saudi National ID", "doc_value": "1058529941"}]).get_data(as_text=True)
    assert "fails its check digit" in r
    r = mpi_register(client, "9811110001", [{"doc_type": "Iqama", "doc_value": "1058529940"}]).get_data(as_text=True)
    assert "an Iqama number has 10 digits starting with 2" in r
    r = mpi_register(client, "9811110001", [{"doc_type": "Saudi National ID", "doc_value": "1058-529-940"}], first="Amal")
    assert r.status_code == 200 and "Amal" in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        a = db.execute("SELECT p.id, p.mrn, d.doc_value FROM patients p JOIN patient_documents d ON d.patient_id = p.id "
                       "WHERE p.first_name = 'Amal'").fetchone()
    assert a["doc_value"] == "1058529940"  # stored normalised
    # the same Saudi number on a second patient is refused, even when 'register anyway' is ticked
    r = mpi_register(client, "9811110002", [{"doc_type": "Saudi National ID", "doc_value": "1058529940"}], first="Other",
                     confirm_duplicate="1").get_data(as_text=True)
    assert f"is already on" in r and a["mrn"] in r and "Merge Records" in r
    # a generic document number already on file asks for confirmation
    iq = mpi_iqama("12345678")
    mpi_register(client, "9811110003", [{"doc_type": "Passport", "doc_value": "K1234567"}, {"doc_type": "Iqama", "doc_value": iq}],
                 first="Basma")
    r = mpi_register(client, "9811110004", [{"doc_type": "Passport", "doc_value": "k 123 4567"}], first="Carla").get_data(as_text=True)
    assert "Passport K1234567 is already on" in r and "Register anyway" in r
    r = mpi_register(client, "9811110004", [{"doc_type": "Passport", "doc_value": "k 123 4567"}], first="Carla",
                     confirm_duplicate="1")
    with app.app_context():
        db = get_db()
        carla = db.execute("SELECT id FROM patients WHERE first_name = 'Carla'").fetchone()
        basma = db.execute("SELECT id FROM patients WHERE first_name = 'Basma'").fetchone()[0]
    assert carla is not None
    # edits: the patient's own numbers are fine; taking someone else's Iqama is refused
    def docs_of(pid):
        with app.app_context():
            return [{k: v for k, v in dict(x).items() if k.startswith("doc_") or k == "id"}
                    for x in get_db().execute("SELECT * FROM patient_documents WHERE patient_id = ? AND deleted = 0", (pid,))]
    t = token(client, f"/patients/{basma}/edit")
    edit = lambda pid, docs, **x: client.post(f"/patients/{pid}/edit", data={"_csrf": t, **BASIC, "phone": "9811110009",
                                                                             "documents_json": json.dumps(docs), **x},
                                              follow_redirects=True).get_data(as_text=True)
    assert "Patient details saved" in edit(basma, docs_of(basma))
    assert "is already on" in edit(carla["id"], docs_of(carla["id"]) + [{"doc_type": "Iqama", "doc_value": iq}])
    # an old, badly typed number stays editable while unchanged; an expired document is only a warning
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO patient_documents (patient_id, doc_type, doc_value) VALUES (?, 'Iqama', '123')", (carla["id"],))
        db.commit()
    old = docs_of(carla["id"])
    for d in old:
        if d["doc_value"] == "123":
            pass
    r = edit(carla["id"], old)
    assert "Patient details saved" in r
    r = edit(carla["id"], old + [{"doc_type": "Border Number", "doc_value": "3123456789", "doc_valid_to": "2020-01-01"}])
    assert "Patient details saved" in r and "Border Number 3123456789 expired on 2020-01-01" in r
    assert "a Border Number has digits only" in edit(carla["id"], old + [{"doc_type": "Border Number", "doc_value": "31A"}])
    # a merged (deleted) patient's number no longer blocks
    with app.app_context():
        db = get_db()
        db.execute("UPDATE patients SET deleted = 1 WHERE id = ?", (a["id"],))
        db.commit()
    r = mpi_register(client, "9811110005", [{"doc_type": "Saudi National ID", "doc_value": "1058529940"}], first="Dana")
    with app.app_context():
        assert get_db().execute("SELECT 1 FROM patients WHERE first_name = 'Dana'").fetchone() is not None
    # ER Identify: the Iqama of a registered patient is refused with a merge link
    t = token(client, "/er/quick")
    client.post("/er/quick", data={"_csrf": t, "arrival_mode": "Walk-in", "doctor_id": "1", "gender": "Female", "age": "30"})
    with app.app_context():
        unk = get_db().execute("SELECT id FROM patients WHERE unidentified = 1 ORDER BY id DESC").fetchone()[0]
    it = token(client, f"/er/patient/{unk}/identify")
    r = client.post(f"/er/patient/{unk}/identify", data={"_csrf": it, "first_name": "Eman", "last_name": "Saleh",
                                                         "gender": "Female", "doc_type": "Iqama", "doc_value": iq},
                    follow_redirects=True).get_data(as_text=True)
    assert "is already on" in r and "Merge " in r
    r = client.post(f"/er/patient/{unk}/identify", data={"_csrf": it, "first_name": "Eman", "last_name": "Saleh",
                                                         "gender": "Female", "doc_type": "Iqama", "doc_value": mpi_iqama("87654321")},
                    follow_redirects=True).get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT doc_type FROM patient_documents WHERE patient_id = ?", (unk,)).fetchone()[0] == "Iqama"


def lic_doctor_login(client, app, doctor_id=1, name="Asha Menon"):
    """An employee (Doctor) linked to the doctor profile; returns the user id."""
    uid = make_employee(client, app, name, user_type="Doctor")
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET doctor_id = ? WHERE id = ?", (doctor_id, uid))
        db.commit()
    return uid


def lic_add(client, uid, **d):
    t = token(client, f"/employees/{uid}/edit")
    return client.post(f"/employees/licences/employee/{uid}", data={"_csrf": t, "authority": "SCFHS", **d},
                       follow_redirects=True).get_data(as_text=True)


def test_practitioner_licences_gate_visits_bookings_and_admissions(client, app):
    login(client)
    uid = lic_doctor_login(client, app)
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    soon = (date.today() + timedelta(days=20)).isoformat()
    assert "Enter the licensing authority" in lic_add(client, uid, licence_no="", valid_to=soon)
    assert "recorded for" in lic_add(client, uid, licence_no="12-RA-0001", classification="Consultant",
                                     specialty="General Surgery", valid_from="2024-01-01", valid_to=yesterday)
    page = client.get(f"/employees/{uid}/edit").get_data(as_text=True)
    assert "12RA0001" in page and "Expired" in page and "differs from the doctor" in page
    # an expired licence refuses the check-in, the booking and the admission
    r = check_in(client, 1)
    msg = "licence (SCFHS 12RA0001) expired on " + yesterday
    assert msg in client.get(r.headers.get("Location", "/encounters/new?appointment_id=1")).get_data(as_text=True) or \
        msg in r.get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM encounters WHERE appointment_id = 1").fetchone()[0] == 0
    t = token(client, "/appointments/new")
    r = client.post("/appointments/new", data={"_csrf": t, "patient_id": 2, "doctor_id": 1, "appt_date": TOMORROW,
                                               "appt_time": "10:00"}, follow_redirects=True).get_data(as_text=True)
    assert "expired on" in r
    # list: expired first; another doctor with a login and no licence shows as missing
    lic_doctor_login(client, app, doctor_id=2, name="Rahul Varma")
    lst = client.get("/employees/licences/").get_data(as_text=True)
    assert "Asha Menon" in lst and "Expired" in lst and "Rahul Varma" in lst and "Missing" in lst
    # the renewal (valid until soon: expiring) lets the doctor work again; a booking after it ends is refused
    assert "recorded for" in lic_add(client, uid, licence_no="12-RA-0002", valid_from=yesterday, valid_to=soon)
    assert "Expiring" in client.get("/employees/licences/").get_data(as_text=True)
    late = (date.today() + timedelta(days=40)).isoformat()
    r = client.post("/appointments/new", data={"_csrf": t, "patient_id": 2, "doctor_id": 1, "appt_date": late,
                                               "appt_time": "10:00"}, follow_redirects=True).get_data(as_text=True)
    assert "expired on " + soon in r
    pid, ipe, a = admit_for_test(client, app)
    assert a is not None
    # the same licence number can't belong to two people
    assert "already recorded for" in lic_add(client, uid + 1, licence_no="12RA0002", valid_to=soon)
    # licence required: a doctor without a licence on record can't be booked (doctor 3 has no login at all)
    st = token(client, "/employees/licences/")
    client.post("/employees/licences/settings", data={"_csrf": st, "require_doctor_licence": "1", "licence_warn_days": "60"})
    r = client.post("/appointments/new", data={"_csrf": t, "patient_id": 2, "doctor_id": 3, "appt_date": TOMORROW,
                                               "appt_time": "10:00"}, follow_redirects=True).get_data(as_text=True)
    assert "has no practising licence recorded" in r
    # an admission under a doctor whose licence lapsed is refused
    with app.app_context():
        db = get_db()
        db.execute("UPDATE practitioner_licences SET valid_to = ? WHERE user_id = ?", (yesterday, uid))
        db.commit()
    pid3 = 3
    t3 = token(client, f"/adt/admit?pid={pid3}")
    with app.app_context():
        bed = get_db().execute("SELECT id FROM ip_beds WHERE bed_no = 'M-02'").fetchone()[0]
    r = client.post("/adt/admit", data={"_csrf": t3, "pid": pid3, "doctor_id": 1, "admission_type": "Emergency",
                                        "reason": "Fever", "payer_type": "Self pay", "bed_id": bed, "deposit": "0",
                                        "mode": "Cash"}, follow_redirects=True).get_data(as_text=True)
    assert "expired on" in r


# ---------------- NCA ECC: audit chain, record views, idle timeout, two-step sign-in (plan phase 46) ----------------
def nca_code(secret, step_offset=0):
    """The authenticator code for `secret` now (+ offset in 30 s steps)."""
    from hms.security import _key, hotp, totp_step
    return hotp(_key(secret), totp_step() + step_offset)


def test_audit_chain_is_tamper_evident(client, app):
    import sqlite3
    from hms.security import drop_triggers, verify
    login(client)
    client.get("/patients/1")
    t = token(client, "/account")
    client.post("/account", data={"_csrf": t, "current_password": "wrong", "new_password": "x", "confirm_password": "x"})
    with app.app_context():
        db = get_db()
        assert verify(db)["ok"]
        last = db.execute("SELECT * FROM audit_log ORDER BY id DESC").fetchone()
        assert last["hash"] and last["at"] and last["ip"] == "127.0.0.1"
        # the triggers refuse changes and deletions
        for sql in ("UPDATE audit_log SET action = 'x' WHERE id = 1", "DELETE FROM audit_log WHERE id = 1"):
            try:
                db.execute(sql)
                assert False, sql
            except sqlite3.IntegrityError as e:
                assert "cannot be" in str(e)
        db.rollback()
    r = app.test_cli_runner().invoke(args=["verify-audit"])
    assert "Audit trail intact" in r.output
    page = client.get("/admin/audit/?verify=1").get_data(as_text=True)
    assert "The audit trail is intact" in page and "login" in page
    # someone with the database file drops the triggers: an edited row and a removed row are both found
    with app.app_context():
        db = get_db()
        drop_triggers(db)
        ids = [r[0] for r in db.execute("SELECT id FROM audit_log ORDER BY id")]
        original = db.execute("SELECT action FROM audit_log WHERE id = ?", (ids[1],)).fetchone()[0]
        db.execute("UPDATE audit_log SET action = 'nothing' WHERE id = ?", (ids[1],))
        db.commit()
        r = verify(db)
        assert (r["ok"], r["broken_id"], r["reason"]) == (False, ids[1], "this row was changed")
        db.execute("UPDATE audit_log SET action = ? WHERE id = ?", (original, ids[1]))
        db.commit()
        assert verify(db)["ok"]
        db.execute("DELETE FROM audit_log WHERE id = ?", (ids[1],))  # a row in the middle
        db.commit()
        r = verify(db)
        assert (r["ok"], r["broken_id"], r["reason"]) == (False, ids[2], "the row before it was removed or changed")
    assert "broken at row" in app.test_cli_runner().invoke(args=["verify-audit"]).output


def test_record_views_are_logged_once_per_window(client, app):
    from hms.security import VIEW_LOG
    eps = {r.endpoint for r in app.url_map.iter_rules()}
    assert not set(VIEW_LOG) - eps, set(VIEW_LOG) - eps
    login(client)
    count = lambda: get_db().execute("SELECT COUNT(*) FROM audit_log WHERE action = 'view'").fetchone()[0]
    with app.app_context():
        before = count()
    client.get("/patients/")  # lists are not logged
    client.get("/patients/1")
    client.get("/patients/1")  # again within the window: once
    client.get("/emr/patient/2")
    client.get("/patients/999")  # 404: not logged
    with app.app_context():
        db = get_db()
        rows = db.execute("SELECT entity, entity_id FROM audit_log WHERE action = 'view' ORDER BY id").fetchall()[before:]
    assert [tuple(r) for r in rows] == [("patient", 1), ("patient", 2)]
    page = client.get("/admin/audit/?action=view&entity=patient&entity_id=1").get_data(as_text=True)
    assert "System Administrator" in page and "patient 1" in page


def test_idle_timeout_signs_out(client, app):
    import time
    login(client)
    assert client.get("/patients/").status_code == 200
    with client.session_transaction() as s:
        s["last_seen"] = time.time() - 31 * 60
    r = client.get("/patients/")
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    assert "signed out after 30 minutes without activity" in client.get("/login").get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM audit_log WHERE action = 'idle_logout'").fetchone()[0] == 1
    # an automatic reload (ER board) doesn't count as activity; the keep-alive ping does
    login(client)
    with client.session_transaction() as s:
        s["last_seen"] = old = time.time() - 10 * 60
    assert client.get("/er/?auto=1").status_code == 200
    with client.session_transaction() as s:
        assert s["last_seen"] == old
    assert client.get("/keepalive").status_code == 204
    with client.session_transaction() as s:
        assert s["last_seen"] > old
    # a shorter limit from the security settings
    t = token(client, "/admin/audit/")
    assert "sign-out after 5 idle minutes" in client.post("/admin/audit/settings", data={"_csrf": t, "idle_minutes": "5", "mfa_policy": "Off"},
                                                          follow_redirects=True).get_data(as_text=True)
    with client.session_transaction() as s:
        s["last_seen"] = time.time() - 6 * 60
    assert "/login" in client.get("/patients/").headers.get("Location", "")
    assert 'data-idle="5"' in (login(client) and client.get("/patients/").get_data(as_text=True))


def test_two_step_sign_in(client, app):
    import time
    from hms.security import hotp, _key
    login(client)
    assert hotp(b"12345678901234567890", 0) == "755224" and hotp(b"12345678901234567890", 1) == "287082"  # RFC 4226
    # turn it on from My account: the key is saved only after a right code
    page = client.get("/account/two-step").get_data(as_text=True)
    with client.session_transaction() as s:
        secret = s["mfa_new_secret"]
    assert secret[:4] in page.replace(" ", "")
    t = token(client, "/account")
    assert "That code is not right" in client.post("/account/two-step", data={"_csrf": t, "code": "000000"},
                                                     follow_redirects=True).get_data(as_text=True)
    with client.session_transaction() as s:
        secret = s["mfa_new_secret"]
    r = client.post("/account/two-step", data={"_csrf": t, "code": nca_code(secret)}, follow_redirects=True)
    assert "Two-step sign-in is on" in r.get_data(as_text=True)
    assert client.get("/patients/").status_code == 200  # this session continues
    # sign in: password, then the code
    client.post("/logout", data={"_csrf": token(client, "/account")})
    lt = token(client)
    r = client.post("/login", data={"_csrf": lt, "username": "admin", "password": "admin-pass-123"})
    assert r.headers["Location"].endswith("/login/verify")
    assert client.get("/patients/").status_code == 302  # not signed in yet
    vt = token(client, "/login/verify")
    r = client.post("/login/verify", data={"_csrf": vt, "code": "123456"}, follow_redirects=True).get_data(as_text=True)
    assert "That code is not right" in r
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM login_attempts WHERE username = 'admin' AND ok = 0").fetchone()[0] >= 1
    code = nca_code(secret, 1)  # the next step is accepted too (clock drift)
    r = client.post("/login/verify", data={"_csrf": vt, "code": code})
    assert r.status_code == 302 and client.get("/patients/").status_code == 200
    # the same code can't be used twice
    client.post("/logout", data={"_csrf": token(client, "/account")})
    client.post("/login", data={"_csrf": token(client), "username": "admin", "password": "admin-pass-123"})
    assert "already used" in client.post("/login/verify", data={"_csrf": token(client, "/login/verify"), "code": code},
                                         follow_redirects=True).get_data(as_text=True)
    # the pending step expires
    with client.session_transaction() as s:
        s["mfa_pending"]["at"] = time.time() - 600
        s.modified = True
    assert "Sign in again" in client.get("/login/verify", follow_redirects=True).get_data(as_text=True)


def test_two_step_policy_enrolment_and_admin_reset(client, app):
    login(client)
    uid = lab_login(app, "nurse1", [("patients", "view")], "Nurse One")
    t = token(client, "/admin/audit/")
    client.post("/admin/audit/settings", data={"_csrf": t, "idle_minutes": "30", "mfa_policy": "Everyone"})
    other = app.test_client()
    r = other.post("/login", data={"_csrf": token(other), "username": "nurse1", "password": "admin-pass-123"})
    assert r.headers["Location"].endswith("/login/verify")
    page = other.get("/login/verify").get_data(as_text=True)
    assert "Set up two-step sign-in" in page and "Enter a setup key" in page
    with other.session_transaction() as s:
        secret = s["mfa_new_secret"]
    r = other.post("/login/verify", data={"_csrf": token(other, "/login/verify"), "code": nca_code(secret)})
    assert r.status_code == 302 and other.get("/patients/").status_code == 200
    with app.app_context():
        assert get_db().execute("SELECT mfa_secret FROM users WHERE id = ?", (uid,)).fetchone()[0] == secret
    # required: the user can't turn it off
    assert "required for your account" in other.post("/account/two-step/off", data={"_csrf": token(other, "/account"),
                                                                                   "current_password": "admin-pass-123"},
                                                     follow_redirects=True).get_data(as_text=True)
    # the administrator resets it: the user's session ends
    rt = token(client, f"/users/{uid}/edit")
    assert "Two-step sign-in reset for Nurse One" in client.post(f"/users/{uid}/two-step/reset", data={"_csrf": rt},
                                                                 follow_redirects=True).get_data(as_text=True)
    assert other.get("/patients/").status_code == 302
    with app.app_context():
        assert get_db().execute("SELECT mfa_secret FROM users WHERE id = ?", (uid,)).fetchone()[0] is None


# ---------------- national code sets: SBS, SFDA, LOINC, ICD-10-AM (plan phase 47) ----------------
def cs_import(client, system, text, **flags):
    import io
    t = token(client, "/master/code-sets/")
    return client.post(f"/master/code-sets/{system}/import", data={"_csrf": t, **flags,
                                                                   "file": (io.BytesIO(text.encode()), f"{system}.csv")},
                       content_type="multipart/form-data", follow_redirects=True).get_data(as_text=True)


def test_code_sets_catalogues_and_master_codes(client, app):
    login(client)
    with app.app_context():
        db = get_db()
        l001 = db.execute("SELECT * FROM services WHERE code = 'L001'").fetchone()
        dolo = db.execute("SELECT * FROM drug_items WHERE brand_name = 'Dolo 500 Tablet'").fetchone()
        param = db.execute("SELECT * FROM lab_parameters WHERE service_id = ? ORDER BY id", (l001["id"],)).fetchone()
    page = client.get("/master/code-sets/").get_data(as_text=True)
    assert "not imported: codes are not checked" in page and "0 of" in page
    svc_form = lambda **x: {"_csrf": token(client, f"/master/services/{l001['id']}"), "code": l001["code"], "name": l001["name"],
                            "category_id": l001["category_id"], "price": l001["price"], "active": "1", **x}
    # before the list is imported any code is kept (unverified)
    r = client.post(f"/master/services/{l001['id']}", data=svc_form(sbs_code="99999-00-00"), follow_redirects=True).get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT sbs_code FROM services WHERE id = ?", (l001["id"],)).fetchone()[0] == "99999-00-00"
    # import: a header picks the columns; duplicates and blank lines skipped; re-import adds nothing twice
    r = cs_import(client, "SBS", "Description,SBS Code\nComplete blood count,66500-00-00\nLiver panel,66512-00-00\n"
                                 "Complete blood count,66500-00-00\n\n")
    assert "SBS import: 2 added, 0 updated, 1 lines skipped" in r
    assert "SBS import: 0 added, 1 updated" in cs_import(client, "SBS", "code,display\n66500-00-00,Full blood count\n"
                                                                     "66512-00-00,Liver panel\n", update="1")
    assert "1 no longer in the list" in cs_import(client, "SBS", "code,display\n66500-00-00,Full blood count\n", replace="1")
    # now the code must be in the list
    r = client.post(f"/master/services/{l001['id']}", data=svc_form(sbs_code="66512-00-00"), follow_redirects=True).get_data(as_text=True)
    assert "SBS code 66512-00-00 is not in the imported SBS list" in r
    page = client.get("/master/code-sets/").get_data(as_text=True)
    assert "Codes not in the list" in page and "99999-00-00" in page
    client.post(f"/master/services/{l001['id']}", data=svc_form(sbs_code=" 66500-00-00 "))
    with app.app_context():
        assert get_db().execute("SELECT sbs_code FROM services WHERE id = ?", (l001["id"],)).fetchone()[0] == "66500-00-00"
    assert "1 of" in client.get("/master/code-sets/").get_data(as_text=True)
    # SFDA on a medicine, LOINC on a lab parameter (tab-separated file)
    cs_import(client, "SFDA", "code\tdisplay\n1234567890\tParacetamol 500 mg tablet\n")
    it = token(client, f"/master/drugs/items/{dolo['id']}")
    item = {"_csrf": it, "item_type": "Medicine", "dose_id": dolo["dose_id"], "brand_name": dolo["brand_name"],
            "price": dolo["price"], "active": "1"}
    assert "SFDA code 111 is not in" in client.post(f"/master/drugs/items/{dolo['id']}", data={**item, "sfda_code": "111"},
                                                   follow_redirects=True).get_data(as_text=True)
    client.post(f"/master/drugs/items/{dolo['id']}", data={**item, "sfda_code": "1234567890"})
    cs_import(client, "LOINC", "LOINC_NUM,LONG_COMMON_NAME\n718-7,Hemoglobin [Mass/volume] in Blood\n")
    pt = token(client, f"/master/diagnostics/lab-tests/{l001['id']}/param/{param['id']}")
    client.post(f"/master/diagnostics/lab-tests/{l001['id']}/param/{param['id']}",
                data={"_csrf": pt, "name": param["name"], "unit": param["unit"] or "", "value_type": param["value_type"],
                      "ref_low": param["ref_low"] if param["ref_low"] is not None else "",
                      "ref_high": param["ref_high"] if param["ref_high"] is not None else "",
                      "options": param["options"] or "", "active": "1", "loinc_code": "718-7"})
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT sfda_code FROM drug_items WHERE id = ?", (dolo["id"],)).fetchone()[0] == "1234567890"
        assert db.execute("SELECT loinc_code FROM lab_parameters WHERE id = ?", (param["id"],)).fetchone()[0] == "718-7"
        assert db.execute("SELECT COUNT(*) FROM code_catalogue").fetchone()[0] == 4


def test_icd10_am_code_system(client, app):
    import io
    from hms.db import migrate
    login(client)
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        db = get_db()
        pid = db.execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
        who = db.execute("SELECT id FROM icd10_codes WHERE code = 'J06.9'").fetchone()[0]
    t = token(client, f"/emr/patient/{pid}?eid={eid}")
    entry = lambda ids: client.post(f"/emr/encounter/{eid}/notes", data={
        "_csrf": t, "entry": "1", "notes": "Seen.", "dx_id": ids, "dx_type": ["Primary"] * len(ids),
        "dx_cert": ["Final"] * len(ids), "dx_remark": [""] * len(ids)}, follow_redirects=True)
    entry([who])
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT code_system FROM encounter_diagnoses WHERE encounter_id = ?", (eid,)).fetchone()[0] == "ICD-10"
        # an older database (code unique on its own, no system column) is rebuilt: ids and diagnosis links are kept
        db.execute("PRAGMA foreign_keys = OFF")
        db.executescript("""CREATE TABLE icd_old (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL UNIQUE COLLATE NOCASE,
                                description TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
                            INSERT INTO icd_old (id, code, description, active) SELECT id, code, description, active FROM icd10_codes;
                            DROP TABLE icd10_codes; ALTER TABLE icd_old RENAME TO icd10_codes;""")
        db.commit()
    with app.app_context():
        migrate()
        db = get_db()
        assert "UNIQUE (code_system, code)" in db.execute("SELECT sql FROM sqlite_master WHERE name = 'icd10_codes'").fetchone()[0]
        assert tuple(db.execute("SELECT code, code_system FROM icd10_codes WHERE id = ?", (who,)).fetchone()) == ("J06.9", "ICD-10")
        assert db.execute("SELECT icd_id FROM encounter_diagnoses WHERE encounter_id = ?", (eid,)).fetchone()[0] == who
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    st = token(client, "/master/code-sets/")
    r = client.post("/master/code-sets/settings", data={"_csrf": st, "diagnosis_code_system": "ICD-10-AM"},
                    follow_redirects=True).get_data(as_text=True)
    assert "Import the ICD-10-AM codes first" in r
    # an AM import: J06.9 exists in WHO ICD-10 too, so a second row
    it = token(client, "/master/icd10")
    r = client.post("/master/icd10/import", data={"_csrf": it, "code_system": "ICD-10-AM",
                                                  "file": (io.BytesIO(b"code,description\nJ06.9,Acute upper respiratory infection, unspecified (AM)\n"
                                                                      b"U07.1,COVID-19, virus identified\n"), "am.csv")},
                    content_type="multipart/form-data", follow_redirects=True).get_data(as_text=True)
    assert "ICD-10-AM import: 2 added" in r
    with app.app_context():
        db = get_db()
        am = db.execute("SELECT id FROM icd10_codes WHERE code = 'J06.9' AND code_system = 'ICD-10-AM'").fetchone()[0]
    assert am != who
    assert "Diagnoses are now coded in ICD-10-AM" in client.post("/master/code-sets/settings", data={
        "_csrf": st, "diagnosis_code_system": "ICD-10-AM"}, follow_redirects=True).get_data(as_text=True)
    found = client.get("/emr/icd10?q=j069").get_json()["results"]
    assert [x["id"] for x in found] == [am]
    assert client.get("/emr/icd10?q=U07").get_json()["results"][0]["code"] == "U07.1"
    entry([am])
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT code_system FROM encounter_diagnoses WHERE encounter_id = ?", (eid,)).fetchone()[0] == "ICD-10-AM"


# ---------------- ZATCA e-invoicing (plan phase 48) ----------------
ZAT_SELLER = {"seller_name": "Hayah Hospital", "seller_name_ar": "مستشفى حياة", "vat_number": "300000000000003",
              "cr_number": "1010010000", "building_no": "1234", "street": "King Fahd Road", "district": "Al Olaya",
              "city": "Riyadh", "postal_code": "12211", "vat_rate": "15"}


def zat_enable(client, **extra):
    t = token(client, "/master/e-invoicing/")
    return client.post("/master/e-invoicing/", data={"_csrf": t, **ZAT_SELLER, "enabled": "1", **extra},
                       follow_redirects=True).get_data(as_text=True)


def zat_issue(client, bid, **form):
    t = token(client, f"/billing/{bid}")
    return client.post(f"/billing/{bid}/einvoice", data={"_csrf": t, **form}, follow_redirects=True).get_data(as_text=True)


def zat_bill_of_appt(client, app, appt):
    eid = enc_id(check_in(client, appt))
    with app.app_context():
        return get_db().execute("SELECT id FROM bills WHERE encounter_id = ?", (eid,)).fetchone()[0]


def test_einvoice_issue_chain_qr_lock_and_credit_note(client, app):
    import json, sqlite3
    import xml.etree.ElementTree as ET
    from hms.einvoice import FIRST_PIH, NS, chain_ok, read_tlv
    login(client)
    bid = zat_bill_of_appt(client, app, 1)
    assert "E-invoicing is off" in zat_issue(client, bid)
    assert "fill in" in zat_enable(client, seller_name_ar="")
    assert "starts and ends with 3" in zat_enable(client, vat_number="123456789012345")
    assert "Bills can now be issued as tax invoices" in zat_enable(client)
    # a self-pay patient (not a citizen): standard-rated, VAT split out of the VAT-inclusive net
    r = zat_issue(client, bid)
    assert "Tax invoice TIN" in r and "amounts are now fixed" in r
    with app.app_context():
        db = get_db()
        b = db.execute("SELECT * FROM bills WHERE id = ?", (bid,)).fetchone()
        inv = db.execute("SELECT * FROM einvoices WHERE bill_id = ?", (bid,)).fetchone()
    t = json.loads(inv["totals"])
    assert (inv["icv"], inv["pih"], inv["doc_type"], inv["kind"]) == (1, FIRST_PIH, "388", "Simplified")
    assert t["payable"] == b["net"] and round(t["tax_excl"] + t["vat"] + t["rounding"], 2) == b["net"]
    assert [c["cat"] for c in t["subtotals"]] == ["S"] and abs(t["vat"] - round(b["net"] - b["net"] / 1.15, 2)) <= 0.01
    root = ET.fromstring(inv["xml"])
    assert root.find("cbc:InvoiceTypeCode", NS).get("name") == "0200000"
    assert root.find("cac:LegalMonetaryTotal/cbc:PayableAmount", NS).text == f"{b['net']:.2f}"
    assert [x.find("cbc:ID", NS).text for x in root.findall("cac:AdditionalDocumentReference", NS)] == ["ICV", "PIH", "QR"]
    qr = read_tlv(inv["qr"])
    assert (qr[1], qr[2], qr[4], qr[6]) == ("Hayah Hospital", "300000000000003", f"{b['net']:.2f}", inv["hash"])
    # the bill is fixed: no discount; a payment still posts
    t2 = token(client, f"/billing/{bid}")
    assert "has a tax invoice" in client.post(f"/billing/{bid}/discount", data={"_csrf": t2, "discount": "10"},
                                              follow_redirects=True).get_data(as_text=True)
    client.post(f"/billing/{bid}/pay", data={"_csrf": t2, "amount": f"{b['net']:.2f}", "mode": "Cash"})
    with app.app_context():
        assert get_db().execute("SELECT status FROM bills WHERE id = ?", (bid,)).fetchone()[0] == "Paid"
    assert "already has a tax invoice" in zat_issue(client, bid)
    # the next invoice chains to the first
    bid2 = zat_bill_of_appt(client, app, 2)
    zat_issue(client, bid2, kind="Standard", buyer_name="Gulf Insurance", buyer_vat="12")
    assert "needs the buyer" in zat_issue(client, bid2, kind="Standard", buyer_name="Gulf Insurance", buyer_vat="12")
    zat_issue(client, bid2, kind="Standard", buyer_name="Gulf Insurance", buyer_vat="310000000000003", buyer_address="Riyadh")
    with app.app_context():
        db = get_db()
        inv2 = db.execute("SELECT * FROM einvoices WHERE bill_id = ?", (bid2,)).fetchone()
        assert (inv2["icv"], inv2["pih"]) == (2, inv["hash"])
        assert ET.fromstring(inv2["xml"]).find("cbc:InvoiceTypeCode", NS).get("name") == "0100000"
        assert chain_ok(db) == (True, 2, None)
        for sql in ("UPDATE einvoices SET hash = 'x'", "DELETE FROM einvoices"):
            try:
                db.execute(sql)
                assert False
            except sqlite3.IntegrityError as e:
                assert "cannot be" in str(e)
        db.rollback()
    x = client.get(f"/billing/einvoice/{inv['id']}.xml")
    assert x.status_code == 200 and x.mimetype == "application/xml" and b"reporting:1.0" in x.data
    # cancelling an invoiced bill issues a credit note referring to the invoice
    t3 = token(client, f"/billing/{bid2}")
    client.post(f"/billing/{bid2}/cancel", data={"_csrf": t3, "reason": "Wrong patient", "refund_mode": "Cash"})
    with app.app_context():
        db = get_db()
        cn = db.execute("SELECT * FROM einvoices WHERE doc_type = '381'").fetchone()
        assert (cn["bill_id"], cn["ref_einvoice_id"], cn["reason"], cn["icv"]) == (bid2, inv2["id"], "Wrong patient", 3)
        assert cn["number"].startswith("CRN")
        croot = ET.fromstring(cn["xml"])
        assert croot.find("cac:BillingReference/cac:InvoiceDocumentReference/cbc:ID", NS).text == inv2["number"]
        assert db.execute("SELECT status FROM bills WHERE id = ?", (bid2,)).fetchone()[0] == "Cancelled"
        assert chain_ok(db)[0]
    page = client.get(f"/billing/{bid}/print").get_data(as_text=True)
    assert "فاتورة ضريبية مبسطة" in page and "300000000000003" in page and "QR:" in page
    assert "intact: 3 documents" in client.get("/master/e-invoicing/?verify=1").get_data(as_text=True)


def test_einvoice_vat_categories_citizen_medicine_and_discount(client, app):
    import json
    login(client)
    zat_enable(client)
    bid = zat_bill_of_appt(client, app, 1)
    with app.app_context():
        db = get_db()
        pid = db.execute("SELECT patient_id FROM bills WHERE id = ?", (bid,)).fetchone()[0]
        db.execute("UPDATE patients SET nationality = 'Saudi' WHERE id = ?", (pid,))
        db.commit()
    assert "Saudi citizen: record the Saudi National ID" in zat_issue(client, bid)
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO patient_documents (patient_id, doc_type, doc_value) VALUES (?, 'Saudi National ID', '1058529940')", (pid,))
        db.commit()
    zat_issue(client, bid)
    with app.app_context():
        inv = get_db().execute("SELECT * FROM einvoices WHERE bill_id = ?", (bid,)).fetchone()
    t, buyer = json.loads(inv["totals"]), json.loads(inv["buyer"])
    assert [(c["cat"], c["code"]) for c in t["subtotals"]] == [("Z", "VATEX-SA-HEA")] and t["vat"] == 0
    assert (buyer["id_scheme"], buyer["id_value"]) == ("NAT", "1058529940") and "VATEX-SA-HEA" in inv["xml"]
    # a non-citizen's bill with a medicine (zero-rated) and a service (15 %), with a discount split pro rata
    bid2 = zat_bill_of_appt(client, app, 2)
    with app.app_context():
        db = get_db()
        dolo = db.execute("SELECT id FROM drug_items WHERE brand_name = 'Dolo 500 Tablet'").fetchone()[0]
        db.execute("DELETE FROM bill_items WHERE bill_id = ?", (bid2,))
        db.execute("INSERT INTO bill_items (bill_id, service, description, qty, rate, amount) VALUES (?, 'order', 'X-ray chest', 1, 300, 300)", (bid2,))
        db.execute("INSERT INTO bill_items (bill_id, service, description, qty, rate, amount, item_id) VALUES (?, 'medicine', 'Dolo 500', 10, 10, 100, ?)",
                   (bid2, dolo))
        from flask import g
        from hms.billing import recalc
        recalc(db, bid2)
        db.commit()
    t2 = token(client, f"/billing/{bid2}")
    client.post(f"/billing/{bid2}/discount", data={"_csrf": t2, "discount": "40"})
    zat_issue(client, bid2)
    with app.app_context():
        db = get_db()
        b = db.execute("SELECT * FROM bills WHERE id = ?", (bid2,)).fetchone()
        t = json.loads(db.execute("SELECT totals FROM einvoices WHERE bill_id = ?", (bid2,)).fetchone()[0])
    cats = {c["cat"]: c for c in t["subtotals"]}
    assert set(cats) == {"S", "Z"} and cats["Z"]["code"] == "VATEX-SA-35"
    assert cats["S"]["discount_inc"] == 30 and cats["Z"]["discount_inc"] == 10  # 40 split 300 : 100
    assert cats["S"]["taxable"] == round(300 / 1.15, 2) - round(30 / 1.15, 2) and cats["Z"]["taxable"] == 90
    assert b["net"] == 360 and t["payable"] == 360 and round(t["tax_excl"] + t["vat"] + t["rounding"], 2) == 360
    assert abs(t["rounding"]) <= 0.02


def test_einvoice_running_bills_ip_final_and_reopen(client, app):
    login(client)
    zat_enable(client)
    pid, ipe, a = admit_for_test(client, app)
    assert "invoiced at billing clearance" in zat_issue(client, a["bill_id"])
    t = token(client, f"/emr/patient/{pid}?eid={ipe}")
    client.post(f"/emr/ip/admission/{a['id']}/advise", data={"_csrf": t, "discharge_type": "Normal"})
    t = token(client, f"/ip-billing/{a['id']}")
    client.post(f"/ip-billing/{a['id']}/finalise", data={"_csrf": t})
    # the discount on the final bill comes before the invoice
    assert "invoiced at billing clearance" in zat_issue(client, a["bill_id"])
    client.post(f"/ip-billing/{a['id']}/discount", data={"_csrf": t, "discount": "100", "reason": "Staff family"})
    with app.app_context():
        due = get_db().execute("SELECT net - paid FROM bills WHERE id = ?", (a["bill_id"],)).fetchone()[0]
    client.post(f"/ip-billing/{a['id']}/payment", data={"_csrf": t, "kind": "Payment", "amount": f"{due:.2f}", "mode": "Cash"})
    r = client.post(f"/ip-billing/{a['id']}/clear", data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    assert "Billing clearance given" in r
    with app.app_context():
        db = get_db()
        inv = db.execute("SELECT * FROM einvoices WHERE bill_id = ?", (a["bill_id"],)).fetchone()
        assert inv is not None and inv["doc_type"] == "388"  # self-pay: issued at clearance
        b = db.execute("SELECT * FROM bills WHERE id = ?", (a["bill_id"],)).fetchone()
        assert __import__("json").loads(inv["totals"])["payable"] == b["net"] and b["discount"] == 100
    # reopening the final bill credits the invoice; clearing again issues a new one
    client.post(f"/ip-billing/{a['id']}/reopen", data={"_csrf": t})
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM einvoices WHERE bill_id = ? AND doc_type = '381'", (a["bill_id"],)).fetchone()[0] == 1
        assert db.execute("SELECT final_at FROM admissions WHERE id = ?", (a["id"],)).fetchone()[0] is None
    client.post(f"/ip-billing/{a['id']}/finalise", data={"_csrf": t})
    with app.app_context():
        due = get_db().execute("SELECT net - paid FROM bills WHERE id = ?", (a["bill_id"],)).fetchone()[0]
    if due > 0.005:
        client.post(f"/ip-billing/{a['id']}/payment", data={"_csrf": t, "kind": "Payment", "amount": f"{due:.2f}", "mode": "Cash"})
    client.post(f"/ip-billing/{a['id']}/clear", data={"_csrf": t})
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM einvoices WHERE bill_id = ? AND doc_type = '388'", (a["bill_id"],)).fetchone()[0] == 2


# ---------------- NPHIES foundation (plan phase 50) ----------------

def nph_setup(client, enabled=True, mode="Mock", provider_name="Hayah Hospital", provider_id="NPH-PROV-1001", **extra):
    t = token(client, "/master/nphies/")
    data = {"_csrf": t, "mode": mode, "provider_name": provider_name, "provider_id": provider_id,
            "chi_id": "CHI-1001", "timeout_sec": "20", **extra}
    if enabled:
        data["enabled"] = "1"
    return client.post("/master/nphies/", data=data, follow_redirects=True).get_data(as_text=True)


def nph_map_payer(client, company="Bupa", payer_id="NPH-PAY-001", vat_number="300000000000003", payer_name="Bupa Arabia"):
    t = token(client, "/master/nphies/")
    return client.post("/master/nphies/payers",
                       data={"_csrf": t, "company": company, "payer_id": payer_id, "payer_name": payer_name,
                             "vat_number": vat_number, "active": "1"},
                       follow_redirects=True).get_data(as_text=True)


def test_nphies_sbs_mappings_and_bill_line_snapshots(client, app):
    login(client)
    cs_import(client, "SBS", "code,display\n90001-00-00,OP Consultation\n80001-00-00,General Bed Day\n66500-00-00,CBC\n30571-00-00,Appendectomy\n")
    cs_import(client, "SFDA", "code,display\nSFDA-001,Dolo 500 Tablet\n")
    with app.app_context():
        db = get_db()
        et = db.execute("SELECT * FROM encounter_types WHERE name = 'Normal'").fetchone()
        bc = db.execute("SELECT * FROM ip_bed_categories WHERE name = 'General Ward'").fetchone()
        l001 = db.execute("SELECT * FROM services WHERE code = 'L001'").fetchone()
        s001 = db.execute("SELECT * FROM services WHERE code = 'S001'").fetchone()
        dolo = db.execute("SELECT * FROM drug_items WHERE brand_name = 'Dolo 500 Tablet'").fetchone()

    # SBS code on Encounter Type (checked against imported SBS list)
    t_et = token(client, f"/master/encounter-types/{et['id']}")
    bad = client.post(f"/master/encounter-types/{et['id']}",
                      data={"_csrf": t_et, "name": et["name"], "base_type": et["base_type"],
                            "sort_order": et["sort_order"], "active": "1", "sbs_code": "BAD-999"},
                      follow_redirects=True).get_data(as_text=True)
    assert "is not in the imported SBS list" in bad
    client.post(f"/master/encounter-types/{et['id']}",
                data={"_csrf": t_et, "name": et["name"], "base_type": et["base_type"],
                      "sort_order": et["sort_order"], "active": "1", "sbs_code": "90001-00-00"})

    # SBS code on Bed Category (checked against imported SBS list)
    t_bc = token(client, f"/master/ip/categories/{bc['id']}")
    assert "is not in the imported SBS list" in client.post(
        f"/master/ip/categories/{bc['id']}",
        data={"_csrf": t_bc, "name": bc["name"], "charge_basis": bc["charge_basis"], "rate": bc["rate"],
              "min_hours": bc["min_hours"], "active": "1", "sbs_code": "NOPE-1"},
        follow_redirects=True).get_data(as_text=True)
    client.post(f"/master/ip/categories/{bc['id']}",
                data={"_csrf": t_bc, "name": bc["name"], "charge_basis": bc["charge_basis"], "rate": bc["rate"],
                      "min_hours": bc["min_hours"], "active": "1", "sbs_code": "80001-00-00"})

    # SBS on Service Master (L001, S001) and SFDA on Medicine (Dolo 500)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE services SET sbs_code = '66500-00-00' WHERE id = ?", (l001["id"],))
        db.execute("UPDATE services SET sbs_code = '30571-00-00' WHERE id = ?", (s001["id"],))
        db.execute("UPDATE drug_items SET sfda_code = 'SFDA-001' WHERE id = ?", (dolo["id"],))
        db.commit()

    # Code Sets shows Encounter Types & Bed Categories coverage
    cs_page = client.get("/master/code-sets/").get_data(as_text=True)
    assert "Encounter types: <strong>1 of" in cs_page and "Bed categories: <strong>1 of" in cs_page

    # 1. Consultation bill line snapshots SBS code (and survives later master changes)
    bid_con = zat_bill_of_appt(client, app, 1)
    client.post(f"/master/encounter-types/{et['id']}",
                data={"_csrf": t_et, "name": et["name"], "base_type": et["base_type"],
                      "sort_order": et["sort_order"], "active": "1", "sbs_code": ""})
    with app.app_context():
        con_line = get_db().execute("SELECT code_system, item_code FROM bill_items WHERE bill_id = ?", (bid_con,)).fetchone()
    assert (con_line["code_system"], con_line["item_code"]) == ("SBS", "90001-00-00")
    assert "SBS 90001-00-00" in client.get(f"/billing/{bid_con}").get_data(as_text=True)

    # 2. Ordered service bill line snapshots SBS code; pharmacy dispense snapshots SFDA code
    with app.app_context():
        e = get_db().execute("SELECT * FROM encounters ORDER BY id DESC LIMIT 1").fetchone()
    t_ord = token(client, f"/emr/patient/{e['patient_id']}?eid={e['id']}&tab=orders")
    client.post(f"/emr/orders/encounter/{e['id']}",
                data={"_csrf": t_ord, "svc_id": l001["id"], "svc_qty": "1", "svc_priority": "Routine", "svc_note": ""})
    with app.app_context():
        oid = get_db().execute("SELECT id FROM service_orders WHERE encounter_id = ?", (e["id"],)).fetchone()[0]
    t_bnew = token(client, f"/billing/new?pid={e['patient_id']}")
    client.post(f"/billing/new?pid={e['patient_id']}", data={"_csrf": t_bnew, "order_id": str(oid)})
    with app.app_context():
        db = get_db()
        svc_line = db.execute("SELECT code_system, item_code FROM bill_items WHERE order_id = ?", (oid,)).fetchone()
    st, tx, _ = inv_ids(app)
    t_stk = token(client, "/stock/entries/new")
    client.post("/stock/entries/new", data={"_csrf": t_stk, "store_id": st["Inpatient Pharmacy Store"],
                                            "item_id": [dolo["id"]], "batch_no": ["NPH1"],
                                            "expiry_date": ["2031-01-31"], "qty": ["20"], "cost": ["0.5"],
                                            "sale_price": ["0.8"], "tax_group_id": [list(tx.values())[0]]})
    t_phm = token(client, f"/pharmacy/ip/patient/{e['patient_id']}")
    r_phm = client.post(f"/pharmacy/ip/patient/{e['patient_id']}",
                        data={"_csrf": t_phm, "item_id": [dolo["id"]], "qty": ["2"]},
                        follow_redirects=True).get_data(as_text=True)
    assert "Pharmacy invoice PHM" in r_phm
    with app.app_context():
        phm_line = get_db().execute("SELECT code_system, item_code FROM bill_items WHERE item_id = ? ORDER BY id DESC LIMIT 1",
                                    (dolo["id"],)).fetchone()
    assert (svc_line["code_system"], svc_line["item_code"]) == ("SBS", "66500-00-00")
    assert (phm_line["code_system"], phm_line["item_code"]) == ("SFDA", "SFDA-001")

    # 3. IP account service order + finalise bed charge snapshot SBS codes
    pid, ipe, a = admit_for_test(client, app, appt=2)
    t_ip = token(client, f"/emr/patient/{pid}?eid={ipe}")
    client.post(f"/emr/orders/encounter/{ipe}",
                data={"_csrf": t_ip, "svc_id": l001["id"], "svc_qty": "1", "svc_priority": "Routine", "svc_note": ""})
    client.post(f"/emr/ip/admission/{a['id']}/advise", data={"_csrf": t_ip, "discharge_type": "Normal"})
    t_ipb = token(client, f"/ip-billing/{a['id']}")
    client.post(f"/ip-billing/{a['id']}/finalise", data={"_csrf": t_ipb})
    with app.app_context():
        db = get_db()
        ip_svc = db.execute("SELECT code_system, item_code FROM bill_items WHERE bill_id = ? AND service = 'order'",
                            (a["bill_id"],)).fetchone()
        ip_bed = db.execute("SELECT code_system, item_code FROM bill_items WHERE bill_id = ? AND service = 'bed'",
                            (a["bill_id"],)).fetchone()
    assert (ip_svc["code_system"], ip_svc["item_code"]) == ("SBS", "66500-00-00")
    assert (ip_bed["code_system"], ip_bed["item_code"]) == ("SBS", "80001-00-00")


def test_nphies_setup_payers_fhir_validation_and_mock_transport(client, app):
    import json
    from hms.nphies import MockTransport
    from hms.nphies_fhir import build_eligibility_bundle, parse_response, validate_bundle

    login(client)
    # Settings & payer validation
    assert "Provider name and NPHIES provider licence ID" in nph_setup(client, enabled=True, provider_id="")
    assert "CHI endpoint URL" in nph_setup(client, enabled=True, mode="Sandbox", endpoint_url="")
    assert "NPHIES settings saved" in nph_setup(client, enabled=True, mode="Mock")
    assert "starts and ends with 3" in nph_map_payer(client, vat_number="123")
    assert "NPHIES payer mapping saved for Bupa" in nph_map_payer(client, company="Bupa", payer_id="NPH-PAY-001")
    assert "already has a NPHIES payer mapping" in nph_map_payer(client, company="Bupa", payer_id="NPH-PAY-999")

    # Create a patient with Iqama, Bupa insurance, consultation + service bill, and OT pre-authorisation
    mpi_register(client, "0551112233", [{"doc_type": "Iqama", "doc_value": mpi_iqama("55551111")}],
                 first="Noura", last_name="Alharbi")
    with app.app_context():
        pid = get_db().execute("SELECT id FROM patients WHERE first_name = 'Noura' ORDER BY id DESC LIMIT 1").fetchone()[0]
    pol_id = ins_policy(app, pid, company="Bupa", policy_no="POL-900", plan="Gold")
    with app.app_context():
        db = get_db()
        doc = db.execute("SELECT id FROM doctors ORDER BY id LIMIT 1").fetchone()
        et_id = db.execute("SELECT id FROM encounter_types WHERE name = 'Normal'").fetchone()[0]
        db.execute("UPDATE encounter_types SET sbs_code = '90001-00-00' WHERE id = ?", (et_id,))
        l001 = db.execute("SELECT * FROM services WHERE code = 'L001'").fetchone()
        db.execute("UPDATE services SET sbs_code = '66500-00-00' WHERE id = ?", (l001["id"],))
        s001 = db.execute("SELECT * FROM services WHERE code = 'S001'").fetchone()
        db.execute("UPDATE services SET sbs_code = '30571-00-00' WHERE id = ?", (s001["id"],))
        u_doc = db.execute("SELECT id FROM users WHERE doctor_id = ? LIMIT 1", (doc["id"],)).fetchone()
        if not u_doc:
            uid_doc = db.execute("""INSERT INTO users (doctor_id, full_name, password_hash, role, user_type, can_login)
                                    VALUES (?, 'Dr. Asha Menon', 'x', 'doctor', 'Doctor', 0)""",
                                 (doc["id"],)).lastrowid
        else:
            uid_doc = u_doc["id"]
        db.execute("""INSERT INTO practitioner_licences (user_id, authority, licence_no, valid_from, valid_to)
                      VALUES (?, 'SCFHS', '11-R-998877', '2025-01-01', '2030-12-31')""", (uid_doc,))
        icd = db.execute("SELECT id FROM icd10_codes WHERE active = 1 ORDER BY id LIMIT 1").fetchone()[0]
        db.commit()

    # Open Insurance visit, record diagnosis, create OT pre-auth
    t_enc = token(client, "/encounters/new")
    client.post("/encounters/new", data={
        "_csrf": t_enc, "patient_id": pid, "doctor_id": doc["id"], "encounter_type_id": et_id,
        "payer_type": "Insurance", "insurance_id": pol_id,
    })
    with app.app_context():
        db = get_db()
        enc = db.execute("SELECT * FROM encounters WHERE patient_id = ? ORDER BY id DESC LIMIT 1", (pid,)).fetchone()
        con_bill = db.execute("SELECT id FROM bills WHERE encounter_id = ?", (enc["id"],)).fetchone()[0]
        db.execute("""INSERT INTO encounter_diagnoses (encounter_id, patient_id, icd_id, code, description, code_system)
                      VALUES (?, ?, ?, 'J06.9', 'Acute upper respiratory infection', 'ICD-10-AM')""",
                   (enc["id"], pid, icd))
        db.commit()

    # Create preauth for an OT request on this visit
    with app.app_context():
        db = get_db()
        ga = db.execute("SELECT id FROM ot_anaesthesia_types WHERE name = 'General anaesthesia'").fetchone()[0]
        ot1 = db.execute("SELECT id FROM ot_theatres WHERE name = 'OT 1'").fetchone()[0]
    t_ot = token(client, f"/emr/ot/request/new?eid={enc['id']}")
    client.post("/emr/ot/request/new", data={
        "_csrf": t_ot, "eid": enc["id"], "service_id": [s001["id"]], "side": ["N/A"], "primary": "0",
        "diagnosis": "K35.8 Acute appendicitis", "surgeon_id": doc["id"], "urgency": "Elective",
        "planned_date": "2026-12-20", "planned_minutes": "60", "anaesthesia_type_id": ga, "theatre_id": ot1,
    })
    with app.app_context():
        ot_id = get_db().execute("SELECT id FROM ot_requests WHERE patient_id = ? ORDER BY id DESC LIMIT 1", (pid,)).fetchone()[0]
    t_pa = token(client, f"/insurance/preauth/new?ot_id={ot_id}")
    client.post(f"/insurance/preauth/new?ot_id={ot_id}", data={
        "_csrf": t_pa, "insurance_id": pol_id, "diagnosis": "K35.8 Acute appendicitis",
        "requested_amount": "45000", "action": "submit",
    })
    with app.app_context():
        pa_id = get_db().execute("SELECT id FROM insurance_preauths WHERE patient_id = ? ORDER BY id DESC LIMIT 1", (pid,)).fetchone()[0]

    # Build & validate Preauth FHIR Bundle -> should fail cleanly if missing SBS on a line, or succeed when coded
    t_pav = token(client, f"/insurance/preauth/{pa_id}")
    r_pa = client.post(f"/insurance/nphies/preauth/{pa_id}/build", data={"_csrf": t_pav}, follow_redirects=True).get_data(as_text=True)
    with app.app_context():
        msg_pa = get_db().execute("SELECT * FROM nphies_messages WHERE preauth_id = ? ORDER BY id DESC LIMIT 1", (pa_id,)).fetchone()
    # Itemised OT lines include assistant/OT time without SBS codes -> validator surfaces exact missing SBS issues
    assert msg_pa["status"] == "Error" and "Missing SBS / SFDA code" in r_pa

    # Approve preauth, create Claim on consultation bill (which has SBS 90001-00-00!) -> Build & Send via MockTransport
    client.post(f"/insurance/preauth/{pa_id}/decide", data={
        "_csrf": t_pav, "decision": "Approved", "approval_no": "APR-NPH-77", "approved_amount": "45000",
    })
    t_clm = token(client, f"/insurance/claims/new?pid={pid}&preauth_id={pa_id}")
    client.post(f"/insurance/claims/new?pid={pid}&preauth_id={pa_id}", data={
        "_csrf": t_clm, "insurance_id": pol_id, "preauth_id": pa_id, "bill_id": str(con_bill),
        f"claimed_{con_bill}": "300", "action": "save",
    })
    with app.app_context():
        clm_id = get_db().execute("SELECT id FROM insurance_claims WHERE patient_id = ? ORDER BY id DESC LIMIT 1", (pid,)).fetchone()[0]
    t_cv = token(client, f"/insurance/claims/{clm_id}")
    r_build = client.post(f"/insurance/nphies/claim/{clm_id}/build", data={"_csrf": t_cv}, follow_redirects=True).get_data(as_text=True)
    assert "CHI profile validation passed" in r_build
    with app.app_context():
        msg_clm = get_db().execute("SELECT * FROM nphies_messages WHERE claim_id = ? ORDER BY id DESC LIMIT 1", (clm_id,)).fetchone()
    assert msg_clm["status"] == "Validated" and msg_clm["payer_id"] == "NPH-PAY-001"
    bundle = json.loads(msg_clm["request_json"])
    clm_res = next(e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Claim")
    assert clm_res["diagnosis"][0]["diagnosisCodeableConcept"]["coding"][0]["code"] == "J06.9"
    assert clm_res["item"][0]["productOrService"]["coding"][0]["code"] == "90001-00-00"
    assert clm_res["insurance"][0]["preAuthRef"] == ["APR-NPH-77"]

    # Download FHIR JSON + record view logged + send via MockTransport
    dl = client.get(f"/insurance/nphies/{msg_clm['id']}/json")
    assert dl.status_code == 200 and dl.mimetype == "application/fhir+json"
    t_mv = token(client, f"/insurance/nphies/{msg_clm['id']}")
    r_send = client.post(f"/insurance/nphies/{msg_clm['id']}/send", data={"_csrf": t_mv}, follow_redirects=True).get_data(as_text=True)
    assert "NPHIES message acknowledged" in r_send
    with app.app_context():
        db = get_db()
        sent = db.execute("SELECT * FROM nphies_messages WHERE id = ?", (msg_clm["id"],)).fetchone()
        view_audit = db.execute("SELECT 1 FROM audit_log WHERE action = 'view' AND entity = 'nphies_message' AND entity_id = ?",
                                (msg_clm["id"],)).fetchone()
    assert sent["status"] == "Acknowledged" and sent["http_status"] == 200 and view_audit is not None
    parsed = parse_response(json.loads(sent["response_json"]))
    assert parsed["resource_type"] == "ClaimResponse" and parsed["outcome"] in ("complete", "queued")

    # Eligibility bundle builder + MockTransport check
    with app.app_context():
        db = get_db()
        pat = db.execute("SELECT * FROM patients WHERE id = ?", (pid,)).fetchone()
        pol = db.execute("SELECT * FROM patient_insurance WHERE id = ?", (pol_id,)).fetchone()
        payer_row = db.execute("SELECT * FROM nphies_payers WHERE company = 'Bupa'").fetchone()
        st = db.execute("SELECT * FROM nphies_settings WHERE id = 1").fetchone()
        _, e_bundle = build_eligibility_bundle(db, dict(st), payer_row, pat, pol, encounter=enc)
    ok_e, errs_e = validate_bundle(e_bundle)
    assert ok_e and errs_e == []
    res_e = MockTransport().send(e_bundle, dict(st))
    assert res_e["ok"] and parse_response(res_e["response"])["inforce"] is True

    # Access check: user without nphies privileges gets 403
    make_user(client, app, "nophies1", privs=["billing:view"])
    relogin(client, "nophies1")
    assert client.get("/master/nphies/").status_code == 403
    assert client.get("/insurance/nphies/").status_code == 403


def test_nphies_migration_old_db(app, tmp_path):
    import sqlite3
    from hms.db import migrate
    path = app.config["DATABASE"]
    con = sqlite3.connect(path)
    con.executescript("""
        PRAGMA foreign_keys = OFF;
        DROP TABLE IF EXISTS nphies_messages;
        DROP TABLE IF EXISTS nphies_payers;
        DROP TABLE IF EXISTS nphies_settings;
    """)
    con.commit()
    con.close()
    with app.app_context():
        db = get_db()
        uid = db.execute("""INSERT INTO users (username, full_name, password_hash, role, user_type)
                            VALUES ('clm_mgr', 'Claims Manager', 'x', 'receptionist', 'Normal User')""").lastrowid
        db.execute("INSERT INTO user_privileges (user_id, menu, action) VALUES (?, 'ins_claims', 'view')", (uid,))
        db.execute("INSERT INTO user_privileges (user_id, menu, action) VALUES (?, 'ins_claims', 'create')", (uid,))
        db.execute("INSERT INTO user_privileges (user_id, menu, action) VALUES (?, 'code_sets', 'view')", (uid,))
        db.commit()
        migrate()
        migrate()  # idempotent
        privs = {(r[0], r[1]) for r in db.execute("SELECT menu, action FROM user_privileges WHERE user_id = ?", (uid,))}
        assert ("nphies_messages", "view") in privs and ("nphies_messages", "create") in privs
        assert ("nphies_setup", "view") in privs
        assert db.execute("SELECT id FROM nphies_settings WHERE id = 1").fetchone()[0] == 1


# ---------------- NPHIES transactions (plan phase 51) ----------------

def nph51_prepare_visit(client, app):
    """Set up NPHIES Mock mode, Bupa payer, a patient with Iqama + SCFHS-licensed doctor, and an Insurance visit."""
    nph_setup(client, enabled=True, mode="Mock")
    nph_map_payer(client, company="Bupa", payer_id="NPH-PAY-001")
    mpi_register(client, "0557778899", [{"doc_type": "Iqama", "doc_value": mpi_iqama("66662222")}],
                 first="Khalid", last_name="Alzahrani")
    with app.app_context():
        db = get_db()
        pid = db.execute("SELECT id FROM patients WHERE first_name = 'Khalid' ORDER BY id DESC LIMIT 1").fetchone()[0]
        doc = db.execute("SELECT id FROM doctors ORDER BY id LIMIT 1").fetchone()
        et_id = db.execute("SELECT id FROM encounter_types WHERE name = 'Normal'").fetchone()[0]
        db.execute("UPDATE encounter_types SET sbs_code = '90001-00-00' WHERE id = ?", (et_id,))
        l001 = db.execute("SELECT * FROM services WHERE code = 'L001'").fetchone()
        db.execute("UPDATE services SET sbs_code = '66500-00-00' WHERE id = ?", (l001["id"],))
        u_doc = db.execute("SELECT id FROM users WHERE doctor_id = ? LIMIT 1", (doc["id"],)).fetchone()
        uid_doc = u_doc["id"] if u_doc else db.execute(
            "INSERT INTO users (doctor_id, full_name, password_hash, role, user_type, can_login) VALUES (?, 'Dr. Asha Menon', 'x', 'doctor', 'Doctor', 0)",
            (doc["id"],)).lastrowid
        db.execute("""INSERT INTO practitioner_licences (user_id, authority, licence_no, valid_from, valid_to)
                      VALUES (?, 'SCFHS', '11-R-778899', '2025-01-01', '2030-12-31')""", (uid_doc,))
        icd = db.execute("SELECT id FROM icd10_codes WHERE active = 1 ORDER BY id LIMIT 1").fetchone()[0]
        db.commit()
    pol_id = ins_policy(app, pid, company="Bupa", policy_no="POL-510", plan="VIP")
    t_enc = token(client, "/encounters/new")
    client.post("/encounters/new", data={
        "_csrf": t_enc, "patient_id": pid, "doctor_id": doc["id"], "encounter_type_id": et_id,
        "payer_type": "Insurance", "insurance_id": pol_id,
    })
    with app.app_context():
        db = get_db()
        enc = db.execute("SELECT * FROM encounters WHERE patient_id = ? ORDER BY id DESC LIMIT 1", (pid,)).fetchone()
        db.execute("""INSERT INTO encounter_diagnoses (encounter_id, patient_id, icd_id, code, description, code_system)
                      VALUES (?, ?, ?, 'J06.9', 'Acute upper respiratory infection', 'ICD-10-AM')""",
                   (enc["id"], pid, icd))
        db.commit()
    return pid, pol_id, enc, l001


def test_nphies_eligibility_patient_encounter_and_expired(client, app):
    login(client)
    pid, pol_id, enc, _ = nph51_prepare_visit(client, app)

    # 1. Patient profile eligibility check (active policy -> Eligible)
    t_pt = token(client, f"/patients/{pid}")
    r_pt = client.post("/insurance/eligibility/check", data={
        "_csrf": t_pt, "patient_id": pid, "insurance_id": pol_id, "next": f"/patients/{pid}",
    }, follow_redirects=True).get_data(as_text=True)
    assert "NPHIES eligibility: Eligible" in r_pt and "OP / IP / Pharmacy benefits active" in r_pt

    # 2. Encounter view eligibility check (links encounter_id)
    t_en = token(client, f"/encounters/{enc['id']}")
    r_en = client.post("/insurance/eligibility/check", data={
        "_csrf": t_en, "patient_id": pid, "insurance_id": pol_id, "encounter_id": enc["id"],
        "next": f"/encounters/{enc['id']}",
    }, follow_redirects=True).get_data(as_text=True)
    assert "NPHIES eligibility: Eligible" in r_en
    with app.app_context():
        rows = get_db().execute("SELECT * FROM insurance_eligibilities WHERE patient_id = ? ORDER BY id", (pid,)).fetchall()
    assert len(rows) == 2 and rows[0]["status"] == "Eligible" and rows[1]["encounter_id"] == enc["id"]
    assert "ELG" in client.get("/insurance/eligibility/").get_data(as_text=True)

    # 3. Expired policy -> MockTransport returns inforce=False (Ineligible)
    with app.app_context():
        db = get_db()
        exp_pol = db.execute(
            """INSERT INTO patient_insurance (patient_id, ins_company, ins_policy_number, ins_plan, ins_valid_to)
               VALUES (?, 'Bupa', 'POL-OLD', 'Silver', '2020-01-01')""", (pid,)).lastrowid
        db.commit()
    t_el = token(client, "/insurance/eligibility/")
    r_exp = client.post("/insurance/eligibility/check", data={
        "_csrf": t_el, "insurance_id": exp_pol, "purpose": "discovery",
    }, follow_redirects=True).get_data(as_text=True)
    assert "Ineligible" in r_exp and "Policy expired on 2020-01-01" in r_exp

    # Access check without ins_eligibility
    make_user(client, app, "noelig1", privs=["patients:view"])
    relogin(client, "noelig1")
    t_noel = token(client, "/")
    assert client.get("/insurance/eligibility/").status_code == 403
    assert client.post("/insurance/eligibility/check", data={"_csrf": t_noel, "insurance_id": pol_id}).status_code == 403


def test_nphies_preauth_send_communication_and_poll(client, app):
    import json
    from hms.nphies import MockTransport, communicate_preauth, poll_preauth

    login(client)
    pid, pol_id, enc, l001 = nph51_prepare_visit(client, app)
    # Place SBS-coded order on encounter and create Draft pre-auth from encounter
    t_ord = token(client, f"/emr/patient/{pid}?eid={enc['id']}&tab=orders")
    client.post(f"/emr/orders/encounter/{enc['id']}", data={
        "_csrf": t_ord, "svc_id": l001["id"], "svc_qty": "1", "svc_priority": "Routine", "svc_note": "",
    })
    t_pa = token(client, f"/insurance/preauth/new?eid={enc['id']}")
    client.post(f"/insurance/preauth/new?eid={enc['id']}", data={
        "_csrf": t_pa, "insurance_id": pol_id, "diagnosis": "J06.9 Acute URI",
        "clinical_summary": "Persistent fever", "requested_amount": "150", "action": "draft",
    })
    with app.app_context():
        db = get_db()
        pa_id = db.execute("SELECT id FROM insurance_preauths WHERE patient_id = ? ORDER BY id DESC LIMIT 1", (pid,)).fetchone()[0]
        # Add clinical note and authorised diagnostic result for Communication attachments
        db.execute(
            """INSERT INTO clinical_notes (patient_id, encounter_id, template_name, template_type, structure, vals)
               VALUES (?, ?, 'Consult note', 'doctor', '[]', ?)""",
            (pid, enc["id"], json.dumps({"History": "High fever x4d"})))
        oid = db.execute("SELECT id FROM service_orders WHERE encounter_id = ?", (enc["id"],)).fetchone()[0]
        db.execute("INSERT INTO diag_results (order_id, section, status, impression, authorised_at) VALUES (?, 'Laboratory', 'Authorised', 'WBC 14.5', '2026-12-14 10:00:00')",
                   (oid,))
        db.commit()

    # 1. Send Draft preauth via HTTP (MockTransport -> Approved)
    t_pav = token(client, f"/insurance/preauth/{pa_id}")
    r_send = client.post(f"/insurance/nphies/preauth/{pa_id}/send", data={"_csrf": t_pav}, follow_redirects=True).get_data(as_text=True)
    assert "NPHIES pre-authorisation: Approved" in r_send
    with app.app_context():
        pa = get_db().execute("SELECT * FROM insurance_preauths WHERE id = ?", (pa_id,)).fetchone()
    assert pa["status"] == "Approved" and pa["approval_no"].startswith("CHI-PA-") and pa["approved_amount"] == 150

    # 2. Simulate Info requested -> Communication with note/result attachments -> Poll -> Approved
    with app.app_context():
        db = get_db()
        pa2_id = db.execute(
            """INSERT INTO insurance_preauths
               (preauth_no, patient_id, insurance_id, ins_company, ins_policy_number, source_type,
                encounter_id, diagnosis, clinical_summary, items_json, requested_amount, status, payer_ref)
               VALUES ('PA2026990002', ?, ?, 'Bupa', 'POL-510', 'Encounter', ?, 'J06.9 Acute URI',
                       'Needs approval', '[]', 150, 'Info requested', 'CHI-QUERY-1')""",
            (pid, pol_id, enc["id"])).lastrowid
        db.commit()

    t_pa2 = token(client, f"/insurance/preauth/{pa2_id}")
    r_comm = client.post(f"/insurance/nphies/preauth/{pa2_id}/communicate", data={
        "_csrf": t_pa2, "message_text": "Attached CBC and fever history", "attach_notes": "1", "attach_results": "1",
    }, follow_redirects=True).get_data(as_text=True)
    assert "NPHIES communication (2 attachment(s)): Acknowledged" in r_comm
    with app.app_context():
        db = get_db()
        pa2 = db.execute("SELECT * FROM insurance_preauths WHERE id = ?", (pa2_id,)).fetchone()
        comm_msg = db.execute("SELECT request_json FROM nphies_messages WHERE preauth_id = ? AND msg_type = 'Communication'",
                              (pa2_id,)).fetchone()
    assert pa2["status"] == "Submitted" and pa2["nphies_status"] == "Communicated"
    comm_res = next(e["resource"] for e in json.loads(comm_msg["request_json"])["entry"]
                    if e["resource"]["resourceType"] == "Communication")
    assert len(comm_res["payload"]) == 3  # 1 text + 1 note + 1 authorised result

    r_poll = client.post(f"/insurance/nphies/preauth/{pa2_id}/poll", data={"_csrf": t_pa2}, follow_redirects=True).get_data(as_text=True)
    assert "NPHIES poll response: Approved" in r_poll
    with app.app_context():
        assert get_db().execute("SELECT status FROM insurance_preauths WHERE id = ?", (pa2_id,)).fetchone()[0] == "Approved"


def test_nphies_claim_send_remittance_sync_and_denial_resubmit(client, app):
    from hms.nphies import MockTransport, sync_claim_remittance

    login(client)
    pid, pol_id, enc, _ = nph51_prepare_visit(client, app)
    with app.app_context():
        db = get_db()
        con_bill = db.execute("SELECT id FROM bills WHERE encounter_id = ?", (enc["id"],)).fetchone()[0]

    # Create Draft Claim and dispatch via NPHIES
    t_cn = token(client, f"/insurance/claims/new?pid={pid}")
    client.post(f"/insurance/claims/new?pid={pid}", data={
        "_csrf": t_cn, "insurance_id": pol_id, "bill_id": str(con_bill),
        f"claimed_{con_bill}": "300", "action": "draft",
    })
    with app.app_context():
        cid = get_db().execute("SELECT id FROM insurance_claims WHERE patient_id = ? ORDER BY id DESC LIMIT 1", (pid,)).fetchone()[0]
    t_cv = token(client, f"/insurance/claims/{cid}")
    r_send = client.post(f"/insurance/nphies/claim/{cid}/send", data={"_csrf": t_cv}, follow_redirects=True).get_data(as_text=True)
    assert "NPHIES claim submission: Submitted" in r_send

    # Sync PaymentReconciliation via MockTransport -> pays the bill via billing.recalc & settles claim
    r_sync = client.post(f"/insurance/nphies/claim/{cid}/sync", data={"_csrf": t_cv}, follow_redirects=True).get_data(as_text=True)
    assert "NPHIES remittance sync: Settled" in r_sync
    with app.app_context():
        db = get_db()
        cl = db.execute("SELECT * FROM insurance_claims WHERE id = ?", (cid,)).fetchone()
        b = db.execute("SELECT * FROM bills WHERE id = ?", (con_bill,)).fetchone()
    assert cl["status"] == "Settled" and cl["total_paid"] == 300 and cl["nphies_status"] == "Reconciled"
    assert b["status"] == "Paid" and b["paid"] == 300
    assert_bill_invariants(app)

    # Denial on remittance sync + Correct & Resubmit flow
    with app.app_context():
        db = get_db()
        db.execute("UPDATE encounters SET status = 'Closed' WHERE id = ?", (enc["id"],))
        db.commit()
        doc = db.execute("SELECT id FROM doctors ORDER BY id LIMIT 1").fetchone()
        et_id = db.execute("SELECT id FROM encounter_types WHERE name = 'Normal'").fetchone()[0]
    t_enc = token(client, "/encounters/new")
    client.post("/encounters/new", data={
        "_csrf": t_enc, "patient_id": pid, "doctor_id": doc["id"], "encounter_type_id": et_id,
        "payer_type": "Insurance", "insurance_id": pol_id,
    })
    with app.app_context():
        db = get_db()
        enc2 = db.execute("SELECT id FROM encounters WHERE patient_id = ? ORDER BY id DESC LIMIT 1", (pid,)).fetchone()[0]
        bill2 = db.execute("SELECT id FROM bills WHERE encounter_id = ?", (enc2,)).fetchone()[0]
    t_cn2 = token(client, f"/insurance/claims/new?pid={pid}&bill_id={bill2}")
    client.post(f"/insurance/claims/new?pid={pid}&bill_id={bill2}", data={
        "_csrf": t_cn2, "insurance_id": pol_id, "bill_id": str(bill2),
        f"claimed_{bill2}": "300", "diagnosis_codes": "J06.9 Acute URI", "action": "submit",
    })
    with app.app_context():
        db = get_db()
        cid2 = db.execute("SELECT id FROM insurance_claims WHERE patient_id = ? ORDER BY id DESC LIMIT 1", (pid,)).fetchone()[0]
        # Wrap ClaimResponse inside a message Bundle for parse_response
        deny_tr = MockTransport(handler=lambda bdl, st: {
            "ok": False, "http_status": 200, "outcome_code": "error", "outcome_text": "Missing clinical justification",
            "response": {"resourceType": "Bundle", "type": "message", "entry": [
                {"resource": {"resourceType": "ClaimResponse", "outcome": "error",
                              "disposition": "Missing clinical justification",
                              "error": [{"code": {"coding": [{"code": "MN-01", "display": "Missing clinical justification"}]}}]}}
            ]},
        })
        from flask import g
        g.user = db.execute("SELECT * FROM users WHERE username = 'admin'").fetchone()
        _, st2, _ = sync_claim_remittance(db, cid2, transport=deny_tr)
        db.commit()
        denied = db.execute("SELECT * FROM insurance_claims WHERE id = ?", (cid2,)).fetchone()
        cb2 = db.execute("SELECT * FROM insurance_claim_bills WHERE claim_id = ?", (cid2,)).fetchone()
    assert st2 == "Denied" and denied["status"] == "Denied" and cb2["denial_code"] == "MN-01"

    # Correct & Resubmit from the Denied claim opens prefilled form & links resubmitted_from_id
    resub_page = client.get(f"/insurance/claims/new?pid={pid}&resubmit_of={cid2}").get_data(as_text=True)
    assert "Resubmitting denied claim" in resub_page
    t_resub = token(client, f"/insurance/claims/new?pid={pid}&resubmit_of={cid2}")
    client.post(f"/insurance/claims/new?pid={pid}&resubmit_of={cid2}", data={
        "_csrf": t_resub, "insurance_id": pol_id, "resubmit_of": cid2, "bill_id": str(bill2),
        f"claimed_{bill2}": "300", "diagnosis_codes": "J06.9 Acute upper respiratory infection",
        "clinical_notes": "Corrected diagnosis & fever chart", "action": "submit",
    })
    with app.app_context():
        db = get_db()
        cid3 = db.execute("SELECT id FROM insurance_claims WHERE patient_id = ? ORDER BY id DESC LIMIT 1", (pid,)).fetchone()[0]
        c3 = db.execute("SELECT * FROM insurance_claims WHERE id = ?", (cid3,)).fetchone()
    assert c3["resubmitted_from_id"] == cid2
    cv3 = client.get(f"/insurance/claims/{cid3}").get_data(as_text=True)
    assert "Resubmitted from" in cv3 and denied["claim_no"] in cv3


def test_nphies_transactions_migration_old_db(app, tmp_path):
    import sqlite3
    from hms.db import migrate
    path = app.config["DATABASE"]
    con = sqlite3.connect(path)
    con.executescript("PRAGMA foreign_keys = OFF; DROP TABLE IF EXISTS insurance_eligibilities;")
    con.commit()
    con.close()
    with app.app_context():
        db = get_db()
        uid = db.execute("""INSERT INTO users (username, full_name, password_hash, role, user_type)
                            VALUES ('fo_elg', 'Front Desk Elig', 'x', 'receptionist', 'Normal User')""").lastrowid
        db.execute("INSERT INTO user_privileges (user_id, menu, action) VALUES (?, 'encounters', 'view')", (uid,))
        db.execute("INSERT INTO user_privileges (user_id, menu, action) VALUES (?, 'encounters', 'create')", (uid,))
        db.commit()
        migrate()
        migrate()
        privs = {(r[0], r[1]) for r in db.execute("SELECT menu, action FROM user_privileges WHERE user_id = ?", (uid,))}
        assert ("ins_eligibility", "view") in privs and ("ins_eligibility", "create") in privs


def test_item_master_barcode_and_gs1_parsing(client, app):
    login(client)
    t = token(client, "/master/drugs/items")
    with app.app_context():
        dose_id = get_db().execute("SELECT id FROM drug_doses WHERE strength = '500 MG' LIMIT 1").fetchone()[0]
    r = client.post("/master/drugs/items", data={
        "_csrf": t, "item_type": "Medicine", "dose_id": dose_id,
        "brand_name": "ScanPar 500 Tablet", "code": "SCANPAR500", "barcode": "6281234567890",
        "price": "2.50", "active": "1",
    }, follow_redirects=True).get_data(as_text=True)
    assert "ScanPar 500 Tablet saved." in r and "6281234567890" in r
    # Duplicate barcode using GTIN-14 leading zero form is refused
    dup = client.post("/master/drugs/items", data={
        "_csrf": t, "item_type": "Medicine", "dose_id": dose_id,
        "brand_name": "ScanPar Clone", "code": "SCANPARCLONE", "barcode": "06281234567890",
        "price": "2.50", "active": "1",
    }, follow_redirects=True).get_data(as_text=True)
    assert "already used by ScanPar 500 Tablet" in dup
    # GS1 DataMatrix string saves its extracted GTIN-14 and is searchable by barcode
    gs1 = client.post("/master/drugs/items", data={
        "_csrf": t, "item_type": "Medicine", "dose_id": dose_id,
        "brand_name": "GS1Par 500 Tablet", "code": "GS1PAR",
        "barcode": "(01)06289876543210(17)281231(10)LOT1", "price": "3.00", "active": "1",
    }, follow_redirects=True).get_data(as_text=True)
    assert "GS1Par 500 Tablet saved." in gs1
    searched = client.get("/master/drugs/items?q=06289876543210").get_data(as_text=True)
    assert "GS1Par 500 Tablet" in searched


def test_closed_loop_mar_barcode_and_five_rights(client, app):
    from datetime import datetime as dt
    login(client)
    pid1, ipe1, a1 = admit_for_test(client, app, appt=1)
    pid2, ipe2, a2 = admit_for_test(client, app, appt=2)
    y = date.today() - timedelta(days=1)
    start = f"{date.today() - timedelta(days=2)} 07:00:00"
    with app.app_context():
        db = get_db()
        mrn1 = db.execute("SELECT mrn FROM patients WHERE id = ?", (pid1,)).fetchone()["mrn"]
        mrn2 = db.execute("SELECT mrn FROM patients WHERE id = ?", (pid2,)).fetchone()["mrn"]
        p500 = db.execute("""SELECT d.id, d.generic_id FROM drug_doses d
                             JOIN drug_generics g ON g.id = d.generic_id
                             WHERE g.name = 'Paracetamol' AND d.strength = '500 MG'""").fetchone()
        p650 = db.execute("""SELECT d.id, d.generic_id FROM drug_doses d
                             JOIN drug_generics g ON g.id = d.generic_id
                             WHERE g.name = 'Paracetamol' AND d.strength = '650 MG'""").fetchone()
        amox = db.execute("""SELECT d.id, d.generic_id FROM drug_doses d
                             JOIN drug_generics g ON g.id = d.generic_id
                             WHERE g.name = 'Amoxicillin' LIMIT 1""").fetchone()
        adol_id = db.execute("SELECT id FROM drug_items WHERE dose_id = ? LIMIT 1", (p500["id"],)).fetchone()[0]
        cal650_id = db.execute("SELECT id FROM drug_items WHERE dose_id = ? LIMIT 1", (p650["id"],)).fetchone()[0]
        amox_id = db.execute("SELECT id FROM drug_items WHERE dose_id = ? LIMIT 1", (amox["id"],)).fetchone()[0]
        db.execute("UPDATE drug_items SET barcode = '06281111111111' WHERE id = ?", (adol_id,))
        db.execute("UPDATE drug_items SET barcode = '06282222222222' WHERE id = ?", (cal650_id,))
        db.execute("UPDATE drug_items SET barcode = '06283333333333' WHERE id = ?", (amox_id,))
        med_para = db.execute(
            """INSERT INTO medications (patient_id, encounter_id, drug, generic_id, dose_id, item_id, dose, route,
                                        frequency, duration, created_at, dispense_status)
               VALUES (?, ?, 'Paracetamol 500 MG', ?, ?, ?, '1 tablet', 'Oral', 'TDS (three times daily)', '5 days', ?, 'Dispensed')""",
            (pid1, ipe1, p500["generic_id"], p500["id"], adol_id, start),
        ).lastrowid
        db.execute(
            """INSERT INTO medications (patient_id, encounter_id, drug, generic_id, dose_id, item_id, dose, route,
                                        frequency, duration, created_at, dispense_status)
               VALUES (?, ?, 'Amoxicillin 500 MG', ?, ?, ?, '1 capsule', 'Oral', 'BD (twice daily)', '5 days', ?, 'Dispensed')""",
            (pid1, ipe1, amox["generic_id"], amox["id"], amox_id, start),
        )
        db.commit()

    page = client.get(f"/nursing/mar/{a1['id']}?date={y}").get_data(as_text=True)
    assert "1. Scan wristband (MRN)" in page and "mar_scan.js" in page
    t = token(client, f"/nursing/mar/{a1['id']}")
    scan_url = f"/nursing/mar/{a1['id']}/scan-check"
    rec_url = f"/nursing/mar/{a1['id']}/record"
    scan = lambda payload: client.post(scan_url, json=payload, headers={"X-CSRF-Token": t})

    # Wrong wristband scan is blocked and logged
    bad_wb = scan({"stage": "Wristband", "wristband_code": mrn2}).get_json()
    assert bad_wb["outcome"] == "Blocked" and bad_wb["right_patient"] is False
    assert mrn2 in bad_wb["message"]

    # Hard block on record POST too, even if an override_reason is supplied
    resp = client.post(rec_url, data={
        "_csrf": t, "medication_id": med_para, "scheduled_at": f"{y} 08:00:00",
        "status": "Given", "given_time": "08:10",
        "patient_scan_code": mrn2, "med_scan_code": "06281111111111", "override_reason": "Trying to bypass",
    }, follow_redirects=True).get_data(as_text=True)
    assert "Wrong patient wristband" in resp

    # Right patient wristband succeeds
    good_wb = scan({"stage": "Wristband", "wristband_code": mrn1}).get_json()
    assert good_wb["outcome"] == "Verified" and good_wb["right_patient"] is True

    # Unknown medicine barcode raises warning
    unk = scan({"stage": "Medicine", "wristband_code": mrn1, "medicine_code": "9999999999999", "day": str(y)}).get_json()
    assert unk["outcome"] == "Warning" and "not found in Item Master" in unk["message"]

    # Wrong drug against selected Paracetamol medication raises Right Drug warning
    wrong_med = scan({
        "stage": "Medicine", "wristband_code": mrn1, "medicine_code": "06283333333333",
        "medication_id": med_para, "scheduled_at": f"{y} 08:00:00", "given_time": "08:10", "day": str(y),
    }).get_json()
    assert wrong_med["outcome"] == "Warning" and wrong_med["five_rights"]["drug"]["ok"] is False
    assert "Wrong medicine scanned" in wrong_med["warnings"][0]

    # Wrong strength (Paracetamol 650 instead of 500) raises warning
    wrong_str = scan({
        "stage": "Medicine", "wristband_code": mrn1, "medicine_code": "06282222222222",
        "medication_id": med_para, "scheduled_at": f"{y} 08:00:00", "given_time": "08:10", "day": str(y),
    }).get_json()
    assert wrong_str["outcome"] == "Warning" and "Wrong strength or dosage form" in wrong_str["warnings"][0]

    # Expired GS1 pack raises expiry warning
    exp_scan = scan({
        "stage": "Medicine", "wristband_code": mrn1,
        "medicine_code": "(01)06281111111111(17)200101(10)OLD",
        "medication_id": med_para, "scheduled_at": f"{y} 08:00:00", "given_time": "08:10", "day": str(y),
    }).get_json()
    assert exp_scan["outcome"] == "Warning" and any("expired" in w for w in exp_scan["warnings"])

    # Valid GS1 scan auto-matches Paracetamol and passes all five rights (without leading 0 check too!)
    ok_scan = scan({
        "stage": "Medicine", "wristband_code": mrn1,
        "medicine_code": "(01)06281111111111(17)291231(10)B42",
        "given_time": "08:10", "day": str(y),
    }).get_json()
    assert ok_scan["outcome"] == "Verified" and ok_scan["medication_id"] == med_para
    assert all(ok_scan["five_rights"][k]["ok"] for k in ("patient", "drug", "dose", "route", "time"))

    # Recording verified dose saves five-rights metadata & audit
    ok_rec = client.post(rec_url, data={
        "_csrf": t, "medication_id": med_para, "scheduled_at": f"{y} 08:00:00",
        "status": "Given", "given_time": "08:10", "dose": "1 tablet", "route": "Oral",
        "patient_scan_code": mrn1, "med_scan_code": "(01)06281111111111(17)291231(10)B42",
    }, follow_redirects=True).get_data(as_text=True)
    assert "Paracetamol 500 MG 08:00: given." in ok_rec and "Barcode verified" in ok_rec

    # Recording with a barcode warning without override_reason is blocked & logged; with override_reason is saved & audited
    blocked_rec = client.post(rec_url, data={
        "_csrf": t, "medication_id": med_para, "scheduled_at": f"{y} 14:00:00",
        "status": "Given", "given_time": "14:15", "dose": "2 tablets", "route": "Oral",
        "patient_scan_code": mrn1, "med_scan_code": "6281111111111",
    }, follow_redirects=True).get_data(as_text=True)
    assert "Enter a barcode override reason" in blocked_rec

    ov_rec = client.post(rec_url, data={
        "_csrf": t, "medication_id": med_para, "scheduled_at": f"{y} 14:00:00",
        "status": "Given", "given_time": "14:15", "dose": "2 tablets", "route": "Oral",
        "patient_scan_code": mrn1, "med_scan_code": "6281111111111",
        "override_reason": "Two 500 mg tabs ordered verbally for fever spike",
    }, follow_redirects=True).get_data(as_text=True)
    assert "Barcode warning overridden and logged" in ov_rec and "Barcode Scan &amp; Warning Log" in ov_rec

    with app.app_context():
        db = get_db()
        vrow = db.execute("SELECT * FROM med_administrations WHERE medication_id = ? AND scheduled_at = ?",
                          (med_para, f"{y} 08:00:00")).fetchone()
        orow = db.execute("SELECT * FROM med_administrations WHERE medication_id = ? AND scheduled_at = ?",
                          (med_para, f"{y} 14:00:00")).fetchone()
        logs = db.execute("SELECT outcome FROM mar_scan_logs WHERE admission_id = ?", (a1["id"],)).fetchall()
        ov_audit = db.execute("SELECT 1 FROM audit_log WHERE action = 'mar_override' AND entity_id = ?",
                              (orow["id"],)).fetchone()
    assert vrow["patient_scanned"] == 1 and vrow["med_scanned"] == 1 and vrow["scanned_item_id"] == adol_id
    assert orow["barcode_warnings"] and "Two 500 mg tabs" in orow["override_reason"] and ov_audit
    outcomes = {r["outcome"] for r in logs}
    assert {"Verified", "Warning", "Blocked", "Overridden"} <= outcomes

    # Access enforcement on scan-check JSON endpoint
    make_user(client, app, "frontdesk_mar")
    relogin(client, "frontdesk_mar")
    t2 = token(client, "/patients/new")
    assert client.post(scan_url, json={"stage": "Wristband", "wristband_code": mrn1},
                       headers={"X-CSRF-Token": t2}).status_code == 403
    client.post("/logout", data={"_csrf": t2})
    t3 = token(client, "/login")
    assert client.post(scan_url, json={"stage": "Wristband", "wristband_code": mrn1},
                       headers={"X-CSRF-Token": t3}).status_code == 401


def test_closed_loop_mar_migration_old_db(app):
    import sqlite3
    from hms.db import migrate
    path = app.config["DATABASE"]
    con = sqlite3.connect(path)
    con.executescript("PRAGMA foreign_keys = OFF; DROP TABLE IF EXISTS mar_scan_logs; DROP INDEX IF EXISTS uq_drug_items_barcode;")
    con.commit()
    con.close()
    with app.app_context():
        db = get_db()
        migrate()
        migrate()
        assert db.execute("SELECT 1 FROM sqlite_master WHERE name = 'mar_scan_logs'").fetchone()
        assert db.execute("SELECT 1 FROM sqlite_master WHERE name = 'uq_drug_items_barcode'").fetchone()
        di_cols = {r["name"] for r in db.execute("PRAGMA table_info(drug_items)")}
        ma_cols = {r["name"] for r in db.execute("PRAGMA table_info(med_administrations)")}
        assert "barcode" in di_cols
        assert {"patient_scanned", "med_scanned", "five_rights", "barcode_warnings", "override_reason"} <= ma_cols





# ---------------- Early warning: NEWS2, alerts, sepsis screen (phase 53a) ----------------

EWS_NORMAL = {"resp_rate": "16", "spo2": "97", "oxygen": "Air", "bp_systolic": "120", "bp_diastolic": "80",
              "pulse": "70", "consciousness": "Alert", "temperature": "37.0"}


def ews_post_set(client, eid, **values):
    t = token(client, f"/nursing/encounter/{eid}")
    return client.post(f"/nursing/encounter/{eid}", data={"_csrf": t, **values},
                       follow_redirects=True).get_data(as_text=True)


def test_news2_score_bands_and_sepsis_rule():
    from hms import ews
    bands = {
        "resp_rate": [(8, 3), (9, 1), (11, 1), (12, 0), (20, 0), (21, 2), (24, 2), (25, 3)],
        "spo2": [(91, 3), (92, 2), (93, 2), (94, 1), (95, 1), (96, 0)],
        "bp_systolic": [(90, 3), (91, 2), (100, 2), (101, 1), (110, 1), (111, 0), (219, 0), (220, 3)],
        "pulse": [(40, 3), (41, 1), (50, 1), (51, 0), (90, 0), (91, 1), (110, 1), (111, 2), (130, 2), (131, 3)],
        "temperature": [(35.0, 3), (35.1, 1), (36.0, 1), (36.1, 0), (38.0, 0), (38.1, 1), (39.0, 1), (39.1, 2)],
    }
    for code, cases in bands.items():
        for value, pts in cases:
            assert ews.points(code, value) == pts, (code, value)
    assert ews.points("oxygen", "Oxygen") == 2 and ews.points("oxygen", "Air") == 0
    assert ews.points("consciousness", "Alert") == 0 and ews.points("consciousness", "Voice") == 3
    assert ews.points("consciousness", "Sleepy") is None and ews.points("pulse", "") is None
    normal = {"resp_rate": 16, "spo2": 97, "oxygen": "Air", "bp_systolic": 120, "pulse": 70,
              "consciousness": "Alert", "temperature": 37.0}
    assert ews.news2(normal) == {"score": 0, "risk": "Low", "points": {k: 0 for k in normal}, "missing": []}
    assert ews.news2({**normal, "consciousness": "New confusion"})["risk"] == "Low-medium"  # a single 3
    assert ews.news2({**normal, "pulse": 95, "spo2": 95, "resp_rate": 21})["risk"] == "Low"  # 4, no single 3
    medium = ews.news2({**normal, "resp_rate": 22, "spo2": 95, "bp_systolic": 105, "pulse": 95})
    assert medium["score"] == 5 and medium["risk"] == "Medium"
    high = ews.news2({**normal, "resp_rate": 26, "spo2": 91, "oxygen": "Oxygen"})
    assert high["score"] == 8 and high["risk"] == "High"
    part = ews.news2({"pulse": 120})
    assert part["score"] is None and part["risk"] == "Incomplete" and "consciousness" in part["missing"]
    assert ews.sepsis_screen(medium, 38.5, []) and ews.sepsis_screen(medium, 35.9, [])
    assert not ews.sepsis_screen(medium, 37.0, ["I10"])
    assert ews.sepsis_screen(medium, 37.0, ["J18.9"]) and ews.sepsis_screen(medium, 37.0, ["A41.9"])
    assert not ews.sepsis_screen(ews.news2({**normal, "temperature": 39.5}), 39.5, ["A41.9"])  # score 2
    assert ews.interval_min("Low", 0) == 720 and ews.interval_min("Low", 3) == 240
    assert ews.interval_min("Medium", 5) == 60 and ews.interval_min("High", 9) == 15
    assert ews.interval_min("Incomplete", None) is None


def test_news2_on_save_alerts_doctor_supersede_delete_acknowledge(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        db = get_db()
        db.execute("UPDATE patients SET date_of_birth = '1980-05-01' WHERE id = 1")
        db.commit()
    form = client.get(f"/nursing/encounter/{eid}").get_data(as_text=True)
    assert "Consciousness (ACVPU)" in form and "Air or oxygen" in form
    page = ews_post_set(client, eid, **EWS_NORMAL)
    assert "NEWS2 0 (Low risk)" in page and "doctor has been alerted" not in page
    v, _vals = latest_set(app, eid)
    assert v["ews_score"] == 0 and v["ews_risk"] == "Low" and v["ews_sepsis"] == 0
    # deteriorating: 3 + 3 + 2 + 2 + 2 + 0 + 1 = 13, fever → sepsis screen positive
    page = ews_post_set(client, eid, **{**EWS_NORMAL, "resp_rate": "26", "spo2": "91", "oxygen": "Oxygen",
                                         "bp_systolic": "95", "bp_diastolic": "60", "pulse": "115",
                                         "temperature": "38.6"})
    assert "NEWS2 13 (High risk)" in page and "Sepsis screen positive" in page and "doctor has been alerted" in page
    high_vid = latest_set(app, eid)[0]["id"]
    # Medium (5), normal temperature, no infection diagnosis: no sepsis flag; the High alert is superseded
    ews_post_set(client, eid, **{**EWS_NORMAL, "resp_rate": "22", "spo2": "95", "bp_systolic": "105",
                                  "pulse": "95"})
    med_vid = latest_set(app, eid)[0]["id"]
    with app.app_context():
        db = get_db()
        alerts = {r["vitals_id"]: r for r in db.execute("SELECT * FROM ews_alerts")}
    assert set(alerts) == {high_vid, med_vid}
    assert alerts[high_vid]["status"] == "Superseded" and alerts[high_vid]["sepsis"] == 1
    assert alerts[high_vid]["risk"] == "High" and "sepsis screen positive (temperature 38.6 °C)" in alerts[high_vid]["summary"]
    assert alerts[med_vid]["status"] == "Open" and alerts[med_vid]["risk"] == "Medium" and alerts[med_vid]["sepsis"] == 0
    # the unacknowledged High (with sepsis) stays visible through the newer alert
    assert "earlier unacknowledged: NEWS2 13 High, sepsis screen positive" in alerts[med_vid]["summary"]
    # a normal set later leaves the open alert waiting for the doctor
    ews_post_set(client, eid, **EWS_NORMAL)
    with app.app_context():
        assert get_db().execute("SELECT status FROM ews_alerts WHERE vitals_id = ?", (med_vid,)).fetchone()[0] == "Open"
    # the doctor sees it: header badge, chart banner, list
    chart = client.get("/emr/patient/1").get_data(as_text=True)
    assert "Early warning – patient deteriorating" in chart and "NEWS2 5 (Medium)" in chart
    assert "Early warnings: 1" in chart
    assert "NEWS2 5 (Medium)" in client.get("/emr/ews-alerts").get_data(as_text=True)
    # deleting the Medium set (entered in error) hides its alert and re-opens the High one
    t = token(client, f"/nursing/encounter/{eid}")
    client.post(f"/nursing/vitals/{med_vid}/delete", data={"_csrf": t})
    lst = client.get("/emr/ews-alerts").get_data(as_text=True)
    assert "NEWS2 13 (High)" in lst and "NEWS2 5 (Medium)" not in lst
    with app.app_context():
        aid = get_db().execute("SELECT id FROM ews_alerts WHERE vitals_id = ?", (high_vid,)).fetchone()[0]
    r = client.post(f"/emr/ews-alerts/{aid}/acknowledge", data={"_csrf": t, "ack_note": " "}, follow_redirects=True)
    assert "Enter the action taken" in r.get_data(as_text=True)
    r = client.post(f"/emr/ews-alerts/{aid}/acknowledge", data={"_csrf": t, "ack_note": "Reviewed, fluids and cultures"},
                    follow_redirects=True)
    assert "acknowledged" in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        a = db.execute("SELECT * FROM ews_alerts WHERE id = ?", (aid,)).fetchone()
        assert a["status"] == "Acknowledged" and a["action_taken"] == "Reviewed, fluids and cultures"
        assert db.execute("SELECT 1 FROM audit_log WHERE action = 'acknowledge' AND entity = 'ews_alert'").fetchone()
    r = client.post(f"/emr/ews-alerts/{aid}/acknowledge", data={"_csrf": t, "ack_note": "again"}, follow_redirects=True)
    assert "no longer open" in r.get_data(as_text=True)
    assert "Early warnings:" not in client.get("/emr/").get_data(as_text=True).split("usermenu")[0]  # badge gone
    # score shown with the vitals
    assert "NEWS2 0" in client.get("/emr/patient/1?tab=vitals").get_data(as_text=True)


def test_news2_incomplete_and_children_not_scored(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    page = ews_post_set(client, eid, pulse="135")
    assert "Vitals recorded for" in page and "risk)." not in page  # no score in the message
    v, _ = latest_set(app, eid)
    assert v["ews_risk"] == "Incomplete" and v["ews_score"] is None
    assert '"missing"' in v["ews_detail"]
    with app.app_context():
        db = get_db()
        db.execute("UPDATE patients SET date_of_birth = date('now', 'localtime', '-10 years') WHERE id = 1")
        db.commit()
    ews_post_set(client, eid, **{**EWS_NORMAL, "resp_rate": "30", "pulse": "140"})
    v, _ = latest_set(app, eid)
    assert v["ews_risk"] == "Not scored" and v["ews_score"] is None
    ews_post_set(client, eid, weight_kg="30")  # no NEWS2 input: not an observation set
    assert latest_set(app, eid)[0]["ews_risk"] is None
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM ews_alerts").fetchone()[0] == 0
    assert "NEWS2 incomplete" in client.get(f"/nursing/encounter/{eid}").get_data(as_text=True)


def test_news2_infection_diagnosis_sepsis_and_ward_board(client, app):
    login(client)
    pid, ipe, a = admit_for_test(client, app)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE patients SET date_of_birth = '1975-01-01' WHERE id = ?", (pid,))
        db.execute("""INSERT INTO encounter_diagnoses (encounter_id, patient_id, code, description)
                      VALUES (?, ?, 'L03.1', 'Cellulitis of limb')""", (ipe, pid))
        db.commit()
        from hms.ipd import inpatients
        sid = [r["station_id"] for r in inpatients(db) if r["id"] == a["id"]][0]
    # 2 + 1 + 0 + 1 + 1 + 0 + 0 = 5 with a normal temperature: positive through the infection diagnosis
    page = ews_post_set(client, ipe, **{**EWS_NORMAL, "resp_rate": "22", "spo2": "95", "bp_systolic": "105",
                                         "pulse": "95"})
    assert "Sepsis screen positive" in page
    board = client.get(f"/nursing/ews/?station_id={sid}").get_data(as_text=True)
    assert "NEWS2 5 · Medium" in board and "Sepsis?" in board and "infection diagnosis L03.1" in board
    assert "Due " in board
    er = client.get("/nursing/ews/?area=er").get_data(as_text=True)
    assert "No open ER visits." in er


def test_news2_privileges_and_upgrade_grants(client, app):
    import sqlite3
    from hms.db import migrate
    login(client)
    nurse = make_employee(client, app, "Nurse Ewa", "Nurse")
    make_login(client, nurse, "ewa", ["nursing_triage:view", "nursing_triage:create"])
    make_user(client, app, "drews", ["emr_patients:view", "emr_patients:consult"], "Doctor")
    relogin(client, "ewa")
    assert client.get("/nursing/ews/").status_code == 403
    assert client.get("/emr/ews-alerts").status_code == 403
    # an older database: no ews_alerts table, no NEWS2 inputs
    with app.app_context():
        db = get_db()
        db.execute("DELETE FROM vital_category_params WHERE param_id IN "
                   "(SELECT id FROM vital_params WHERE code IN ('consciousness', 'oxygen'))")
        db.execute("DELETE FROM vital_params WHERE code IN ('consciousness', 'oxygen')")
        db.commit()
    con = sqlite3.connect(app.config["DATABASE"])
    con.executescript("PRAGMA foreign_keys = OFF; DROP TABLE ews_alerts;")
    con.commit()
    con.close()
    with app.app_context():
        migrate()
        migrate()
        db = get_db()
        codes = {r[0] for r in db.execute("""SELECT p.code FROM vital_category_params cp JOIN vital_params p ON p.id = cp.param_id
                                             JOIN vital_categories c ON c.id = cp.category_id WHERE c.name = 'General'""")}
        assert {"consciousness", "oxygen"} <= codes
        privs = {(r[0], r[1], r[2]) for r in db.execute(
            """SELECT u.username, p.menu, p.action FROM user_privileges p JOIN users u ON u.id = p.user_id
               WHERE p.menu IN ('nursing_ews', 'emr_ews')""")}
        assert ("ewa", "nursing_ews", "view") in privs and ("ewa", "emr_ews", "view") not in privs
        assert {("drews", "emr_ews", "view"), ("drews", "emr_ews", "acknowledge")} <= privs
    assert client.get("/nursing/ews/").status_code == 200


# ---------------- Order sets for CPOE (phase 53b) ----------------

def oset_ids(app):
    """Service ids by code and the drug ids the order set tests use."""
    with app.app_context():
        db = get_db()
        svc = {r["code"]: r["id"] for r in db.execute("SELECT id, code FROM services")}
        g = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM drug_generics")}
        para = db.execute("SELECT id FROM drug_doses WHERE generic_id = ? AND strength = '500 MG'",
                          (g["Paracetamol"],)).fetchone()[0]
        amox = db.execute("SELECT id FROM drug_doses WHERE generic_id = ?",
                          (g["Amoxicillin + Clavulanic Acid"],)).fetchone()[0]
    return svc, g, para, amox


def oset_make(client, app, name="Community-acquired pneumonia", codes="j18, J15"):
    """An order set with CBC (L001), L002, Paracetamol 500 and Amoxicillin + Clavulanic Acid; returns its id."""
    svc, g, para, amox = oset_ids(app)
    t = token(client, "/master/order-sets/new")
    r = client.post("/master/order-sets/new", data={"_csrf": t, "name": name, "description": "Adult, ward",
                                                    "diagnosis_codes": codes, "active": "1"})
    sid = int(r.headers["Location"].rstrip("/").rsplit("/", 1)[1])
    client.post(f"/master/order-sets/{sid}/services", data={"_csrf": t, "svc_id": [svc["L001"], svc["L002"]],
                                                            "svc_qty": ["1", "1"], "svc_priority": ["Urgent", "Routine"],
                                                            "svc_note": ["Baseline", ""]})
    client.post(f"/master/order-sets/{sid}/medicine", data={"_csrf": t, "generic_id": g["Paracetamol"], "dose_id": para,
                                                            "dose": "1 tablet", "route": "Oral",
                                                            "frequency": "TDS (three times daily)", "duration": "5 days"})
    client.post(f"/master/order-sets/{sid}/medicine", data={"_csrf": t, "generic_id": g["Amoxicillin + Clavulanic Acid"],
                                                            "dose_id": amox, "route": "Oral",
                                                            "frequency": "BD (twice daily)", "duration": "7 days"})
    return sid


def test_order_set_master_lines_and_rules(client, app):
    login(client)
    svc, g, para, amox = oset_ids(app)
    sid = oset_make(client, app)
    t = token(client, f"/master/order-sets/{sid}")
    with app.app_context():
        db = get_db()
        s = db.execute("SELECT * FROM order_sets WHERE id = ?", (sid,)).fetchone()
        lines = db.execute("SELECT * FROM order_set_lines WHERE set_id = ? ORDER BY sort_order", (sid,)).fetchall()
    assert s["diagnosis_codes"] == "J18, J15" and s["active"] == 1
    assert [x["kind"] for x in lines] == ["service", "service", "medicine", "medicine"]
    assert lines[0]["priority"] == "Urgent" and lines[0]["note"] == "Baseline"
    assert lines[2]["drug"].startswith("Paracetamol") and lines[2]["dose_id"] == para and lines[2]["route"] == "Oral"
    view = client.get(f"/master/order-sets/{sid}").get_data(as_text=True)
    assert "Add to order set" in view and "Paracetamol" in view and "data-check-url" not in view  # no patient check
    # surgery, duplicates, bad route and duplicate names are refused
    r = client.post(f"/master/order-sets/{sid}/services", data={"_csrf": t, "svc_id": [svc["S001"]], "svc_qty": ["1"],
                                                                "svc_priority": ["Routine"], "svc_note": [""]},
                    follow_redirects=True).get_data(as_text=True)
    assert "is a surgery" in r
    r = client.post(f"/master/order-sets/{sid}/services", data={"_csrf": t, "svc_id": [svc["L001"]], "svc_qty": ["1"],
                                                                "svc_priority": ["Routine"], "svc_note": [""]},
                    follow_redirects=True).get_data(as_text=True)
    assert "is already in this order set" in r
    r = client.post(f"/master/order-sets/{sid}/medicine", data={"_csrf": t, "drug": "Something", "route": "Mouth"},
                    follow_redirects=True).get_data(as_text=True)
    assert "Choose a valid route." in r
    r = client.post("/master/order-sets/new", data={"_csrf": t, "name": "community-ACQUIRED pneumonia"},
                    follow_redirects=True).get_data(as_text=True)
    assert "already exists" in r
    # a line can be removed; the set is deactivated, not deleted
    client.post(f"/master/order-sets/line/{lines[1]['id']}/remove", data={"_csrf": t})
    client.post(f"/master/order-sets/{sid}/edit", data={"_csrf": t, "name": "Community-acquired pneumonia",
                                                        "diagnosis_codes": "J18"})
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM order_set_lines WHERE set_id = ?", (sid,)).fetchone()[0] == 3
        assert db.execute("SELECT active FROM order_sets WHERE id = ?", (sid,)).fetchone()[0] == 0
    assert "Inactive" in client.get("/master/order-sets/").get_data(as_text=True)


def test_order_set_applied_on_an_op_visit_with_the_usual_checks(client, app):
    login(client)
    svc, g, para, amox = oset_ids(app)
    oset_make(client, app, "Chest pain workup", codes="I20")
    sid = oset_make(client, app)
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        db = get_db()
        pid = db.execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
        db.execute("INSERT INTO encounter_diagnoses (encounter_id, patient_id, code, description) "
                   "VALUES (?, ?, 'J18.9', 'Pneumonia, unspecified')", (eid, pid))
        db.commit()
    chart = client.get(f"/emr/patient/{pid}?eid={eid}&tab=orders").get_data(as_text=True)
    assert "Use an order set" in chart
    t = token(client, f"/emr/patient/{pid}?eid={eid}")
    # CBC already ordered by hand; a penicillin allergy
    client.post(f"/emr/orders/encounter/{eid}", data={"_csrf": t, "svc_id": svc["L001"], "svc_qty": "1",
                                                     "svc_priority": "Routine", "svc_note": ""})
    client.post(f"/emr/allergies/patient/{pid}", data={"_csrf": t, "eid": eid, "allergen_type": "Drug class",
                                                      "allergen": "Penicillin", "reaction": "Rash", "severity": "Severe"})
    pick = client.get(f"/emr/order-sets/encounter/{eid}").get_data(as_text=True)
    assert pick.index("Community-acquired pneumonia") < pick.index("Chest pain workup")  # suggested first
    assert "Matches diagnosis J18.9" in pick
    page = client.get(f"/emr/order-sets/encounter/{eid}?set_id={sid}").get_data(as_text=True)
    assert "Already ordered in this visit" in page and "Order the ticked lines" in page
    with app.app_context():
        lines = {r["service_id"] or r["drug"]: r["id"] for r in
                 get_db().execute("SELECT * FROM order_set_lines WHERE set_id = ?", (sid,))}
    r = client.post(f"/emr/order-sets/encounter/{eid}/apply", data={"_csrf": t, "set_id": sid},
                    follow_redirects=True).get_data(as_text=True)
    assert "Tick at least one line" in r
    r = client.post(f"/emr/order-sets/encounter/{eid}/apply",
                    data={"_csrf": t, "set_id": sid, "line_id": list(lines.values()),
                          f"priority_{lines[svc['L002']]}": "STAT"}, follow_redirects=True).get_data(as_text=True)
    assert "Order set Community-acquired pneumonia applied" in r and "1 service" in r and "1 medicine prescribed" in r
    assert "is already ordered in this visit" in r
    assert "not prescribed – it raises an allergy alert" in r
    with app.app_context():
        db = get_db()
        orders = db.execute("SELECT * FROM service_orders WHERE encounter_id = ? ORDER BY id", (eid,)).fetchall()
        meds = db.execute("SELECT * FROM medications WHERE encounter_id = ?", (eid,)).fetchall()
        assert db.execute("SELECT 1 FROM audit_log WHERE action = 'apply_order_set'").fetchone()
    assert len(orders) == 2 and orders[1]["service_id"] == svc["L002"] and orders[1]["order_set_id"] == sid
    assert orders[1]["priority"] == "STAT" and orders[0]["order_set_id"] is None
    assert len(meds) == 1 and "Paracetamol" in meds[0]["drug"] and meds[0]["order_set_id"] == sid
    assert meds[0]["dispense_status"] == "Pending" and meds[0]["frequency"] == "TDS (three times daily)"
    # unticked lines are not ordered; a cancelled visit takes no order set
    with app.app_context():
        db = get_db()
        db.execute("UPDATE encounters SET status = 'Cancelled' WHERE id = ?", (eid,))
        db.commit()
    r = client.get(f"/emr/order-sets/encounter/{eid}", follow_redirects=True).get_data(as_text=True)
    assert "only be used while the visit is open" in r
    # an inactive set can't be applied
    eid2 = enc_id(check_in(client, 2))
    with app.app_context():
        db = get_db()
        db.execute("UPDATE order_sets SET active = 0 WHERE id = ?", (sid,))
        db.commit()
    r = client.post(f"/emr/order-sets/encounter/{eid2}/apply", data={"_csrf": t, "set_id": sid,
                                                                     "line_id": list(lines.values())},
                    follow_redirects=True).get_data(as_text=True)
    assert "is inactive" in r
    assert client.get(f"/emr/order-sets/encounter/{eid2}?set_id={sid}").status_code == 404
    # a dose deactivated since the set was made: the skipped line is named
    with app.app_context():
        db = get_db()
        db.execute("UPDATE order_sets SET active = 1 WHERE id = ?", (sid,))
        db.execute("UPDATE drug_doses SET active = 0 WHERE id = ?", (para,))
        db.commit()
    para_line = [v for k, v in lines.items() if isinstance(k, str) and k.startswith("Paracetamol")]
    r = client.post(f"/emr/order-sets/encounter/{eid2}/apply",
                    data={"_csrf": t, "set_id": sid, "line_id": para_line + [lines[svc["L002"]]]},
                    follow_redirects=True).get_data(as_text=True)
    assert "Not ordered: Paracetamol" in r and "Choose the recommended dose again" in r


def test_order_set_on_an_inpatient_posts_to_the_ip_account(client, app):
    login(client)
    svc, g, para, amox = oset_ids(app)
    sid = oset_make(client, app)
    pid, ipe, a = admit_for_test(client, app)
    with app.app_context():
        ids = [r[0] for r in get_db().execute("SELECT id FROM order_set_lines WHERE set_id = ? AND (service_id = ? "
                                              "OR drug LIKE 'Paracetamol%')", (sid, svc["L001"]))]
    t = token(client, f"/emr/patient/{pid}?eid={ipe}")
    r = client.post(f"/emr/order-sets/encounter/{ipe}/apply", data={"_csrf": t, "set_id": sid, "line_id": ids},
                    follow_redirects=True).get_data(as_text=True)
    assert "charged to the IP account" in r
    with app.app_context():
        db = get_db()
        o = db.execute("SELECT * FROM service_orders WHERE encounter_id = ?", (ipe,)).fetchone()
        bill = db.execute("SELECT bill_id FROM admissions WHERE id = ?", (a["id"],)).fetchone()[0]
        m = db.execute("SELECT * FROM medications WHERE encounter_id = ?", (ipe,)).fetchone()
    assert o["bill_id"] == bill and o["order_set_id"] == sid
    assert m["dispense_status"] == "Pending" and m["order_set_id"] == sid


def test_order_set_privileges_and_upgrade_grant(client, app):
    import sqlite3
    from hms.db import migrate
    login(client)
    make_user(client, app, "tmpl", ["form_templates:view", "form_templates:create", "form_templates:edit"])
    make_user(client, app, "viewdoc", ["emr_patients:view"], "Doctor")
    eid = enc_id(check_in(client, 1))
    relogin(client, "viewdoc")
    assert client.get("/master/order-sets/").status_code == 403
    assert client.get(f"/emr/order-sets/encounter/{eid}").status_code == 403  # consult needed
    relogin(client, "tmpl")
    assert client.get("/master/order-sets/").status_code == 403
    con = sqlite3.connect(app.config["DATABASE"])
    con.executescript("PRAGMA foreign_keys = OFF; DROP TABLE order_set_lines; DROP TABLE order_sets;")
    con.commit()
    con.close()
    with app.app_context():
        migrate()
        migrate()
        privs = {r[0] for r in get_db().execute("""SELECT p.action FROM user_privileges p JOIN users u ON u.id = p.user_id
                                                   WHERE u.username = 'tmpl' AND p.menu = 'order_sets'""")}
    assert privs == {"view", "create", "edit"}
    assert client.get("/master/order-sets/").status_code == 200
    assert client.get("/emr/drugs/search?q=para").status_code == 200  # the master's medicine picker
    assert client.get("/emr/orders/services?q=cbc").status_code == 200  # and the service picker
    with app.app_context():
        pid = get_db().execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
    assert client.get(f"/emr/allergies/patient/{pid}/check?drug=Aspirin").status_code == 403  # no patient data


# ---------------- Incident reporting (phase 54a) ----------------

def inc_report(client, **extra):
    """Report an incident as the signed-in user; returns the page after the redirect."""
    t = token(client, "/quality/incidents/report")
    data = {"_csrf": t, "kind": "Incident", "category": "Medication error", "occurred_at": "2026-12-01T10:30",
            "harm": "Mild", "description": "Wrong dose of paracetamol given at 10:00, noticed at handover.",
            "location": "Male Ward", **extra}
    return client.post("/quality/incidents/report", data=data, follow_redirects=True).get_data(as_text=True)


def test_incident_reported_by_any_user_named_and_anonymous(client, app):
    login(client)
    make_user(client, app, "rita", ["fo_dashboard:view"])  # any member of staff
    with app.app_context():
        mrn = get_db().execute("SELECT mrn FROM patients WHERE id = 1").fetchone()[0]
    relogin(client, "rita")
    assert "Report an incident" in client.get("/").get_data(as_text=True)  # user menu
    page = inc_report(client)
    assert "Choose what is reported" not in page and "reported. You can follow it" in page
    assert "Medication error" in client.get("/quality/incidents/mine").get_data(as_text=True)
    # validation
    bad = inc_report(client, kind="", category="Nope", harm="", occurred_at="2099-01-01T10:00", description="short",
                     mrn="NOPE1")
    for m in ("Choose what is reported", "Choose the category", "Choose the harm", "can't be in the future",
              "Describe what happened", "No patient with MRN NOPE1"):
        assert m in bad.replace("&#39;", "'"), m
    # anonymous: no reporter, audit row without user and address, not in My reports
    page = inc_report(client, anonymous="1", harm="Severe", category="Patient fall", mrn=mrn,
                      description="Patient found on the floor beside the bed, head injury.")
    assert "anonymously – your name and computer address are not stored" in page
    with app.app_context():
        db = get_db()
        rows = db.execute("SELECT * FROM incidents ORDER BY id").fetchall()
        anon = rows[-1]
        a = db.execute("SELECT * FROM audit_log WHERE entity = 'incident' AND entity_id = ? AND action = 'report'",
                       (anon["id"],)).fetchone()
        named = db.execute("SELECT * FROM audit_log WHERE entity = 'incident' AND entity_id = ? AND action = 'report'",
                           (rows[0]["id"],)).fetchone()
        from hms.security import verify
        assert verify(db)["ok"]  # the chain still verifies with the anonymous row
    assert len(rows) == 2 and rows[0]["reported_by"] is not None and rows[0]["incident_no"].startswith("INC")
    assert anon["anonymous"] == 1 and anon["reported_by"] is None and a["user_id"] is None and a["ip"] is None
    assert named["user_id"] == rows[0]["reported_by"]
    assert anon["patient_id"] == 1 and anon["sentinel"] == 1 and anon["rca_due"]
    assert "Patient fall" not in client.get("/quality/incidents/mine").get_data(as_text=True)
    assert client.get("/quality/incidents/").status_code == 403  # the quality list is not for every user


def test_incident_investigation_actions_and_closing_rules(client, app):
    login(client)
    inc_report(client, harm="Severe", category="Patient fall", description="Patient fell in the bathroom; hip fracture.")
    inc_report(client, kind="Near miss", harm="No harm", description="Insulin almost given to the wrong patient.")
    with app.app_context():
        db = get_db()
        sev, near = [r["id"] for r in db.execute("SELECT id FROM incidents ORDER BY id")]
        admin_id = db.execute("SELECT id FROM users WHERE username = 'admin'").fetchone()[0]
        db.execute("UPDATE incidents SET rca_due = '2026-01-01' WHERE id = ?", (sev,))
        db.commit()
    lst = client.get("/quality/incidents/").get_data(as_text=True)
    assert "RCA overdue" in lst and "Sentinel" in lst
    assert client.get("/quality/incidents/?sentinel=1").get_data(as_text=True).count("Patient fall") >= 1
    t = token(client, f"/quality/incidents/{sev}")
    close = lambda iid, **d: client.post(f"/quality/incidents/{iid}/close", data={"_csrf": t, **d},
                                         follow_redirects=True).get_data(as_text=True)
    assert "Investigate the report before closing it" in close(sev, closure_summary="x", lessons="y")
    client.post(f"/quality/incidents/{sev}/investigate", data={"_csrf": t, "investigator_id": admin_id, "kind": "Incident",
                                                               "category": "Patient fall", "harm": "Severe"})
    client.post(f"/quality/incidents/{sev}/actions", data={"_csrf": t, "kind": "Preventive", "action": "Grab rails in bathrooms",
                                                           "owner": "Facilities", "due_date": "2026-01-15"})
    r = close(sev, closure_summary="Done", lessons="Rails")
    assert "needs its contributing factors and root cause" in r and "1 action is still open" in r
    assert "1 action" in client.get("/quality/incidents/").get_data(as_text=True)  # overdue action shown
    with app.app_context():
        aid = get_db().execute("SELECT id FROM incident_actions WHERE incident_id = ?", (sev,)).fetchone()[0]
    r = client.post(f"/quality/incidents/action/{aid}/status", data={"_csrf": t, "status": "Done", "note": ""},
                    follow_redirects=True).get_data(as_text=True)
    assert "Add a note" in r
    client.post(f"/quality/incidents/action/{aid}/status", data={"_csrf": t, "status": "Done", "note": "Fitted 10 Jan"})
    client.post(f"/quality/incidents/{sev}/analysis", data={"_csrf": t, "contributing_factors": "Wet floor, no rails",
                                                            "root_cause": "No fall-risk review of bathrooms"})
    assert "Enter the closure summary" in close(sev, closure_summary="", lessons="")
    assert "closed" in close(sev, closure_summary="Rails fitted, audit planned", lessons="Assess bathroom risk")
    with app.app_context():
        i = get_db().execute("SELECT * FROM incidents WHERE id = ?", (sev,)).fetchone()
    assert i["status"] == "Closed" and i["sentinel"] == 1 and i["closed_by"] == admin_id
    r = client.post(f"/quality/incidents/{sev}/analysis", data={"_csrf": t, "root_cause": "changed"},
                    follow_redirects=True).get_data(as_text=True)
    assert "can no longer be changed" in r
    # a near miss: investigated, upgraded to sentinel by hand, then rejected as a duplicate
    client.post(f"/quality/incidents/{near}/investigate", data={"_csrf": t, "investigator_id": admin_id, "kind": "Near miss",
                                                                "category": "Patient identification", "harm": "No harm",
                                                                "sentinel": "1"})
    with app.app_context():
        i = get_db().execute("SELECT * FROM incidents WHERE id = ?", (near,)).fetchone()
    assert i["sentinel"] == 1 and i["rca_due"] and i["category"] == "Patient identification"
    assert "Enter why the report is rejected" in client.post(f"/quality/incidents/{near}/reject", data={"_csrf": t, "reason": ""},
                                                             follow_redirects=True).get_data(as_text=True)
    client.post(f"/quality/incidents/{near}/reject", data={"_csrf": t, "reason": "Duplicate of an earlier report"})
    assert "Rejected" in client.get(f"/quality/incidents/{near}").get_data(as_text=True)
    assert "Root cause" in client.get(f"/quality/incidents/{sev}/print").get_data(as_text=True)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT 1 FROM audit_log WHERE action = 'view' AND entity = 'incident'").fetchone()
        assert db.execute("SELECT 1 FROM audit_log WHERE action = 'print' AND entity = 'incident'").fetchone()


def test_incident_privileges(client, app):
    login(client)
    inc_report(client)
    make_user(client, app, "qview", ["incidents:view"])
    make_user(client, app, "qinv", ["incidents:view", "incidents:investigate"])
    with app.app_context():
        iid = get_db().execute("SELECT id FROM incidents").fetchone()[0]
    relogin(client, "qview")
    assert client.get(f"/quality/incidents/{iid}").status_code == 200
    t = token(client, "/quality/incidents/report")
    assert client.post(f"/quality/incidents/{iid}/investigate", data={"_csrf": t}).status_code == 403
    assert client.get(f"/quality/incidents/{iid}/print").status_code == 403
    relogin(client, "qinv")
    t = token(client, "/quality/incidents/report")
    assert client.post(f"/quality/incidents/{iid}/close", data={"_csrf": t}).status_code == 403
    with app.app_context():
        me = get_db().execute("SELECT id FROM users WHERE username = 'qinv'").fetchone()[0]
    r = client.post(f"/quality/incidents/{iid}/investigate", data={"_csrf": t, "investigator_id": me, "kind": "Incident",
                                                                   "category": "Medication error", "harm": "Mild"},
                    follow_redirects=True).get_data(as_text=True)
    assert "is under investigation" in r


# ---------------- Infection control and quality KPIs (phase 54b) ----------------

def iso_station(app, aid):
    with app.app_context():
        from hms.ipd import inpatients
        return [r["station_id"] for r in inpatients(get_db()) if r["id"] == aid][0]


def test_isolation_shown_everywhere_and_terminal_clean(client, app):
    login(client)
    pid, ipe, a = admit_for_test(client, app)
    sid = iso_station(app, a["id"])
    chart = f"/emr/patient/{pid}?eid={ipe}"
    t = token(client, chart)
    page = client.get(chart).get_data(as_text=True)
    assert "Start isolation precautions" in page and "Isolation precautions</div>" not in page
    r = client.post(f"/quality/infection/patient/{pid}/isolate", data={"_csrf": t, "kind": "Contact", "reason": "",
                                                                       "next": chart}, follow_redirects=True).get_data(as_text=True)
    assert "Choose the isolation type and enter the reason" in r
    r = client.post(f"/quality/infection/patient/{pid}/isolate", data={"_csrf": t, "kind": "Contact", "reason": "MRSA",
                                                                       "next": chart}, follow_redirects=True).get_data(as_text=True)
    assert "Contact isolation started" in r and "☣ Isolation precautions" in r and "MRSA" in r
    r = client.post(f"/quality/infection/patient/{pid}/isolate", data={"_csrf": t, "kind": "Contact", "reason": "again"},
                    follow_redirects=True).get_data(as_text=True)
    assert "already in contact isolation" in r
    badge = 'class="badge iso"'
    assert badge in client.get(f"/nursing/?view=ip&station_id={sid}").get_data(as_text=True)
    assert badge in client.get(f"/adt/beds?station_id={sid}").get_data(as_text=True)
    assert badge in client.get(f"/nursing/ews/?station_id={sid}").get_data(as_text=True)
    lst = client.get("/quality/infection/").get_data(as_text=True)
    assert "MRSA" in lst and "bed M-01" in lst
    # the bed left by an isolated patient gets a terminal clean
    with app.app_context():
        from hms.ipd import open_cleaning
        db = get_db()
        bed = db.execute("SELECT bed_id FROM bed_stays WHERE admission_id = ? ORDER BY id DESC", (a["id"],)).fetchone()[0]
        open_cleaning(db, bed, a["id"], "Discharge")
        job = db.execute("SELECT * FROM bed_cleaning ORDER BY id DESC").fetchone()
        db.commit()
    assert job["terminal"] == 1 and "Contact – MRSA" in job["note"]
    assert "Terminal clean" in client.get(f"/housekeeping/?station_id={sid}").get_data(as_text=True)
    # ending needs a reason
    with app.app_context():
        iid = get_db().execute("SELECT id FROM patient_isolations").fetchone()[0]
    assert "Enter why isolation ends" in client.post(f"/quality/infection/isolation/{iid}/end",
                                                     data={"_csrf": t, "end_reason": ""}, follow_redirects=True).get_data(as_text=True)
    client.post(f"/quality/infection/isolation/{iid}/end", data={"_csrf": t, "end_reason": "3 negative screens"})
    assert badge not in client.get(f"/nursing/?view=ip&station_id={sid}").get_data(as_text=True)
    assert "3 negative screens" in client.get("/quality/infection/").get_data(as_text=True)


def test_isolation_privileges(client, app):
    login(client)
    make_user(client, app, "nursiso", ["nursing_triage:view", "nursing_triage:create"], "Nurse")
    check_in(client, 1)
    make_user(client, app, "frontiso", ["fo_dashboard:view"])
    relogin(client, "frontiso")
    t = token(client, "/quality/incidents/report")
    assert client.post("/quality/infection/patient/1/isolate", data={"_csrf": t, "kind": "Droplet",
                                                                     "reason": "Influenza"}).status_code == 403
    assert client.get("/quality/infection/").status_code == 403
    relogin(client, "nursiso")
    with app.app_context():
        eid = get_db().execute("SELECT id FROM encounters WHERE patient_id = 1 AND status = 'Open'").fetchone()[0]
    assert "Start isolation precautions" in client.get(f"/nursing/encounter/{eid}").get_data(as_text=True)
    t = token(client, "/quality/incidents/report")
    r = client.post("/quality/infection/patient/1/isolate", data={"_csrf": t, "kind": "Droplet", "reason": "Influenza",
                                                                  "next": "/nursing/"}, follow_redirects=True)
    assert "Droplet isolation started" in r.get_data(as_text=True)
    page = client.get(f"/nursing/encounter/{eid}").get_data(as_text=True)
    assert "☣ Isolation precautions" in page and "Influenza" in page
    # without `next` a nurse lands on a page she can open (not the EMR chart)
    r = client.post("/quality/infection/patient/1/isolate", data={"_csrf": t, "kind": "Airborne", "reason": "TB?"})
    assert r.headers["Location"].endswith("/nursing/")
    assert client.get("/quality/infection/").status_code == 403  # the list is the infection control team's


def test_hai_log_and_quality_kpis(client, app):
    login(client)
    pid, ipe, a = admit_for_test(client, app)
    with app.app_context():
        db = get_db()
        mrn = db.execute("SELECT mrn FROM patients WHERE id = ?", (pid,)).fetchone()[0]
        db.execute("UPDATE admissions SET admitted_at = datetime('now', 'localtime', '-6 days') WHERE id = ?", (a["id"],))
        db.execute("UPDATE bed_stays SET from_at = datetime('now', 'localtime', '-6 days') WHERE admission_id = ?", (a["id"],))
        db.commit()
    t = token(client, "/quality/infection/hai")
    new = lambda **d: client.post("/quality/infection/hai/new", data={"_csrf": t, "mrn": mrn, "kind": "CAUTI (catheter urinary tract)",
                                                                       **d}, follow_redirects=True).get_data(as_text=True)
    today = date.today()
    assert "Enter the MRN of an inpatient" in new(mrn="NOPE", onset_date=today.isoformat())
    assert "has no admission covering" in new(onset_date=(today - timedelta(days=30)).isoformat())
    assert "Choose the type of infection" in new(onset_date=today.isoformat(), kind="Flu")
    r = new(onset_date=(today - timedelta(days=6)).isoformat())
    assert "present on admission" in r  # hospital day 1
    r = new(onset_date=(today - timedelta(days=2)).isoformat(), organism="E. coli", device="Foley catheter")
    assert "onset hospital day 5" in r
    with app.app_context():
        db = get_db()
        hai = db.execute("SELECT * FROM hai_cases ORDER BY id").fetchall()
    assert hai[1]["ward"] and " · " in hai[1]["ward"] and hai[1]["status"] == "Suspected"  # station · ward copied
    r = client.post(f"/quality/infection/hai/{hai[1]['id']}/status", data={"_csrf": t, "status": "Confirmed", "note": ""},
                    follow_redirects=True).get_data(as_text=True)
    assert "Enter the basis" in r
    client.post(f"/quality/infection/hai/{hai[1]['id']}/status", data={"_csrf": t, "status": "Confirmed",
                                                                       "note": "Urine culture > 10^5 E. coli, catheter > 2 days"})
    client.post(f"/quality/infection/hai/{hai[0]['id']}/status", data={"_csrf": t, "status": "Ruled out", "note": "POA"})
    lst = client.get(f"/quality/infection/hai?from={(today - timedelta(days=10)).isoformat()}").get_data(as_text=True)
    assert "Confirmed" in lst and "Ruled out" in lst and "Hospital day 5" in lst
    # incidents (yesterday: a time later today would be refused as in the future) and an isolation for the KPIs
    inc_report(client, category="Patient fall", mrn=mrn, occurred_at=f"{(today - timedelta(days=1)).isoformat()}T08:00", harm="Moderate",
               description="Patient slipped getting out of bed, bruised hip.")
    inc_report(client, kind="Near miss", category="Medication error", occurred_at=f"{(today - timedelta(days=1)).isoformat()}T09:00",
               description="Double dose of insulin prepared, stopped by the second nurse.")
    with app.app_context():
        op_mrn = get_db().execute("SELECT mrn FROM patients WHERE id != ? AND deleted = 0 ORDER BY id LIMIT 1",
                                  (pid,)).fetchone()[0]
    inc_report(client, category="Patient fall", mrn=op_mrn, occurred_at=f"{(today - timedelta(days=1)).isoformat()}T10:00",
               description="Outpatient slipped in the clinic waiting area.")  # not an inpatient: not in the rate
    client.post(f"/quality/infection/patient/{pid}/isolate", data={"_csrf": t, "kind": "Contact", "reason": "ESBL"})
    with app.app_context():
        from hms.kpis import compute
        groups, pdays = compute(get_db(), today - timedelta(days=10), today)
    k = {x["name"]: x for _g, rows in groups for x in rows}
    assert pdays > 0
    assert k["Incidents reported"]["value"] == 3 and k["Near-miss share"]["value"] == 33.3
    assert k["Patient falls per 1000 patient-days"]["num"] == 1
    assert k["Medication incidents per 1000 patient-days"]["num"] == 0  # a near miss isn't an incident
    assert k["Confirmed HAI per 1000 patient-days"]["num"] == 1
    assert k["Confirmed HAI per 1000 patient-days"]["value"] == round(1000 / pdays, 2)
    assert k["Isolation days"]["formula"].startswith("Days of isolation") and k["Isolation days"]["value"] < 1
    page = client.get(f"/quality/kpis/?from={(today - timedelta(days=10)).isoformat()}").get_data(as_text=True)
    assert "Patient falls per 1000 patient-days" in page and "Confirmed HAI per 1000 patient-days" in page
    assert "Quality KPIs" in client.get("/quality/kpis/print").get_data(as_text=True)
    make_user(client, app, "nokpi", ["incidents:view"])
    relogin(client, "nokpi")
    assert client.get("/quality/kpis/").status_code == 403
    assert client.get("/quality/infection/hai").status_code == 403


def test_merge_with_the_same_isolation_on_both_records(client, app):
    login(client)
    t = token(client, "/quality/incidents/report")
    with app.app_context():
        db = get_db()
        g_ = db.execute("SELECT gender FROM patients WHERE deleted = 0 GROUP BY gender HAVING COUNT(*) > 1").fetchone()[0]
        keep, dup = [r["id"] for r in db.execute("SELECT id FROM patients WHERE deleted = 0 AND gender = ? ORDER BY id LIMIT 2",
                                                 (g_,))]
    for pid in (keep, dup):
        client.post(f"/quality/infection/patient/{pid}/isolate", data={"_csrf": t, "kind": "Contact", "reason": "MRSA"})
    client.post(f"/quality/infection/patient/{dup}/isolate", data={"_csrf": t, "kind": "Droplet", "reason": "Influenza"})
    mt = token(client, "/patients/merge/")
    r = client.post("/patients/merge/", data={"_csrf": mt, "keep": keep, "dup": dup, "reason": "Same ID", "confirm": "1"},
                    follow_redirects=True).get_data(as_text=True)
    assert "merged into" in r
    with app.app_context():
        rows = get_db().execute("SELECT kind, ended_at, end_reason FROM patient_isolations WHERE patient_id = ? ORDER BY id",
                                (keep,)).fetchall()
    active = sorted(x["kind"] for x in rows if x["ended_at"] is None)
    assert active == ["Contact", "Droplet"] and any((x["end_reason"] or "").startswith("Merged into") for x in rows)


# ---------------- Arabic / right-to-left interface (phase 55) ----------------

def test_i18n_catalogue_covers_templates_menus_and_helpers(app):
    from hms import i18n
    with app.app_context():
        assert i18n.missing() == []  # every tr() / bi() / L() text, menu title, label and description has Arabic
        cat = i18n.catalogue("ar")
        assert all(v.strip() for v in cat.values())
        # placeholders survive translation
        for k, v in cat.items():
            assert sorted(re.findall(r"%\((\w+)\)s", k)) == sorted(re.findall(r"%\((\w+)\)s", v)), k
        assert i18n.translate("Home", "ar") == "الرئيسية" and i18n.translate("Not in the catalogue", "ar") == "Not in the catalogue"
        assert i18n.translate("Welcome, %(name)s", "ar", name="Asha") == "مرحبًا، Asha"
        assert i18n.bi("Bill no.") == "رقم الفاتورة · Bill no." and i18n.bi("Not in the catalogue") == "Not in the catalogue"
        assert i18n.nice_date("2026-12-14", "ar") == "14 ديسمبر 2026" and i18n.nice_date("2026-12-14", "en") == "14 Dec 2026"
        assert i18n.time12("14:05", "ar") == "02:05 م" and i18n.time12("00:30", "en") == "12:30 AM"


def test_language_switch_sign_in_page_account_and_rtl(client, app):
    t = token(client)
    assert 'dir="ltr"' in client.get("/login").get_data(as_text=True)
    assert client.post("/language", data={"language": "ar"}).status_code == 400  # CSRF
    r = client.post("/language", data={"_csrf": t, "language": "ar", "next": "//evil.example/x"})
    assert r.headers["Location"].endswith("/login")  # unsafe next → the sign-in page
    page = client.get("/login").get_data(as_text=True)
    assert 'lang="ar" dir="rtl"' in page and "تسجيل الدخول" in page and ">English</button>" in page
    # the language picked on the sign-in page becomes the user's language
    login(client)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT language FROM users WHERE username = 'admin'").fetchone()[0] == "ar"
        assert db.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'set_language'").fetchone()[0] == 1
    home = client.get("/").get_data(as_text=True)
    assert 'dir="rtl"' in home and "تسجيل الخروج" in home and "حسابي" in home and "مرحبًا" in home
    side = client.get("/patients/").get_data(as_text=True)
    assert "تسجيل المرضى" in side and "الاستقبال" in side
    # after signing out the sign-in page stays Arabic, but another user isn't switched by it
    client.post("/logout", data={"_csrf": token(client, "/account")})
    assert 'dir="rtl"' in client.get("/login").get_data(as_text=True)
    login(client, "admin")
    make_user(client, app, "langtest")
    relogin(client, "langtest")
    with app.app_context():
        assert get_db().execute("SELECT language FROM users WHERE username = 'langtest'").fetchone()[0] == "en"
    # My account: the user changes it back; unknown languages are refused
    t = token(client, "/account")
    assert "Unknown language" in client.post("/language", data={"_csrf": t, "language": "xx", "next": "/account"},
                                             follow_redirects=True).get_data(as_text=True)
    client.post("/language", data={"_csrf": t, "language": "ar", "next": "/account"})
    acc = client.get("/account").get_data(as_text=True)
    assert 'dir="rtl"' in acc and "اللغة" in acc and '<option value="ar" lang="ar" selected>' in acc
    client.post("/language", data={"_csrf": t, "language": "en", "next": "/account"})
    assert 'dir="ltr"' in client.get("/account").get_data(as_text=True)


def test_language_kept_through_two_step_sign_in(client, app):
    login(client)
    lab_login(app, "nurse2", [("patients", "view")], "Nurse Two")
    t = token(client, "/admin/audit/")
    client.post("/admin/audit/settings", data={"_csrf": t, "idle_minutes": "30", "mfa_policy": "Everyone"})
    other = app.test_client()
    other.post("/language", data={"_csrf": token(other), "language": "ar", "next": "/login"})
    r = other.post("/login", data={"_csrf": token(other), "username": "nurse2", "password": "admin-pass-123"})
    assert r.headers["Location"].endswith("/login/verify")
    page = other.get("/login/verify").get_data(as_text=True)
    assert 'dir="rtl"' in page and "إعداد التحقق بخطوتين" in page
    with other.session_transaction() as s:
        secret = s["mfa_new_secret"]
    other.post("/login/verify", data={"_csrf": token(other, "/login/verify"), "code": nca_code(secret)})
    with app.app_context():
        assert get_db().execute("SELECT language FROM users WHERE username = 'nurse2'").fetchone()[0] == "ar"
    assert 'dir="rtl"' in other.get("/patients/").get_data(as_text=True)


def test_every_page_renders_in_arabic(app, client):
    """Every GET page without URL parameters renders right-to-left for an Arabic-language admin."""
    login(client)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET language = 'ar' WHERE username = 'admin'")
        db.commit()
    checked = 0
    for rule in app.url_map.iter_rules():
        if "GET" not in rule.methods or rule.arguments or rule.endpoint in {"auth.logout", "static"}:
            continue
        r = client.get(rule.rule)
        assert r.status_code < 500, (rule.rule, r.status_code)
        if r.status_code == 200 and r.mimetype == "text/html" and "<html" in r.get_data(as_text=True):
            html = r.get_data(as_text=True)
            assert 'dir="rtl"' in html or 'dir="ltr"' in html, rule.rule
            checked += 1
    assert checked > 50


def test_messages_and_script_texts_follow_the_users_language(app, client):
    """55b: flash / RuleError / JSON error texts and script texts are translated when shown; English outside requests."""
    from hms import i18n
    from hms.errors import json_error
    with app.app_context():
        # pattern keys come from the code: f-strings give {0}, {1} …; placeholders survive translation
        keys = i18n.python_messages()
        assert "Encounter {0} closed." in keys and "Patient registered." in keys and "Invoice{0} {1} created for {2} service{3}." in keys
        cat = i18n.catalogue("ar")
        for k, v in cat.items():
            if i18n.PLACEHOLDER.search(k):
                assert set(i18n.PLACEHOLDER.findall(v)) <= set(i18n.PLACEHOLDER.findall(k)), k
        assert "Saving…" in i18n.js_texts() and "Enter the patient's name and mobile number." in i18n.js_texts()
        # no request (CLI, worker): English, never an error
        assert i18n.lang() == "en" and i18n.tr("Home") == "Home" and i18n.message("Patient registered.") == "Patient registered."
    with app.test_request_context():
        from flask import g
        g.lang = "ar"
        assert i18n.message("Patient registered.") == "تم تسجيل المريض."
        assert i18n.message("Encounter E-77 closed.") == "تم إغلاق الزيارة E-77."
        assert i18n.message("Marked as Cancelled.") == "تم التعيين كـ ملغى."  # a value that is a catalogue text too
        assert i18n.message("Something nobody translated.") == "Something nobody translated."
        # a value may be empty (the singular of "service{3}")
        assert i18n.message("Invoice INV9 created for 1 service.") == "تم إنشاء الفاتورة/الفواتير INV9 لعدد 1 خدمة."
        assert json_error("That page or record doesn't exist.", 404)[0].get_json()["error"] == "هذه الصفحة أو السجل غير موجود."
        g.lang = "en"
        assert i18n.message("Encounter E-77 closed.") == "Encounter E-77 closed." and i18n.js_catalogue() == {}
    login(client)
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        db = get_db()
        no = db.execute("SELECT encounter_no FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
        db.execute("UPDATE users SET language = 'ar' WHERE username = 'admin'")
        db.commit()
    page = client.post(f"/encounters/{eid}/close", data={"_csrf": token(client, f"/encounters/{eid}")},
                       follow_redirects=True).get_data(as_text=True)
    assert f"تم إغلاق الزيارة {no}." in page and "الزيارات" in page
    # the page bodies of the front office and the script dictionary
    assert "تسجيل مريض" in client.get("/patients/").get_data(as_text=True)
    bills = client.get("/billing/").get_data(as_text=True)
    js = _json.loads(re.search(r'id="hmsI18n">(.*?)</script>', bills).group(1))
    assert "+ فاتورة جديدة" in bills and js["Saving…"] == "جارٍ الحفظ…" and "Home" not in js  # only the scripts' texts
    # forms in Arabic still submit the English values: an option shows tr(text) only with value="English"
    bid = bill_of(app, eid)["id"]
    for path in ("/patients/new", "/appointments/new", "/encounters/new?patient_id=1", f"/billing/{bid}", "/billing/",
                 "/encounters/", "/appointments/"):
        html = client.get(path).get_data(as_text=True)
        for attrs, text in re.findall(r"<option([^>]*)>([^<]*)</option>", html):
            val = re.search(r'value="([^"]*)"', attrs)
            submitted = val.group(1) if val else text
            assert not re.search("[\u0600-\u06FF]", submitted), (path, attrs, text)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET language = 'en' WHERE username = 'admin'")
        db.commit()
    assert '<script type="application/json" id="hmsI18n">{}</script>' in client.get("/billing/").get_data(as_text=True)


def test_arabic_digits_typed_by_users_are_saved_and_searched_as_western_digits(app, client):
    from hms import i18n
    assert i18n.western_digits("٠٥٥-۱۲۳ ٫٥ غرفة") == "055-123 .5 غرفة"
    login(client)
    with app.app_context():
        db = get_db()
        phone = db.execute("SELECT phone FROM patients WHERE phone IS NOT NULL AND phone != '' ORDER BY id").fetchone()[0]
    arabic = phone.translate({ord(str(i)): chr(0x0660 + i) for i in range(10)})
    assert arabic != phone
    assert phone in client.get(f"/patients/?q={arabic}").get_data(as_text=True)  # search typed in Arabic digits
    eid = enc_id(check_in(client, 1))
    bid = bill_of(app, eid)["id"]
    t = token(client, f"/billing/{bid}")
    client.post(f"/billing/{bid}/pay", data={"_csrf": t, "amount": "٥٠", "mode": "Cash", "reference": "رقم ۷۷"})
    with app.app_context():
        pay = get_db().execute("SELECT amount, reference FROM payments WHERE bill_id = ? ORDER BY id DESC", (bid,)).fetchone()
    assert pay["amount"] == 50 and pay["reference"] == "رقم 77"


def test_ward_pages_in_arabic_keep_english_values_and_slips_are_bilingual(app, client):
    """55b-3: nursing, MAR, I/O, ER, EWS, pharmacy, indents, verbal orders and downtime pages in Arabic; their forms
    still submit English values; the appointment slip, visit slip and token screen print in both languages."""
    login(client)
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET language = 'ar' WHERE username = 'admin'")
        db.commit()
    blueprints = {"nursing", "wardnursing", "mar", "io", "er", "ews", "pharmacy", "ippharmacy", "indent", "verbal",
                  "downtime"}
    checked = 0
    for rule in app.url_map.iter_rules():
        if "GET" not in rule.methods or rule.arguments or rule.endpoint.split(".")[0] not in blueprints:
            continue
        r = client.get(rule.rule)
        assert r.status_code < 500, rule.rule
        if r.status_code != 200 or r.mimetype != "text/html":
            continue
        html = r.get_data(as_text=True)
        checked += 1
        for attrs, text in re.findall(r"<option([^>]*)>([^<]*)</option>", html):
            val = re.search(r'value="([^"]*)"', attrs)
            assert not re.search("[\u0600-\u06FF]", val.group(1) if val else text), (rule.rule, attrs, text)
    assert checked >= 10
    board = client.get("/er/").get_data(as_text=True)
    assert "+ تسجيل سريع" in board and 'dir="rtl"' in board
    assert "اختر محطة التمريض" in client.get("/nursing/mar/").get_data(as_text=True)
    # slips handed to patients: both languages, English layout, whoever prints them
    slip = client.get("/appointments/1/print").get_data(as_text=True)
    assert 'dir="ltr"' in slip and "قسيمة الموعد · Appointment slip" in slip and "الطبيب · Doctor" in slip
    visit = client.get(f"/encounters/{eid}/print").get_data(as_text=True)
    assert 'dir="ltr"' in visit and "رقم الدور · Token" in visit and "visit slip" in visit and "قسيمة زيارة" in visit
    screen = client.get("/encounters/token-display").get_data(as_text=True)
    assert 'dir="ltr"' in screen and "يُنادى الآن · Now calling" in screen
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET language = 'en' WHERE username = 'admin'")
        db.commit()


def arabic_pages_keep_english_values(app, client, blueprints, minimum):
    """Arabic admin: every GET page (no URL parameters) of the blueprints renders, and no <option> submits Arabic."""
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET language = 'ar' WHERE username = 'admin'")
        db.commit()
    checked = 0
    for rule in app.url_map.iter_rules():
        if "GET" not in rule.methods or rule.arguments or rule.endpoint.split(".")[0] not in blueprints:
            continue
        r = client.get(rule.rule)
        assert r.status_code < 500, rule.rule
        if r.status_code != 200 or r.mimetype != "text/html":
            continue
        html = r.get_data(as_text=True)
        checked += 1
        for attrs, text in re.findall(r"<option([^>]*)>([^<]*)</option>", html):
            val = re.search(r'value="([^"]*)"', attrs)
            assert not re.search("[\u0600-\u06FF]", val.group(1) if val else text), (rule.rule, attrs, text)
    assert checked >= minimum, checked
    return checked


def test_emr_and_diagnostics_pages_in_arabic(app, client):
    """55b-4a: EMR, laboratory, radiology / cardiology, notes, critical results, order sets in Arabic."""
    login(client)
    eid = enc_id(check_in(client, 1))
    arabic_pages_keep_english_values(app, client, {"emr", "lab", "radiology", "cardiology", "notes", "critical",
                                                   "ordersets", "ordersetuse", "allergies", "diagmaster",
                                                   "assessments"}, 8)
    with app.app_context():
        pid = get_db().execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
    chart = client.get(f"/emr/patient/{pid}?eid={eid}").get_data(as_text=True)
    assert 'dir="rtl"' in chart and "الشكاوى الرئيسية" in chart and "عرض المريض" in chart
    assert "فحوصات مختبر مفوترة بانتظار عيناتها" in client.get("/lab/collection").get_data(as_text=True)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET language = 'en' WHERE username = 'admin'")
        db.commit()
    assert "Chief complaints" in client.get(f"/emr/patient/{pid}?eid={eid}").get_data(as_text=True)


def test_dental_and_operation_theatre_pages_in_arabic(app, client):
    """55b-4b: dental chart set-up, dental lab, OT requests, check-ups, schedule, cases, tariff, charges in Arabic."""
    login(client)
    arabic_pages_keep_english_values(app, client, {"dental", "dentalmaster", "dlab", "dlabdoc", "ot", "otdoc", "otbill",
                                                   "otreport", "otcase", "otpac", "otsched", "otpreop", "ottariff"}, 8)
    tariff = client.get("/master/ot-tariff/").get_data(as_text=True)
    assert 'dir="rtl"' in tariff and "الجراح المساعد (% من أتعاب الجراح)" in tariff
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET language = 'en' WHERE username = 'admin'")
        db.commit()
    assert "Assistant surgeon (% of surgeon fee)" in client.get("/master/ot-tariff/").get_data(as_text=True)


def test_ivf_pages_in_arabic(app, client):
    """55b-4c: IVF couples, cycles, embryology, lab, donors, packages and consent forms in Arabic."""
    login(client)
    couple = ivf_couple(client, app)
    cid = int(start_cycle(client, couple, "ICSI").headers["Location"].rstrip("/").rsplit("/", 1)[1])
    arabic_pages_keep_english_values(app, client, {"ivf", "ivfcycle", "embryology", "ivflab", "ivfpkg", "ivfdonor",
                                                   "ivfconsent", "ivfconsentforms"}, 6)
    cycles = client.get("/ivf/cycles/").get_data(as_text=True)
    assert 'dir="rtl"' in cycles and "دورات العلاج" in cycles
    for page in (f"/ivf/cycles/{cid}", f"/ivf/cycles/new?couple_id={couple}", f"/service/ivf-lab/{cid}"):
        assert client.get(page).status_code == 200, page
        html = client.get(page).get_data(as_text=True)
        for attrs, text in re.findall(r"<option([^>]*)>([^<]*)</option>", html):
            val = re.search(r'value="([^"]*)"', attrs)
            assert not re.search("[\u0600-\u06FF]", val.group(1) if val else text), (page, attrs, text)
    assert "البروتوكول" in client.get(f"/ivf/cycles/{cid}").get_data(as_text=True)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET language = 'en' WHERE username = 'admin'")
        db.commit()


def test_inpatient_pages_in_arabic_and_bilingual_admission_prints(app, client):
    """55b-5a: ADT, IP chart, IP billing, Bed Master and housekeeping in Arabic; admission slip and IP bill bilingual."""
    login(client)
    _pid, ip_eid, adm = admit_for_test(client, app)
    aid = adm["id"]
    arabic_pages_keep_english_values(app, client, {"adt", "ipemr", "ipbilling", "ipsetup", "housekeeping"}, 8)
    view = client.get(f"/adt/admission/{aid}").get_data(as_text=True)
    assert 'dir="rtl"' in view
    for attrs, text in re.findall(r"<option([^>]*)>([^<]*)</option>", view):
        val = re.search(r'value="([^"]*)"', attrs)
        assert not re.search("[\u0600-\u06FF]", val.group(1) if val else text), (attrs, text)
    slip = client.get(f"/adt/admission/{aid}/slip").get_data(as_text=True)
    assert 'dir="ltr"' in slip and "قسيمة التنويم · Admission slip" in slip
    bill = client.get(f"/ip-billing/{aid}/print").get_data(as_text=True)
    assert 'dir="ltr"' in bill and "فاتورة مؤقتة (غير نهائية) · Interim bill (not final)" in bill
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET language = 'en' WHERE username = 'admin'")
        db.commit()


def test_insurance_reports_quality_privacy_pages_in_arabic(app, client):
    """55b-5b: pre-authorisation, claims, eligibility, NPHIES messages, Reports & BI, incidents, infection control,
    quality KPIs, privacy and retention in Arabic; dropdowns still submit English values."""
    login(client)
    arabic_pages_keep_english_values(app, client, {"preauth", "claims", "nphies_msg", "elig", "reports", "incidents",
                                                   "infection", "kpis", "privacy", "retention"}, 10)
    page = client.get("/quality/incidents/report").get_data(as_text=True)
    assert 'dir="rtl"' in page and "ما الذي تبلّغ عنه؟" in page
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET language = 'en' WHERE username = 'admin'")
        db.commit()
    assert "What are you reporting?" in client.get("/quality/incidents/report").get_data(as_text=True)


def test_setup_screens_in_arabic_and_no_page_submits_arabic_values(app, client):
    """55b-5c: master data, inventory, settings, users, staff in Arabic. Across every page of every module (no URL
    parameters) shown to an Arabic user, no dropdown submits an Arabic value."""
    login(client)
    blueprints = {bp for bp in app.blueprints if bp not in {"static"}}
    checked = arabic_pages_keep_english_values(app, client, blueprints, 150)
    pr = client.get("/purchase/requests/").get_data(as_text=True)
    from hms import i18n
    assert 'dir="rtl"' in pr and i18n.translate("Purchase Requests", "ar") in pr, checked
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET language = 'en' WHERE username = 'admin'")
        db.commit()


def test_bilingual_patient_prints_and_arabic_consent_text(client, app):
    login(client)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE patients SET full_name_ar = 'أرون كومار' WHERE id = (SELECT patient_id FROM appointments WHERE id = 1)")
        db.commit()
    # the invoice: labels in both languages whoever prints it, and the Arabic name
    eid = enc_id(check_in(client, 1))
    b = bill_of(app, eid)
    inv = client.get(f"/billing/{b['id']}/print").get_data(as_text=True)
    assert 'dir="ltr"' in inv and "رقم الفاتورة · Bill no." in inv and "صافي المستحق · Net payable" in inv and "أرون كومار" in inv
    assert "رقم الزيارة · Encounter no." in inv
    # an Arabic-language clerk prints the same layout: English order and dates, bilingual labels
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET language = 'ar' WHERE username = 'admin'")
        db.commit()
    inv_ar = client.get(f"/billing/{b['id']}/print").get_data(as_text=True)
    assert '<html lang="en" dir="ltr">' in inv_ar and "رقم الفاتورة · Bill no." in inv_ar and not any(m in inv_ar for m in __import__("hms.i18n", fromlist=["x"]).AR_MONTHS) \
        and date.today().strftime("%b") in inv_ar
    assert 'dir="rtl"' in client.get(f"/billing/{b['id']}").get_data(as_text=True)  # the screen follows the user
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET language = 'en' WHERE username = 'admin'")
        db.commit()
    # OT consent: an Arabic text on the form is copied with the placeholders filled and printed under the English
    req, _e = ot_make_request(client, app)
    tt = token(client, "/master/ot-tariff/")
    with app.app_context():
        tpl = get_db().execute("SELECT * FROM ot_consent_templates WHERE kind = 'surgery'").fetchone()
    client.post("/master/ot-tariff/", data={"_csrf": tt, "what": "consent", "kind": "surgery", "title": tpl["title"],
                                            "body": tpl["body"], "body_ar": "أوافق على إجراء {procedures} للمريض {patient}."})
    with app.app_context():
        t2 = get_db().execute("SELECT * FROM ot_consent_templates WHERE kind = 'surgery'").fetchone()
    assert t2["version"] == tpl["version"] + 1 and t2["body_ar"].startswith("أوافق")
    vt = token(client, f"/emr/ot/request/{req['id']}")
    client.post(f"/emr/ot/request/{req['id']}/consent/surgery", data={"_csrf": vt})
    with app.app_context():
        c = get_db().execute("SELECT * FROM ot_consents WHERE request_id = ? AND kind = 'surgery'", (req["id"],)).fetchone()
    assert "Appendectomy" in c["body_ar"] and "{patient}" not in c["body_ar"]
    pr = client.get(f"/emr/ot/consent/{c['id']}/print").get_data(as_text=True)
    assert 'class="ar-text"' in pr and "أوافق على إجراء" in pr and "الشاهد · Witness" in pr and "أرون كومار" in pr
    # the wristband carries the Arabic name and stays left-to-right even for an Arabic-language user
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET language = 'ar' WHERE username = 'admin'")
        db.execute("UPDATE patients SET full_name_ar = 'مريضة التنويم' WHERE id = (SELECT patient_id FROM appointments WHERE id = 2)")
        db.commit()
    _pid, _ipe, a = admit_for_test(client, app, appt=2)
    band = client.get(f"/adt/admission/{a['id']}/band").get_data(as_text=True)
    assert '<html lang="en" dir="ltr">' in band and "مريضة التنويم" in band


# ---------------- Privacy notice, consents and data export (phase 56a) ----------------

def priv_purposes(app):
    with app.app_context():
        return {r["code"]: r["id"] for r in get_db().execute("SELECT code, id FROM privacy_purposes")}


def priv_record(client, app, pid=1, **over):
    ids = priv_purposes(app)
    data = {"_csrf": token(client, f"/privacy/patient/{pid}"), "method": "Verbal", "given_by": "Patient", "confirm": "1",
            f"decision_{ids['reminders']}": "Given", f"decision_{ids['research']}": "Declined",
            f"decision_{ids['marketing']}": "Given", **over}
    return client.post(f"/privacy/patient/{pid}/record", data=data, follow_redirects=True).get_data(as_text=True)


def test_privacy_notice_record_withdraw_print_and_new_version(client, app):
    from hms import privacy
    login(client)
    assert "Privacy notice not recorded" in client.get("/patients/1").get_data(as_text=True)
    ids = priv_purposes(app)
    # every optional purpose needs a choice, the notice must be confirmed, a guardian needs a name
    page = priv_record(client, app, **{f"decision_{ids['research']}": ""})
    assert "Choose Given or Declined" in page
    assert "Tick that the patient" in priv_record(client, app, confirm="")
    assert "Enter the guardian" in priv_record(client, app, given_by="Guardian")
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM patient_privacy_consents").fetchone()[0] == 0
    page = priv_record(client, app)
    assert "Privacy notice v1 recorded" in page
    with app.app_context():
        db = get_db()
        rows = {r["purpose_id"]: r["decision"] for r in db.execute("SELECT * FROM patient_privacy_consents")}
        assert rows[ids["care"]] == "Informed" and rows[ids["research"]] == "Declined" and len(rows) == 6
        assert privacy.consented(db, 1, "reminders") and not privacy.consented(db, 1, "research")
        assert db.execute("SELECT 1 FROM audit_log WHERE action = 'privacy_record' AND entity_id = 1").fetchone()
        cid = db.execute("SELECT id FROM patient_privacy_consents WHERE purpose_id = ?", (ids["reminders"],)).fetchone()[0]
        care = db.execute("SELECT id FROM patient_privacy_consents WHERE purpose_id = ?", (ids["care"],)).fetchone()[0]
    view = client.get("/patients/1").get_data(as_text=True)
    assert "Privacy notice v1 recorded" in view and "Declined or withdrawn: Use of de-identified data" in view
    t = token(client, "/privacy/patient/1")
    assert "Enter how the patient asked" in client.post(f"/privacy/consent/{cid}/withdraw", data={"_csrf": t},
                                                       follow_redirects=True).get_data(as_text=True)
    assert "Only a consent the patient gave" in client.post(f"/privacy/consent/{care}/withdraw",
                                                            data={"_csrf": t, "reason": "x"}, follow_redirects=True).get_data(as_text=True)
    page = client.post(f"/privacy/consent/{cid}/withdraw", data={"_csrf": t, "reason": "Asked at the front desk"},
                       follow_redirects=True).get_data(as_text=True)
    assert "Consent withdrawn" in page
    with app.app_context():
        assert not privacy.consented(get_db(), 1, "reminders")
    # the printed form is bilingual and carries the choices
    pr = client.get("/privacy/patient/1/print").get_data(as_text=True)
    assert '<html lang="en" dir="ltr">' in pr and "أوافق · I agree" in pr and "☑" in pr and "مسودة" in pr
    # a new version: the patient needs updating; unchanged text makes no version
    nt = token(client, "/privacy/notice")
    r = client.post("/privacy/notice/publish", data={"_csrf": nt, "title": "Patient privacy notice", "body": "New text.",
                                                     "body_ar": "نص جديد"}, follow_redirects=True).get_data(as_text=True)
    assert "Version 2 is now the notice" in r
    assert "unchanged" in client.post("/privacy/notice/publish", data={"_csrf": nt, "title": "Patient privacy notice",
                                                                       "body": "New text.", "body_ar": "نص جديد"},
                                      follow_redirects=True).get_data(as_text=True)
    assert "Privacy notice needs updating" in client.get("/patients/1").get_data(as_text=True)
    priv_record(client, app)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM patient_privacy_consents WHERE superseded_at IS NOT NULL").fetchone()[0] == 6
        assert {r[0] for r in db.execute("SELECT notice_version FROM patient_privacy_consents WHERE superseded_at IS NULL")} == {2}
        assert privacy.status(db, 1)["state"] == "current"
    # a new purpose (consent) makes every recorded patient need an update
    client.post("/privacy/purposes", data={"_csrf": nt, "new_name": "Photos for teaching", "new_basis": "Consent"})
    with app.app_context():
        assert privacy.status(get_db(), 1)["state"] == "old"


def test_privacy_export_privileges_and_upgrade_grant(client, app):
    import json as _json
    import sqlite3
    from hms.db import migrate
    login(client)
    check_in(client, 1)
    inc_report(client, mrn=get_db_val(app, "SELECT mrn FROM patients WHERE id = 1"))
    r = client.get("/privacy/patient/1/export")
    assert r.status_code == 200 and "attachment" in r.headers["Content-Disposition"]
    data = _json.loads(r.get_data(as_text=True))
    assert data["patient"]["id"] == 1 and data["sections"]["Visits"]
    assert not any("incident" in k.lower() for k in data["sections"])
    with app.app_context():
        assert get_db().execute("SELECT 1 FROM audit_log WHERE action = 'privacy_export' AND entity_id = 1").fetchone()
    make_user(client, app, "regclerk", ["patients:view", "patients:create"])
    make_user(client, app, "plainfo", ["patients:view"])
    relogin(client, "regclerk")
    assert client.get("/privacy/").status_code == 403
    con = sqlite3.connect(app.config["DATABASE"])
    con.executescript("PRAGMA foreign_keys = OFF; DROP TABLE patient_privacy_consents; DROP TABLE privacy_purposes; "
                      "DROP TABLE privacy_notices;")
    con.commit()
    con.close()
    with app.app_context():
        migrate()
        migrate()
        db = get_db()
        privs = {r[0] for r in db.execute("""SELECT p.action FROM user_privileges p JOIN users u ON u.id = p.user_id
                                             WHERE u.username = 'regclerk' AND p.menu = 'privacy_consents'""")}
        assert db.execute("SELECT COUNT(*) FROM privacy_notices").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM privacy_purposes").fetchone()[0] == 6
    assert privs == {"view", "record", "print"}
    assert client.get("/privacy/").status_code == 200
    assert "Privacy notice not recorded" in client.get("/patients/1").get_data(as_text=True)
    assert client.get("/privacy/patient/1/export").status_code == 403  # export is granted by hand
    assert client.get("/privacy/notice").status_code == 403
    relogin(client, "plainfo")
    assert "Privacy notice" not in client.get("/patients/1").get_data(as_text=True)
    assert client.get("/privacy/patient/1").status_code == 403


# ---------------- Downtime view and data retention (phase 56b) ----------------

def dt_chart(app, pid, eid):
    """An allergy, a medicine, a diagnosis and a flagged authorised result on the visit."""
    with app.app_context():
        db = get_db()
        aid = db.execute("""INSERT INTO patient_allergies (patient_id, allergen_type, allergen, severity)
                            VALUES (?, 'Drug', 'Penicillin', 'Severe')""", (pid,)).lastrowid
        db.execute("INSERT INTO allergy_reactions (allergy_id, reaction, severity) VALUES (?, 'Anaphylaxis', 'Severe')", (aid,))
        db.execute("""INSERT INTO medications (patient_id, encounter_id, drug, dose, route, frequency)
                      VALUES (?, ?, 'Ceftriaxone 1 g', '1 g', 'IV', 'Once daily')""", (pid, eid))
        db.execute("""INSERT INTO encounter_diagnoses (encounter_id, patient_id, code, description)
                      VALUES (?, ?, 'L03.1', 'Cellulitis of limb')""", (eid, pid))
        oid = db.execute("""INSERT INTO service_orders (order_no, encounter_id, patient_id, service_code, service_name,
                               category_name) VALUES ('ORDDT1', ?, ?, 'L001', 'Serum potassium', 'Lab')""", (eid, pid)).lastrowid
        rid = db.execute("""INSERT INTO diag_results (order_id, section, status, authorised_at)
                            VALUES (?, 'Laboratory', 'Authorised', datetime('now', 'localtime', '-2 hours'))""", (oid,)).lastrowid
        db.execute("""INSERT INTO diag_result_values (result_id, name, unit, value, flag)
                      VALUES (?, 'Potassium', 'mmol/L', '6.4', 'HH')""", (rid,))
        db.commit()


def test_downtime_view_print_snapshot_and_export(client, app, tmp_path):
    import sqlite3
    from hms.db import migrate
    login(client)
    pid, ipe, _adm = admit_for_test(client, app)
    dt_chart(app, pid, ipe)
    t = token(client, "/er/quick")
    client.post("/er/quick", data={"_csrf": t, "arrival_mode": "Ambulance", "doctor_id": "1", "gender": "Male", "age": "30"})
    name = get_db_val(app, "SELECT full_name FROM patients WHERE id = ?", (pid,))
    page = client.get("/downtime/").get_data(as_text=True)
    for text in (name, "Penicillin", "Anaphylaxis", "Ceftriaxone 1 g", "Cellulitis of limb", "Potassium 6.4 mmol/L HH",
                 "Unknown Male", "ER"):
        assert text in page, text
    er = client.get("/downtime/?station=ER").get_data(as_text=True)
    assert "Unknown Male" in er and name not in er
    pr = client.get("/downtime/print").get_data(as_text=True)
    assert '<html lang="en" dir="ltr">' in pr and "Penicillin" in pr and "data-autoprint" in pr
    r = client.get("/downtime/snapshot")
    snap = r.get_data(as_text=True)
    assert "attachment" in r.headers["Content-Disposition"] and "Penicillin" in snap and "<script" not in snap
    with app.app_context():
        assert {a[0] for a in get_db().execute("SELECT action FROM audit_log WHERE entity = 'downtime'")} >= {"print", "downtime_snapshot"}
    out = app.test_cli_runner().invoke(args=["downtime-export", "--to", str(tmp_path / "snap")])
    assert "Downtime snapshot written" in out.output
    files = list((tmp_path / "snap").glob("downtime-*.html"))
    assert len(files) == 1 and "Penicillin" in files[0].read_text(encoding="utf-8")
    # granted on upgrade to Vitals / EMR users; others don't see it
    make_user(client, app, "dtnurse", ["nursing_triage:view"], "Nurse")
    make_user(client, app, "dtclerk", ["patients:view"])
    con = sqlite3.connect(app.config["DATABASE"])
    con.executescript("DROP TABLE retention_runs; DROP TABLE retention_rules;")
    con.commit()
    con.close()
    with app.app_context():
        migrate()
        migrate()
        privs = {r[0] for r in get_db().execute("""SELECT p.action FROM user_privileges p JOIN users u ON u.id = p.user_id
                                                   WHERE u.username = 'dtnurse' AND p.menu = 'downtime'""")}
        assert get_db().execute("SELECT COUNT(*) FROM retention_rules WHERE active = 0").fetchone()[0] == 4
    assert privs == {"view", "print"}
    relogin(client, "dtnurse")
    assert "Penicillin" in client.get("/downtime/").get_data(as_text=True)
    relogin(client, "dtclerk")
    assert client.get("/downtime/").status_code == 403


def rt_old_patient(app, mrn, **extra):
    with app.app_context():
        db = get_db()
        cols = {"mrn": mrn, "full_name": f"Old {mrn}", "first_name": "Old", "last_name": mrn, "phone": "0500000000",
                "email": "old@example.com", "date_of_birth": "1950-06-15", "gender": "Female", "home_address1": "12 Palm St",
                "kin_first_name": "Kin", "created_at": "2010-03-01 10:00:00", **extra}
        pid = db.execute(f"INSERT INTO patients ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                         list(cols.values())).lastrowid
        db.commit()
        return pid


def rt_rules(client, **over):
    data = {"_csrf": token(client, "/privacy/retention/")}
    for key, period, unit in (("patients", 10, "years"), ("nphies_messages", 10, "years"), ("login_attempts", 365, "days"),
                              ("downtime_files", 7, "days")):
        data.update({f"period_{key}": period, f"unit_{key}": unit, f"basis_{key}": ""})
    data.update(over)
    return client.post("/privacy/retention/rules", data=data, follow_redirects=True).get_data(as_text=True)


def test_retention_dry_run_holds_and_anonymise(client, app):
    import os
    import time
    login(client)
    a = rt_old_patient(app, "OLD-A")
    b = rt_old_patient(app, "OLD-B")
    c = rt_old_patient(app, "OLD-C")
    with app.app_context():
        db = get_db()
        db.execute("""INSERT INTO patient_documents (patient_id, sort, doc_type, doc_value) VALUES (?, 1, 'Passport', 'P1234567')""", (a,))
        db.execute("""INSERT INTO patient_insurance (patient_id, sort, ins_company, ins_policy_number, ins_membership_no)
                      VALUES (?, 1, 'Bupa', 'POL-9', 'MEM-9')""", (a,))
        db.execute("""INSERT INTO bills (bill_no, patient_id, net, paid, status, bill_at)
                      VALUES ('INVOLD1', ?, 100, 0, 'Unpaid', '2010-03-01 10:00:00')""", (c,))
        db.execute("INSERT INTO login_attempts (username, ok, at) VALUES ('ghost', 0, '2020-01-01 00:00:00')")
        db.execute("INSERT INTO login_attempts (username, ok) VALUES ('recent', 0)")
        db.commit()
    page = client.get("/privacy/retention/").get_data(as_text=True)
    assert "rule off" in page and "Placeholder period" in page
    t = token(client, "/privacy/retention/")
    assert "No rule is switched on" in client.post("/privacy/retention/run", data={"_csrf": t},
                                                   follow_redirects=True).get_data(as_text=True)
    assert "Enter the basis" in rt_rules(client, active_patients="1")
    assert "Retention schedule saved" in rt_rules(client, active_patients="1", basis_patients="Hospital policy (test)",
                                                  active_login_attempts="1", basis_login_attempts="NCA ECC (test)",
                                                  period_login_attempts="30")
    hold = client.post("/privacy/retention/hold", data={"_csrf": t, "mrn": "OLD-B", "reason": "Court case 12/2026"},
                       follow_redirects=True).get_data(as_text=True)
    assert "Retention hold placed on OLD-B" in hold
    page = client.get("/privacy/retention/").get_data(as_text=True)
    assert "To anonymise" in page and "Retention hold" in page and "Unpaid bill" in page
    # dry run from the command line changes nothing
    out = app.test_cli_runner().invoke(args=["retention-run"])
    assert "Inactive patients: 1 due (2 kept" in out.output and "Sign-in attempts: 1 due" in out.output
    assert get_db_val(app, "SELECT full_name FROM patients WHERE id = ?", (a,)) == "Old OLD-A"
    r = client.post("/privacy/retention/run", data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    assert "Retention applied" in r
    with app.app_context():
        db = get_db()
        p = db.execute("SELECT * FROM patients WHERE id = ?", (a,)).fetchone()
        assert p["full_name"] == "Anonymised patient" and p["mrn"] == "OLD-A" and p["gender"] == "Female"
        assert p["phone"] is None and p["email"] is None and p["first_name"] is None and p["home_address1"] is None
        assert p["kin_first_name"] is None and p["date_of_birth"] == "1950-01-01" and p["anonymised_at"]
        assert db.execute("SELECT COUNT(*) FROM patient_documents WHERE patient_id = ?", (a,)).fetchone()[0] == 0
        ins = db.execute("SELECT * FROM patient_insurance WHERE patient_id = ?", (a,)).fetchone()
        assert ins["ins_company"] == "Bupa" and ins["ins_policy_number"] is None and ins["ins_membership_no"] is None
        for kept in (b, c):
            assert db.execute("SELECT full_name FROM patients WHERE id = ?", (kept,)).fetchone()[0].startswith("Old")
        assert [r[0] for r in db.execute("SELECT username FROM login_attempts WHERE username IN ('ghost', 'recent')")] == ["recent"]
        assert db.execute("SELECT 1 FROM audit_log WHERE action = 'anonymise' AND entity_id = ?", (a,)).fetchone()
        assert db.execute("SELECT 1 FROM audit_log WHERE action = 'retention_run'").fetchone()
        assert db.execute("SELECT COUNT(*) FROM retention_runs WHERE mode = 'Applied'").fetchone()[0] == 1
    # the anonymised record still opens; a merge refuses it (its identity can't be checked)
    assert client.get(f"/patients/{a}").status_code == 200
    assert client.get(f"/emr/patient/{a}").status_code == 200
    with app.app_context():
        from hms.merge import _patient, problems
        db = get_db()
        assert any("anonymised" in x for x in problems(db, _patient(db, c), _patient(db, a)))
    # released hold: B goes on the next run; A isn't picked again
    rel = client.post(f"/privacy/retention/hold/{b}/release", data={"_csrf": t}, follow_redirects=True).get_data(as_text=True)
    assert "Retention hold released" in rel
    out = app.test_cli_runner().invoke(args=["retention-run", "--apply"])
    assert "Inactive patients: 1 done (1 kept" in out.output
    assert get_db_val(app, "SELECT full_name FROM patients WHERE id = ?", (b,)) == "Anonymised patient"
    # old downtime snapshots are deleted by their rule
    folder = app.config["DOWNTIME_DIR"]
    os.makedirs(folder, exist_ok=True)
    old, new = os.path.join(folder, "downtime-20200101-0000.html"), os.path.join(folder, "downtime-new.html")
    for f in (old, new):
        open(f, "w").write("x")
    os.utime(old, (time.time() - 30 * 86400, time.time() - 30 * 86400))
    rt_rules(client, active_patients="1", basis_patients="Hospital policy (test)", active_downtime_files="1",
             basis_downtime_files="Policy (test)")
    client.post("/privacy/retention/run", data={"_csrf": token(client, "/privacy/retention/")})
    assert not os.path.exists(old) and os.path.exists(new)
    # privileges: the menu is granted by hand
    make_user(client, app, "rtclerk", ["patients:view", "patients:create"])
    relogin(client, "rtclerk")
    assert client.get("/privacy/retention/").status_code == 403


def dr_bundle(app, dest):
    """A recovery bundle written into `dest` (phase 57a); returns its folder."""
    from hms import dr
    with app.app_context():
        folder, _m = dr.make_bundle(str(dest), keep=0)
    return folder


def dr_rehash(folder, rel):
    """Rewrite the manifest entry of one file after a test changed it (a consistent forgery)."""
    import json
    import os
    from hms import dr
    mpath = os.path.join(folder, "manifest.json")
    m = json.load(open(mpath, encoding="utf-8"))
    p = os.path.join(folder, *rel.split("/"))
    m["files"][rel] = {"sha256": dr.sha256(p), "size": os.path.getsize(p)}
    json.dump(m, open(mpath, "w", encoding="utf-8"))


def test_dr_bundle_pull_rejects_tampering_and_keeps_generations(client, app, tmp_path):
    import json
    import os
    import sqlite3
    import shutil
    from datetime import datetime
    from hms import dr
    login(client)
    main, store = tmp_path / "main", tmp_path / "standby"
    run = app.test_cli_runner()
    out = run.invoke(args=["dr-bundle", "--to", str(main)])
    assert out.exit_code == 0 and "Recovery bundle written" in out.output
    first = sorted(os.listdir(main))[0]
    m = json.load(open(main / first / "manifest.json", encoding="utf-8"))
    assert {"app/hms/__init__.py", "app/hms/dr.py", "app/requirements.txt", "data/hms.sqlite", "data/secret_key"} <= set(m["files"])
    assert not any("__pycache__" in f or f.endswith(".pyc") for f in m["files"])
    assert m["secret_key"] == "included" and m["database"]["tables"]["patients"] >= 1 and m["audit"]["rows"] >= 1
    with app.app_context():
        assert tuple(get_db().execute("SELECT ok, source FROM dr_bundles WHERE name = ?", (first,)).fetchone()) == (1, "CLI")
    out = run.invoke(args=["dr-pull", "--from", str(main), "--store", str(store)])
    assert out.exit_code == 0 and f"accepted  {first}" in out.output
    assert "No new bundles" in run.invoke(args=["dr-pull", "--from", str(main), "--store", str(store)]).output
    idx = json.load(open(store / "index.json", encoding="utf-8"))
    assert idx["bundles"][first]["result"] == "ok" and idx["pin"]["key_fp"] == m["key_fp"]
    # changed code, a planted file, a forged key: rejected, the pull fails, the good bundle stays
    bad1 = dr_bundle(app, main)
    with open(os.path.join(bad1, "app", "hms", "dr.py"), "a", encoding="utf-8") as f:
        f.write("\n# planted\n")
    bad2 = dr_bundle(app, main)
    open(os.path.join(bad2, "app", "hms", "evil.py"), "w").write("import os")
    bad3 = dr_bundle(app, main)
    open(os.path.join(bad3, "data", "secret_key"), "w").write("another-key")
    dr_rehash(bad3, "data/secret_key")
    out = run.invoke(args=["dr-pull", "--from", str(main), "--store", str(store)])
    assert out.exit_code == 1
    assert "file changed or damaged: app/hms/dr.py" in out.output
    assert "file not in the manifest: app/hms/evil.py" in out.output
    assert "does not match the manifest's key fingerprint" in out.output
    assert sorted(os.listdir(store / "rejected")) == sorted(os.path.basename(b) for b in (bad1, bad2, bad3))
    assert dr.latest_good(str(store)) == first
    status = run.invoke(args=["dr-status", "--store", str(store)]).output
    assert f"Newest good bundle: {first}" in status and "rejected" in status
    # checks against the previous bundle and the pinned key
    good = str(store / "bundles" / first)
    assert dr.verify_bundle(good)["ok"]
    res = dr.verify_bundle(good, previous={"audit": {"rows": 1, "last_hash": "not-in-this-chain"}})
    assert not res["ok"] and "does not continue the previous backup" in res["errors"][0]
    res = dr.verify_bundle(good, previous={"audit": {"rows": 10 ** 6, "last_hash": ""}})
    assert "shorter than in the previous backup" in res["errors"][0]
    res = dr.verify_bundle(good, previous={"audit": {"rows": 0, "last_hash": ""}, "database": {"tables": {"patients": 1000}}})
    assert res["ok"] and res["suspect"] and res["suspect"][0].startswith("patients:")
    assert "different secret key" in dr.verify_bundle(good, pin="0" * 16)["errors"][0]
    res = dr.verify_bundle(good, previous={"audit": {"rows": 0, "last_hash": ""},
                                           "code": {"hash": "older-code", "commit": m["code"]["commit"]}})
    assert res["ok"] and "code changed without a new version" in res["suspect"][0]
    # the main server stopped making bundles: the pull fails as STALE
    out = run.invoke(args=["dr-pull", "--from", str(main), "--store", str(store), "--max-age", "0.0001"])
    assert out.exit_code == 1 and "STALE" in out.output
    # restore checks the key the standby trusts, also for a bundle named by path
    idx = json.load(open(store / "index.json", encoding="utf-8"))
    pin = idx["pin"]["key_fp"]
    idx["pin"]["key_fp"] = "0" * 16
    json.dump(idx, open(store / "index.json", "w", encoding="utf-8"))
    out = run.invoke(args=["dr-restore", "--into", str(tmp_path / "x"), "--store", str(store), "--bundle", str(main / first)])
    assert out.exit_code != 0 and "different secret key" in out.output and not (tmp_path / "x").exists()
    idx["pin"]["key_fp"] = pin
    json.dump(idx, open(store / "index.json", "w", encoding="utf-8"))
    # a damaged database: integrity / row counts
    broken = tmp_path / "broken"
    shutil.copytree(good, broken)
    con = sqlite3.connect(broken / "data" / "hms.sqlite")
    con.execute("DELETE FROM appointments")
    con.commit()
    con.close()
    dr_rehash(str(broken), "data/hms.sqlite")
    assert any(e.startswith("table appointments has 0 rows") for e in dr.verify_bundle(str(broken))["errors"])
    # a valid later bundle is accepted after the rejected ones; the source is never touched
    later = dr_bundle(app, main)
    out = run.invoke(args=["dr-pull", "--from", str(main), "--store", str(store)])
    assert f"accepted  {os.path.basename(later)}" in out.output and len(os.listdir(main)) == 5
    # generations: newest `keep` good ones plus one per day; never fewer than `keep`
    gen = tmp_path / "gen"
    names = ["hms-dr-20261201-090000", "hms-dr-20261201-100000", "hms-dr-20261210-090000",
             "hms-dr-20261214-080000", "hms-dr-20261214-090000", "hms-dr-20261215-090000"]
    idx = {"bundles": {n: {"result": "ok"} for n in names}}
    idx["bundles"]["hms-dr-20261101-090000"] = {"result": "rejected"}
    for n in idx["bundles"]:
        os.makedirs(gen / ("rejected" if n.endswith("1101-090000") else "bundles") / n)
    removed = dr.prune(str(gen), idx, keep=2, days=10, now=datetime(2026, 12, 15, 12))
    assert sorted(removed) == ["hms-dr-20261101-090000", "hms-dr-20261201-090000", "hms-dr-20261201-100000",
                               "hms-dr-20261214-080000"]
    assert sorted(os.listdir(gen / "bundles")) == ["hms-dr-20261210-090000", "hms-dr-20261214-090000", "hms-dr-20261215-090000"]
    assert dr.prune(str(gen), idx, keep=5, days=0) == []  # fewer than keep: nothing goes


def test_dr_restore_runs_with_banner_and_recovery_page(client, app, tmp_path):
    import os
    from hms import dr, security
    login(client)
    page = client.get("/admin/recovery/").get_data(as_text=True)
    assert "No bundles yet" in page and "None yet" in page
    t = token(client, "/admin/recovery/")
    r = client.post("/admin/recovery/run", data={"_csrf": t}, follow_redirects=True)
    assert "Recovery bundle hms-dr-" in r.get_data(as_text=True)
    with app.app_context():
        row = get_db().execute("SELECT * FROM dr_bundles ORDER BY id DESC").fetchone()
        assert row["ok"] == 1 and row["source"] == "Screen" and row["created_by"] == 1
        assert get_db().execute("SELECT 1 FROM audit_log WHERE action = 'dr_bundle'").fetchone()
    page = client.get("/admin/recovery/").get_data(as_text=True)
    assert row["name"] in page and "h old" in page
    run = app.test_cli_runner()
    store, live = tmp_path / "drs", tmp_path / "live"
    assert run.invoke(args=["dr-pull", "--from", str(tmp_path / "dr")]).exit_code == 0  # default store DR_STORE
    out = run.invoke(args=["dr-restore", "--into", str(live)])
    assert out.exit_code == 0 and f"Restored {row['name']}" in out.output
    for rel in ("hms/__init__.py", "hms/templates/base.html", "requirements.txt", "instance/hms.sqlite",
                "instance/secret_key", "instance/dr_restored.json"):
        assert (live / rel).exists(), rel
    again = run.invoke(args=["dr-restore", "--into", str(live)])
    assert again.exit_code != 0 and "is not empty" in again.output
    out = run.invoke(args=["dr-restore", "--into", str(live), "--bundle", str(store / "bundles" / row["name"]), "--force"])
    assert out.exit_code == 0 and "What was there before is in" in out.output
    assert [d for d in os.listdir(tmp_path) if d.startswith("live.replaced-")]
    # the restored copy runs: audit row, chain intact, banner on every page until dismissed
    inst = live / "instance"
    restored = create_app({"TESTING": True, "DATABASE": str(inst / "hms.sqlite"), "UPLOAD_DIR": str(inst / "uploads"),
                           "SECRET_KEY": (inst / "secret_key").read_text().strip(), "DR_MARKER": str(inst / "dr_restored.json"),
                           "DR_DIR": str(tmp_path / "dr2")})
    with restored.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'dr_restore'").fetchone()[0] == 1
        assert security.verify(db)["ok"]
    create_app({"TESTING": True, "DATABASE": str(inst / "hms.sqlite"), "SECRET_KEY": "test",
                "DR_MARKER": str(inst / "dr_restored.json"), "UPLOAD_DIR": str(inst / "uploads")})
    with restored.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM audit_log WHERE action = 'dr_restore'").fetchone()[0] == 1  # once
    c = restored.test_client()
    login(c)
    p = c.get("/patients/1").get_data(as_text=True)
    assert "running from the backup of" in p and "dr-banner" in p
    rp = c.get("/admin/recovery/").get_data(as_text=True)
    assert "This server was restored from a backup" in rp
    c.post("/admin/recovery/dismiss", data={"_csrf": token(c, "/admin/recovery/")})
    assert "dr-banner" not in c.get("/patients/1").get_data(as_text=True)
    assert dr._read_json(str(inst / "dr_restored.json"))["dismissed_by"]
    # the original server shows no banner; the menu is granted by hand
    assert "dr-banner" not in client.get("/patients/1").get_data(as_text=True)
    make_user(client, app, "drclerk", ["patients:view"])
    relogin(client, "drclerk")
    assert client.get("/admin/recovery/").status_code == 403


def test_sigv4_matches_the_aws_published_example():
    """AWS S3 documentation, 'Signature Calculations for the Authorization Header', example GET Bucket (List Objects)."""
    import hashlib
    from datetime import datetime, timezone
    from hms.offsite import sigv4_headers
    h = sigv4_headers("GET", "https://examplebucket.s3.amazonaws.com/?max-keys=2&prefix=J",
                      {"host": "examplebucket.s3.amazonaws.com"}, hashlib.sha256(b"").hexdigest(),
                      "AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "us-east-1",
                      now=datetime(2013, 5, 24, tzinfo=timezone.utc))
    assert h["authorization"] == ("AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request,"
                                  "SignedHeaders=host;x-amz-content-sha256;x-amz-date,"
                                  "Signature=34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7")


class S3Stub:
    """A local S3-compatible server for tests (phase 57b): checks the signature, Content-MD5 and payload hash of each
    PUT, keeps the objects in order, answers HEAD; `fail` makes every request answer 500."""

    def __init__(self, access_key="AKTEST", secret_key="secret-test-key", region="me-central-1"):
        import base64
        import hashlib
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from hms.offsite import sigv4_headers
        stub = self
        self.objects, self.order, self.headers, self.fail, self.problems = {}, [], {}, False, []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _check(self, body):
                sent = {k.lower(): v for k, v in self.headers.items()}
                signed = sent["authorization"].split("SignedHeaders=")[1].split(",")[0].split(";")
                base = {k: sent[k] for k in signed if k not in ("x-amz-date", "x-amz-content-sha256")}
                from datetime import datetime, timezone
                when = datetime.strptime(sent["x-amz-date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
                url = f"http://{sent['host']}{self.path}"
                want = sigv4_headers(self.command, url, base, sent["x-amz-content-sha256"], access_key, secret_key,
                                     region, now=when)["authorization"]
                if want != sent["authorization"]:
                    stub.problems.append(f"bad signature {self.path}")
                if body is not None:
                    if hashlib.sha256(body).hexdigest() != sent["x-amz-content-sha256"]:
                        stub.problems.append(f"payload hash {self.path}")
                    if base64.b64encode(hashlib.md5(body).digest()).decode() != sent.get("content-md5"):
                        stub.problems.append(f"content-md5 {self.path}")
                return sent

            def do_PUT(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                if stub.fail:
                    self.send_response(500); self.end_headers(); self.wfile.write(b"<Error>down</Error>"); return
                sent = self._check(body)
                stub.objects[self.path], stub.headers[self.path] = body, sent
                stub.order.append(self.path)
                self.send_response(200)
                self.send_header("ETag", '"' + hashlib.md5(body).hexdigest() + '"')
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_HEAD(self):
                if stub.fail or self.path not in stub.objects:
                    self.send_response(404); self.send_header("Content-Length", "0"); self.end_headers(); return
                self._check(None)
                self.send_response(200)
                self.send_header("Content-Length", str(len(stub.objects[self.path])))
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.cfg = {"endpoint": f"http://127.0.0.1:{self.port}", "bucket": "hosp-dr", "region": region,
                    "access_key": access_key, "secret_key": secret_key, "lock_mode": "COMPLIANCE", "lock_days": "30"}

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def test_offsite_copies_to_nas_folder_and_s3_with_retry(client, app, tmp_path):
    import os
    login(client)
    nas = tmp_path / "nas"
    stub = S3Stub()
    try:
        app.config["BACKUP_FOLDERS"] = [str(nas)]
        app.config["BACKUP_S3"] = stub.cfg
        run = app.test_cli_runner()
        out = run.invoke(args=["dr-bundle"])
        assert out.exit_code == 0, out.output
        name = sorted(os.listdir(tmp_path / "dr"))[0]
        assert f"copied    {name} → {nas}" in out.output and "hosp-dr/hayah/" in out.output
        assert (nas / name / "manifest.json").exists() and not list(nas.glob("*.partial"))
        assert stub.problems == []
        prefix = f"/hosp-dr/hayah/{name}/"
        assert stub.order[-1] == prefix + "manifest.json"  # the completion marker goes last
        assert prefix + "data/hms.sqlite" in stub.objects and prefix + "app/hms/dr.py" in stub.objects
        h = stub.headers[prefix + "data/hms.sqlite"]
        assert h["x-amz-server-side-encryption"] == "AES256" and h["x-amz-object-lock-mode"] == "COMPLIANCE"
        assert "x-amz-object-lock-retain-until-date" in h
        assert "up to date" in run.invoke(args=["dr-copy"]).output
        # the NAS copy can be the standby's pull source
        assert "accepted" in run.invoke(args=["dr-pull", "--from", str(nas), "--store", str(tmp_path / "sb")]).output
        # the cloud is down: the run fails, the bundle waits and is never pruned, the next run catches up
        stub.fail = True
        out = run.invoke(args=["dr-bundle", "--keep", "1"])
        assert out.exit_code == 1 and "FAILED" in out.output
        second = sorted(os.listdir(tmp_path / "dr"))[-1]
        out = run.invoke(args=["dr-bundle", "--keep", "1"])
        assert out.exit_code == 1
        assert second in os.listdir(tmp_path / "dr")  # kept: not yet copied everywhere
        page = client.get("/admin/recovery/").get_data(as_text=True)
        assert "Failed" in page and "bundle(s)" in page and "HTTP 500" in page
        stub.fail = False
        out = run.invoke(args=["dr-copy"])
        assert out.exit_code == 0 and f"copied    {second} → " in out.output and stub.problems == []
        page = client.get("/admin/recovery/").get_data(as_text=True)
        assert page.count("Up to date") == 2
        with app.app_context():
            db = get_db()
            assert db.execute("SELECT COUNT(*) FROM dr_copies WHERE ok = 0").fetchone()[0] >= 2
            assert db.execute("SELECT 1 FROM audit_log WHERE action = 'dr_copy'").fetchone()
    finally:
        stub.close()


def test_job_worker_runs_due_jobs_once_with_lease_and_retry(client, app, tmp_path):
    import os
    from datetime import datetime, timedelta
    from hms import jobs
    login(client)
    page = client.get("/admin/jobs/").get_data(as_text=True)
    assert "Never started" in page and "Recovery bundle and off-site copies" in page
    now = datetime.now() + timedelta(seconds=1)
    with app.app_context():
        db = get_db()
        assert {r["key"]: r["every_minutes"] for r in db.execute("SELECT * FROM scheduled_jobs")} == \
            {"dr_bundle": 60, "downtime_export": 60, "hl7_send": 1}
        db.execute("UPDATE scheduled_jobs SET active = 0 WHERE key = 'hl7_send'")
        db.commit()
        db.execute("UPDATE scheduled_jobs SET lease_until = ? WHERE key = 'downtime_export'",
                   (jobs.now_str(now + timedelta(minutes=5)),))  # another worker holds it
        db.commit()
        out = jobs.run_due(db, "w1", now)
        assert [(k, ok) for k, ok, _m in out] == [("dr_bundle", True)]
        assert len(os.listdir(tmp_path / "dr")) == 1
        row = db.execute("SELECT * FROM scheduled_jobs WHERE key = 'dr_bundle'").fetchone()
        assert row["next_run_at"] == jobs.now_str(now + timedelta(minutes=60)) and row["lease_until"] is None
        assert jobs.run_due(db, "w1", now) == []  # nothing due twice
        db.execute("UPDATE scheduled_jobs SET lease_until = NULL WHERE key = 'downtime_export'")
        db.commit()
        assert [k for k, ok, _m in jobs.run_due(db, "w1", now) if ok] == ["downtime_export"]
        assert len(os.listdir(tmp_path / "downtime")) == 1
        # a failing job is retried after 15 minutes and keeps its error
        app.config["BACKUP_FOLDERS"] = [str(tmp_path / "t.sqlite" / "not-a-folder")]
        later = now + timedelta(minutes=61)
        res = {k: (ok, m) for k, ok, m in jobs.run_due(db, "w1", later)}
        assert res["dr_bundle"][0] is False and "copy failed" in res["dr_bundle"][1] and res["downtime_export"][0]
        row = db.execute("SELECT * FROM scheduled_jobs WHERE key = 'dr_bundle'").fetchone()
        assert row["last_ok"] == 0 and row["next_run_at"] == jobs.now_str(later + timedelta(minutes=15))
        app.config["BACKUP_FOLDERS"] = []
        assert db.execute("SELECT COUNT(*) FROM job_runs").fetchone()[0] == 4
    # the worker command, once
    with app.app_context():
        get_db().execute("UPDATE scheduled_jobs SET next_run_at = '2000-01-01 00:00:00'")
        get_db().commit()
    out = app.test_cli_runner().invoke(args=["worker", "--once"])
    assert out.exit_code == 0 and "dr_bundle: ok" in out.output and "downtime_export: ok" in out.output
    page = client.get("/admin/jobs/").get_data(as_text=True)
    assert "Running" in page and "OK" in page
    # schedule: validation, switching off, run now
    t = token(client, "/admin/jobs/")
    r = client.post("/admin/jobs/save", data={"_csrf": t, "every_dr_bundle": "0", "active_dr_bundle": "1",
                                              "every_downtime_export": "60", "active_downtime_export": "1",
                                              "every_hl7_send": "1"}, follow_redirects=True)
    assert "between 1 minute and 7 days" in r.get_data(as_text=True)
    client.post("/admin/jobs/save", data={"_csrf": t, "every_dr_bundle": "30", "active_dr_bundle": "1",
                                          "every_downtime_export": "60", "every_hl7_send": "1"})
    with app.app_context():
        rows = {r["key"]: (r["every_minutes"], r["active"]) for r in get_db().execute("SELECT * FROM scheduled_jobs")}
    assert rows == {"dr_bundle": (30, 1), "downtime_export": (60, 0), "hl7_send": (1, 0)}
    assert "every 0.5 h" in client.get("/admin/recovery/").get_data(as_text=True)
    r = client.post("/admin/jobs/downtime_export/run", data={"_csrf": t}, follow_redirects=True)
    assert "Downtime sheet: downtime-" in r.get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT source FROM job_runs ORDER BY id DESC").fetchone()[0] == "Screen"
    make_user(client, app, "jobclerk", ["patients:view"])
    relogin(client, "jobclerk")
    assert client.get("/admin/jobs/").status_code == 403


class MLLPStub:
    """An integration engine for tests (phase 57c): receives MLLP frames, keeps them, answers with `mode`
    (AA, AE, AR, or 'drop' to close without an answer)."""

    def __init__(self):
        import socket
        import threading
        self.mode, self.received = "AA", []
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self.alive = True
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while self.alive:
            try:
                conn, _a = self.sock.accept()
            except OSError:
                return
            with conn:
                buf = b""
                while not buf.endswith(b"\x1c\r"):
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
                msg = buf.strip(b"\x0b\x1c\r").decode("utf-8")
                self.received.append(msg)
                if self.mode == "drop":
                    continue
                ctl = msg.split("\r")[0].split("|")[9]
                ack = f"MSH|^~\\&|MIRTH|LAB|HAYAH|HAYAH|20261215||ACK|A{ctl}|P|2.5.1\rMSA|{self.mode}|{ctl}|test answer\r"
                conn.sendall(b"\x0b" + ack.encode() + b"\x1c\r")

    def close(self):
        self.alive = False
        self.sock.close()


def test_hl7_events_outbox_mllp_ack_order_and_retry(client, app):
    from datetime import datetime, timedelta
    from hms import hl7
    login(client)
    assert hl7.esc("a|b^c&d~e\\f") == "a\\F\\b\\S\\c\\T\\d\\R\\e\\E\\f"
    # no channel: nothing is queued
    t = token(client, "/patients/new")
    client.post("/patients/new", data={"_csrf": t, **BASIC, "first_name": "Nochan", "last_name": "Person"})
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM hl7_messages").fetchone()[0] == 0
    stub = MLLPStub()
    try:
        app.config["HL7_CHANNELS"] = [{"name": "mirth", "host": "127.0.0.1", "port": stub.port, "events": ["ADT", "ORM"],
                                       "receiving_app": "MIRTH", "receiving_facility": "LAB", "timeout": 5}]
        client.post("/patients/new", data={"_csrf": t, **BASIC, "first_name": "Hl7", "last_name": "Person|Pipe"})
        pid, ipe, adm = admit_for_test(client, app)
        with app.app_context():
            db = get_db()
            lab = db.execute("SELECT id FROM services WHERE category_id IN (SELECT id FROM service_categories WHERE name = 'Laboratory') LIMIT 1").fetchone()[0]
        order_services(client, pid, ipe, [str(lab)])
        with app.app_context():
            db = get_db()
            rows = db.execute("SELECT * FROM hl7_messages ORDER BY id").fetchall()
            assert [r["msg_type"] for r in rows] == ["ADT^A28", "ADT^A04", "ADT^A01", "ORM^O01"]
            assert all(r["status"] == "Pending" for r in rows)
            a28 = rows[0]["payload"]
            assert a28.startswith("MSH|^~\\&|HAYAH|HAYAH|MIRTH|LAB|") and "ADT^A28^ADT_A05" in a28
            assert "Person\\F\\Pipe^Hl7" in a28  # escaped name
            a01 = rows[2]["payload"].split("\r")
            pv1 = next(x for x in a01 if x.startswith("PV1")).split("|")
            assert pv1[2] == "I" and ("M-01" in pv1[3] or "F-01" in pv1[3]) and pv1[19]
            orm = rows[3]["payload"]
            assert "ORC|NW|" in orm and "OBR|1|" in orm
            # the engine accepts everything
            out = hl7.send_pending(db)
            assert out == {"sent": 4, "error": 0, "failed": 0}
            assert [m.split("\r")[0].split("|")[8] for m in stub.received] == \
                ["ADT^A28^ADT_A05", "ADT^A04^ADT_A01", "ADT^A01^ADT_A01", "ORM^O01^ORM_O01"]
            assert {r["status"] for r in db.execute("SELECT status FROM hl7_messages")} == {"Sent"}
            # an application error holds the channel (order matters) and is retried with backoff
            hl7.emit(db, "A31", pid)
            hl7.emit(db, "A02", admission_id=adm["id"])
            db.commit()
            stub.mode = "AE"
            assert hl7.send_pending(db) == {"sent": 0, "error": 1, "failed": 0}
            st = [r["status"] for r in db.execute("SELECT status FROM hl7_messages ORDER BY id DESC LIMIT 2")]
            assert st == ["Pending", "Error"]
            stub.mode = "AA"
            assert hl7.send_pending(db)["sent"] == 0  # not due yet
            assert hl7.send_pending(db, now=datetime.now() + timedelta(minutes=3))["sent"] == 2
            # the engine is down: Error; a rejection: Failed, which doesn't hold the channel
            stub.mode = "drop"
            hl7.emit(db, "A31", pid)
            db.commit()
            assert hl7.send_pending(db)["error"] == 1
            stub.mode = "AR"
            hl7.emit(db, "A31", pid)
            db.commit()
            later = datetime.now() + timedelta(hours=2)
            assert hl7.send_pending(db, now=later) == {"sent": 0, "error": 0, "failed": 2}
            failed = db.execute("SELECT id FROM hl7_messages WHERE status = 'Failed' ORDER BY id").fetchall()
            mid = failed[0]["id"]
        # the page, a message, send again, skip
        page = client.get("/admin/hl7/").get_data(as_text=True)
        assert "mirth" in page and "127.0.0.1" in page and "ORM^O01" in page
        assert "ADT^A31" in client.get("/admin/hl7/?status=Failed").get_data(as_text=True)
        v = client.get(f"/admin/hl7/{mid}").get_data(as_text=True)
        assert "PID|1||" in v and "Send again" in v
        tk = token(client, f"/admin/hl7/{mid}")
        client.post(f"/admin/hl7/{mid}/resend", data={"_csrf": tk})
        r = client.post(f"/admin/hl7/{failed[1]['id']}/skip", data={"_csrf": tk, "reason": ""}, follow_redirects=True)
        assert "Enter why" in r.get_data(as_text=True)
        client.post(f"/admin/hl7/{failed[1]['id']}/skip", data={"_csrf": tk, "reason": "Entered in the LIS by hand"})
        stub.mode = "AA"
        with app.app_context():
            db = get_db()
            assert hl7.send_pending(db)["sent"] == 1
            st = {r["id"]: r["status"] for r in db.execute("SELECT id, status FROM hl7_messages")}
            assert st[mid] == "Sent" and st[failed[1]["id"]] == "Skipped"
            acts = {r[0] for r in db.execute("SELECT action FROM audit_log WHERE entity = 'hl7_message'")}
            assert {"view", "hl7_resend", "hl7_skip"} <= acts
            # the worker job sends what is due
            from hms import jobs
            hl7.emit(db, "A31", pid)
            db.commit()
            db.execute("UPDATE scheduled_jobs SET active = 0 WHERE key != 'hl7_send'")
            db.execute("UPDATE scheduled_jobs SET next_run_at = '2000-01-01 00:00:00'")
            db.commit()
            res = jobs.run_due(db, "w")
            assert res == [("hl7_send", True, "sent 1, to retry 0, failed 0")]
    finally:
        stub.close()
    make_user(client, app, "hl7clerk", ["patients:view"])
    relogin(client, "hl7clerk")
    assert client.get("/admin/hl7/").status_code == 403


def test_blood_bank_masters_isbt_questions_subquestions_and_bag_store_link(client, app):
    login(client)
    # Blood Bank sub-store seeded & toggleable in Master -> Stores & Taxes
    stores_page = client.get("/master/inventory/stores").get_data(as_text=True)
    assert "Blood Bank Sub-Store" in stores_page and "Blood bank" in stores_page
    t = token(client, "/master/inventory/stores")
    r = client.post("/master/inventory/stores", data={
        "_csrf": t, "name": "Backup BB Store", "code": "BBS2", "store_type": "Sub",
        "main_store_id": "2", "is_blood_bank": "1", "active": "1",
    }, follow_redirects=True)
    assert "Backup BB Store saved." in r.get_data(as_text=True)

    # Create a Blood bag item in Item Master and stock it into the Blood Bank sub-store
    t = token(client, "/master/drugs/items")
    r = client.post("/master/drugs/items", data={
        "_csrf": t, "code": "BAG-QUAD", "brand_name": "Quadruple Bag 450 mL",
        "item_type": "Blood bag", "uom": "Piece", "pack": "Each", "price": "0", "active": "1", "track_expiry": "1",
    }, follow_redirects=True)
    assert "Quadruple Bag 450 mL" in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        bb_store = db.execute("SELECT id FROM inv_stores WHERE code = 'BBSTORE'").fetchone()["id"]
        bag_item = db.execute("SELECT id FROM drug_items WHERE code = 'BAG-QUAD'").fetchone()["id"]
    t = token(client, "/stock/entries/new")
    client.post("/stock/entries/new", data={
        "_csrf": t, "store_id": bb_store, "item_id": [str(bag_item)], "batch_no": ["LOT-BB1"],
        "expiry_date": ["2028-12-31"], "qty": ["12"], "cost_rate": ["25"], "sale_price": ["0"],
    })

    # ISBT Product Master
    t = token(client, "/master/blood-bank/products")
    r = client.post("/master/blood-bank/products", data={
        "_csrf": t, "product_code": "E0312X", "name": "Whole Blood Leukoreduced", "name_ar": "دم كامل مفلتر",
        "category": "Whole Blood", "is_whole_blood": "1", "shelf_life_days": "35", "shelf_life_hours": "0",
        "temp_min": "2.0", "temp_max": "6.0", "default_volume_ml": "450", "sort_order": "60", "active": "1",
    }, follow_redirects=True)
    assert "ISBT product E0312X saved." in r.get_data(as_text=True)
    with app.app_context():
        prod_id = get_db().execute("SELECT id FROM bb_isbt_products WHERE product_code = 'E0312X'").fetchone()["id"]

    # Main question + conditional sub-question + temporary deferral
    t = token(client, f"/master/blood-bank/questions?product_id={prod_id}")
    client.post("/master/blood-bank/questions", data={
        "_csrf": t, "isbt_product_id": str(prod_id), "question_text": "Any recent travel?",
        "answer_type": "Yes/No", "deferral_type": "None", "required": "1", "sort_order": "10", "active": "1",
    })
    with app.app_context():
        parent_id = get_db().execute("SELECT id FROM bb_questions WHERE isbt_product_id = ? AND parent_question_id IS NULL",
                                     (prod_id,)).fetchone()["id"]
    r = client.post("/master/blood-bank/questions", data={
        "_csrf": t, "isbt_product_id": str(prod_id), "parent_question_id": str(parent_id), "trigger_answer": "Yes",
        "question_text": "Travel to Yellow Fever zone?", "answer_type": "Yes/No",
        "deferral_type": "Temporary", "deferral_answer": "Yes", "deferral_days": "90",
        "deferral_reason": "Yellow fever exposure", "required": "1", "sort_order": "11", "active": "1",
    }, follow_redirects=True)
    assert "Question saved." in r.get_data(as_text=True)
    assert "If Yes:" in r.get_data(as_text=True)

    # Link empty blood bag to store item and ISBT product; shows BB sub-store stock
    t = token(client, "/master/blood-bank/bags")
    r = client.post("/master/blood-bank/bags", data={
        "_csrf": t, "name": "Quad Bag Leukoreduced", "bag_system": "Quadruple",
        "item_id": str(bag_item), "isbt_product_id": str(prod_id), "volume_ml": "450",
        "anticoagulant": "CPD/SAGM", "active": "1",
    }, follow_redirects=True)
    page = r.get_data(as_text=True)
    assert "Blood bag Quad Bag Leukoreduced saved." in page and "12" in page


def test_blood_bank_donor_screening_equestionnaire_blocking_and_exam(client, app):
    login(client)
    # Invalid Saudi National ID refused
    t = token(client, "/blood-bank/donors/new")
    r = client.post("/blood-bank/donors/new", data={
        "_csrf": t, "id_type": "Saudi National ID", "id_number": "1000000001", "full_name": "Bad Check Digit",
        "gender": "Male", "date_of_birth": "1995-05-10", "phone": "0500000001",
    }, follow_redirects=True)
    assert "check digit" in r.get_data(as_text=True)

    # Valid Saudi National ID (1000000008 passes Luhn check)
    r = client.post("/blood-bank/donors/new", data={
        "_csrf": t, "id_type": "Saudi National ID", "id_number": "1000000008", "full_name": "Tariq Al-Harbi",
        "full_name_ar": "طارق الحربي", "gender": "Male", "date_of_birth": "1992-03-14", "phone": "0551112233",
        "blood_group": "O+", "donor_type": "Voluntary",
    }, follow_redirects=True)
    assert "registered." in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        d1 = db.execute("SELECT id FROM bb_donors WHERE id_number = '1000000008'").fetchone()["id"]
        wb = db.execute("SELECT id FROM bb_isbt_products WHERE product_code = 'E0312'").fetchone()["id"]
        qs = {row["question_text"]: row["id"] for row in db.execute(
            "SELECT id, question_text FROM bb_questions WHERE isbt_product_id = ?", (wb,))}

    # Start screening and generate public e-Questionnaire link
    t = token(client, f"/blood-bank/donors/{d1}")
    client.post(f"/blood-bank/donors/{d1}/screen", data={"_csrf": t, "isbt_product_id": str(wb)})
    with app.app_context():
        don1 = get_db().execute("SELECT id FROM bb_donations WHERE donor_id = ? ORDER BY id DESC LIMIT 1", (d1,)).fetchone()["id"]
    t = token(client, f"/blood-bank/donors/donation/{don1}")
    r = client.post(f"/blood-bank/donors/donation/{don1}/eq-link", data={"_csrf": t}, follow_redirects=True)
    assert "e-Questionnaire link generated." in r.get_data(as_text=True)
    with app.app_context():
        tok = get_db().execute("SELECT token FROM bb_questionnaire_links WHERE donation_id = ?", (don1,)).fetchone()["token"]

    # Unauthenticated donor accesses public link; no donor PII exposed; bad token returns 404
    pub = app.test_client()
    assert pub.get("/blood-bank/eq/does-not-exist").status_code == 404
    eq_page = pub.get(f"/blood-bank/eq/{tok}").get_data(as_text=True)
    assert "Blood Donor e-Questionnaire" in eq_page and "1000000008" not in eq_page and "0551112233" not in eq_page

    # Donor submits e-Questionnaire with Yellow Fever sub-question = Yes (90-day temp deferral)
    t_pub = token(pub, f"/blood-bank/eq/{tok}")
    r = pub.post(f"/blood-bank/eq/{tok}", data={
        "_csrf": t_pub,
        f"q_{qs['Are you feeling well and healthy today?']}": "Yes",
        f"q_{qs['Have you ever tested positive for HIV, Hepatitis B, or Hepatitis C?']}": "No",
        f"q_{qs['Have you been diagnosed with or exposed to Yellow Fever or Malaria recently?']}": "Yes",
        f"q_{qs['Diagnosed with Yellow Fever in the last 3 months?']}": "Yes",
        f"q_{qs['Travel to a malaria-endemic area or malaria treatment in the last 12 months?']}": "No",
        f"q_{qs['Are you currently taking any medications or antibiotics?']}": "No",
        "pdpl_consent": "1",
    })
    assert r.status_code == 200 and "submitted for verification" in r.get_data(as_text=True)
    assert pub.get(f"/blood-bank/eq/{tok}").status_code == 404  # single-use token

    # Verify questionnaire -> defer (temporary 90-day block applied to donor)
    t = token(client, f"/blood-bank/donors/donation/{don1}")
    r = client.post(f"/blood-bank/donors/donation/{don1}/verify", data={
        "_csrf": t, "decision": "defer", "deferral_type": "Temporary", "deferral_days": "90",
        "deferral_reason": "Yellow fever diagnosis (3-month temporary deferral)",
    }, follow_redirects=True)
    assert "Donor deferred" in r.get_data(as_text=True)
    with app.app_context():
        d_row = get_db().execute("SELECT status, blocked_until FROM bb_donors WHERE id = ?", (d1,)).fetchone()
        assert d_row["status"] == "Temporary block" and d_row["blocked_until"] is not None

    # Blocked donor cannot start a new screening until unblocked
    t = token(client, f"/blood-bank/donors/{d1}")
    r = client.post(f"/blood-bank/donors/{d1}/screen", data={"_csrf": t, "isbt_product_id": str(wb)}, follow_redirects=True)
    assert "temporarily blocked" in r.get_data(as_text=True)
    client.post(f"/blood-bank/donors/{d1}/unblock", data={"_csrf": t, "reason": "Verified travel error"})

    # Second screening: manual questionnaire with HIV positive -> cannot pass, permanent block applied
    client.post(f"/blood-bank/donors/{d1}/screen", data={"_csrf": t, "isbt_product_id": str(wb)})
    with app.app_context():
        don2 = get_db().execute("SELECT id FROM bb_donations WHERE donor_id = ? ORDER BY id DESC LIMIT 1", (d1,)).fetchone()["id"]
    t = token(client, f"/blood-bank/donors/donation/{don2}/questionnaire")
    client.post(f"/blood-bank/donors/donation/{don2}/questionnaire", data={
        "_csrf": t,
        f"q_{qs['Are you feeling well and healthy today?']}": "Yes",
        f"q_{qs['Have you ever tested positive for HIV, Hepatitis B, or Hepatitis C?']}": "Yes",
        f"q_{qs['Specify test or diagnosis details']}": "HIV positive test",
        f"q_{qs['Have you been diagnosed with or exposed to Yellow Fever or Malaria recently?']}": "No",
        f"q_{qs['Are you currently taking any medications or antibiotics?']}": "No",
        "pdpl_consent": "1",
    })
    t = token(client, f"/blood-bank/donors/donation/{don2}")
    r = client.post(f"/blood-bank/donors/donation/{don2}/verify", data={"_csrf": t, "decision": "pass"}, follow_redirects=True)
    assert "Permanent deferral rule triggered" in r.get_data(as_text=True)
    client.post(f"/blood-bank/donors/donation/{don2}/verify", data={
        "_csrf": t, "decision": "defer", "deferral_type": "Permanent", "deferral_reason": "Reactive TTI history (HIV / HBV / HCV)",
    })
    with app.app_context():
        assert get_db().execute("SELECT status FROM bb_donors WHERE id = ?", (d1,)).fetchone()["status"] == "Permanent block"

    # Female donor passes questionnaire, fails physical exam (Hb 11.8 < 12.5 g/dL) -> auto-deferred; then male donor passes
    t = token(client, "/blood-bank/donors/new")
    client.post("/blood-bank/donors/new", data={
        "_csrf": t, "id_type": "Passport", "id_number": "P998877", "full_name": "Sara Al-Qahtani",
        "gender": "Female", "date_of_birth": "1996-07-01", "phone": "0552223344", "blood_group": "A+",
    })
    client.post("/blood-bank/donors/new", data={
        "_csrf": t, "id_type": "Passport", "id_number": "P998878", "full_name": "Omar Al-Ghamdi",
        "gender": "Male", "date_of_birth": "1990-01-20", "phone": "0553334455", "blood_group": "O+",
    })
    with app.app_context():
        db = get_db()
        df_id = db.execute("SELECT id FROM bb_donors WHERE id_number = 'P998877'").fetchone()["id"]
        dm_id = db.execute("SELECT id FROM bb_donors WHERE id_number = 'P998878'").fetchone()["id"]
    for did_x, hb_val, exp_status in ((df_id, "11.8", "Deferred"), (dm_id, "14.2", "Exam passed")):
        t = token(client, f"/blood-bank/donors/{did_x}")
        client.post(f"/blood-bank/donors/{did_x}/screen", data={"_csrf": t, "isbt_product_id": str(wb)})
        with app.app_context():
            eid_x = get_db().execute("SELECT id FROM bb_donations WHERE donor_id = ? ORDER BY id DESC LIMIT 1", (did_x,)).fetchone()["id"]
        t = token(client, f"/blood-bank/donors/donation/{eid_x}/questionnaire")
        client.post(f"/blood-bank/donors/donation/{eid_x}/questionnaire", data={
            "_csrf": t,
            f"q_{qs['Are you feeling well and healthy today?']}": "Yes",
            f"q_{qs['Have you ever tested positive for HIV, Hepatitis B, or Hepatitis C?']}": "No",
            f"q_{qs['Have you been diagnosed with or exposed to Yellow Fever or Malaria recently?']}": "No",
            f"q_{qs['Are you currently taking any medications or antibiotics?']}": "No",
            "pdpl_consent": "1",
        })
        t = token(client, f"/blood-bank/donors/donation/{eid_x}")
        client.post(f"/blood-bank/donors/donation/{eid_x}/verify", data={"_csrf": t, "decision": "pass"})
        t = token(client, f"/blood-bank/donors/donation/{eid_x}/exam")
        client.post(f"/blood-bank/donors/donation/{eid_x}/exam", data={
            "_csrf": t, "bp_systolic": "120", "bp_diastolic": "78", "pulse": "74", "temperature": "36.7",
            "weight_kg": "68", "hemoglobin": hb_val, "hematocrit": "42", "arm_inspection": "Clear",
        })
        with app.app_context():
            assert get_db().execute("SELECT status FROM bb_donations WHERE id = ?", (eid_x,)).fetchone()["status"] == exp_status


def test_blood_bank_58a_access_migration_and_arabic(client, app, tmp_path):
    login(client)
    make_user(client, app, "bbnurse", ["bb_donors:view", "bb_donors:create", "bb_donors:edit"])
    relogin(client, "bbnurse")
    assert client.get("/blood-bank/donors/").status_code == 200
    assert client.get("/master/blood-bank/products").status_code == 403
    # verify requires bb_donors:verify
    t = token(client, "/blood-bank/donors/new")
    assert client.post("/blood-bank/donors/donation/1/verify", data={"_csrf": t, "decision": "pass"}).status_code == 403

    # Arabic check for all Blood Bank master & donor screens
    relogin(client, "admin", "admin-pass-123")
    arabic_pages_keep_english_values(app, client, {"bbmaster", "bbdonor"}, 4)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET language = 'en' WHERE username = 'admin'")
        db.commit()

    # Migration on an old-shape database without Blood Bank tables / inv_stores.is_blood_bank
    old_db = tmp_path / "old_bb.sqlite"
    import sqlite3
    conn = sqlite3.connect(old_db)
    conn.executescript("""
        CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE, full_name TEXT NOT NULL,
                            password_hash TEXT, role TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
                            created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')));
        CREATE TABLE user_privileges (user_id INTEGER NOT NULL, menu TEXT NOT NULL, action TEXT NOT NULL,
                                      PRIMARY KEY (user_id, menu, action));
        CREATE TABLE inv_stores (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, code TEXT,
                                 store_type TEXT NOT NULL DEFAULT 'Sub', is_pharmacy INTEGER NOT NULL DEFAULT 0,
                                 department_id INTEGER, active INTEGER NOT NULL DEFAULT 1);
        INSERT INTO users (id, username, full_name, role) VALUES (1, 'admin', 'Admin', 'admin');
        INSERT INTO users (id, username, full_name, role) VALUES (2, 'svc', 'Service Mgr', 'receptionist');
        INSERT INTO user_privileges VALUES (2, 'services', 'view'), (2, 'services', 'edit');
    """)
    conn.commit()
    conn.close()
    migrated_app = create_app({"TESTING": True, "DATABASE": str(old_db)})
    with migrated_app.app_context():
        db = get_db()
        cols = {r["name"] for r in db.execute("PRAGMA table_info(inv_stores)")}
        assert "is_blood_bank" in cols
        assert db.execute("SELECT COUNT(*) FROM bb_isbt_products").fetchone()[0] >= 5
        assert db.execute("SELECT COUNT(*) FROM bb_questions").fetchone()[0] >= 5
        assert db.execute("SELECT COUNT(*) FROM bb_bag_types").fetchone()[0] >= 1
        privs = {(r["menu"], r["action"]) for r in db.execute("SELECT menu, action FROM user_privileges WHERE user_id = 2")}
        assert ("bb_master", "view") in privs and ("bb_master", "edit") in privs
        assert ("bb_donors", "view") not in privs


def test_blood_bank_questionnaire_choice_yesno_validation_and_permanent_deferral_lock(client, app):
    login(client)
    # Add a Choice question with a Temporary deferral rule onto Whole Blood (E0312)
    with app.app_context():
        db = get_db()
        wb = db.execute("SELECT id FROM bb_isbt_products WHERE product_code = 'E0312'").fetchone()["id"]
    t = token(client, f"/master/blood-bank/questions?product_id={wb}")
    r = client.post("/master/blood-bank/questions", data={
        "_csrf": t, "isbt_product_id": str(wb), "question_text": "Recent dental or surgical procedure?",
        "answer_type": "Choice", "choices": "None|Cleaning|Extraction",
        "deferral_type": "Temporary", "deferral_answer": "Extraction", "deferral_days": "7",
        "deferral_reason": "Recent tooth extraction", "required": "1", "sort_order": "50", "active": "1",
    }, follow_redirects=True)
    assert "Question saved." in r.get_data(as_text=True)

    # Register donor and start screening + generate public e-Questionnaire link
    t = token(client, "/blood-bank/donors/new")
    client.post("/blood-bank/donors/new", data={
        "_csrf": t, "id_type": "Passport", "id_number": "P774411", "full_name": "Nasser Al-Otaibi",
        "gender": "Male", "date_of_birth": "1991-06-15", "phone": "0557778899", "blood_group": "B+",
    })
    with app.app_context():
        db = get_db()
        did = db.execute("SELECT id FROM bb_donors WHERE id_number = 'P774411'").fetchone()["id"]
        qs = {row["question_text"]: row["id"] for row in db.execute(
            "SELECT id, question_text FROM bb_questions WHERE isbt_product_id = ?", (wb,))}
    t = token(client, f"/blood-bank/donors/{did}")
    client.post(f"/blood-bank/donors/{did}/screen", data={"_csrf": t, "isbt_product_id": str(wb)})
    with app.app_context():
        eid = get_db().execute("SELECT id FROM bb_donations WHERE donor_id = ? ORDER BY id DESC LIMIT 1", (did,)).fetchone()["id"]
    t = token(client, f"/blood-bank/donors/donation/{eid}")
    client.post(f"/blood-bank/donors/donation/{eid}/eq-link", data={"_csrf": t})
    with app.app_context():
        tok = get_db().execute("SELECT token FROM bb_questionnaire_links WHERE donation_id = ?", (eid,)).fetchone()["token"]

    pub = app.test_client()
    t_pub = token(pub, f"/blood-bank/eq/{tok}")
    base_answers = {
        "_csrf": t_pub,
        f"q_{qs['Are you feeling well and healthy today?']}": "Yes",
        f"q_{qs['Have you ever tested positive for HIV, Hepatitis B, or Hepatitis C?']}": "No",
        f"q_{qs['Have you been diagnosed with or exposed to Yellow Fever or Malaria recently?']}": "No",
        f"q_{qs['Are you currently taking any medications or antibiotics?']}": "No",
        f"q_{qs['Recent dental or surgical procedure?']}": "None",
        "pdpl_consent": "1",
    }

    # 1. Public e-Questionnaire must reject arbitrary text on Yes/No questions (cannot bypass deferral rules)
    bad_yesno = {**base_answers, f"q_{qs['Have you ever tested positive for HIV, Hepatitis B, or Hepatitis C?']}": "Maybe"}
    r = pub.post(f"/blood-bank/eq/{tok}", data=bad_yesno)
    assert r.status_code == 200 and "Choose a valid answer for:" in r.get_data(as_text=True)

    # 2. Public e-Questionnaire must reject arbitrary text on Choice questions
    bad_choice = {**base_answers, f"q_{qs['Recent dental or surgical procedure?']}": "Other procedure"}
    r = pub.post(f"/blood-bank/eq/{tok}", data=bad_choice)
    assert r.status_code == 200 and "Choose a valid answer for:" in r.get_data(as_text=True)

    # 3. Sub-question Yes/No validation must also reject invalid values
    bad_sub = {
        **base_answers,
        f"q_{qs['Have you been diagnosed with or exposed to Yellow Fever or Malaria recently?']}": "Yes",
        f"q_{qs['Diagnosed with Yellow Fever in the last 3 months?']}": "Bypass",
        f"q_{qs['Travel to a malaria-endemic area or malaria treatment in the last 12 months?']}": "No",
    }
    r = pub.post(f"/blood-bank/eq/{tok}", data=bad_sub)
    assert r.status_code == 200 and "Choose a valid answer for:" in r.get_data(as_text=True)

    # Nothing saved and token remains usable after rejected attempts
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status FROM bb_donations WHERE id = ?", (eid,)).fetchone()["status"] == "Questionnaire sent"
        assert db.execute("SELECT COUNT(*) FROM bb_questionnaires WHERE donation_id = ?", (eid,)).fetchone()[0] == 0
        assert db.execute("SELECT used_at FROM bb_questionnaire_links WHERE token = ?", (tok,)).fetchone()["used_at"] is None

    # Staff manual fill endpoint also enforces Choice / Yes/No validation
    t_man = token(client, f"/blood-bank/donors/donation/{eid}/questionnaire")
    r = client.post(f"/blood-bank/donors/donation/{eid}/questionnaire", data={
        **base_answers, "_csrf": t_man, f"q_{qs['Recent dental or surgical procedure?']}": "Invalid",
    })
    assert r.status_code == 200 and "Choose a valid answer for:" in r.get_data(as_text=True)

    # 4. Valid submission with Permanent deferral trigger (HIV/HBV/HCV = Yes)
    perm_answers = {**base_answers, f"q_{qs['Have you ever tested positive for HIV, Hepatitis B, or Hepatitis C?']}": "Yes"}
    r = pub.post(f"/blood-bank/eq/{tok}", data=perm_answers)
    assert r.status_code == 200 and "submitted for verification" in r.get_data(as_text=True)

    # Donation view hides Temporary deferral option and Verify & pass when Permanent rule is triggered
    view_html = client.get(f"/blood-bank/donors/donation/{eid}").get_data(as_text=True)
    assert 'value="Temporary"' not in view_html and 'value="pass"' not in view_html

    # 5. Verifier cannot downgrade a Permanent questionnaire flag to Temporary
    t_ver = token(client, f"/blood-bank/donors/donation/{eid}")
    r = client.post(f"/blood-bank/donors/donation/{eid}/verify", data={
        "_csrf": t_ver, "decision": "defer", "deferral_type": "Temporary",
        "deferral_days": "7", "deferral_reason": "Attempted downgrade",
    }, follow_redirects=True)
    assert "cannot downgrade to temporary deferral" in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status FROM bb_donations WHERE id = ?", (eid,)).fetchone()["status"] == "Questionnaire filled"
        assert db.execute("SELECT status FROM bb_donors WHERE id = ?", (did,)).fetchone()["status"] == "Eligible"
        assert db.execute("SELECT COUNT(*) FROM bb_donor_blocks WHERE donor_id = ?", (did,)).fetchone()[0] == 0

    # Permanent deferral succeeds and permanently blocks the donor
    r = client.post(f"/blood-bank/donors/donation/{eid}/verify", data={
        "_csrf": t_ver, "decision": "defer", "deferral_type": "Permanent",
    }, follow_redirects=True)
    assert "Donor deferred (permanent)" in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status, deferral_type FROM bb_donations WHERE id = ?", (eid,)).fetchone()["deferral_type"] == "Permanent"
        assert db.execute("SELECT status FROM bb_donors WHERE id = ?", (did,)).fetchone()["status"] == "Permanent block"


def test_blood_bank_bridges_status_cancel_patient_shortcut_and_retention(client, app):
    login(client)
    # 1. Patient -> Donor shortcut, document pre-fill, and direct link once registered
    t = token(client, "/patients/new")
    import json as _json
    client.post("/patients/new", data={
        "_csrf": t, **BASIC, "first_name": "Kareem", "last_name": "Saleh",
        "phone": "0554443322", "documents_json": _json.dumps([{"doc_type": "Passport", "doc_value": "P551122"}]),
    })
    with app.app_context():
        db = get_db()
        pid = db.execute("SELECT id FROM patients WHERE first_name = 'Kareem' AND last_name = 'Saleh'").fetchone()["id"]
        wb = db.execute("SELECT id FROM bb_isbt_products WHERE product_code = 'E0312'").fetchone()["id"]

    pat_html = client.get(f"/patients/{pid}").get_data(as_text=True)
    assert f"/blood-bank/donors/new?patient_id={pid}" in pat_html and "Register as blood donor" in pat_html

    donor_form = client.get(f"/blood-bank/donors/new?patient_id={pid}").get_data(as_text=True)
    assert "Kareem Saleh" in donor_form and 'value="P551122"' in donor_form and '<option value="Passport" selected>' in donor_form

    t = token(client, "/blood-bank/donors/new")
    r = client.post("/blood-bank/donors/new", data={
        "_csrf": t, "patient_id": str(pid), "id_type": "Passport", "id_number": "P551122",
        "full_name": "Kareem Saleh", "gender": "Male", "date_of_birth": "1990-01-01",
        "phone": "0554443322", "blood_group": "O+", "donor_type": "Voluntary",
    }, follow_redirects=True)
    assert "registered." in r.get_data(as_text=True)
    with app.app_context():
        did = get_db().execute("SELECT id FROM bb_donors WHERE patient_id = ?", (pid,)).fetchone()["id"]

    # Patient view now links directly to the donor profile, and /new?patient_id redirects there
    pat_html = client.get(f"/patients/{pid}").get_data(as_text=True)
    assert f"/blood-bank/donors/{did}" in pat_html and "Register as blood donor" not in pat_html
    redir = client.get(f"/blood-bank/donors/new?patient_id={pid}")
    assert redir.status_code == 302 and f"/blood-bank/donors/{did}" in redir.headers["Location"]

    # 2. STATUS_CLASS pill mapping + cancel screening route + public link lock
    t = token(client, f"/blood-bank/donors/{did}")
    client.post(f"/blood-bank/donors/{did}/screen", data={"_csrf": t, "isbt_product_id": str(wb)})
    with app.app_context():
        eid = get_db().execute("SELECT id FROM bb_donations WHERE donor_id = ? ORDER BY id DESC LIMIT 1", (did,)).fetchone()["id"]

    reg_view = client.get(f"/blood-bank/donors/donation/{eid}").get_data(as_text=True)
    assert 'badge appt' in reg_view and "Cancel screening" in reg_view

    t = token(client, f"/blood-bank/donors/donation/{eid}")
    client.post(f"/blood-bank/donors/donation/{eid}/eq-link", data={"_csrf": t})
    with app.app_context():
        tok = get_db().execute("SELECT token FROM bb_questionnaire_links WHERE donation_id = ?", (eid,)).fetchone()["token"]
    sent_view = client.get(f"/blood-bank/donors/donation/{eid}").get_data(as_text=True)
    assert 'badge note-pending' in sent_view and f"/blood-bank/eq/{tok}" in sent_view

    # Empty cancel reason refused
    r = client.post(f"/blood-bank/donors/donation/{eid}/cancel", data={"_csrf": t, "cancel_reason": ""}, follow_redirects=True)
    assert "Enter the reason for cancelling this donation screening." in r.get_data(as_text=True)

    # Valid cancel moves status to Cancelled, hides link, returns 404 on public e-Questionnaire, and audits
    r = client.post(f"/blood-bank/donors/donation/{eid}/cancel",
                    data={"_csrf": t, "cancel_reason": "Donor left early"}, follow_redirects=True)
    cancel_view = r.get_data(as_text=True)
    assert "cancelled." in cancel_view and "Donor left early" in cancel_view
    assert 'badge enc-cancelled' in cancel_view and f"/blood-bank/eq/{tok}" not in cancel_view
    assert app.test_client().get(f"/blood-bank/eq/{tok}").status_code == 404

    # Cannot re-cancel a cancelled donation
    r = client.post(f"/blood-bank/donors/donation/{eid}/cancel",
                    data={"_csrf": t, "cancel_reason": "Again"}, follow_redirects=True)
    assert "Only open screening episodes" in r.get_data(as_text=True)

    # 3. PDPL retention blocks open donations and anonymises linked bb_donors PII safely (no unique clash)
    p_open = rt_old_patient(app, "OLD-BB1")
    p_an1 = rt_old_patient(app, "OLD-BB2")
    p_an2 = rt_old_patient(app, "OLD-BB3")
    with app.app_context():
        db = get_db()
        d_open = db.execute("""INSERT INTO bb_donors (donor_no, patient_id, id_type, id_number, full_name, gender,
                                                      date_of_birth, phone, email, address, blood_group, created_at)
                               VALUES ('BBD20100001', ?, 'Passport', 'P100001', 'Old Donor One', 'Female',
                                       '1950-06-15', '0500000001', 'd1@example.com', '1 St', 'A+', '2010-01-01 10:00:00')""",
                            (p_open,)).lastrowid
        db.execute("""INSERT INTO bb_donations (donation_no, donor_id, isbt_product_id, status, created_at)
                      VALUES ('DON20100001', ?, ?, 'Registered', '2010-01-01 10:00:00')""", (d_open, wb))
        d_an1 = db.execute("""INSERT INTO bb_donors (donor_no, patient_id, id_type, id_number, full_name, gender,
                                                     date_of_birth, phone, email, address, blood_group, status, created_at)
                              VALUES ('BBD20100002', ?, 'Passport', 'P100002', 'Old Donor Two', 'Female',
                                      '1950-06-15', '0500000002', 'd2@example.com', '2 St', 'O-', 'Permanent block', '2010-01-01 10:00:00')""",
                           (p_an1,)).lastrowid
        d_an2 = db.execute("""INSERT INTO bb_donors (donor_no, patient_id, id_type, id_number, full_name, gender,
                                                     date_of_birth, phone, email, address, blood_group, created_at)
                              VALUES ('BBD20100003', ?, 'Passport', 'P100003', 'Old Donor Three', 'Female',
                                      '1950-06-15', '0500000003', 'd3@example.com', '3 St', 'B+', '2010-01-01 10:00:00')""",
                           (p_an2,)).lastrowid
        db.commit()

    rt_rules(client, active_patients="1", basis_patients="Hospital policy (test)")
    dry = client.get("/privacy/retention/").get_data(as_text=True)
    assert "Open blood donation" in dry
    client.post("/privacy/retention/run", data={"_csrf": token(client, "/privacy/retention/")})
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT full_name FROM bb_donors WHERE id = ?", (d_open,)).fetchone()["full_name"] == "Old Donor One"
        for did_a, exp_bg, exp_st in ((d_an1, "O-", "Permanent block"), (d_an2, "B+", "Eligible")):
            row = db.execute("SELECT * FROM bb_donors WHERE id = ?", (did_a,)).fetchone()
            assert row["full_name"] == "Anonymised patient" and row["id_number"] == f"ANON-{did_a}"
            assert row["phone"] == "" and row["email"] is None and row["address"] is None
            assert row["date_of_birth"] == "1950-01-01" and row["blood_group"] == exp_bg and row["status"] == exp_st

    # Access check: cancel route requires bb_donors:edit
    make_user(client, app, "bbviewer", ["bb_donors:view"])
    relogin(client, "bbviewer")
    t = token(client, "/blood-bank/donors/")
    assert client.post(f"/blood-bank/donors/donation/{eid}/cancel",
                       data={"_csrf": t, "cancel_reason": "No edit priv"}).status_code == 403




def test_blood_bank_58b_collection_din_bag_use_labels_and_interval(client, app):
    """58b-1: collection gives an ISBT 128 DIN, takes a bag from the Blood Bank store, quarantines the unit,
    sets the donor's last donation (56-day rule) and prints labels."""
    from hms.blood_bank import din_display, iso7064_check, next_din
    from hms.inventory import stock_in
    assert iso7064_check("G123498654321") == "H"  # published ISBT 128 example (JPAC Red Book annex 2)
    assert din_display("G123498654321") == "G123 498 654 321"
    login(client)
    yy = date.today().strftime("%y")

    # facility number: placeholder warning, invalid refused, valid saved
    assert "placeholder W0000" in client.get("/blood-bank/collection/").get_data(as_text=True)
    t = token(client, "/master/blood-bank/settings")
    r = client.post("/master/blood-bank/settings", data={"_csrf": t, "facility_code": "12345"}, follow_redirects=True)
    assert "one letter and four digits" in r.get_data(as_text=True)
    with app.app_context():
        assert next_din(get_db()) == f"W0000{yy}000001"

    did, eid = bb58_passed_donation(client, app, "P580001", "Khalid Al-Otaibi")
    page = client.get(f"/blood-bank/donors/donation/{eid}").get_data(as_text=True)
    assert f"/blood-bank/collection/donation/{eid}" in page
    with app.app_context():
        db = get_db()
        bag = db.execute("SELECT * FROM bb_bag_types WHERE active = 1 ORDER BY id LIMIT 1").fetchone()
        store = db.execute("SELECT id FROM inv_stores WHERE is_blood_bank = 1").fetchone()["id"]
    form = {"bag_type_id": str(bag["id"]), "store_id": str(store), "started": "00:00", "ended": "00:00",
            "volume_ml": "450", "outcome": "Complete", "reaction": "None"}

    # no bag in the Blood Bank store: refused, nothing written
    t = token(client, f"/blood-bank/collection/donation/{eid}")
    r = client.post(f"/blood-bank/collection/donation/{eid}", data={"_csrf": t, **form}, follow_redirects=True)
    assert "No usable" in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM bb_collections").fetchone()[0] == 0
        stock_in(db, store, bag["item_id"], 3, "GRN", "TEST", None, "BAGLOT1", (date.today() + timedelta(days=300)).isoformat(), 12)
        db.commit()

    # a reaction needs a description
    r = client.post(f"/blood-bank/collection/donation/{eid}", data={"_csrf": t, **form, "reaction": "Mild"},
                    follow_redirects=True)
    assert "Describe the donor reaction." in r.get_data(as_text=True)

    r = client.post(f"/blood-bank/collection/donation/{eid}", data={"_csrf": t, **form}, follow_redirects=True)
    body = r.get_data(as_text=True)
    din1 = f"W0000{yy}000001"
    assert "Blood collected" in body and din_display(din1) in body
    with app.app_context():
        db = get_db()
        c = db.execute("SELECT * FROM bb_collections WHERE donation_id = ?", (eid,)).fetchone()
        assert c["din"] == din1 and c["bag_batch_no"] == "BAGLOT1" and c["volume_ml"] == 450
        assert db.execute("SELECT status FROM bb_donations WHERE id = ?", (eid,)).fetchone()["status"] == "Collected"
        assert db.execute("SELECT last_donation_at FROM bb_donors WHERE id = ?", (did,)).fetchone()[0][:10] == date.today().isoformat()
        assert db.execute("SELECT SUM(qty) FROM stock_batches WHERE store_id = ? AND item_id = ?",
                          (store, bag["item_id"])).fetchone()[0] == 2
        mv = db.execute("SELECT * FROM stock_moves WHERE kind = 'Blood collection'").fetchone()
        assert mv["qty"] == -1 and mv["ref_no"] == din1
        u = db.execute("SELECT * FROM bb_units WHERE collection_id = ?", (c["id"],)).fetchall()
        assert len(u) == 1 and u[0]["status"] == "Quarantine" and u[0]["unit_no"] == din1 + "E0312"
        assert u[0]["expires_at"][:10] == (date.today() + timedelta(days=35)).isoformat()
        cid = c["id"]

    # the donation can't be collected twice; the donor can't start a new screening (56 days)
    assert "Only a donation whose physical exam passed" in client.get(
        f"/blood-bank/collection/donation/{eid}", follow_redirects=True).get_data(as_text=True)
    t = token(client, f"/blood-bank/donors/{did}")
    with app.app_context():
        wb = get_db().execute("SELECT id FROM bb_isbt_products WHERE product_code = 'E0312'").fetchone()["id"]
    r = client.post(f"/blood-bank/donors/{did}/screen", data={"_csrf": t, "isbt_product_id": str(wb)}, follow_redirects=True)
    assert "56-day interval not met" in r.get_data(as_text=True)

    # labels: DIN, boxed check character, quarantine; printing is audited
    lab = client.get(f"/blood-bank/collection/{cid}/labels?preview=1").get_data(as_text=True)
    assert din_display(din1) in lab and iso7064_check(din1) in lab and "QUARANTINE" in lab and "TEST FACILITY NUMBER" in lab
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM audit_log WHERE action = 'print_label' AND entity = 'bb_collection'"
                                ).fetchone()[0] == 1

    # an exam from another day must be repeated; a failed collection makes no unit but still counts as a donation
    t = token(client, "/master/blood-bank/settings")
    client.post("/master/blood-bank/settings", data={"_csrf": t, "facility_code": "W1234"})
    did2, eid2 = bb58_passed_donation(client, app, "P580002", "Majed Al-Shehri")
    with app.app_context():
        db = get_db()
        db.execute("UPDATE bb_physical_exams SET examined_at = datetime('now', 'localtime', '-1 day') WHERE donation_id = ?", (eid2,))
        db.commit()
    assert "not recorded today" in client.get(f"/blood-bank/collection/donation/{eid2}",
                                              follow_redirects=True).get_data(as_text=True)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE bb_physical_exams SET examined_at = datetime('now', 'localtime') WHERE donation_id = ?", (eid2,))
        db.commit()
    t = token(client, f"/blood-bank/collection/donation/{eid2}")
    r = client.post(f"/blood-bank/collection/donation/{eid2}", data={"_csrf": t, **form, "outcome": "Failed", "volume_ml": "40"},
                    follow_redirects=True)
    assert "Note why the collection failed." in r.get_data(as_text=True)
    r = client.post(f"/blood-bank/collection/donation/{eid2}", data={"_csrf": t, **form, "outcome": "Failed", "volume_ml": "40",
                                                                    "reaction": "Moderate", "reaction_note": "Fainted",
                                                                    "note": "Vein collapsed"}, follow_redirects=True)
    assert "Collection failed" in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        c2 = db.execute("SELECT * FROM bb_collections WHERE donation_id = ?", (eid2,)).fetchone()
        assert c2["din"] == f"W1234{yy}000001" and c2["reaction"] == "Moderate"
        assert db.execute("SELECT COUNT(*) FROM bb_units WHERE collection_id = ?", (c2["id"],)).fetchone()[0] == 0
        assert db.execute("SELECT last_donation_at FROM bb_donors WHERE id = ?", (did2,)).fetchone()[0] is not None

    # privileges: a donor nurse without bb_collection can't collect; Arabic pages post English values
    make_user(client, app, "bbscreen", ["bb_donors:view"])
    relogin(client, "bbscreen")
    assert client.get("/blood-bank/collection/").status_code == 403
    relogin(client, "admin", "admin-pass-123")
    arabic_pages_keep_english_values(app, client, {"bbcollect", "bbmaster"}, 2)
    did3, eid3 = bb58_passed_donation(client, app, "P580003", "Faisal Al-Dosari")
    for url in (f"/blood-bank/collection/donation/{eid3}", f"/blood-bank/collection/{cid}"):
        html = client.get(url).get_data(as_text=True)
        assert 'dir="rtl"' in html
        for attrs, text in re.findall(r"<option([^>]*)>([^<]*)</option>", html):
            val = re.search(r'value="([^"]*)"', attrs)
            assert not re.search("[؀-ۿ]", val.group(1) if val else text), (url, attrs, text)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET language = 'en' WHERE username = 'admin'")
        db.commit()


def bb58_passed_donation(client, app, id_number, name, gender="Male", hb="14.5"):
    """Blood Bank test helper: register a donor and take one donation through questionnaire and a Fit exam.
    Returns (donor_id, donation_id)."""
    t = token(client, "/blood-bank/donors/new")
    client.post("/blood-bank/donors/new", data={
        "_csrf": t, "id_type": "Passport", "id_number": id_number, "full_name": name, "gender": gender,
        "date_of_birth": "1990-04-02", "phone": "0550000" + id_number[-3:], "blood_group": "O+"})
    with app.app_context():
        db = get_db()
        did = db.execute("SELECT id FROM bb_donors WHERE id_number = ?", (id_number,)).fetchone()["id"]
        wb = db.execute("SELECT id FROM bb_isbt_products WHERE product_code = 'E0312'").fetchone()["id"]
        qs = db.execute("""SELECT id, answer_type, deferral_answer FROM bb_questions
                           WHERE isbt_product_id = ? AND active = 1 AND parent_question_id IS NULL""", (wb,)).fetchall()
    t = token(client, f"/blood-bank/donors/{did}")
    client.post(f"/blood-bank/donors/{did}/screen", data={"_csrf": t, "isbt_product_id": str(wb)})
    with app.app_context():
        eid = get_db().execute("SELECT id FROM bb_donations WHERE donor_id = ? ORDER BY id DESC LIMIT 1",
                               (did,)).fetchone()["id"]
    answers = {}
    for q in qs:
        if q["answer_type"] == "Yes/No":
            answers[f"q_{q['id']}"] = "Yes" if q["deferral_answer"] == "No" else "No"
        else:
            answers[f"q_{q['id']}"] = "n/a"
    t = token(client, f"/blood-bank/donors/donation/{eid}/questionnaire")
    client.post(f"/blood-bank/donors/donation/{eid}/questionnaire", data={"_csrf": t, "pdpl_consent": "1", **answers})
    t = token(client, f"/blood-bank/donors/donation/{eid}")
    client.post(f"/blood-bank/donors/donation/{eid}/verify", data={"_csrf": t, "decision": "pass"})
    t = token(client, f"/blood-bank/donors/donation/{eid}/exam")
    client.post(f"/blood-bank/donors/donation/{eid}/exam", data={
        "_csrf": t, "bp_systolic": "122", "bp_diastolic": "80", "pulse": "72", "temperature": "36.6",
        "weight_kg": "75", "hemoglobin": hb, "hematocrit": "43", "arm_inspection": "Clear"})
    with app.app_context():
        assert get_db().execute("SELECT status FROM bb_donations WHERE id = ?", (eid,)).fetchone()["status"] == "Exam passed"
    return did, eid


def test_blood_bank_58b_processing_reactive_decision_release_manual_and_stock(client, app):
    """58b-2: separation, grouping, TTI results; a reactive result is held until staff block the donor or repeat the
    test; release by a second person; manual release (two people) only while results are missing; blood stock.
    Results are entered directly in the Blood Bank here (setting); the Laboratory flow has its own test."""
    login(client)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE bb_settings SET result_source = 'Blood Bank' WHERE id = 1")
        db.commit()
    make_user(client, app, "bbtech", ["bb_processing:view", "bb_processing:edit", "bb_stock:view"])
    make_user(client, app, "bbsup", ["bb_processing:view", "bb_processing:release", "bb_processing:override",
                                     "bb_stock:view", "bb_stock:discard", "bb_stock:print"])
    make_user(client, app, "bbsup2", ["bb_processing:view", "bb_processing:override"])
    relogin(client, "admin", "admin-pass-123")
    cid = bb58_collected(client, app, "P581001", "Saad Al-Qahtani")
    with app.app_context():
        db = get_db()
        tests = {r["code"]: r["id"] for r in db.execute("SELECT id, code FROM bb_tti_tests WHERE active = 1")}
        prbc = db.execute("SELECT id FROM bb_isbt_products WHERE product_code = 'E0154'").fetchone()["id"]
        ffp = db.execute("SELECT id FROM bb_isbt_products WHERE product_code = 'E0664'").fetchone()["id"]
        plt = db.execute("SELECT id FROM bb_isbt_products WHERE product_code = 'E0758'").fetchone()["id"]
        cryo = db.execute("SELECT id FROM bb_isbt_products WHERE product_code = 'E0956'").fetchone()["id"]
        started = db.execute("SELECT started_at FROM bb_collections WHERE id = ?", (cid,)).fetchone()[0]
    assert {"HIV", "HBSAG", "HBC", "HCV", "SYPH", "HTLV", "NAT"} <= set(tests)
    url = f"/blood-bank/processing/{cid}"

    # separation: at most three components from a triple bag, within the collected volume
    t = token(client, url)
    four = {"_csrf": t, "product_id": [str(prbc), str(ffp), str(plt), str(cryo)],
            f"volume_{prbc}": "250", f"volume_{ffp}": "150", f"volume_{plt}": "30", f"volume_{cryo}": "10"}
    assert "at most 3 components" in client.post(f"{url}/separate", data=four, follow_redirects=True).get_data(as_text=True)
    r = client.post(f"{url}/separate", data={"_csrf": t, "product_id": [str(prbc), str(ffp)], f"volume_{prbc}": "300",
                                             f"volume_{ffp}": "200"}, follow_redirects=True)
    assert "more than the collected volume" in r.get_data(as_text=True)
    r = client.post(f"{url}/separate", data={"_csrf": t, "product_id": [str(prbc), str(ffp)], f"volume_{prbc}": "260",
                                             f"volume_{ffp}": "180"}, follow_redirects=True)
    assert "Separated into 2 components." in r.get_data(as_text=True)
    with app.app_context():
        units = {u["product_code"]: u for u in get_db().execute("SELECT * FROM bb_units WHERE collection_id = ?", (cid,))}
    assert units["E0312"]["status"] == "Processed" and units["E0154"]["status"] == units["E0664"]["status"] == "Quarantine"
    t0 = datetime.strptime(started, "%Y-%m-%d %H:%M:%S")
    assert units["E0154"]["expires_at"] == (t0 + timedelta(days=42)).strftime("%Y-%m-%d %H:%M:%S")

    # release needs the group and every result
    page = client.get(url).get_data(as_text=True)
    assert "Record the ABO / Rh group first." in page and "Enter every infection test result first." in page
    client.post(f"{url}/grouping", data={"_csrf": t, "abo_group": "O", "rh_d": "Positive"})
    res = {"_csrf": t, **{f"result_{tid}": "Non-reactive" for tid in tests.values()}}
    res[f"result_{tests['HIV']}"] = "Reactive"
    r = client.post(f"{url}/results", data=res, follow_redirects=True)
    assert "Tick the confirmation" in r.get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM bb_donation_tests WHERE collection_id = ?", (cid,)).fetchone()[0] == 0
    r = client.post(f"{url}/results", data={**res, f"confirm_{tests['HIV']}": "1"}, follow_redirects=True)
    body = r.get_data(as_text=True)
    assert "Block the donor or Repeat the test" in body and "A reactive or indeterminate result is the latest" in body
    assert "Reactive – decision needed" in client.get("/blood-bank/processing/?tab=decision").get_data(as_text=True)

    # a reactive result can't be released manually either
    relogin(client, "bbsup")
    t = token(client, url)
    r = client.post(f"{url}/manual", data={"_csrf": t, "reason": "Massive haemorrhage"}, follow_redirects=True)
    assert "be released manually" in r.get_data(as_text=True)
    assert client.post(f"{url}/release", data={"_csrf": t}, follow_redirects=True).status_code == 200
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM bb_units WHERE collection_id = ? AND status = 'Available'", (cid,)).fetchone()[0] == 0
        hiv = db.execute("SELECT id FROM bb_donation_tests WHERE collection_id = ? AND test_code = 'HIV'", (cid,)).fetchone()["id"]

    # decision: repeat the test (the reactive result stays on record), the repeat is non-reactive
    relogin(client, "admin", "admin-pass-123")
    t = token(client, url)
    r = client.post(f"{url}/decision/{hiv}", data={"_csrf": t, "choice": "repeat", "note": "Repeat in duplicate"},
                    follow_redirects=True)
    assert "repeat the test" in r.get_data(as_text=True)
    client.post(f"{url}/results", data={"_csrf": t, f"result_{tests['HIV']}": "Non-reactive"})
    with app.app_context():
        rows = get_db().execute("SELECT result, attempt, decision FROM bb_donation_tests WHERE collection_id = ? AND test_code = 'HIV' "
                                "ORDER BY attempt", (cid,)).fetchall()
    assert [(r["result"], r["attempt"], r["decision"]) for r in rows] == [("Reactive", 1, "Repeat"), ("Non-reactive", 2, None)]

    # the person who entered results can't release; a second person can
    r = client.post(f"{url}/release", data={"_csrf": t}, follow_redirects=True)
    assert "someone who entered none of this donation" in r.get_data(as_text=True)
    relogin(client, "bbtech")
    t = token(client, url)
    assert client.post(f"{url}/release", data={"_csrf": t}).status_code == 403
    assert client.post(f"{url}/manual", data={"_csrf": t, "reason": "Trauma"}).status_code == 403
    relogin(client, "bbsup")
    t = token(client, url)
    r = client.post(f"{url}/release", data={"_csrf": t}, follow_redirects=True)
    assert "2 units released to blood stock." in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        rel = db.execute("SELECT * FROM bb_units WHERE collection_id = ? AND status = 'Available'", (cid,)).fetchall()
        assert len(rel) == 2 and all(u["abo_group"] == "O" and u["rh_d"] == "Positive" and not u["untested"] for u in rel)
        ffp_uid = next(u["id"] for u in rel if u["product_code"] == "E0664")
        prbc_uid = next(u["id"] for u in rel if u["product_code"] == "E0154")

    # blood stock: grid, unit label with the group, discard with a reason, expired units
    stock = client.get("/blood-bank/stock/").get_data(as_text=True)
    assert "E0154" in stock and "E0664" in stock
    lab = client.get(f"/blood-bank/stock/unit/{prbc_uid}/label?preview=1").get_data(as_text=True)
    assert "O Rh D Pos" in lab and "QUARANTINE" not in lab
    t = token(client, f"/blood-bank/stock/unit/{ffp_uid}")
    r = client.post(f"/blood-bank/stock/unit/{ffp_uid}/discard", data={"_csrf": t, "reason": "Other"}, follow_redirects=True)
    assert "Describe the reason for discarding." in r.get_data(as_text=True)
    r = client.post(f"/blood-bank/stock/unit/{ffp_uid}/discard", data={"_csrf": t, "reason": "Damaged bag", "note": "Leak at port"},
                    follow_redirects=True)
    assert "discarded" in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT discard_reason FROM bb_units WHERE id = ?", (ffp_uid,)).fetchone()[0] == "Damaged bag: Leak at port"
        db.execute("UPDATE bb_units SET expires_at = datetime('now', 'localtime', '-1 hour') WHERE id = ?", (prbc_uid,))
        db.commit()
    exp = client.get("/blood-bank/stock/?tab=expired").get_data(as_text=True)
    assert f"/blood-bank/stock/unit/{prbc_uid}/discard" in exp
    assert f"/blood-bank/stock/unit/{prbc_uid}\"" not in client.get("/blood-bank/stock/").get_data(as_text=True)
    client.post(f"/blood-bank/stock/unit/{prbc_uid}/discard", data={"_csrf": t, "reason": "Expired", "back": "list"})
    with app.app_context():
        assert get_db().execute("SELECT status FROM bb_units WHERE id = ?", (prbc_uid,)).fetchone()[0] == "Discarded"

    # block path: a confirmed reactive HCV -> block the donor (temporary needs days), every unit discarded
    relogin(client, "admin", "admin-pass-123")
    cid2 = bb58_collected(client, app, "P581002", "Yousef Al-Harthi")
    url2 = f"/blood-bank/processing/{cid2}"
    t = token(client, url2)
    client.post(f"{url2}/results", data={"_csrf": t, f"result_{tests['HCV']}": "Reactive", f"confirm_{tests['HCV']}": "1"})
    with app.app_context():
        db = get_db()
        hcv = db.execute("SELECT id FROM bb_donation_tests WHERE collection_id = ?", (cid2,)).fetchone()["id"]
        did2 = db.execute("SELECT donor_id FROM bb_collections WHERE id = ?", (cid2,)).fetchone()[0]
    r = client.post(f"{url2}/decision/{hcv}", data={"_csrf": t, "choice": "block", "block_type": "Temporary"},
                    follow_redirects=True)
    assert "number of days" in r.get_data(as_text=True)
    r = client.post(f"{url2}/decision/{hcv}", data={"_csrf": t, "choice": "block", "block_type": "Permanent"},
                    follow_redirects=True)
    assert "Donor blocked (permanent) and 1 units discarded." in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status FROM bb_donors WHERE id = ?", (did2,)).fetchone()[0] == "Permanent block"
        blk = db.execute("SELECT * FROM bb_donor_blocks WHERE donor_id = ? AND active = 1", (did2,)).fetchone()
        assert blk["source"] == "TTI reactive" and "Anti-HCV" in blk["reason"]
        assert db.execute("SELECT status FROM bb_units WHERE collection_id = ?", (cid2,)).fetchone()[0] == "Discarded"
    r = client.post(f"{url2}/separate", data={"_csrf": t, "product_id": [str(prbc), str(ffp)], f"volume_{prbc}": "200",
                                              f"volume_{ffp}": "150"}, follow_redirects=True)
    assert "donor was blocked" in r.get_data(as_text=True)
    assert "Blocked" in client.get("/blood-bank/processing/?tab=blocked").get_data(as_text=True)

    # manual release before testing: two different authorised people; later results confirm the units
    cid3 = bb58_collected(client, app, "P581003", "Bandar Al-Anazi")
    url3 = f"/blood-bank/processing/{cid3}"
    relogin(client, "bbsup")
    t = token(client, url3)
    r = client.post(f"{url3}/manual", data={"_csrf": t, "reason": "Massive haemorrhage in theatre"}, follow_redirects=True)
    assert "Record the ABO / Rh group first." in r.get_data(as_text=True)
    relogin(client, "admin", "admin-pass-123")
    t = token(client, url3)
    client.post(f"{url3}/grouping", data={"_csrf": t, "abo_group": "O", "rh_d": "Positive"})
    relogin(client, "bbsup")
    t = token(client, url3)
    r = client.post(f"{url3}/manual", data={"_csrf": t, "reason": "Massive haemorrhage in theatre"}, follow_redirects=True)
    assert "A second authorised person must verify it." in r.get_data(as_text=True)
    with app.app_context():
        mid = get_db().execute("SELECT id FROM bb_manual_releases WHERE collection_id = ?", (cid3,)).fetchone()["id"]
    r = client.post(f"{url3}/manual/{mid}", data={"_csrf": t, "choice": "approve"}, follow_redirects=True)
    assert "A second person must verify" in r.get_data(as_text=True)
    relogin(client, "bbsup2")
    t = token(client, url3)
    r = client.post(f"{url3}/manual/{mid}", data={"_csrf": t, "choice": "approve"}, follow_redirects=True)
    assert "released before the tests are complete" in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        u3 = db.execute("SELECT * FROM bb_units WHERE collection_id = ?", (cid3,)).fetchone()
        assert u3["status"] == "Available" and u3["untested"] == 1 and u3["manual_release_id"] == mid
        m = db.execute("SELECT * FROM bb_manual_releases WHERE id = ?", (mid,)).fetchone()
        assert m["status"] == "Verified" and m["verified_by"] != m["requested_by"]
    relogin(client, "bbsup")
    assert "UNTESTED" in client.get(f"/blood-bank/stock/unit/{u3['id']}/label?preview=1").get_data(as_text=True)
    relogin(client, "admin", "admin-pass-123")
    t = token(client, url3)
    client.post(f"{url3}/results", data={"_csrf": t, **{f"result_{tid}": "Non-reactive" for tid in tests.values()}})
    relogin(client, "bbsup")
    t = token(client, url3)
    client.post(f"{url3}/release", data={"_csrf": t})
    with app.app_context():
        assert get_db().execute("SELECT untested FROM bb_units WHERE id = ?", (u3["id"],)).fetchone()[0] == 0

    # Infection Tests master, Arabic pages post English values
    relogin(client, "admin", "admin-pass-123")
    t = token(client, "/master/blood-bank/tests")
    r = client.post("/master/blood-bank/tests", data={"_csrf": t, "code": "MAL", "name": "Malaria antigen", "method": "RDT",
                                                     "sort_order": "80", "active": "1"}, follow_redirects=True)
    assert "Malaria antigen" in r.get_data(as_text=True)
    arabic_pages_keep_english_values(app, client, {"bbproc", "bbstock", "bbmaster"}, 3)
    for page_url in (url, url2, url3, f"/blood-bank/stock/unit/{u3['id']}"):
        html = client.get(page_url).get_data(as_text=True)
        assert 'dir="rtl"' in html
        for attrs, text in re.findall(r"<option([^>]*)>([^<]*)</option>", html):
            val = re.search(r'value="([^"]*)"', attrs)
            assert not re.search("[؀-ۿ]", val.group(1) if val else text), (page_url, attrs, text)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET language = 'en' WHERE username = 'admin'")
        db.commit()


def bb58_collected(client, app, id_number, name):
    """Blood Bank test helper: a donor through screening and a Complete collection on a triple bag (bags stocked).
    Returns the collection id."""
    from hms.inventory import stock_in
    _did, eid = bb58_passed_donation(client, app, id_number, name)
    with app.app_context():
        db = get_db()
        bag = db.execute("SELECT * FROM bb_bag_types WHERE active = 1 ORDER BY id LIMIT 1").fetchone()
        store = db.execute("SELECT id FROM inv_stores WHERE is_blood_bank = 1").fetchone()["id"]
        stock_in(db, store, bag["item_id"], 1, "GRN", "TEST", None, "BAGLOT9", (date.today() + timedelta(days=300)).isoformat(), 12)
        db.commit()
    t = token(client, f"/blood-bank/collection/donation/{eid}")
    now_hm = datetime.now().strftime("%H:%M")  # recent: plasma / platelets have an 8-hour separation limit
    client.post(f"/blood-bank/collection/donation/{eid}", data={
        "_csrf": t, "bag_type_id": str(bag["id"]), "store_id": str(store), "started": now_hm, "ended": now_hm,
        "volume_ml": "450", "outcome": "Complete", "reaction": "None"})
    with app.app_context():
        return get_db().execute("SELECT id FROM bb_collections WHERE donation_id = ?", (eid,)).fetchone()["id"]


def test_every_menu_action_has_a_privilege_column():
    """User Management shows one column per ACTIONS entry: an action missing there can't be granted."""
    from hms.modules import ACTIONS, MODULES
    missing = {(item["key"], a) for m in MODULES.values() for item in m["menu"] for a in item.get("actions", [])
               if a not in ACTIONS}
    assert not missing, missing


def test_blood_bank_58b_lab_donor_tests_and_separation_limit(client, app):
    """58b-3: donor tests in Service Management → Laboratory → Donor Tests (receive, enter, a second lab user
    authorises or returns); only authorised results count in the Blood Bank; separation time limit per product."""
    login(client)
    make_user(client, app, "labtech", ["lab_donor_tests:view", "lab_donor_tests:edit"])
    make_user(client, app, "labpath", ["lab_donor_tests:view", "lab_donor_tests:authorise"])
    make_user(client, app, "bbrel", ["bb_processing:view", "bb_processing:release", "bb_stock:view"])
    relogin(client, "admin", "admin-pass-123")
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT result_source FROM bb_settings").fetchone()[0] == "Laboratory"
        assert {r[0]: r[1] for r in db.execute("SELECT product_code, separation_hours FROM bb_isbt_products")}["E0664"] == 8
        tests = {r["code"]: r["id"] for r in db.execute("SELECT id, code FROM bb_tti_tests WHERE active = 1")}
        prbc = db.execute("SELECT id FROM bb_isbt_products WHERE product_code = 'E0154'").fetchone()["id"]
        ffp = db.execute("SELECT id FROM bb_isbt_products WHERE product_code = 'E0664'").fetchone()["id"]
    cid = bb58_collected(client, app, "P582001", "Nasser Al-Shammari")
    with app.app_context():
        din = get_db().execute("SELECT din FROM bb_collections WHERE id = ?", (cid,)).fetchone()["din"]
    url = f"/blood-bank/processing/{cid}"

    # the Blood Bank can't enter results when the Laboratory does
    t = token(client, url)
    page = client.get(url).get_data(as_text=True)
    assert "entered and authorised in the Laboratory" in page and f"/service/lab/donor-tests/{cid}" in page
    r = client.post(f"{url}/results", data={"_csrf": t, f"result_{tests['HIV']}": "Non-reactive"}, follow_redirects=True)
    assert "entered and authorised in the Laboratory" in r.get_data(as_text=True)

    # separation limit: 9 hours after collection FFP is refused, red cells alone are not enough (2 needed) -> with
    # platelets refused too, so separate red cells + cryo (no limit)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE bb_collections SET started_at = datetime('now', 'localtime', '-9 hours') WHERE id = ?", (cid,))
        db.commit()
        cryo = db.execute("SELECT id FROM bb_isbt_products WHERE product_code = 'E0956'").fetchone()["id"]
    assert "Too late: limit 8 h after collection" in client.get(url).get_data(as_text=True)
    r = client.post(f"{url}/separate", data={"_csrf": t, "product_id": [str(prbc), str(ffp)], f"volume_{prbc}": "260",
                                             f"volume_{ffp}": "180"}, follow_redirects=True)
    assert "must be separated within 8 hours of collection" in r.get_data(as_text=True)
    r = client.post(f"{url}/separate", data={"_csrf": t, "product_id": [str(prbc), str(cryo)], f"volume_{prbc}": "260",
                                             f"volume_{cryo}": "20"}, follow_redirects=True)
    assert "Separated into 2 components." in r.get_data(as_text=True)

    # Laboratory: receive (scan), enter, authorise by a second user
    relogin(client, "labtech")
    assert din_text_in(client.get("/service/lab/donor-tests/").get_data(as_text=True), din)
    t = token(client, f"/service/lab/donor-tests/{cid}")
    r = client.post(f"/service/lab/donor-tests/{cid}", data={"_csrf": t, "abo_group": "A", "rh_d": "Negative"},
                    follow_redirects=True)
    assert "Receive the tube before entering results." in r.get_data(as_text=True)
    client.post("/service/lab/donor-tests/", data={"_csrf": t, "din": f"={din}00"[:14]})
    with app.app_context():
        assert get_db().execute("SELECT lab_received_by FROM bb_collections WHERE id = ?", (cid,)).fetchone()[0] is not None
    res = {"_csrf": t, "abo_group": "A", "rh_d": "Negative", **{f"result_{tid}": "Non-reactive" for tid in tests.values()}}
    r = client.post(f"/service/lab/donor-tests/{cid}", data=res, follow_redirects=True)
    assert "A second lab user must authorise them." in r.get_data(as_text=True)
    assert client.post(f"/service/lab/donor-tests/{cid}/authorise", data={"_csrf": t}).status_code == 403

    # entered but not authorised: nothing counts in the Blood Bank yet
    relogin(client, "bbrel")
    page = client.get(url).get_data(as_text=True)
    assert "Awaiting lab authorisation" in page
    t = token(client, url)
    r = client.post(f"{url}/release", data={"_csrf": t}, follow_redirects=True)
    assert "has not authorised the blood group yet" in r.get_data(as_text=True)

    # the authoriser returns one result for correction, then authorises the corrected entry
    relogin(client, "labpath")
    t = token(client, f"/service/lab/donor-tests/{cid}")
    with app.app_context():
        hiv = get_db().execute("SELECT id FROM bb_donation_tests WHERE collection_id = ? AND test_code = 'HIV'", (cid,)).fetchone()["id"]
    r = client.post(f"/service/lab/donor-tests/{cid}/authorise", data={"_csrf": t, "choice": "return", "rid": str(hiv)},
                    follow_redirects=True)
    assert "Give the reason for returning" in r.get_data(as_text=True)
    client.post(f"/service/lab/donor-tests/{cid}/authorise", data={"_csrf": t, "choice": "return", "rid": str(hiv),
                                                                   "note": "Wrong plate"})
    client.post(f"/service/lab/donor-tests/{cid}/authorise", data={"_csrf": t, "choice": "authorise"})
    relogin(client, "labtech")
    t = token(client, f"/service/lab/donor-tests/{cid}")
    client.post(f"/service/lab/donor-tests/{cid}", data={"_csrf": t, f"result_{tests['HIV']}": "Non-reactive"})
    relogin(client, "labpath")
    t = token(client, f"/service/lab/donor-tests/{cid}")
    client.post(f"/service/lab/donor-tests/{cid}/authorise", data={"_csrf": t, "choice": "authorise"})
    with app.app_context():
        db = get_db()
        rows = db.execute("SELECT status, attempt FROM bb_donation_tests WHERE collection_id = ? AND test_code = 'HIV' ORDER BY attempt",
                          (cid,)).fetchall()
        assert [(r["status"], r["attempt"]) for r in rows] == [("Returned", 1), ("Authorised", 2)]
        c = db.execute("SELECT grouping_status, abo_group FROM bb_collections WHERE id = ?", (cid,)).fetchone()
        assert c["grouping_status"] == "Authorised" and c["abo_group"] == "A"

    # the donor's recorded group (O+) differs from the lab's A Rh D negative: release held; donor record corrected
    relogin(client, "bbrel")
    t = token(client, url)
    r = client.post(f"{url}/release", data={"_csrf": t}, follow_redirects=True)
    assert "differs from the donor" in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE bb_donors SET blood_group = 'A-' WHERE id = (SELECT donor_id FROM bb_collections WHERE id = ?)", (cid,))
        db.commit()
    r = client.post(f"{url}/release", data={"_csrf": t}, follow_redirects=True)
    assert "2 units released to blood stock." in r.get_data(as_text=True)

    # a reactive lab result: the Blood Bank decides; a repeat goes back to the lab worklist
    relogin(client, "admin", "admin-pass-123")
    cid2 = bb58_collected(client, app, "P582002", "Rakan Al-Juhani")
    relogin(client, "labtech")
    t = token(client, "/service/lab/donor-tests/")
    client.post("/service/lab/donor-tests/", data={"_csrf": t, "cid": str(cid2)})
    res = {"_csrf": t, "abo_group": "O", "rh_d": "Positive", **{f"result_{tid}": "Non-reactive" for tid in tests.values()},
           f"result_{tests['HBSAG']}": "Reactive", f"confirm_{tests['HBSAG']}": "1"}
    client.post(f"/service/lab/donor-tests/{cid2}", data=res)
    relogin(client, "labpath")
    t = token(client, f"/service/lab/donor-tests/{cid2}")
    r = client.post(f"/service/lab/donor-tests/{cid2}/authorise", data={"_csrf": t, "choice": "authorise"}, follow_redirects=True)
    assert "the Blood Bank decides" in r.get_data(as_text=True)
    relogin(client, "admin", "admin-pass-123")
    with app.app_context():
        hbs = get_db().execute("SELECT id FROM bb_donation_tests WHERE collection_id = ? AND test_code = 'HBSAG'", (cid2,)).fetchone()["id"]
    t = token(client, f"/blood-bank/processing/{cid2}")
    client.post(f"/blood-bank/processing/{cid2}/decision/{hbs}", data={"_csrf": t, "choice": "repeat"})
    relogin(client, "labtech")
    assert din_text_in(client.get("/service/lab/donor-tests/?tab=result").get_data(as_text=True),
                       get_din(app, cid2))
    page = client.get(f"/service/lab/donor-tests/{cid2}").get_data(as_text=True)
    assert f'name="result_{tests["HBSAG"]}"' in page and f'name="result_{tests["HIV"]}"' not in page

    # Arabic: the lab pages post English values; the setting switches back to Blood Bank entry
    relogin(client, "admin", "admin-pass-123")
    arabic_pages_keep_english_values(app, client, {"bblab"}, 1)
    html = client.get(f"/service/lab/donor-tests/{cid2}").get_data(as_text=True)
    for attrs, text in re.findall(r"<option([^>]*)>([^<]*)</option>", html):
        val = re.search(r'value="([^"]*)"', attrs)
        assert not re.search("[\u0600-\u06FF]", val.group(1) if val else text), (attrs, text)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET language = 'en' WHERE username = 'admin'")
        db.commit()
    t = token(client, "/master/blood-bank/settings")
    client.post("/master/blood-bank/settings", data={"_csrf": t, "facility_code": "W0000", "result_source": "Blood Bank"})
    with app.app_context():
        assert get_db().execute("SELECT result_source FROM bb_settings").fetchone()[0] == "Blood Bank"


def din_text_in(html, din):
    """Blood Bank test helper: the eye-readable donation number (4-3-3-3) appears on the page."""
    from hms.blood_bank import din_display
    return din_display(din) in html


def get_din(app, cid):
    """Blood Bank test helper: a collection's donation number."""
    with app.app_context():
        return get_db().execute("SELECT din FROM bb_collections WHERE id = ?", (cid,)).fetchone()["din"]


def test_blood_bank_58c_compatibility_rules():
    """58c: red cells O←O, A←A/O, B←B/O, AB←any, RhD-negative patients get RhD-negative red cells; plasma reversed;
    whole blood ABO-identical; platelets / cryo allowed with a warning when not identical."""
    from hms.blood_bank import compatible
    red = {"O": {"O"}, "A": {"A", "O"}, "B": {"B", "O"}, "AB": {"A", "B", "AB", "O"}}
    plasma = {"O": {"O", "A", "B", "AB"}, "A": {"A", "AB"}, "B": {"B", "AB"}, "AB": {"AB"}}
    for p in ("O", "A", "B", "AB"):
        for prh in ("Positive", "Negative"):
            for u in ("O", "A", "B", "AB"):
                for urh in ("Positive", "Negative"):
                    rh_ok = not (prh == "Negative" and urh == "Positive")
                    assert compatible("Red Cells", p, prh, u, urh)[0] == (u in red[p] and rh_ok), (p, prh, u, urh)
                    assert compatible("Whole Blood", p, prh, u, urh)[0] == (u == p and rh_ok)
                    assert compatible("Plasma", p, prh, u, urh)[0] == (u in plasma[p])
                    ok, warn = compatible("Platelets", p, prh, u, urh)
                    assert ok and ((warn is None) == (u == p))
    assert compatible("Red Cells", None, None, "O", "Negative") == (False, None)


def test_blood_bank_58c_requests_sample_two_sample_rule_crossmatch_and_reservation(client, app):
    """58c-1: request from the EMR, sample received and grouped, wrong-blood-in-tube check, two-sample rule (O red
    cells / AB plasma until confirmed), reservation guarded, cross-match (IAT when the screen is positive),
    incompatible frees the unit, expired sample frees reservations, cancel; OT link; Laboratory mode."""
    login(client)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE bb_settings SET result_source = 'Blood Bank' WHERE id = 1")
        db.commit()
    u = bb58c_stock(app, [("O", "Positive", "E0154"), ("A", "Positive", "E0154"), ("A", "Positive", "E0154"),
                          ("O", "Negative", "E0154"), ("AB", "Positive", "E0664"), ("A", "Positive", "E0664")])
    eid = enc_id(check_in(client, 1))
    t = token(client, f"/emr/blood/request/new?eid={eid}")
    form = {"_csrf": t, "eid": str(eid), "units_Red Cells": "2", "units_Plasma": "1", "priority": "Routine",
            "indication": "Symptomatic anaemia", "hb": "6.8", "doctor_id": "1"}
    r = client.post(f"/emr/blood/request/new?eid={eid}", data=form, follow_redirects=True)
    assert "consented to the transfusion" in r.get_data(as_text=True)
    r = client.post(f"/emr/blood/request/new?eid={eid}", data={**form, "consent_confirmed": "1"})
    rid = int(r.headers["Location"].rsplit("/", 1)[1])
    url = f"/emr/blood/request/{rid}"
    with app.app_context():
        pid = get_db().execute("SELECT patient_id FROM bb_requests WHERE id = ?", (rid,)).fetchone()[0]
    assert f"/emr/blood/request/{rid}" in client.get(f"/emr/patient/{pid}?eid={eid}").get_data(as_text=True)
    assert "Symptomatic anaemia" in client.get(url).get_data(as_text=True)
    assert "BRQ" in client.get(f"{url}/label?preview=1").get_data(as_text=True)

    # sample: the label check is required; grouped A+ with a negative screen
    t = token(client, url)
    taken1 = (datetime.now() - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
    r = client.post(f"/blood-bank/requests/{rid}/sample", data={"_csrf": t, "taken_at": taken1, "taken_by_name": "Nurse Hala"},
                    follow_redirects=True)
    assert "Check that the tube label matches" in r.get_data(as_text=True)
    client.post(f"/blood-bank/requests/{rid}/sample", data={"_csrf": t, "taken_at": taken1, "taken_by_name": "Nurse Hala",
                                                           "label_checked": "1"})
    with app.app_context():
        s1 = get_db().execute("SELECT id FROM bb_patient_samples WHERE request_id = ?", (rid,)).fetchone()["id"]
    client.post(f"/blood-bank/requests/sample/{s1}/result", data={"_csrf": t, "abo_group": "A", "rh_d": "Positive",
                                                                  "antibody_screen": "Negative"})

    # two-sample rule: only group O red cells and group AB plasma are offered
    page = client.get(url).get_data(as_text=True)
    assert "group O red cells and group AB plasma only" in page
    assert f'name="unit_id" value="{u[0]}"' in page and f'name="unit_id" value="{u[4]}"' in page
    assert f'name="unit_id" value="{u[1]}"' not in page and f'name="unit_id" value="{u[5]}"' not in page
    r = client.post(f"/blood-bank/requests/{rid}/select", data={"_csrf": t, "unit_id": [str(u[1])]}, follow_redirects=True)
    assert "can&#39;t be given to this patient" in r.get_data(as_text=True)
    r = client.post(f"/blood-bank/requests/{rid}/select", data={"_csrf": t, "unit_id": [str(u[0]), str(u[4])]},
                    follow_redirects=True)
    assert "2 units reserved." in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        assert {r_["id"]: r_["status"] for r_ in db.execute("SELECT id, status FROM bb_units WHERE id IN (?, ?)", (u[0], u[4]))} \
            == {u[0]: "Reserved", u[4]: "Reserved"}
        xm = {r_["unit_id"]: r_ for r_ in db.execute("SELECT * FROM bb_crossmatches WHERE request_id = ?", (rid,))}
        assert xm[u[4]]["status"] == "Authorised" and xm[u[0]]["status"] == "Pending"
    # the same unit can't be reserved twice
    r = client.post(f"/blood-bank/requests/{rid}/select", data={"_csrf": t, "unit_id": [str(u[0])]}, follow_redirects=True)
    assert "can&#39;t be given to this patient or is no longer available" in r.get_data(as_text=True)
    client.post(f"/blood-bank/requests/{rid}/crossmatch", data={"_csrf": t, f"method_{xm[u[0]]['id']}": "Immediate spin",
                                                                f"result_{xm[u[0]]['id']}": "Compatible"})

    # a second sample with another group: wrong blood in tube, refused; it is rejected
    taken2 = (datetime.now() - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    client.post(f"/blood-bank/requests/{rid}/sample", data={"_csrf": t, "taken_at": taken2, "taken_by_name": "Nurse Hala",
                                                           "label_checked": "1"})
    with app.app_context():
        s2 = get_db().execute("SELECT id FROM bb_patient_samples WHERE request_id = ? ORDER BY id DESC", (rid,)).fetchone()["id"]
    r = client.post(f"/blood-bank/requests/sample/{s2}/result", data={"_csrf": t, "abo_group": "B", "rh_d": "Positive",
                                                                      "antibody_screen": "Negative"}, follow_redirects=True)
    assert "Possible wrong blood" in r.get_data(as_text=True)
    client.post(f"/blood-bank/requests/sample/{s2}/reject", data={"_csrf": t, "reason": "Wrong patient label"})

    # a third sample agrees (A+): group confirmed, A red cells now offered; positive screen needs IAT
    taken3 = (datetime.now() - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M")
    client.post(f"/blood-bank/requests/{rid}/sample", data={"_csrf": t, "taken_at": taken3, "taken_by_name": "Nurse Reem",
                                                           "label_checked": "1"})
    with app.app_context():
        s3 = get_db().execute("SELECT id FROM bb_patient_samples WHERE request_id = ? ORDER BY id DESC", (rid,)).fetchone()["id"]
    client.post(f"/blood-bank/requests/sample/{s3}/result", data={"_csrf": t, "abo_group": "A", "rh_d": "Positive",
                                                                  "antibody_screen": "Positive"})
    page = client.get(url).get_data(as_text=True)
    assert "Confirmed by two samples" in page and f'name="unit_id" value="{u[1]}"' in page
    client.post(f"/blood-bank/requests/{rid}/select", data={"_csrf": t, "unit_id": [str(u[1])]})
    with app.app_context():
        x1 = get_db().execute("SELECT id FROM bb_crossmatches WHERE unit_id = ?", (u[1],)).fetchone()["id"]
    r = client.post(f"/blood-bank/requests/{rid}/crossmatch", data={"_csrf": t, f"method_{x1}": "Immediate spin",
                                                                    f"result_{x1}": "Compatible"}, follow_redirects=True)
    assert "cross-match by IAT" in r.get_data(as_text=True)
    client.post(f"/blood-bank/requests/{rid}/crossmatch", data={"_csrf": t, f"method_{x1}": "IAT", f"result_{x1}": "Incompatible"})
    with app.app_context():
        assert get_db().execute("SELECT status FROM bb_units WHERE id = ?", (u[1],)).fetchone()[0] == "Available"

    # every sample older than the validity period: reservations go back to stock
    with app.app_context():
        db = get_db()
        db.execute("UPDATE bb_patient_samples SET taken_at = datetime('now', 'localtime', '-4 days') WHERE request_id = ?", (rid,))
        db.commit()
    client.get(url)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status FROM bb_units WHERE id = ?", (u[0],)).fetchone()[0] == "Available"
        assert db.execute("SELECT status, note FROM bb_crossmatches WHERE unit_id = ?", (u[0],)).fetchone()["note"] == "Sample expired"

    # cancel the request (reason required)
    r = client.post(f"{url}/cancel", data={"_csrf": t}, follow_redirects=True)
    assert "Give the reason for cancelling." in r.get_data(as_text=True)
    client.post(f"{url}/cancel", data={"_csrf": t, "reason": "Patient improved"})
    with app.app_context():
        assert get_db().execute("SELECT status FROM bb_requests WHERE id = ?", (rid,)).fetchone()[0] == "Cancelled"

    # OT: "Request blood" on the surgery request, red cells prefilled from its blood units
    req, _ = ot_make_request(client, app, blood_units="2")
    assert f"/emr/blood/request/new?eid={req['encounter_id']}&amp;ot_request_id={req['id']}" in \
        client.get(f"/emr/ot/request/{req['id']}").get_data(as_text=True)
    page = client.get(f"/emr/blood/request/new?eid={req['encounter_id']}&ot_request_id={req['id']}").get_data(as_text=True)
    assert 'name="units_Red Cells" min="0" max="20" value="2"' in page

    # Laboratory mode: the blood bank can't enter; the lab enters, a second lab user authorises
    make_user(client, app, "xmtech", ["lab_crossmatch:view", "lab_crossmatch:edit"])
    make_user(client, app, "xmpath", ["lab_crossmatch:view", "lab_crossmatch:authorise"])
    relogin(client, "admin", "admin-pass-123")
    with app.app_context():
        db = get_db()
        db.execute("UPDATE bb_settings SET result_source = 'Laboratory' WHERE id = 1")
        db.commit()
    eid2 = enc_id(check_in(client, 2))
    t = token(client, f"/emr/blood/request/new?eid={eid2}")
    r = client.post(f"/emr/blood/request/new?eid={eid2}", data={**form, "_csrf": t, "eid": str(eid2), "units_Plasma": "0",
                                                               "units_Red Cells": "1", "consent_confirmed": "1"})
    rid2 = int(r.headers["Location"].rsplit("/", 1)[1])
    client.post(f"/blood-bank/requests/{rid2}/sample", data={"_csrf": t, "taken_at": taken1, "taken_by_name": "Nurse Hala",
                                                            "label_checked": "1"})
    with app.app_context():
        s4 = get_db().execute("SELECT id FROM bb_patient_samples WHERE request_id = ?", (rid2,)).fetchone()["id"]
    r = client.post(f"/blood-bank/requests/sample/{s4}/result", data={"_csrf": t, "abo_group": "O", "rh_d": "Negative",
                                                                      "antibody_screen": "Negative"}, follow_redirects=True)
    assert "entered and authorised in the Laboratory" in r.get_data(as_text=True)
    relogin(client, "xmtech")
    t = token(client, f"/service/lab/crossmatch/{rid2}")
    client.post(f"/service/lab/crossmatch/{rid2}", data={"_csrf": t, f"abo_{s4}": "O", f"rh_{s4}": "Negative",
                                                         f"screen_{s4}": "Negative"})
    assert client.post(f"/service/lab/crossmatch/{rid2}/authorise", data={"_csrf": t}).status_code == 403
    relogin(client, "xmpath")
    t = token(client, f"/service/lab/crossmatch/{rid2}")
    client.post(f"/service/lab/crossmatch/{rid2}/authorise", data={"_csrf": t, "choice": "authorise"})
    relogin(client, "admin", "admin-pass-123")
    t = token(client, f"/emr/blood/request/{rid2}")
    page = client.get(f"/emr/blood/request/{rid2}").get_data(as_text=True)
    assert f'name="unit_id" value="{u[3]}"' in page and f'name="unit_id" value="{u[0]}"' not in page  # O-negative patient: O-negative red cells only
    client.post(f"/blood-bank/requests/{rid2}/select", data={"_csrf": t, "unit_id": [str(u[3])]})
    with app.app_context():
        x2 = get_db().execute("SELECT id FROM bb_crossmatches WHERE request_id = ?", (rid2,)).fetchone()["id"]
    relogin(client, "xmtech")
    t = token(client, f"/service/lab/crossmatch/{rid2}")
    client.post(f"/service/lab/crossmatch/{rid2}", data={"_csrf": t, f"method_{x2}": "Immediate spin", f"result_{x2}": "Compatible"})
    relogin(client, "xmpath")
    t = token(client, f"/service/lab/crossmatch/{rid2}")
    client.post(f"/service/lab/crossmatch/{rid2}/authorise", data={"_csrf": t, "choice": "authorise"})
    with app.app_context():
        x = get_db().execute("SELECT status, result FROM bb_crossmatches WHERE id = ?", (x2,)).fetchone()
        assert (x["status"], x["result"]) == ("Authorised", "Compatible")
    relogin(client, "admin", "admin-pass-123")
    assert "1/1" in client.get("/blood-bank/requests/").get_data(as_text=True)

    # Arabic: the new pages post English values
    arabic_pages_keep_english_values(app, client, {"bbreq", "bbxlab"}, 2)
    for page_url in (f"/emr/blood/request/{rid2}", f"/emr/blood/request/new?eid={eid2}", f"/service/lab/crossmatch/{rid2}"):
        html = client.get(page_url).get_data(as_text=True)
        assert 'dir="rtl"' in html
        for attrs, text in re.findall(r"<option([^>]*)>([^<]*)</option>", html):
            val = re.search(r'value="([^"]*)"', attrs)
            assert not re.search("[؀-ۿ]", val.group(1) if val else text), (page_url, attrs, text)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET language = 'en' WHERE username = 'admin'")
        db.commit()


def bb58c_stock(app, specs):
    """Blood Bank test helper: released (Available) units straight into stock, one donation each.
    specs = [(abo, rh, product_code)]; returns the unit ids in order."""
    ids = []
    with app.app_context():
        db = get_db()
        bag = db.execute("SELECT id FROM bb_bag_types ORDER BY id LIMIT 1").fetchone()["id"]
        store = db.execute("SELECT id FROM inv_stores WHERE is_blood_bank = 1").fetchone()["id"]
        for n, (abo, rh, code) in enumerate(specs):
            seq = db.execute("SELECT COUNT(*) FROM bb_donors").fetchone()[0] + 1
            did = db.execute("""INSERT INTO bb_donors (donor_no, id_type, id_number, full_name, gender, date_of_birth, phone)
                                VALUES (?, 'Passport', ?, ?, 'Male', '1990-01-01', '0500000000')""",
                             (f"BBDT{seq:06d}", f"TS{seq:06d}", f"Stock donor {seq}")).lastrowid
            prod = db.execute("SELECT * FROM bb_isbt_products WHERE product_code = ?", (code,)).fetchone()
            eid = db.execute("""INSERT INTO bb_donations (donation_no, donor_id, isbt_product_id, status)
                                VALUES (?, ?, ?, 'Collected')""", (f"DONT{seq:06d}", did, prod["id"])).lastrowid
            din = f"T9999{datetime.now():%y}{seq:06d}"
            cid = db.execute("""INSERT INTO bb_collections (donation_id, donor_id, din, bag_type_id, store_id, started_at,
                                                            ended_at, volume_ml, outcome, abo_group, rh_d, grouping_status)
                                VALUES (?, ?, ?, ?, ?, datetime('now', 'localtime'), datetime('now', 'localtime'), 450,
                                        'Complete', ?, ?, 'Authorised')""", (eid, did, din, bag, store, abo, rh)).lastrowid
            ids.append(db.execute("""INSERT INTO bb_units (unit_no, din, collection_id, donation_id, isbt_product_id,
                                                           product_code, product_name, volume_ml, abo_group, rh_d,
                                                           collected_at, expires_at, status, released_at)
                                     VALUES (?, ?, ?, ?, ?, ?, ?, 250, ?, ?, datetime('now', 'localtime'),
                                             datetime('now', 'localtime', '+30 days'), 'Available', datetime('now', 'localtime'))""",
                                  (din + code, din, cid, eid, prod["id"], code, prod["name"], abo, rh)).lastrowid)
        db.commit()
    return ids


def test_blood_bank_58c_issue_bedside_check_transfusion_reaction_return_recall(client, app):
    """58c-2: issue with charging, slip, bedside two-person check (wrong patient / unit blocked and logged), start with
    vitals, end (unit transfused), reaction → stopped + incident + investigation, timely / late return (charge
    reversed), emergency issue without cross-match, recall of an issued unit when its donor is blocked."""
    login(client)
    make_user(client, app, "txnurse", ["nursing_transfusion:view", "nursing_transfusion:edit"])
    make_user(client, app, "txnurse2", ["nursing_transfusion:view"])
    relogin(client, "admin", "admin-pass-123")
    with app.app_context():
        db = get_db()
        db.execute("UPDATE bb_settings SET result_source = 'Blood Bank' WHERE id = 1")
        svc = db.execute("SELECT id FROM services WHERE active = 1 AND category_id NOT IN "
                         "(SELECT id FROM service_categories WHERE name = 'Surgery') ORDER BY id LIMIT 1").fetchone()[0]
        db.execute("UPDATE bb_isbt_products SET service_id = ? WHERE product_code = 'E0154'", (svc,))
        db.commit()
        nurse2 = db.execute("SELECT id FROM users WHERE username = 'txnurse2'").fetchone()[0]
    u = bb58c_stock(app, [("O", "Positive", "E0154"), ("AB", "Positive", "E0664"), ("O", "Negative", "E0154"),
                          ("O", "Negative", "E0154"), ("A", "Positive", "E0154"), ("AB", "Negative", "E0664")])
    eid = enc_id(check_in(client, 1))
    rid = bb58c_ready_request(client, app, eid, {"Red Cells": 1, "Plasma": 1}, [u[0], u[1]])
    url = f"/emr/blood/request/{rid}"
    with app.app_context():
        xms = {r_["unit_id"]: r_["id"] for r_ in get_db().execute("SELECT * FROM bb_crossmatches WHERE request_id = ?", (rid,))}
        mrn = get_db().execute("SELECT p.mrn FROM bb_requests r JOIN patients p ON p.id = r.patient_id WHERE r.id = ?",
                               (rid,)).fetchone()[0]

    # issue: the receiver's name is required; red cells charged (service linked), plasma not (no service)
    t = token(client, url)
    r = client.post(f"/blood-bank/issue/request/{rid}", data={"_csrf": t, "xm_id": [str(xms[u[0]]), str(xms[u[1]])]},
                    follow_redirects=True)
    assert "Enter who collects the blood" in r.get_data(as_text=True)
    r = client.post(f"/blood-bank/issue/request/{rid}", data={"_csrf": t, "xm_id": [str(xms[u[0]]), str(xms[u[1]])],
                                                              "received_by_name": "Porter Saleh"})
    assert "/slip" in r.headers["Location"]
    slip = client.get(r.headers["Location"] + "&preview=1").get_data(as_text=True)
    assert "BLOOD ISSUE SLIP" in slip and "Porter Saleh" in slip
    with app.app_context():
        db = get_db()
        iss = {r_["unit_id"]: r_ for r_ in db.execute("SELECT * FROM bb_issues WHERE request_id = ?", (rid,))}
        assert db.execute("SELECT status FROM bb_units WHERE id = ?", (u[0],)).fetchone()[0] == "Issued"
        assert iss[u[0]]["order_id"] and db.execute("SELECT encounter_id FROM service_orders WHERE id = ?",
                                                    (iss[u[0]]["order_id"],)).fetchone()[0] == eid
        assert iss[u[1]]["order_id"] is None and "no linked service" in iss[u[1]]["charge_note"]
        din0 = db.execute("SELECT din FROM bb_units WHERE id = ?", (u[0],)).fetchone()[0]
    red, plasma = iss[u[0]]["id"], iss[u[1]]["id"]

    # bedside check: wrong patient and wrong unit are blocked and logged; a second nurse is required
    relogin(client, "txnurse")
    assert "Porter" not in client.get("/nursing/transfusion/").get_data(as_text=True)
    t = token(client, f"/nursing/transfusion/{red}")
    chk = {"_csrf": t, "scan_mrn": mrn, "scan_unit": f"={din0}00", "product_code": "E0154",
           "second_checker_id": str(nurse2), "chk_identity": "1", "chk_group": "1", "chk_expiry": "1"}
    r = client.post(f"/nursing/transfusion/{red}/check", data={**chk, "scan_mrn": "MRN-WRONG"}, follow_redirects=True)
    assert "WRONG PATIENT" in r.get_data(as_text=True)
    r = client.post(f"/nursing/transfusion/{red}/check", data={**chk, "product_code": "E0664"}, follow_redirects=True)
    assert "WRONG UNIT" in r.get_data(as_text=True)
    r = client.post(f"/nursing/transfusion/{red}/check", data={**chk, "second_checker_id": ""}, follow_redirects=True)
    assert "second nurse" in r.get_data(as_text=True)
    with app.app_context():
        logs = [r_["result"] for r_ in get_db().execute("SELECT result FROM bb_bedside_logs WHERE issue_id = ? ORDER BY id", (red,))]
        assert logs == ["Wrong patient", "Wrong unit"]
    r = client.post(f"/nursing/transfusion/{red}/start", data={"_csrf": t, "temperature": "36.8"}, follow_redirects=True)
    assert "Do the bedside check first." in r.get_data(as_text=True)
    client.post(f"/nursing/transfusion/{red}/check", data=chk)
    vit = {"temperature": "36.8", "pulse": "80", "bp_systolic": "118", "bp_diastolic": "74", "resp_rate": "16", "spo2": "98"}
    r = client.post(f"/nursing/transfusion/{red}/start", data={"_csrf": t, "temperature": "36.8"}, follow_redirects=True)
    assert "at least temperature, pulse and blood pressure" in r.get_data(as_text=True)
    client.post(f"/nursing/transfusion/{red}/start", data={"_csrf": t, **vit})
    client.post(f"/nursing/transfusion/{red}/vitals", data={"_csrf": t, "stage": "15 min", **vit})
    client.post(f"/nursing/transfusion/{red}/end", data={"_csrf": t, "volume_ml": "280", **vit})
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status FROM bb_issues WHERE id = ?", (red,)).fetchone()[0] == "Completed"
        assert db.execute("SELECT status FROM bb_units WHERE id = ?", (u[0],)).fetchone()[0] == "Transfused"
        assert [r_[0] for r_ in db.execute("SELECT stage FROM bb_transfusion_vitals WHERE issue_id = ? ORDER BY id", (red,))] \
            == ["Pre", "15 min", "Post"]
        din1 = db.execute("SELECT din FROM bb_units WHERE id = ?", (u[1],)).fetchone()[0]

    # plasma: started, then a severe reaction stops it, reports an incident, the blood bank investigates
    t = token(client, f"/nursing/transfusion/{plasma}")
    client.post(f"/nursing/transfusion/{plasma}/check", data={**chk, "_csrf": t, "scan_unit": din1, "product_code": "E0664"})
    client.post(f"/nursing/transfusion/{plasma}/start", data={"_csrf": t, **vit})
    client.post(f"/nursing/transfusion/{plasma}/reaction", data={"_csrf": t, "reaction_type": "Anaphylaxis",
                                                                 "severity": "Severe", "symptoms": "Wheeze, hypotension 80/40",
                                                                 "actions": "Stopped, adrenaline given", "volume_ml": "60",
                                                                 "bp_systolic": "80", "bp_diastolic": "40"})
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status FROM bb_issues WHERE id = ?", (plasma,)).fetchone()[0] == "Stopped"
        rx = db.execute("SELECT * FROM bb_reactions WHERE issue_id = ?", (plasma,)).fetchone()
        assert rx["status"] == "Open" and rx["severity"] == "Severe"
        inc = db.execute("SELECT * FROM incidents WHERE category = 'Blood / transfusion'").fetchone()
        assert inc["sentinel"] == 1 and inc["harm"] == "Severe"
    relogin(client, "admin", "admin-pass-123")
    assert "Anaphylaxis" in client.get("/blood-bank/issue/reactions").get_data(as_text=True)
    t = token(client, f"/blood-bank/issue/reactions/{rx['id']}")
    r = client.post(f"/blood-bank/issue/reactions/{rx['id']}", data={"_csrf": t, "investigation": "DAT negative"},
                    follow_redirects=True)
    assert "investigation and the outcome" in r.get_data(as_text=True)
    client.post(f"/blood-bank/issue/reactions/{rx['id']}", data={"_csrf": t, "investigation": "DAT negative, no haemolysis",
                                                                "outcome": "Allergic (anaphylactic) – probable"})
    with app.app_context():
        assert get_db().execute("SELECT status FROM bb_reactions WHERE id = ?", (rx["id"],)).fetchone()[0] == "Closed"

    # returns: in time with the cold chain → stock (charge reversed); late → discarded
    rid2 = bb58c_ready_request(client, app, eid, {"Red Cells": 3}, [u[2]])
    with app.app_context():
        x2 = get_db().execute("SELECT id FROM bb_crossmatches WHERE request_id = ? AND unit_id = ?", (rid2, u[2])).fetchone()[0]
    t = token(client, f"/emr/blood/request/{rid2}")
    client.post(f"/blood-bank/issue/request/{rid2}", data={"_csrf": t, "xm_id": str(x2), "received_by_name": "Nurse Hala"})
    with app.app_context():
        i2 = get_db().execute("SELECT * FROM bb_issues WHERE request_id = ?", (rid2,)).fetchone()
    client.post(f"/blood-bank/issue/{i2['id']}/return", data={"_csrf": t, "reason": "Surgery postponed", "cold_chain": "1"})
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status FROM bb_units WHERE id = ?", (u[2],)).fetchone()[0] == "Available"
        assert db.execute("SELECT status FROM service_orders WHERE id = ?", (i2["order_id"],)).fetchone()[0] == "Cancelled"
        assert db.execute("SELECT status FROM bb_issues WHERE id = ?", (i2["id"],)).fetchone()[0] == "Returned"
    bb58c_reserve(client, app, rid2, [u[2]])
    with app.app_context():
        x3 = get_db().execute("SELECT id FROM bb_crossmatches WHERE request_id = ? AND unit_id = ? AND status = 'Authorised'",
                              (rid2, u[2])).fetchone()[0]
    client.post(f"/blood-bank/issue/request/{rid2}", data={"_csrf": t, "xm_id": str(x3), "received_by_name": "Nurse Hala"})
    with app.app_context():
        db = get_db()
        i3 = db.execute("SELECT id FROM bb_issues WHERE request_id = ? AND status = 'Issued'", (rid2,)).fetchone()[0]
        db.execute("UPDATE bb_issues SET issued_at = datetime('now', 'localtime', '-2 hours') WHERE id = ?", (i3,))
        db.commit()
    r = client.post(f"/blood-bank/issue/{i3}/return", data={"_csrf": t, "reason": "Not used", "cold_chain": "1"},
                    follow_redirects=True)
    assert "Unit discarded" in r.get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT status FROM bb_units WHERE id = ?", (u[2],)).fetchone()[0] == "Discarded"

    # recall: the donor of an issued unit is blocked on a reactive result → the unit is recalled, the start refused
    bb58c_reserve(client, app, rid2, [u[3]])
    with app.app_context():
        db = get_db()
        x4 = db.execute("SELECT id FROM bb_crossmatches WHERE request_id = ? AND unit_id = ?", (rid2, u[3])).fetchone()[0]
        cid4 = db.execute("SELECT collection_id FROM bb_units WHERE id = ?", (u[3],)).fetchone()[0]
        test = db.execute("SELECT * FROM bb_tti_tests ORDER BY id LIMIT 1").fetchone()
        don4 = db.execute("SELECT donation_id FROM bb_collections WHERE id = ?", (cid4,)).fetchone()[0]
        tr_id = db.execute("""INSERT INTO bb_donation_tests (donation_id, collection_id, test_id, test_code, test_name, result,
                                                             attempt, entered_by, status)
                              VALUES (?, ?, ?, ?, ?, 'Reactive', 1, 1, 'Authorised')""",
                           (don4, cid4, test["id"], test["code"], test["name"])).lastrowid
        db.commit()
    client.post(f"/blood-bank/issue/request/{rid2}", data={"_csrf": t, "xm_id": str(x4), "received_by_name": "Nurse Hala"})
    t = token(client, f"/blood-bank/processing/{cid4}")
    r = client.post(f"/blood-bank/processing/{cid4}/decision/{tr_id}", data={"_csrf": t, "choice": "block",
                                                                             "block_type": "Permanent"}, follow_redirects=True)
    assert "flagged for recall" in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT recall_at FROM bb_units WHERE id = ?", (u[3],)).fetchone()[0] is not None
        i4 = db.execute("SELECT id FROM bb_issues WHERE unit_id = ?", (u[3],)).fetchone()[0]
        din3 = db.execute("SELECT din FROM bb_units WHERE id = ?", (u[3],)).fetchone()[0]
    relogin(client, "txnurse")
    t = token(client, f"/nursing/transfusion/{i4}")
    assert "Recalled" in client.get(f"/nursing/transfusion/{i4}").get_data(as_text=True)
    client.post(f"/nursing/transfusion/{i4}/check", data={**chk, "_csrf": t, "scan_unit": din3})
    r = client.post(f"/nursing/transfusion/{i4}/start", data={"_csrf": t, **vit}, follow_redirects=True)
    assert "The unit is recalled" in r.get_data(as_text=True)

    # emergency issue without cross-match: Emergency requests only; group O red cells / AB plasma
    relogin(client, "admin", "admin-pass-123")
    eid3 = enc_id(check_in(client, 2))
    t = token(client, f"/emr/blood/request/new?eid={eid3}")
    r = client.post(f"/emr/blood/request/new?eid={eid3}", data={"_csrf": t, "eid": str(eid3), "units_Red Cells": "1",
                                                               "units_Plasma": "1", "priority": "Emergency",
                                                               "indication": "Major trauma, haemorrhagic shock", "doctor_id": "1"})
    rid3 = int(r.headers["Location"].rsplit("/", 1)[1])
    page = client.get(f"/emr/blood/request/{rid3}").get_data(as_text=True)
    assert "Emergency issue without cross-match" in page
    t = token(client, f"/emr/blood/request/{rid3}")
    r = client.post(f"/blood-bank/issue/request/{rid3}/emergency", data={"_csrf": t, "unit_id": str(u[4]),
                                                                         "reason": "Haemorrhagic shock", "received_by_name": "ER nurse"},
                    follow_redirects=True)
    assert "must be group O" in r.get_data(as_text=True)
    r = client.post(f"/blood-bank/issue/request/{rid3}/emergency", data={"_csrf": t, "unit_id": [str(u[5])],
                                                                         "reason": "Haemorrhagic shock", "received_by_name": "ER nurse"},
                    follow_redirects=True)
    assert "EMERGENCY – NOT CROSS-MATCHED" in r.get_data(as_text=True)
    with app.app_context():
        e3 = get_db().execute("SELECT * FROM bb_issues WHERE request_id = ?", (rid3,)).fetchone()
        assert e3["emergency"] == 1 and e3["crossmatch_id"] is None
    t = token(client, f"/emr/blood/request/{rid}")
    client.post(f"/blood-bank/issue/request/{rid}/complete", data={"_csrf": t})
    with app.app_context():
        assert get_db().execute("SELECT status FROM bb_requests WHERE id = ?", (rid,)).fetchone()[0] == "Completed"

    # Arabic
    arabic_pages_keep_english_values(app, client, {"bbtx", "bbissue"}, 2)
    for page_url in (f"/nursing/transfusion/{i4}", f"/emr/blood/request/{rid3}", f"/blood-bank/issue/reactions/{rx['id']}"):
        html = client.get(page_url).get_data(as_text=True)
        assert 'dir="rtl"' in html
        for attrs, text in re.findall(r"<option([^>]*)>([^<]*)</option>", html):
            val = re.search(r'value="([^"]*)"', attrs)
            assert not re.search("[؀-ۿ]", val.group(1) if val else text), (page_url, attrs, text)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET language = 'en' WHERE username = 'admin'")
        db.commit()


def bb58c_ready_request(client, app, eid, items, unit_ids):
    """Blood Bank test helper (setting Blood Bank): a request on visit `eid` with `items` {category: units}, a valid
    authorised sample (group A+, screen negative) and `unit_ids` reserved and cross-matched compatible. Returns its id."""
    t = token(client, f"/emr/blood/request/new?eid={eid}")
    data = {"_csrf": t, "eid": str(eid), "priority": "Routine", "indication": "Anaemia", "doctor_id": "1",
            "consent_confirmed": "1", **{f"units_{c}": str(n) for c, n in items.items()}}
    r = client.post(f"/emr/blood/request/new?eid={eid}", data=data)
    rid = int(r.headers["Location"].rsplit("/", 1)[1])
    taken = (datetime.now() - timedelta(minutes=20)).strftime("%Y-%m-%dT%H:%M")
    client.post(f"/blood-bank/requests/{rid}/sample", data={"_csrf": t, "taken_at": taken, "taken_by_name": "Nurse Hala",
                                                           "label_checked": "1"})
    with app.app_context():
        sid = get_db().execute("SELECT id FROM bb_patient_samples WHERE request_id = ? ORDER BY id DESC", (rid,)).fetchone()[0]
    client.post(f"/blood-bank/requests/sample/{sid}/result", data={"_csrf": t, "abo_group": "A", "rh_d": "Positive",
                                                                   "antibody_screen": "Negative"})
    bb58c_reserve(client, app, rid, unit_ids)
    return rid


def bb58c_reserve(client, app, rid, unit_ids):
    """Blood Bank test helper: reserve units on a request and cross-match the red cells compatible (Immediate spin)."""
    t = token(client, f"/emr/blood/request/{rid}")
    client.post(f"/blood-bank/requests/{rid}/select", data={"_csrf": t, "unit_id": [str(x) for x in unit_ids]})
    with app.app_context():
        pend = [r_["id"] for r_ in get_db().execute("SELECT id FROM bb_crossmatches WHERE request_id = ? AND status = 'Pending'",
                                                    (rid,))]
    if pend:
        data = {"_csrf": t}
        for x in pend:
            data[f"method_{x}"], data[f"result_{x}"] = "Immediate spin", "Compatible"
        client.post(f"/blood-bank/requests/{rid}/crossmatch", data=data)


def test_cssd_59a_cycle_store_link_load_monitoring_release_issue_use_recall(client, app):
    """59a: set master with Item Master links; wash → pack (second person, packaging taken from the CSSD sub-store)
    → load (BI required with implants, BI item taken) → result (failure reprocesses) → implant quarantine until a
    negative BI, release by another person, early release only with override → sterile store → issue → use on a
    patient → receive dirty; a positive BI recalls a released load; expired packs go back to reprocessing."""
    from hms.inventory import stock_in
    login(client)
    cssd_bowie_dick(app)
    make_user(client, app, "cssdsup", ["cssd_process:view", "cssd_process:release", "cssd_process:override"])
    relogin(client, "admin", "admin-pass-123")
    with app.app_context():
        db = get_db()
        store = db.execute("SELECT id FROM inv_stores WHERE is_cssd = 1").fetchone()["id"]
        items = {r["code"]: r["id"] for r in db.execute("SELECT id, code FROM drug_items WHERE code LIKE 'CSSD-%'")}
        copies = {r["barcode"]: r["id"] for r in db.execute("SELECT id, barcode FROM cssd_copies")}
        washer = db.execute("SELECT id FROM cssd_machines WHERE kind = 'Washer-disinfector'").fetchone()["id"]
        steam = db.execute("SELECT * FROM cssd_machines WHERE kind = 'Steam'").fetchone()
        sup = db.execute("SELECT id FROM users WHERE username = 'cssdsup'").fetchone()["id"]
        pid1 = db.execute("SELECT id, mrn FROM patients ORDER BY id LIMIT 1").fetchone()
    assert {"CSSD-POUCH", "CSSD-WRAP", "CSSD-FILTER", "CSSD-BI-STEAM"} <= set(items) and steam["bi_item_id"] == items["CSSD-BI-STEAM"]

    # set master: an unknown item code is refused; a known one links the instrument to Item Master
    t = token(client, "/master/cssd/sets")
    base = {"_csrf": t, "code": "EYE-MIN", "name": "Eye minor set", "add_copies": "1", "active": "1"}
    r = client.post("/master/cssd/sets", data={**base, "items": "2 x Iris scissors [NOPE-1]"}, follow_redirects=True)
    assert "No active item with code NOPE-1" in r.get_data(as_text=True)
    client.post("/master/cssd/sets", data={**base, "items": "2 x Iris scissors\n1 x Lid speculum [CSSD-POUCH]"})
    with app.app_context():
        db = get_db()
        eye = db.execute("SELECT id FROM cssd_sets WHERE code = 'EYE-MIN'").fetchone()["id"]
        assert [(r_["qty"], r_["item_id"]) for r_ in db.execute("SELECT * FROM cssd_set_items WHERE set_id = ? ORDER BY sort", (eye,))] \
            == [(2, None), (1, items["CSSD-POUCH"])]
        assert db.execute("SELECT barcode FROM cssd_copies WHERE set_id = ?", (eye,)).fetchone()[0] == "EYE-MIN-01"

    lap, ortho = copies["LAP-MAJ-01"], copies["ORTHO-IMP-01"]
    t = token(client, "/cssd/")
    # wash: a failed cycle leaves the sets dirty, a passed one washes them
    client.post("/cssd/wash", data={"_csrf": t, "machine_id": str(washer), "cycle_no": "W-101", "result": "Fail",
                                    "copy_id": [str(lap), str(ortho)]})
    with app.app_context():
        assert get_db().execute("SELECT status FROM cssd_copies WHERE id = ?", (lap,)).fetchone()[0] == "Dirty"
    client.post("/cssd/wash", data={"_csrf": t, "machine_id": str(washer), "cycle_no": "W-102", "result": "Pass",
                                    "copy_id": [str(lap), str(ortho)]})

    # pack: a second person checks the count; the packaging must be in the CSSD sub-store
    cssd_inspect(client, app, lap)
    r = client.post(f"/cssd/pack/{lap}", data={"_csrf": t, "check": cssd_checks(app), "checked_by": "1"}, follow_redirects=True)
    assert "not yourself" in r.get_data(as_text=True)
    cssd_inspect(client, app, lap)
    r = client.post(f"/cssd/pack/{lap}", data={"_csrf": t, "check": cssd_checks(app), "checked_by": str(sup)}, follow_redirects=True)
    assert "Not enough SMS sterilization wrap" in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        for code, qty in (("CSSD-WRAP", 10), ("CSSD-FILTER", 5), ("CSSD-BI-STEAM", 5), ("CSSD-POUCH", 10)):
            stock_in(db, store, items[code], qty, "GRN", "TEST", None, "LOT1", (date.today() + timedelta(days=300)).isoformat(), 1)
        db.commit()
    for cid in (lap, ortho):
        cssd_inspect(client, app, cid)
        client.post(f"/cssd/pack/{cid}", data={"_csrf": t, "check": cssd_checks(app), "checked_by": str(sup)})
    with app.app_context():
        db = get_db()
        wraps = db.execute("SELECT SUM(qty) FROM stock_batches WHERE store_id = ? AND item_id = ?", (store, items["CSSD-WRAP"])).fetchone()[0]
        assert wraps == 8  # double wrap takes two sheets
        packs = {r_["copy_id"]: r_["id"] for r_ in db.execute("SELECT id, copy_id FROM cssd_packs")}

    # load: implants need a BI and its lot; the BI comes out of the CSSD store
    load = {"_csrf": t, "machine_id": str(steam["id"]), "program": "134 °C 4 min (wrapped)", "cycle_no": "C-501",
            "pack_id": [str(packs[lap]), str(packs[ortho])]}
    r = client.post("/cssd/load", data=load, follow_redirects=True)
    assert "needs a biological indicator" in r.get_data(as_text=True)
    r = client.post("/cssd/load", data={**load, "bi_used": "1"}, follow_redirects=True)
    assert "Enter the biological indicator lot." in r.get_data(as_text=True)
    r = client.post("/cssd/load", data={**load, "bi_used": "1", "bi_lot": "BI-7788"})
    lid = int(r.headers["Location"].rsplit("/", 1)[1])
    with app.app_context():
        assert get_db().execute("SELECT SUM(qty) FROM stock_batches WHERE store_id = ? AND item_id = ?",
                                (store, items["CSSD-BI-STEAM"])).fetchone()[0] == 4

    # a failed check fails the load: the sets go back to reprocessing
    res = {"_csrf": t, "physical_ok": "Pass", "external_ci_ok": "Pass", "internal_ci_ok": "Fail", "pcd_ok": "Pass"}
    r = client.post(f"/cssd/load/{lid}/result", data=res, follow_redirects=True)
    assert "Describe the failure." in r.get_data(as_text=True)
    client.post(f"/cssd/load/{lid}/result", data={**res, "result_note": "Internal CI not changed in ORTHO set"})
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status FROM cssd_loads WHERE id = ?", (lid,)).fetchone()[0] == "Failed"
        assert {r_[0] for r_ in db.execute("SELECT status FROM cssd_copies WHERE id IN (?, ?)", (lap, ortho))} == {"Dirty"}

    # again: wash, pack, load; checks pass → the implant load waits for the BI
    client.post("/cssd/wash", data={"_csrf": t, "machine_id": str(washer), "cycle_no": "W-103", "result": "Pass",
                                    "copy_id": [str(lap), str(ortho)]})
    for cid in (lap, ortho):
        cssd_inspect(client, app, cid)
        client.post(f"/cssd/pack/{cid}", data={"_csrf": t, "check": cssd_checks(app), "checked_by": str(sup)})
    with app.app_context():
        packs = {r_["copy_id"]: r_["id"] for r_ in get_db().execute("SELECT id, copy_id FROM cssd_packs WHERE status = 'Packed'")}
    r = client.post("/cssd/load", data={**load, "cycle_no": "C-502", "bi_used": "1", "bi_lot": "BI-7788",
                                        "pack_id": [str(packs[lap]), str(packs[ortho])]})
    lid = int(r.headers["Location"].rsplit("/", 1)[1])
    client.post(f"/cssd/load/{lid}/result", data={**res, "_csrf": t, "internal_ci_ok": "Pass"})
    with app.app_context():
        assert get_db().execute("SELECT status FROM cssd_loads WHERE id = ?", (lid,)).fetchone()[0] == "Quarantine"
    r = client.post(f"/cssd/load/{lid}/release", data={"_csrf": t}, follow_redirects=True)
    assert "waits for a negative biological indicator" in r.get_data(as_text=True)
    r = client.post(f"/cssd/load/{lid}/early", data={"_csrf": t, "reason": "Emergency fixation"}, follow_redirects=True)
    assert "someone other than the operator" in r.get_data(as_text=True)
    client.post(f"/cssd/load/{lid}/bi", data={"_csrf": t, "bi_result": "Negative"})
    r = client.post(f"/cssd/load/{lid}/release", data={"_csrf": t}, follow_redirects=True)
    assert "someone other than the operator" in r.get_data(as_text=True)
    relogin(client, "cssdsup")
    t = token(client, f"/cssd/load/{lid}")
    client.post(f"/cssd/load/{lid}/release", data={"_csrf": t})
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status FROM cssd_loads WHERE id = ?", (lid,)).fetchone()[0] == "Released"
        k = db.execute("SELECT * FROM cssd_packs WHERE copy_id = ? ORDER BY id DESC", (lap,)).fetchone()
        assert k["status"] == "Sterile" and k["expires_at"][:10] == (date.today() + timedelta(days=30)).isoformat()
    assert "IMPLANTS" in client.get(f"/cssd/pack/{packs[ortho]}/label?preview=1").get_data(as_text=True)

    # issue to a department, use on a patient, receive back dirty
    relogin(client, "admin", "admin-pass-123")
    t = token(client, "/cssd/?tab=store")
    with app.app_context():
        loc = get_db().execute("SELECT id FROM cssd_locations WHERE kind = 'Procedure room'").fetchone()["id"]
    r = client.post("/cssd/issue", data={"_csrf": t, "copy_code": ["LAP-MAJ-01"], "location_id": str(loc)}, follow_redirects=True)
    assert "Enter who collects the sets." in r.get_data(as_text=True)
    # ticked and scanned at once: issued once
    r = client.post("/cssd/issue", data={"_csrf": t, "codes": "LAP-MAJ-01 ORTHO-IMP-01", "copy_code": ["LAP-MAJ-01"],
                                         "location_id": str(loc), "received_by_name": "OT nurse Amal"}, follow_redirects=True)
    assert "2 packs issued." in r.get_data(as_text=True)
    r = client.post(f"/cssd/pack/{k['id']}/use", data={"_csrf": t, "mrn": "NO-SUCH"}, follow_redirects=True)
    assert "No patient with MRN" in r.get_data(as_text=True)
    client.post(f"/cssd/pack/{k['id']}/use", data={"_csrf": t, "mrn": pid1["mrn"]})
    client.post("/cssd/receive", data={"_csrf": t, "codes": "LAP-MAJ-01, ORTHO-IMP-01", "department_id": "1"})
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status, patient_id FROM cssd_packs WHERE id = ?", (k["id"],)).fetchone()[:] == ("Used", pid1["id"])
        assert db.execute("SELECT status FROM cssd_packs WHERE id = ?", (packs[ortho],)).fetchone()[0] == "Used"
        assert db.execute("SELECT status FROM cssd_copies WHERE id = ?", (lap,)).fetchone()[0] == "Dirty"
        assert len(db.execute("SELECT id FROM cssd_events WHERE copy_id = ?", (lap,)).fetchall()) >= 8
    hist = client.get(f"/cssd/copy/{lap}").get_data(as_text=True)
    assert "Used" in hist and pid1["mrn"] in hist and "W-103" in hist
    with app.app_context():
        db = get_db()
        k_wash = db.execute("SELECT w.cycle_no FROM cssd_packs k JOIN cssd_washes w ON w.id = k.wash_id WHERE k.id = ?",
                            (k["id"],)).fetchone()[0]
        assert k_wash == "W-103"  # the pack keeps its own wash cycle

    # a positive BI on a released load recalls its packs not yet used
    mn = copies["MINOR-01"]
    client.post("/cssd/wash", data={"_csrf": t, "machine_id": str(washer), "cycle_no": "W-104", "result": "Pass", "copy_id": [str(mn)]})
    cssd_inspect(client, app, mn)
    client.post(f"/cssd/pack/{mn}", data={"_csrf": t, "check": cssd_checks(app), "checked_by": str(sup)})
    with app.app_context():
        pk = get_db().execute("SELECT id FROM cssd_packs WHERE copy_id = ? AND status = 'Packed'", (mn,)).fetchone()["id"]
    r = client.post("/cssd/load", data={"_csrf": t, "machine_id": str(steam["id"]), "cycle_no": "C-503", "bi_used": "1",
                                        "bi_lot": "BI-7789", "pack_id": [str(pk)]})
    lid2 = int(r.headers["Location"].rsplit("/", 1)[1])
    client.post(f"/cssd/load/{lid2}/result", data={**res, "_csrf": t, "internal_ci_ok": "Pass"})
    relogin(client, "cssdsup")
    t = token(client, f"/cssd/load/{lid2}")
    r = client.post(f"/cssd/load/{lid2}/release", data={"_csrf": t}, follow_redirects=True)
    assert "Load released" in r.get_data(as_text=True), re.findall(r'class="flash[^"]*">([^<]*)', r.get_data(as_text=True))
    relogin(client, "admin", "admin-pass-123")
    t = token(client, f"/cssd/load/{lid2}")
    client.post(f"/cssd/load/{lid2}/bi", data={"_csrf": t, "bi_result": "Positive"})
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status FROM cssd_loads WHERE id = ?", (lid2,)).fetchone()[0] == "Recalled"
        assert db.execute("SELECT status FROM cssd_packs WHERE id = ?", (pk,)).fetchone()[0] == "Recalled"
        assert db.execute("SELECT status FROM cssd_copies WHERE id = ?", (mn,)).fetchone()[0] == "Dirty"

    # expired sterile packs go back to reprocessing
    eye_c = copies.get("EYE-MIN-01") or get_db_copy(app, "EYE-MIN-01")
    client.post("/cssd/wash", data={"_csrf": t, "machine_id": str(washer), "cycle_no": "W-105", "result": "Pass", "copy_id": [str(eye_c)]})
    cssd_inspect(client, app, eye_c)
    client.post(f"/cssd/pack/{eye_c}", data={"_csrf": t, "check": cssd_checks(app), "checked_by": str(sup), "packaging_id": "1"})
    with app.app_context():
        pk2 = get_db().execute("SELECT id FROM cssd_packs WHERE copy_id = ? AND status = 'Packed'", (eye_c,)).fetchone()["id"]
    r = client.post("/cssd/load", data={"_csrf": t, "machine_id": str(steam["id"]), "cycle_no": "C-504", "pack_id": [str(pk2)]})
    lid3 = int(r.headers["Location"].rsplit("/", 1)[1])
    client.post(f"/cssd/load/{lid3}/result", data={**res, "_csrf": t, "internal_ci_ok": "Pass"})
    relogin(client, "cssdsup")
    t = token(client, f"/cssd/load/{lid3}")
    client.post(f"/cssd/load/{lid3}/release", data={"_csrf": t})
    with app.app_context():
        db = get_db()
        db.execute("UPDATE cssd_packs SET expires_at = datetime('now', 'localtime', '-1 day') WHERE id = ?", (pk2,))
        db.commit()
    relogin(client, "admin", "admin-pass-123")
    assert "sterile packs have expired" in client.get("/cssd/?tab=store").get_data(as_text=True)
    t = token(client, "/cssd/")
    client.post("/cssd/expired", data={"_csrf": t})
    with app.app_context():
        assert get_db().execute("SELECT status FROM cssd_packs WHERE id = ?", (pk2,)).fetchone()[0] == "Expired"

    # Arabic: the CSSD pages post English values
    arabic_pages_keep_english_values(app, client, {"cssd", "cssdmaster"}, 4)
    for page_url in (f"/cssd/load/{lid}", f"/cssd/copy/{lap}", "/cssd/?tab=washed", "/cssd/?tab=packed", "/cssd/?tab=store"):
        html = client.get(page_url).get_data(as_text=True)
        assert 'dir="rtl"' in html
        for attrs, text in re.findall(r"<option([^>]*)>([^<]*)</option>", html):
            val = re.search(r'value="([^"]*)"', attrs)
            assert not re.search("[؀-ۿ]", val.group(1) if val else text), (page_url, attrs, text)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET language = 'en' WHERE username = 'admin'")
        db.commit()


def get_db_copy(app, barcode):
    """CSSD test helper: a set copy's id by barcode."""
    with app.app_context():
        return get_db().execute("SELECT id FROM cssd_copies WHERE barcode = ?", (barcode,)).fetchone()["id"]


def test_cssd_59a_sets_mapped_to_surgery_issued_for_the_case_and_confirmed_in_theatre(client, app):
    """59a: a set mapped to the surgery service is listed when issuing for the operation; the pack carries the
    patient, goes to the theatre's location, shows on the ward checklist and is confirmed used on the theatre case."""
    login(client)
    cssd_bowie_dick(app)
    make_user(client, app, "cssdsup2", ["cssd_process:view", "cssd_process:release"])
    relogin(client, "admin", "admin-pass-123")
    rid = ot_ready_request(client, app)
    with app.app_context():
        db = get_db()
        s001 = db.execute("SELECT id FROM services WHERE code = 'S001'").fetchone()[0]
        lap_set = db.execute("SELECT * FROM cssd_sets WHERE code = 'LAP-MAJ'").fetchone()
        items = "\n".join(f"{r['qty']} x {r['name']}" for r in db.execute("SELECT * FROM cssd_set_items WHERE set_id = ?",
                                                                          (lap_set["id"],)))
        store = db.execute("SELECT id FROM inv_stores WHERE is_cssd = 1").fetchone()["id"]
        wrap = db.execute("SELECT id FROM drug_items WHERE code = 'CSSD-WRAP'").fetchone()["id"]
        from hms.inventory import stock_in
        stock_in(db, store, wrap, 10, "GRN", "TEST", None, "LOT1", (date.today() + timedelta(days=300)).isoformat(), 1)
        washer = db.execute("SELECT id FROM cssd_machines WHERE kind = 'Washer-disinfector'").fetchone()["id"]
        steam = db.execute("SELECT id FROM cssd_machines WHERE kind = 'Steam'").fetchone()["id"]
        sup = db.execute("SELECT id FROM users WHERE username = 'cssdsup2'").fetchone()["id"]
        cid = db.execute("SELECT id FROM cssd_copies WHERE barcode = 'LAP-MAJ-02'").fetchone()["id"]
        patient = db.execute("SELECT patient_id, encounter_id FROM ot_requests WHERE id = ?", (rid,)).fetchone()
        db.commit()
    t = token(client, f"/master/cssd/sets/{lap_set['id']}")
    r = client.post(f"/master/cssd/sets/{lap_set['id']}", data={"_csrf": t, "code": "LAP-MAJ", "name": lap_set["name"],
                                                               "items": items, "packaging_id": str(lap_set["packaging_id"]),
                                                               "service_id": [str(s001)], "active": "1"}, follow_redirects=True)
    assert "For:" in r.get_data(as_text=True)
    # sterilize one copy
    t = token(client, "/cssd/")
    client.post("/cssd/wash", data={"_csrf": t, "machine_id": str(washer), "cycle_no": "W-1", "result": "Pass", "copy_id": [str(cid)]})
    cssd_inspect(client, app, cid)
    client.post(f"/cssd/pack/{cid}", data={"_csrf": t, "check": cssd_checks(app), "checked_by": str(sup)})
    with app.app_context():
        pk = get_db().execute("SELECT id FROM cssd_packs WHERE copy_id = ?", (cid,)).fetchone()["id"]
    r = client.post("/cssd/load", data={"_csrf": t, "machine_id": str(steam), "cycle_no": "C-1", "pack_id": [str(pk)]})
    lid = int(r.headers["Location"].rsplit("/", 1)[1])
    client.post(f"/cssd/load/{lid}/result", data={"_csrf": t, "physical_ok": "Pass", "external_ci_ok": "Pass",
                                                  "internal_ci_ok": "Pass", "pcd_ok": "Pass"})
    relogin(client, "cssdsup2")
    t = token(client, f"/cssd/load/{lid}")
    client.post(f"/cssd/load/{lid}/release", data={"_csrf": t})
    relogin(client, "admin", "admin-pass-123")

    # issue for the surgery: the mapped set is listed with its sterile count; the theatre's location is preselected
    page = client.get(f"/cssd/issue?ot_request_id={rid}").get_data(as_text=True)
    assert "Major laparotomy set" in page and "LAP-MAJ-02" in page and "LAP-MAJ-01" not in page
    with app.app_context():
        ot_loc = get_db().execute("""SELECT l.id FROM cssd_locations l JOIN ot_theatres t ON t.id = l.theatre_id
                                     WHERE t.name = 'OT 1'""").fetchone()["id"]
    assert f'value="{ot_loc}" selected' in page
    t = token(client, f"/cssd/issue?ot_request_id={rid}")
    client.post("/cssd/issue", data={"_csrf": t, "ot_request_id": str(rid), "copy_code": ["LAP-MAJ-02"],
                                     "location_id": str(ot_loc), "received_by_name": "OT tech Faisal"})
    with app.app_context():
        k = get_db().execute("SELECT * FROM cssd_packs WHERE id = ?", (pk,)).fetchone()
        assert (k["status"], k["patient_id"], k["encounter_id"], k["ot_request_id"], k["location_id"]) == \
            ("Issued", patient["patient_id"], patient["encounter_id"], rid, ot_loc)
    assert "1 of 1 issued by CSSD" in client.get(f"/nursing/preop/request/{rid}").get_data(as_text=True)

    # theatre: the nurse confirms the pack opened on the patient
    ot_through_theatre(client, app, rid, [("S001", "N/A")], minutes=60)
    case = client.get(f"/ot/case/{rid}").get_data(as_text=True)
    assert "Sterile instrument packs" in case and "LAP-MAJ-02" in case
    t = token(client, f"/ot/case/{rid}")
    client.post(f"/ot/case/{rid}/cssd", data={"_csrf": t, "pack_id": [str(pk)]})
    with app.app_context():
        db = get_db()
        k = db.execute("SELECT * FROM cssd_packs WHERE id = ?", (pk,)).fetchone()
        assert k["status"] == "Used" and k["ot_case_id"] == db.execute("SELECT id FROM ot_cases WHERE request_id = ?",
                                                                       (rid,)).fetchone()[0]
    # a recall of that load now lists the patient
    assert patient["patient_id"] and "Used" in client.get(f"/cssd/load/{lid}").get_data(as_text=True)


def cssd_checks(app):
    """CSSD test helper: ids of the active packing checklist items (all must be ticked)."""
    with app.app_context():
        return [str(r[0]) for r in get_db().execute(
            "SELECT id FROM cssd_checklist_items WHERE stage = 'Packing' AND active = 1")]


def cssd_inspect(client, app, cid, found=None):
    """CSSD test helper: inspect a washed copy against its current version (all found, or `found` {index: n})."""
    import json
    with app.app_context():
        db = get_db()
        set_id = db.execute("SELECT set_id FROM cssd_copies WHERE id = ?", (cid,)).fetchone()[0]
        items = json.loads(db.execute("SELECT items_json FROM cssd_set_versions WHERE set_id = ? ORDER BY version_no DESC",
                                      (set_id,)).fetchone()[0])
        checks = [str(r[0]) for r in db.execute("SELECT id FROM cssd_checklist_items WHERE stage = 'Inspection' AND active = 1")]
    t = token(client, f"/cssd/inspect/{cid}")
    data = {"_csrf": t, "check": checks}
    for n, e in enumerate(items):
        data[f"found_{n}"] = str((found or {}).get(n, e["qty"]))
        data[f"damaged_{n}"] = "0"
    return client.post(f"/cssd/inspect/{cid}", data=data, follow_redirects=True)



def test_cssd_59b1_versions_receipts_inspection_checklist_and_procedure_order(client, app):
    """59b-1: changing a set's instruments makes a new version (old packs keep theirs); receiving gives a receipt
    number; packing needs an inspection against the current version and the full packing checklist; a shortfall is
    a discrepancy and the pack is labelled incomplete; a pack is issued for an OP procedure order with the patient."""
    login(client)
    make_user(client, app, "cssdchk", ["cssd_process:view"])
    relogin(client, "admin", "admin-pass-123")
    with app.app_context():
        db = get_db()
        mset = db.execute("SELECT * FROM cssd_sets WHERE code = 'MINOR'").fetchone()
        cid = db.execute("SELECT id FROM cssd_copies WHERE barcode = 'MINOR-01'").fetchone()["id"]
        washer = db.execute("SELECT id FROM cssd_machines WHERE kind = 'Washer-disinfector'").fetchone()["id"]
        sup = db.execute("SELECT id FROM users WHERE username = 'cssdchk'").fetchone()["id"]
        store = db.execute("SELECT id FROM inv_stores WHERE is_cssd = 1").fetchone()["id"]
        pouch = db.execute("SELECT id FROM drug_items WHERE code = 'CSSD-POUCH'").fetchone()["id"]
        from hms.inventory import stock_in
        stock_in(db, store, pouch, 10, "GRN", "TEST", None, "L1", (date.today() + timedelta(days=300)).isoformat(), 1)
        assert db.execute("SELECT version_no FROM cssd_set_versions WHERE set_id = ?", (mset["id"],)).fetchone()[0] == 1
        db.commit()

    # receiving: a receipt number; scanning a set that is already dirty is refused
    t = token(client, "/cssd/")
    r = client.post("/cssd/receive", data={"_csrf": t, "codes": "MINOR-01"}, follow_redirects=True)
    assert "already waiting for reprocessing" in r.get_data(as_text=True)
    client.post("/cssd/wash", data={"_csrf": t, "machine_id": str(washer), "cycle_no": "W-9", "result": "Pass", "copy_id": [str(cid)]})

    # packing without an inspection, then without the checklist, is refused
    r = client.post(f"/cssd/pack/{cid}", data={"_csrf": t, "check": cssd_checks(app), "checked_by": str(sup)}, follow_redirects=True)
    assert "Inspect the set against its instrument list" in r.get_data(as_text=True)
    r = client.post(f"/cssd/inspect/{cid}", data={"_csrf": t, "found_0": "1"}, follow_redirects=True)
    assert "Tick every item of the inspection checklist" in r.get_data(as_text=True)
    # one mosquito forceps missing (item 2 expects 2) → discrepancy
    r = cssd_inspect(client, app, cid, found={2: 1})
    assert "Discrepancy recorded" in r.get_data(as_text=True)
    r = client.post(f"/cssd/pack/{cid}", data={"_csrf": t, "check": cssd_checks(app)[:-1], "checked_by": str(sup)}, follow_redirects=True)
    assert "Tick every item of the packing checklist." in r.get_data(as_text=True)
    client.post(f"/cssd/pack/{cid}", data={"_csrf": t, "check": cssd_checks(app), "checked_by": str(sup)})
    with app.app_context():
        db = get_db()
        k = db.execute("SELECT * FROM cssd_packs WHERE copy_id = ?", (cid,)).fetchone()
        v1 = db.execute("SELECT id FROM cssd_set_versions WHERE set_id = ? AND version_no = 1", (mset["id"],)).fetchone()[0]
        assert k["count_ok"] == 0 and "Mosquito forceps: 1/2" in k["count_note"] and k["version_id"] == v1
        assert len(__import__("json").loads(k["checklist_json"])) == len(cssd_checks(app))
    assert "INCOMPLETE" in client.get(f"/cssd/pack/{k['id']}/label?preview=1").get_data(as_text=True)

    # a new composition makes version 2; the pack keeps version 1
    t = token(client, f"/master/cssd/sets/{mset['id']}")
    client.post(f"/master/cssd/sets/{mset['id']}", data={"_csrf": t, "code": "MINOR", "name": mset["name"],
                                                          "items": "1 x Scalpel handle No. 3\n1 x Iris scissors\n3 x Mosquito forceps\n1 x Needle holder",
                                                          "packaging_id": str(mset["packaging_id"]), "version_note": "Extra forceps",
                                                          "active": "1"})
    page = client.get(f"/master/cssd/sets/{mset['id']}").get_data(as_text=True)
    assert "Composition versions" in page and "Extra forceps" in page and "v2" in page
    # saving again without a change keeps version 2
    client.post(f"/master/cssd/sets/{mset['id']}", data={"_csrf": t, "code": "MINOR", "name": mset["name"],
                                                          "items": "1 x Scalpel handle No. 3\n1 x Iris scissors\n3 x Mosquito forceps\n1 x Needle holder",
                                                          "packaging_id": str(mset["packaging_id"]), "active": "1"})
    with app.app_context():
        db = get_db()
        assert [r_[0] for r_ in db.execute("SELECT version_no FROM cssd_set_versions WHERE set_id = ? ORDER BY 1", (mset["id"],))] == [1, 2]
        assert db.execute("SELECT version_id FROM cssd_packs WHERE id = ?", (k["id"],)).fetchone()[0] == v1

    # receive the second copy back from a location: receipt number and lines
    with app.app_context():
        db = get_db()
        loc = db.execute("SELECT id FROM cssd_locations WHERE kind = 'ER'").fetchone()["id"]
        c2 = db.execute("SELECT id FROM cssd_copies WHERE barcode = 'MINOR-02'").fetchone()["id"]
        db.execute("UPDATE cssd_copies SET status = 'Issued' WHERE id = ?", (c2,))
        db.commit()
    r = client.post("/cssd/receive", data={"_csrf": t, "codes": "MINOR-02, minor-02", "location_id": str(loc)}, follow_redirects=True)
    assert re.search(r"Receipt CSR\d{10}: 1 sets received", r.get_data(as_text=True))
    with app.app_context():
        rc = get_db().execute("SELECT * FROM cssd_receipts ORDER BY id DESC").fetchone()
        assert rc["location_id"] == loc and get_db().execute(
            "SELECT COUNT(*) FROM cssd_receipt_lines WHERE receipt_id = ?", (rc["id"],)).fetchone()[0] == 1

    # an OP procedure mapped to the set: issue for the order carries the patient
    with app.app_context():
        db = get_db()
        p001 = db.execute("SELECT id FROM services WHERE code = 'P001'").fetchone()[0]
        db.execute("INSERT INTO cssd_service_sets (service_id, set_id) VALUES (?, ?)", (p001, mset["id"]))
        db.execute("UPDATE cssd_packs SET status = 'Sterile', expires_at = datetime('now', 'localtime', '+30 days') WHERE id = ?", (k["id"],))
        db.execute("UPDATE cssd_copies SET status = 'Sterile' WHERE id = ?", (cid,))
        db.commit()
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        pid = get_db().execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
    order_services(client, pid, eid, [str(p001)])
    with app.app_context():
        oid = get_db().execute("SELECT id FROM service_orders WHERE encounter_id = ? AND service_id = ?", (eid, p001)).fetchone()[0]
    page = client.get("/cssd/issue").get_data(as_text=True)
    assert "Procedure order" in page and "Simple Dressing" in page
    page = client.get(f"/cssd/issue?service_order_id={oid}").get_data(as_text=True)
    assert "Minor procedure set" in page and "MINOR-01" in page
    t = token(client, f"/cssd/issue?service_order_id={oid}")
    client.post("/cssd/issue", data={"_csrf": t, "service_order_id": str(oid), "copy_code": ["MINOR-01"], "location_id": str(loc),
                                     "received_by_name": "Nurse Reem"})
    with app.app_context():
        k2 = get_db().execute("SELECT * FROM cssd_packs WHERE id = ?", (k["id"],)).fetchone()
        assert (k2["status"], k2["service_order_id"], k2["patient_id"], k2["encounter_id"]) == ("Issued", oid, pid, eid)


def cssd_bowie_dick(app, result="Pass"):
    """CSSD test helper: today's Bowie-Dick test on every steam sterilizer (loads need a passed one)."""
    with app.app_context():
        db = get_db()
        db.execute("""INSERT INTO cssd_qc_tests (machine_id, test, result, note)
                      SELECT id, 'Bowie-Dick', ?, 'test' FROM cssd_machines WHERE kind = 'Steam'""", (result,))
        db.commit()


def test_cssd_59b2_bowie_dick_gate_qc_log_and_repairs(client, app):
    """59b-2: a steam load needs today's passed Bowie-Dick test (a failed one takes the sterilizer out of use);
    the QC page shows due / failed tests and records results (failure needs a note); damaged or missing instruments
    found at inspection open repair records that are followed to closure."""
    login(client)
    make_user(client, app, "cssdq", ["cssd_process:view"])
    relogin(client, "admin", "admin-pass-123")
    with app.app_context():
        db = get_db()
        steam = db.execute("SELECT id FROM cssd_machines WHERE kind = 'Steam'").fetchone()["id"]
        washer = db.execute("SELECT id FROM cssd_machines WHERE kind = 'Washer-disinfector'").fetchone()["id"]
        cid = db.execute("SELECT id FROM cssd_copies WHERE barcode = 'DELIVERY-01'").fetchone()["id"]
        sup = db.execute("SELECT id FROM users WHERE username = 'cssdq'").fetchone()["id"]
        store = db.execute("SELECT id FROM inv_stores WHERE is_cssd = 1").fetchone()["id"]
        wrap = db.execute("SELECT id FROM drug_items WHERE code = 'CSSD-WRAP'").fetchone()["id"]
        from hms.inventory import stock_in
        stock_in(db, store, wrap, 10, "GRN", "TEST", None, "L1", (date.today() + timedelta(days=300)).isoformat(), 1)
        db.commit()
    page = client.get("/cssd/qc/").get_data(as_text=True)
    assert "Bowie-Dick" in page and "Daily – blocks loads" in page
    assert "Bowie-Dick – Due" in client.get("/cssd/").get_data(as_text=True)

    # inspection with one damaged and one missing instrument → two repair records
    t = token(client, "/cssd/")
    client.post("/cssd/wash", data={"_csrf": t, "machine_id": str(washer), "cycle_no": "W-1", "result": "Pass", "copy_id": [str(cid)]})
    with app.app_context():
        import json as _j
        items = _j.loads(get_db().execute("""SELECT items_json FROM cssd_set_versions v JOIN cssd_copies c ON c.set_id = v.set_id
                                              WHERE c.id = ? ORDER BY version_no DESC""", (cid,)).fetchone()[0])
        checks = [str(r_[0]) for r_ in get_db().execute("SELECT id FROM cssd_checklist_items WHERE stage = 'Inspection'")]
    data = {"_csrf": t, "check": checks}
    for n, e in enumerate(items):
        data[f"found_{n}"], data[f"damaged_{n}"] = str(e["qty"]), "0"
    data["damaged_1"] = "1"        # episiotomy scissors damaged
    data["found_0"] = "1"          # one cord clamp forceps missing (2 expected)
    client.post(f"/cssd/inspect/{cid}", data=data)
    with app.app_context():
        reps = get_db().execute("SELECT * FROM cssd_repairs WHERE copy_id = ? ORDER BY id", (cid,)).fetchall()
        assert [(r_["reason"], r_["instrument"], r_["qty"]) for r_ in reps] == \
            [("Missing", "Cord clamp forceps", 1), ("Damaged", "Episiotomy scissors", 1)]
    assert "Episiotomy scissors" in client.get("/cssd/qc/repairs").get_data(as_text=True)
    t = token(client, "/cssd/qc/repairs")
    r = client.post("/cssd/qc/repairs", data={"_csrf": t, "repair_id": str(reps[1]["id"]), "status": "Sent for repair"}, follow_redirects=True)
    assert "Enter who repairs the instrument." in r.get_data(as_text=True)
    client.post("/cssd/qc/repairs", data={"_csrf": t, "repair_id": str(reps[1]["id"]), "status": "Sent for repair", "vendor": "Medi-Tech Riyadh"})
    client.post("/cssd/qc/repairs", data={"_csrf": t, "repair_id": str(reps[1]["id"]), "status": "Repaired"})
    r = client.post("/cssd/qc/repairs", data={"_csrf": t, "repair_id": str(reps[0]["id"]), "status": "Condemned"}, follow_redirects=True)
    assert "reason for condemning" in r.get_data(as_text=True)
    client.post("/cssd/qc/repairs", data={"_csrf": t, "repair_id": str(reps[0]["id"]), "status": "Found", "note": "In the OT tray"})
    with app.app_context():
        assert [r_[0] for r_ in get_db().execute("SELECT status FROM cssd_repairs WHERE copy_id = ? ORDER BY id", (cid,))] == ["Found", "Repaired"]
    assert "Episiotomy scissors" not in client.get("/cssd/qc/repairs").get_data(as_text=True)

    # pack and try to load without a Bowie-Dick test
    client.post(f"/cssd/pack/{cid}", data={"_csrf": t, "check": cssd_checks(app), "checked_by": str(sup)})
    with app.app_context():
        pk = get_db().execute("SELECT id FROM cssd_packs WHERE copy_id = ?", (cid,)).fetchone()["id"]
    load = {"_csrf": t, "machine_id": str(steam), "cycle_no": "C-1", "pack_id": [str(pk)]}
    r = client.post("/cssd/load", data=load, follow_redirects=True)
    assert "record today&#39;s Bowie-Dick test before the first load" in r.get_data(as_text=True)
    # a failed test needs a note and blocks the sterilizer
    t = token(client, "/cssd/qc/")
    r = client.post("/cssd/qc/", data={"_csrf": t, "machine_id": str(steam), "test": "Bowie-Dick", "result": "Fail"}, follow_redirects=True)
    assert "Describe the failure" in r.get_data(as_text=True)
    r = client.post("/cssd/qc/", data={"_csrf": t, "machine_id": str(steam), "test": "Soil test", "result": "Pass"}, follow_redirects=True)
    assert "is not done on a steam machine" in r.get_data(as_text=True)
    client.post("/cssd/qc/", data={"_csrf": t, "machine_id": str(steam), "test": "Bowie-Dick", "result": "Fail",
                                   "note": "Non-uniform colour change; engineer called"})
    r = client.post("/cssd/load", data=load, follow_redirects=True)
    assert "out of use until a test passes" in r.get_data(as_text=True)
    assert "Bowie-Dick – Failed" in client.get("/cssd/").get_data(as_text=True)
    client.post("/cssd/qc/", data={"_csrf": t, "machine_id": str(steam), "test": "Bowie-Dick", "result": "Pass", "cycle_no": "BD-2"})
    r = client.post("/cssd/load", data=load)
    assert "/cssd/load/" in r.headers["Location"]
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM cssd_qc_tests WHERE machine_id = ?", (steam,)).fetchone()[0] == 2
    arabic_pages_keep_english_values(app, client, {"cssdqc"}, 2)



def test_form_validation_messages_show_in_arabic(client, app):
    """Validation lists (errors.append / problems.append) are in the Arabic coverage check and are shown translated,
    also when built with values (pattern keys)."""
    from hms import i18n
    keys = i18n.python_messages()
    assert "Enter the location name." in keys and "A location named {0} already exists." in keys
    login(client)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET language = 'ar' WHERE username = 'admin'")
        db.commit()
    relogin(client, "admin", "admin-pass-123")
    t = token(client, "/master/cssd/locations")
    html = client.post("/master/cssd/locations", data={"_csrf": t, "name": "", "kind": "Ward", "active": "1"},
                       follow_redirects=True).get_data(as_text=True)
    assert "أدخل اسم الموقع." in html and "Enter the location name." not in html
    html = client.post("/master/cssd/locations", data={"_csrf": t, "name": "Emergency Department", "kind": "ER", "active": "1"},
                       follow_redirects=True).get_data(as_text=True)
    assert "يوجد موقع باسم Emergency Department بالفعل." in html
    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET language = 'en' WHERE username = 'admin'")
        db.commit()


def cssd_sterile_pack(app, barcode, days=30):
    """Put a set copy straight into the sterile store (pack Sterile, expiring in `days`); returns the pack id."""
    with app.app_context():
        db = get_db()
        c = db.execute("SELECT * FROM cssd_copies WHERE barcode = ?", (barcode,)).fetchone()
        exp = (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        pid = db.execute("""INSERT INTO cssd_packs (pack_no, copy_id, set_id, status, sterilized_at, expires_at)
                            VALUES (?, ?, ?, 'Sterile', datetime('now', 'localtime'), ?)""",
                         (f"PKT-{barcode}-{days}", c["id"], c["set_id"], exp)).lastrowid
        db.execute("UPDATE cssd_copies SET status = 'Sterile', pack_id = ? WHERE id = ?", (pid, c["id"]))
        db.commit()
        return pid


def test_cssd_59c1_storage_bins_put_away_and_surgery_reservations(client, app):
    """59c-1: released packs are put in a rack / shelf / bin by scan and moved between bins; packs are reserved for a
    scheduled surgery (first expiry first, valid at its start), refused for anything else, released when the surgery
    is postponed, preselected and issued for the case (bin and reservation cleared)."""
    login(client)
    rid = ot_ready_request(client, app)
    start = (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%d 09:00")
    with app.app_context():
        db = get_db()
        s001 = db.execute("SELECT id FROM services WHERE code = 'S001'").fetchone()[0]
        lap = db.execute("SELECT id FROM cssd_sets WHERE code = 'LAP-MAJ'").fetchone()[0]
        minor = db.execute("SELECT id FROM cssd_sets WHERE code = 'MINOR'").fetchone()[0]
        db.execute("INSERT INTO cssd_service_sets (service_id, set_id, qty) VALUES (?, ?, 2), (?, ?, 1)", (s001, lap, s001, minor))
        db.execute("UPDATE ot_requests SET status = 'Scheduled', scheduled_start = ? WHERE id = ?", (start, rid))
        req_no = db.execute("SELECT request_no FROM ot_requests WHERE id = ?", (rid,)).fetchone()[0]
        loc = db.execute("SELECT id FROM cssd_locations WHERE kind = 'Procedure room'").fetchone()[0]
        db.commit()
    p1 = cssd_sterile_pack(app, "LAP-MAJ-01", 30)
    p2 = cssd_sterile_pack(app, "LAP-MAJ-02", 1)     # expires before the surgery: never reserved for it
    p3 = cssd_sterile_pack(app, "MINOR-01", 30)

    # every released pack must be located: the store shows the packs without a bin
    page = client.get("/cssd/?tab=store").get_data(as_text=True)
    assert "3 sterile packs are not in a storage bin yet." in page and "Not in a bin" in page
    t = token(client, "/cssd/?tab=store")
    r = client.post("/cssd/put-away", data={"_csrf": t, "bin_code": "R9-X", "codes": "LAP-MAJ-01"}, follow_redirects=True)
    assert "No storage bin with code R9-X." in r.get_data(as_text=True)
    r = client.post("/cssd/put-away", data={"_csrf": t, "bin_code": "r1-s1-b1", "codes": "LAP-MAJ-01 LAP-MAJ-02 MINOR-01"},
                    follow_redirects=True)
    assert "3 packs placed in bin R1-S1-B1." in r.get_data(as_text=True)
    r = client.post("/cssd/put-away", data={"_csrf": t, "bin_code": "R1-S1-B1", "codes": "LAP-MAJ-01"}, follow_redirects=True)
    assert "already in this bin" in r.get_data(as_text=True)
    client.post("/cssd/put-away", data={"_csrf": t, "bin_code": "R1-S1-B2", "codes": "LAP-MAJ-01"})
    with app.app_context():
        db = get_db()
        ev = [tuple(r_) for r_ in db.execute("""SELECT event, note FROM cssd_events WHERE pack_id = ? ORDER BY id""", (p1,))]
        assert ev == [("Put away", "R1-S1-B1"), ("Moved", "R1-S1-B1 → R1-S1-B2")]
        b1 = db.execute("SELECT id FROM cssd_bins WHERE code = 'R1-S1-B1'").fetchone()[0]
    assert "not in a storage bin" not in client.get("/cssd/?tab=store").get_data(as_text=True)
    assert "LAP-MAJ-02" in client.get(f"/cssd/?tab=store&bin={b1}").get_data(as_text=True)
    # a bin holding packs can't be made inactive; a new bin is added in CSSD Setup
    t = token(client, "/master/cssd/bins")
    r = client.post(f"/master/cssd/bins/{b1}", data={"_csrf": t, "code": "R1-S1-B1", "rack": "Rack 1"}, follow_redirects=True)
    assert "Move the packs out of this bin before making it inactive." in r.get_data(as_text=True)
    r = client.post("/master/cssd/bins", data={"_csrf": t, "code": "r2-s1-b1", "rack": "Rack 2", "shelf": "Shelf 1",
                                               "active": "1"}, follow_redirects=True)
    assert "Bin R2-S1-B1 saved." in r.get_data(as_text=True)

    # reservations: the surgery needs 2 laparotomy sets and 1 minor set; one laparotomy pack expires before it
    page = client.get("/cssd/reservations").get_data(as_text=True)
    assert req_no in page and "Major laparotomy set" in page
    t = token(client, "/cssd/reservations")
    r = client.post(f"/cssd/reservations/{rid}/reserve", data={"_csrf": t}, follow_redirects=True)
    assert f"2 packs reserved for {req_no}. Not enough sterile packs: Major laparotomy set (1)." in r.get_data(as_text=True)
    with app.app_context():
        held = {r_[0] for r_ in get_db().execute("SELECT id FROM cssd_packs WHERE reserved_ot_request_id = ?", (rid,))}
        assert held == {p1, p3}
    # a reserved pack can't be issued for anything else
    t = token(client, "/cssd/issue")
    r = client.post("/cssd/issue", data={"_csrf": t, "location_id": str(loc), "received_by_name": "Nurse Huda",
                                         "codes": "LAP-MAJ-01"}, follow_redirects=True)
    assert f"LAP-MAJ-01 is reserved for surgery {req_no}" in r.get_data(as_text=True)
    # postponing the surgery lapses the reservation when the store is opened
    with app.app_context():
        get_db().execute("UPDATE ot_requests SET status = 'Postponed' WHERE id = ?", (rid,))
        get_db().commit()
    client.get("/cssd/")
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM cssd_packs WHERE reserved_ot_request_id IS NOT NULL").fetchone()[0] == 0
        assert db.execute("SELECT note FROM cssd_events WHERE pack_id = ? AND event = 'Reservation released'",
                          (p1,)).fetchone()[0] == f"{req_no} · lapsed"
        db.execute("UPDATE ot_requests SET status = 'Scheduled' WHERE id = ?", (rid,))
        db.commit()
    t = token(client, "/cssd/reservations")
    client.post(f"/cssd/reservations/{rid}/reserve", data={"_csrf": t})
    r = client.post(f"/cssd/reservations/{rid}/release", data={"_csrf": t}, follow_redirects=True)
    assert "2 reserved packs released." in r.get_data(as_text=True)
    client.post(f"/cssd/reservations/{rid}/reserve", data={"_csrf": t})
    # issuing for the case preselects its reserved packs; the bin and the reservation are cleared on issue
    page = client.get(f"/cssd/issue?ot_request_id={rid}").get_data(as_text=True)
    assert 'value="LAP-MAJ-01" aria-label="LAP-MAJ-01" checked' in page and 'value="LAP-MAJ-02" aria-label="LAP-MAJ-02" >' in page
    t = token(client, f"/cssd/issue?ot_request_id={rid}")
    client.post("/cssd/issue", data={"_csrf": t, "ot_request_id": str(rid), "location_id": str(loc),
                                     "received_by_name": "Nurse Huda", "copy_code": ["LAP-MAJ-01", "MINOR-01"]})
    with app.app_context():
        rows = get_db().execute("SELECT status, bin_id, reserved_ot_request_id, ot_request_id FROM cssd_packs WHERE id IN (?, ?)",
                                (p1, p3)).fetchall()
        assert [tuple(r_) for r_ in rows] == [("Issued", None, None, rid)] * 2
        assert get_db().execute("SELECT bin_id FROM cssd_packs WHERE id = ?", (p2,)).fetchone()[0] == b1


def test_cssd_59c2_department_requests_allocation_acknowledgement_and_unused_return(client, app):
    """59c-2: a ward asks the CSSD for sets; the CSSD approves or rejects (reason), issues free packs first expiry
    first (a pack reserved for a surgery is skipped, a set not requested refused), the ward acknowledges each pack by
    scan (request Received when all are), and an unused intact pack goes back to the sterile store."""
    login(client)
    make_user(client, app, "wardsets", ["cssd_requests:view", "cssd_requests:create", "cssd_requests:acknowledge"])
    with app.app_context():
        db = get_db()
        lap = db.execute("SELECT id FROM cssd_sets WHERE code = 'LAP-MAJ'").fetchone()[0]
        minor = db.execute("SELECT id FROM cssd_sets WHERE code = 'MINOR'").fetchone()[0]
        loc = db.execute("SELECT id FROM cssd_locations WHERE kind = 'Procedure room'").fetchone()[0]
    p_late = cssd_sterile_pack(app, "MINOR-01", 40)
    p_soon = cssd_sterile_pack(app, "MINOR-02", 10)
    p_lap = cssd_sterile_pack(app, "LAP-MAJ-01", 20)
    p_lap2 = cssd_sterile_pack(app, "LAP-MAJ-02", 5)
    rid_ot = ot_ready_request(client, app)
    with app.app_context():   # LAP-MAJ-02 (the soonest to expire) is held for a surgery
        get_db().execute("UPDATE ot_requests SET status = 'Scheduled', scheduled_start = datetime('now', 'localtime', '+1 day') WHERE id = ?", (rid_ot,))
        get_db().execute("UPDATE cssd_packs SET reserved_ot_request_id = ? WHERE id = ?", (rid_ot, p_lap2))
        get_db().commit()

    # the ward raises a request
    relogin(client, "wardsets")
    t = token(client, "/cssd/requests/new")
    r = client.post("/cssd/requests/new", data={"_csrf": t, "location_id": str(loc), "priority": "Urgent",
                                               "set_id": [""], "qty": [""]}, follow_redirects=True)
    assert "Add at least one set." in r.get_data(as_text=True)
    r = client.post("/cssd/requests/new", data={"_csrf": t, "location_id": str(loc), "priority": "Urgent",
                                               "set_id": [str(minor), str(lap)], "qty": ["1", "1"],
                                               "note": "Dressing round"}, follow_redirects=True)
    body = r.get_data(as_text=True)
    assert "sent to the CSSD" in body
    with app.app_context():
        q = get_db().execute("SELECT * FROM cssd_requests ORDER BY id DESC").fetchone()
    assert q["status"] == "Requested" and q["request_no"].startswith("CRQ")
    # a second request is rejected with a reason
    client.post("/cssd/requests/new", data={"_csrf": t, "location_id": str(loc), "set_id": [str(minor)], "qty": ["5"]})
    with app.app_context():
        q2 = get_db().execute("SELECT id FROM cssd_requests ORDER BY id DESC").fetchone()[0]
    relogin(client, "admin", "admin-pass-123")
    t = token(client, "/cssd/allocation/")
    assert q["request_no"] in client.get("/cssd/allocation/").get_data(as_text=True)
    r = client.post(f"/cssd/allocation/{q2}/decide", data={"_csrf": t, "decision": "Rejected"}, follow_redirects=True)
    assert "Give the reason for rejecting the request." in r.get_data(as_text=True)
    client.post(f"/cssd/allocation/{q2}/decide", data={"_csrf": t, "decision": "Rejected", "reason": "Use the minor set stock"})
    # approve; the allocation proposes the free packs first expiry first, skipping the reserved one
    client.post(f"/cssd/allocation/{q['id']}/decide", data={"_csrf": t, "decision": "Approved"})
    page = client.get(f"/cssd/allocation/{q['id']}").get_data(as_text=True)
    assert 'value="MINOR-02" checked' in page and 'value="LAP-MAJ-01" checked' in page
    assert "MINOR-01" not in page and "LAP-MAJ-02" not in page
    r = client.post(f"/cssd/allocation/{q['id']}/issue", data={"_csrf": t, "received_by_name": "Nurse Huda",
                                                             "copy_code": ["MINOR-02", "MINOR-01"]}, follow_redirects=True)
    assert "MINOR-01: this set is not requested, or its quantity is already issued." in r.get_data(as_text=True)
    client.post(f"/cssd/allocation/{q['id']}/issue", data={"_csrf": t, "received_by_name": "Nurse Huda", "copy_code": ["MINOR-02"]})
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status FROM cssd_requests WHERE id = ?", (q["id"],)).fetchone()[0] == "Partly issued"
        k = db.execute("SELECT status, request_id, location_id FROM cssd_packs WHERE id = ?", (p_soon,)).fetchone()
        assert tuple(k) == ("Issued", q["id"], loc)
    client.post(f"/cssd/allocation/{q['id']}/issue", data={"_csrf": t, "received_by_name": "Nurse Huda", "codes": "LAP-MAJ-01"})
    with app.app_context():
        assert get_db().execute("SELECT status FROM cssd_requests WHERE id = ?", (q["id"],)).fetchone()[0] == "Issued"

    # the ward acknowledges by scan: once per pack; all acknowledged → Received
    relogin(client, "wardsets")
    t = token(client, f"/cssd/requests/{q['id']}")
    r = client.post("/cssd/requests/acknowledge", data={"_csrf": t, "codes": "MINOR-01"}, follow_redirects=True)
    assert "MINOR-01 is not an issued pack." in r.get_data(as_text=True)
    client.post("/cssd/requests/acknowledge", data={"_csrf": t, "codes": "MINOR-02", "back": f"/cssd/requests/{q['id']}"})
    r = client.post("/cssd/requests/acknowledge", data={"_csrf": t, "codes": "MINOR-02"}, follow_redirects=True)
    assert "These packs were already acknowledged." in r.get_data(as_text=True)
    client.post("/cssd/requests/acknowledge", data={"_csrf": t, "pack_code": ["LAP-MAJ-01"]})
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status FROM cssd_requests WHERE id = ?", (q["id"],)).fetchone()[0] == "Received"
        assert db.execute("SELECT COUNT(*) FROM cssd_events WHERE event = 'Received at destination'").fetchone()[0] == 2
    # only an unissued request can be cancelled
    r = client.post(f"/cssd/requests/{q['id']}/cancel", data={"_csrf": t}, follow_redirects=True)
    assert "Only a request with nothing issued yet can be cancelled." in r.get_data(as_text=True)

    # an unused pack comes back: intact → back to the sterile store (keeps its expiry, needs put-away)
    relogin(client, "admin", "admin-pass-123")
    t = token(client, "/cssd/?tab=issued")
    r = client.post("/cssd/return-unused", data={"_csrf": t, "codes": "LAP-MAJ-01"}, follow_redirects=True)
    assert "Confirm the pack is intact" in r.get_data(as_text=True)
    with app.app_context():
        exp = get_db().execute("SELECT expires_at FROM cssd_packs WHERE id = ?", (p_lap,)).fetchone()[0]
    r = client.post("/cssd/return-unused", data={"_csrf": t, "codes": "LAP-MAJ-01", "intact": "1"}, follow_redirects=True)
    assert "1 unused packs returned to the sterile store." in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        k = db.execute("SELECT * FROM cssd_packs WHERE id = ?", (p_lap,)).fetchone()
        assert (k["status"], k["expires_at"], k["location_id"], k["bin_id"], k["ack_at"]) == ("Sterile", exp, None, None, None)
        assert db.execute("SELECT status FROM cssd_copies WHERE id = ?", (k["copy_id"],)).fetchone()[0] == "Sterile"
    assert "LAP-MAJ-01" in client.get("/cssd/?tab=store&unshelved=1").get_data(as_text=True)


def test_cssd_59c3_loaner_sets_and_implant_register(client, app):
    """59c-3: a vendor's loaner set is received with a second-person count, runs the normal cycle as a temporary set,
    is offered when issuing for its surgery, goes back only after washing (shortfall needs a note) and is retired;
    implants placed are recorded on the OT case from the GS1 / UDI barcode (lot or serial required, expired refused),
    found in the implant register by lot and kept (not deleted) when removed in error. A device's SFDA field holds its
    MDNR registration and is not checked against the SFDA drug list."""
    login(client)
    make_user(client, app, "loancheck", ["cssd_process:view"])
    relogin(client, "admin", "admin-pass-123")
    rid = ot_ready_request(client, app)
    with app.app_context():
        db = get_db()
        vid = db.execute("INSERT INTO vendors (code, name) VALUES ('ORTHO', 'Ortho Systems KSA')").lastrowid
        db.execute("INSERT INTO code_catalogue (system, code, display) VALUES ('SFDA', '1234567890', 'Some drug')")
        checker = db.execute("SELECT id FROM users WHERE username = 'loancheck'").fetchone()[0]
        db.commit()
    # Item Master: an implant's SFDA field is its device registration, not checked against the drug list
    t = token(client, "/master/drugs/items")
    r = client.post("/master/drugs/items", data={"_csrf": t, "item_type": "Implant", "brand_name": "Locking plate 6-hole",
                                                 "code": "IMP-LP6", "barcode": "05012345678900", "sfda_code": "MDNR 22-0001",
                                                 "uom": "Piece", "price": "1200", "active": "1"}, follow_redirects=True)
    assert "Locking plate 6-hole saved" in r.get_data(as_text=True)
    r = client.post("/master/drugs/items", data={"_csrf": t, "item_type": "Consumable", "brand_name": "Gauze roll",
                                                 "sfda_code": "NOTINLIST", "uom": "Roll", "price": "1", "active": "1"},
                    follow_redirects=True)
    assert "Gauze roll saved" in r.get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT sfda_code FROM drug_items WHERE code = 'IMP-LP6'").fetchone()[0] == "MDNR22-0001"

    # receive a loaner set for the surgery: a second person counts it
    t = token(client, "/cssd/loaners/")
    form = {"_csrf": t, "vendor_id": str(vid), "name": "Tibial nail system", "ot_request_id": str(rid),
            "items": "2 x Reamer\nNail inserter\n3 x Locking screw driver", "implant": "1"}
    r = client.post("/cssd/loaners/", data=form, follow_redirects=True)
    assert "A second person checks the count of a loaner set." in r.get_data(as_text=True)
    r = client.post("/cssd/loaners/", data={**form, "checked_by": str(checker)}, follow_redirects=True)
    assert "goes through washing, inspection, packing and sterilization before use" in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        ln = db.execute("SELECT * FROM cssd_loaners").fetchone()
        s = db.execute("SELECT * FROM cssd_sets WHERE id = ?", (ln["set_id"],)).fetchone()
        assert (s["code"], s["vendor_id"], s["implant"]) == (ln["loaner_no"], vid, 1)
        assert [(r_["qty"], r_["name"]) for r_ in db.execute("SELECT qty, name FROM cssd_set_items WHERE set_id = ? ORDER BY sort", (s["id"],))] == \
            [(2, "Reamer"), (1, "Nail inserter"), (3, "Locking screw driver")]
        copy = db.execute("SELECT * FROM cssd_copies WHERE id = ?", (ln["copy_id"],)).fetchone()
        assert copy["status"] == "Dirty" and copy["barcode"] == f"{ln['loaner_no']}-01"
    # it can't go back unwashed
    r = client.post(f"/cssd/loaners/{ln['id']}/return", data={"_csrf": t, "count_ok": "1", "collected_by": "Rep Omar"},
                    follow_redirects=True)
    assert "Wash (decontaminate) the loaner set before it goes back to the vendor." in r.get_data(as_text=True)
    # sterile: offered when issuing for its surgery
    cssd_sterile_pack(app, copy["barcode"], 30)
    page = client.get(f"/cssd/issue?ot_request_id={rid}").get_data(as_text=True)
    assert "Tibial nail system" in page and copy["barcode"] in page

    # implants on the OT case
    ot_through_theatre(client, app, rid, [("S001", "N/A")], minutes=60)
    ct = token(client, f"/ot/case/{rid}")
    r = client.post(f"/ot/case/{rid}/implant", data={"_csrf": ct, "udi": "(01)05012345678900"}, follow_redirects=True)
    assert "Enter the lot or serial number from the implant package (UDI)." in r.get_data(as_text=True)
    r = client.post(f"/ot/case/{rid}/implant", data={"_csrf": ct, "udi": "(01)05012345678900(17)200101(10)OLD1"},
                    follow_redirects=True)
    assert "This implant has expired: do not implant it." in r.get_data(as_text=True)
    r = client.post(f"/ot/case/{rid}/implant", data={"_csrf": ct, "udi": "(01)05012345678900(17)301231(10)LOT77(21)SN001",
                                                    "site": "Left tibia", "loaner_id": str(ln["id"])}, follow_redirects=True)
    assert "Implant recorded: Locking plate 6-hole." in r.get_data(as_text=True)
    client.post(f"/ot/case/{rid}/implant", data={"_csrf": ct, "description": "Interlocking screw 5 mm", "lot": "S-55"})
    with app.app_context():
        db = get_db()
        u = db.execute("SELECT * FROM ot_implant_uses ORDER BY id").fetchall()
        pid = db.execute("SELECT patient_id FROM ot_requests WHERE id = ?", (rid,)).fetchone()[0]
        assert (u[0]["gtin"], u[0]["lot"], u[0]["serial"], u[0]["expiry"], u[0]["sfda_code"], u[0]["patient_id"],
                u[0]["loaner_id"]) == ("05012345678900", "LOT77", "SN001", "2030-12-31", "MDNR22-0001", pid, ln["id"])
        assert u[1]["item_id"] is None and u[1]["description"] == "Interlocking screw 5 mm"
        mrn = db.execute("SELECT mrn FROM patients WHERE id = ?", (pid,)).fetchone()[0]
    page = client.get("/cssd/loaners/implants?q=LOT77").get_data(as_text=True)
    assert mrn in page and "Locking plate 6-hole" in page and ln["loaner_no"] in page
    assert mrn in client.get("/cssd/loaners/implants?q=(01)05012345678900(10)LOT77").get_data(as_text=True)
    # removed in error: kept with the reason, out of the register
    r = client.post(f"/ot/case/{rid}/implant/{u[1]['id']}/remove", data={"_csrf": ct, "reason": "x"}, follow_redirects=True)
    assert "Give the reason the implant record was entered in error." in r.get_data(as_text=True)
    client.post(f"/ot/case/{rid}/implant/{u[1]['id']}/remove", data={"_csrf": ct, "reason": "Wrong patient case"})
    assert "Interlocking screw" not in client.get("/cssd/loaners/implants?q=S-55").get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT removed_reason FROM ot_implant_uses WHERE id = ?", (u[1]["id"],)).fetchone()[0] == "Wrong patient case"

    # back to the vendor after washing: a shortfall needs a note; the copy is retired and the set made inactive
    with app.app_context():
        get_db().execute("UPDATE cssd_copies SET status = 'Washed', pack_id = NULL WHERE id = ?", (ln["copy_id"],))
        get_db().commit()
    t = token(client, "/cssd/loaners/")
    r = client.post(f"/cssd/loaners/{ln['id']}/return", data={"_csrf": t, "collected_by": "Rep Omar"}, follow_redirects=True)
    assert "Describe what is missing or damaged in the returned set." in r.get_data(as_text=True)
    r = client.post(f"/cssd/loaners/{ln['id']}/return", data={"_csrf": t, "collected_by": "Rep Omar",
                                                              "return_note": "One reamer bent"}, follow_redirects=True)
    assert f"Loaner set {ln['loaner_no']} returned to Ortho Systems KSA." in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status, return_count_ok FROM cssd_loaners WHERE id = ?", (ln["id"],)).fetchone()[:] == ("Returned", 0)
        assert db.execute("SELECT status FROM cssd_copies WHERE id = ?", (ln["copy_id"],)).fetchone()[0] == "Retired"
        assert db.execute("SELECT active FROM cssd_sets WHERE id = ?", (ln["set_id"],)).fetchone()[0] == 0
        assert [r_[0] for r_ in db.execute("SELECT event FROM cssd_events WHERE copy_id = ? ORDER BY id", (ln["copy_id"],))][:2] == \
            ["Added to service", "Loaner received"]


def cssd_load_row(app, load_no, status="Released", bi_result=None, started="2026-01-01 08:00:00"):
    """A sterilization load straight in the database (steam sterilizer); returns its id."""
    with app.app_context():
        db = get_db()
        steam = db.execute("SELECT id FROM cssd_machines WHERE kind = 'Steam'").fetchone()[0]
        lid = db.execute("""INSERT INTO cssd_loads (load_no, machine_id, cycle_no, status, bi_used, bi_result, started_at,
                                                    released_at) VALUES (?, ?, 'C', ?, ?, ?, ?, ?)""",
                         (load_no, steam, status, 1 if bi_result else 0, bi_result, started,
                          started if status == "Released" else None)).lastrowid
        db.commit()
        return lid


def test_cssd_59d1_nonconformance_incident_and_recall_workflow(client, app):
    """59d-1: a non-conformance opens a Quality incident (CAPA there); a positive BI on a released load opens a recall
    with notices for the doctor of each patient whose pack was used and infection control, lists the sterilizer's loads
    since its last negative BI to recall too, and closes only with every notice recorded, no recalled pack still out,
    a closure note and – when required – a valid practising licence."""
    login(client)
    rid = ot_ready_request(client, app)
    with app.app_context():
        db = get_db()
        r = db.execute("""SELECT r.patient_id, r.encounter_id, d.full_name AS surgeon FROM ot_requests r
                          JOIN doctors d ON d.id = r.surgeon_id WHERE r.id = ?""", (rid,)).fetchone()
        loc = db.execute("SELECT id FROM cssd_locations WHERE kind = 'Procedure room'").fetchone()[0]
    old = cssd_load_row(app, "LD-OLD", started="2026-01-01 08:00:00")                         # before the negative BI
    cssd_load_row(app, "LD-NEG", bi_result="Negative", started="2026-01-02 08:00:00")
    other = cssd_load_row(app, "LD-MID", started="2026-01-03 08:00:00")                       # suspect
    lid = cssd_load_row(app, "LD-POS", bi_result="Pending", started="2026-01-04 08:00:00")
    used = cssd_sterile_pack(app, "LAP-MAJ-01")
    out = cssd_sterile_pack(app, "LAP-MAJ-02")
    store = cssd_sterile_pack(app, "MINOR-01")
    mid = cssd_sterile_pack(app, "MINOR-02")
    with app.app_context():
        db = get_db()
        db.execute("UPDATE cssd_packs SET load_id = ? WHERE id IN (?, ?, ?)", (lid, used, out, store))
        db.execute("UPDATE cssd_packs SET load_id = ? WHERE id = ?", (other, mid))
        db.execute("""UPDATE cssd_packs SET status = 'Used', ot_request_id = ?, patient_id = ?, encounter_id = ? WHERE id = ?""",
                   (rid, r["patient_id"], r["encounter_id"], used))
        db.execute("UPDATE cssd_packs SET status = 'Issued', location_id = ? WHERE id = ?", (loc, out))
        db.execute("UPDATE cssd_copies SET status = 'Issued' WHERE pack_id IN (?, ?)", (used, out))
        db.commit()

    # positive BI → recall with notices, a non-conformance and an incident
    t = token(client, f"/cssd/load/{lid}")
    client.post(f"/cssd/load/{lid}/bi", data={"_csrf": t, "bi_result": "Positive"})
    with app.app_context():
        db = get_db()
        rc = db.execute("SELECT * FROM cssd_recalls WHERE load_id = ?", (lid,)).fetchone()
        assert rc["status"] == "Open"
        notices = db.execute("SELECT kind, patient_id, notify_whom FROM cssd_recall_notices WHERE recall_id = ? ORDER BY id",
                             (rc["id"],)).fetchall()
        assert [tuple(x) for x in notices] == [("Treating doctor", r["patient_id"], r["surgeon"]),
                                              ("Infection control", None, "Infection prevention and control")]
        nc = db.execute("SELECT * FROM cssd_nonconformances WHERE recall_id = ?", (rc["id"],)).fetchone()
        inc = db.execute("SELECT * FROM incidents WHERE id = ?", (nc["incident_id"],)).fetchone()
        assert (nc["kind"], inc["category"], inc["status"]) == ("Positive BI", "Sterilization / CSSD", "Reported")
        assert db.execute("SELECT status FROM cssd_packs WHERE id = ?", (store,)).fetchone()[0] == "Recalled"
    page = client.get(f"/cssd/quality/recalls/{rc['id']}").get_data(as_text=True)
    assert "LD-MID" in page and "LD-OLD" not in page and "1 recalled packs are still out" in page
    # the sterilizer's loads since the last negative BI are recalled too (each with its own recall)
    t = token(client, f"/cssd/quality/recalls/{rc['id']}")
    client.post(f"/cssd/quality/recalls/{rc['id']}/more", data={"_csrf": t, "load_id": [str(other)]})
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT status FROM cssd_loads WHERE id = ?", (other,)).fetchone()[0] == "Recalled"
        assert db.execute("SELECT source_load_id FROM cssd_recalls WHERE load_id = ?", (other,)).fetchone()[0] == lid
    # closing: notices, packs back, note, licence
    close = lambda **d: client.post(f"/cssd/quality/recalls/{rc['id']}/close", data={"_csrf": t, **d},
                                    follow_redirects=True).get_data(as_text=True)
    assert "Record the 2 notices still waiting before closing the recall." in close(close_note="All patients reviewed")
    with app.app_context():
        nids = [x[0] for x in get_db().execute("SELECT id FROM cssd_recall_notices WHERE recall_id = ?", (rc["id"],))]
    r_ = client.post(f"/cssd/quality/notice/{nids[0]}", data={"_csrf": t}, follow_redirects=True)
    assert "Enter who was told." in r_.get_data(as_text=True)
    for n in nids:
        client.post(f"/cssd/quality/notice/{n}", data={"_csrf": t, "notified_to": "Dr on call", "note": "By phone"})
    assert "Recalled packs are still out (LAP-MAJ-02)" in close(close_note="All patients reviewed")
    tr_ = token(client, "/cssd/")
    client.post("/cssd/receive", data={"_csrf": tr_, "codes": "LAP-MAJ-02"})
    assert "Write the closure note" in close(close_note="ok")
    with app.app_context():
        get_db().execute("UPDATE compliance_settings SET require_cssd_licence = 1")
        if get_db().execute("SELECT COUNT(*) FROM compliance_settings").fetchone()[0] == 0:
            get_db().execute("INSERT INTO compliance_settings (id, require_cssd_licence) VALUES (1, 1)")
        get_db().commit()
    assert "You have no practising licence recorded" in close(close_note="All patients reviewed, no infection")
    with app.app_context():
        admin = get_db().execute("SELECT id FROM users WHERE username = 'admin'").fetchone()[0]
        get_db().execute("""INSERT INTO practitioner_licences (user_id, authority, licence_no, valid_from, valid_to)
                            VALUES (?, 'SCFHS', 'ST-1', '2020-01-01', '2099-12-31')""", (admin,))
        get_db().commit()
    assert "closed." in close(close_note="All patients reviewed, no infection")
    with app.app_context():
        assert get_db().execute("SELECT status FROM cssd_recalls WHERE id = ?", (rc["id"],)).fetchone()[0] == "Closed"
        get_db().execute("UPDATE compliance_settings SET require_cssd_licence = 0")
        get_db().commit()

    # recall by hand (override) and a non-conformance recorded from the list
    t = token(client, f"/cssd/load/{old}")
    r_ = client.post(f"/cssd/quality/load/{old}/recall", data={"_csrf": t, "reason": "x"}, follow_redirects=True)
    assert "Give the reason for recalling the load." in r_.get_data(as_text=True)
    client.post(f"/cssd/quality/load/{old}/recall", data={"_csrf": t, "reason": "Printout shows 128 °C only"})
    with app.app_context():
        assert get_db().execute("SELECT status FROM cssd_loads WHERE id = ?", (old,)).fetchone()[0] == "Recalled"
    t = token(client, "/cssd/quality/nonconformances")
    r_ = client.post("/cssd/quality/nonconformances", data={"_csrf": t, "kind": "Wet pack", "code": "MINOR-01",
                                                            "description": "Pack wet after the cycle"}, follow_redirects=True)
    body = r_.get_data(as_text=True)
    assert "recorded; incident" in body and "Wet pack" in body
    with app.app_context():
        assert get_db().execute("SELECT event FROM cssd_events WHERE event = 'Non-conformance'").fetchone() is not None


def test_cssd_59d2_dashboard_report_and_par_levels(client, app):
    """59d-2: the CSSD dashboard counts stages and what needs attention (overdue BI, expiring packs, recalls …); the
    report for a period gives loads per sterilizer with BI / Bowie-Dick failure rates, turnaround, packs per location
    and consumables (CSV too); par levels per location show packs held and on order, and the shortfall becomes a
    set request."""
    login(client)
    with app.app_context():
        db = get_db()
        loc = db.execute("SELECT id FROM cssd_locations WHERE kind = 'Procedure room'").fetchone()[0]
        minor = db.execute("SELECT id FROM cssd_sets WHERE code = 'MINOR'").fetchone()[0]
        lap = db.execute("SELECT id FROM cssd_sets WHERE code = 'LAP-MAJ'").fetchone()[0]
    today = date.today().isoformat()
    cssd_load_row(app, "LD-BI1", status="Quarantine", bi_result="Pending", started=f"{date.today() - timedelta(days=3)} 08:00:00")
    cssd_load_row(app, "LD-F1", status="Failed", started=f"{today} 07:00:00")
    cssd_load_row(app, "LD-P1", status="Recalled", bi_result="Positive", started=f"{today} 06:00:00")
    cssd_bowie_dick(app)
    cssd_bowie_dick(app, "Fail")
    soon = cssd_sterile_pack(app, "MINOR-01", 3)
    held = cssd_sterile_pack(app, "MINOR-02", 30)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE cssd_packs SET status = 'Issued', location_id = ? WHERE id = ?", (loc, held))
        db.execute("UPDATE cssd_copies SET status = 'Issued' WHERE pack_id = ?", (held,))
        db.commit()
    page = client.get("/cssd/dashboard/").get_data(as_text=True)
    assert "LD-BI1" in page and "Biological indicators not read after 48 hours" in page
    assert "Sterile packs expiring within 7 days" in page
    report = client.get(f"/cssd/dashboard/report?from={today}&to={today}").get_data(as_text=True)
    assert "Steam Sterilizer 1" in report and "1 / 1 (100.0 %)" in report and "1 / 2 (50.0 %)" in report
    r = client.get(f"/cssd/dashboard/report?from={today}&to={today}&format=csv")
    assert r.mimetype == "text/csv" and "Loads failed,1" in r.get_data(as_text=True)

    # par levels: 3 minor sets at the procedure room, 1 held there → short 2; 1 laparotomy set → short 1
    t = token(client, "/cssd/dashboard/par")
    r = client.post("/cssd/dashboard/par", data={"_csrf": t, "location_id": str(loc), "set_id": str(minor), "qty": "101"},
                    follow_redirects=True)
    assert "Par level: 0 to 100 packs (0 removes it)." in r.get_data(as_text=True)
    client.post("/cssd/dashboard/par", data={"_csrf": t, "location_id": str(loc), "set_id": str(minor), "qty": "3"})
    client.post("/cssd/dashboard/par", data={"_csrf": t, "location_id": str(loc), "set_id": str(lap), "qty": "1"})
    with app.app_context():
        from hms.cssd.dashboard import par_rows
        rows = {x["set_id"]: (x["qty"], x["held"], x["on_order"], x["short"]) for x in par_rows(get_db(), loc)}
    assert rows == {minor: (3, 1, 0, 2), lap: (1, 0, 0, 1)}
    assert "Locations below par" in client.get("/cssd/dashboard/").get_data(as_text=True)
    r = client.post(f"/cssd/dashboard/par/{loc}/request", data={"_csrf": t}, follow_redirects=True)
    assert "3 packs." in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        q = db.execute("SELECT * FROM cssd_requests ORDER BY id DESC").fetchone()
        lines = {x["set_id"]: x["qty"] for x in db.execute("SELECT * FROM cssd_request_lines WHERE request_id = ?", (q["id"],))}
        assert (q["location_id"], q["status"], lines) == (loc, "Requested", {minor: 2, lap: 1})
        rows = {x["set_id"]: x["short"] for x in par_rows(db, loc)}
    assert rows == {minor: 0, lap: 0}   # now on order
    r = client.post(f"/cssd/dashboard/par/{loc}/request", data={"_csrf": t}, follow_redirects=True)
    assert "has no shortfall against its par levels" in r.get_data(as_text=True)
    client.post("/cssd/dashboard/par", data={"_csrf": t, "location_id": str(loc), "set_id": str(lap), "qty": "0"})
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM cssd_par_levels WHERE set_id = ?", (lap,)).fetchone()[0] == 0


# ---------------- front-office outpatient flow ----------------

def test_front_office_doctor_completed_queue_and_prints(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        db = get_db()
        pid, enc_no = db.execute("SELECT patient_id, encounter_no FROM encounters WHERE id = ?", (eid,)).fetchone()
        svc = db.execute("SELECT id FROM services WHERE code = 'L001'").fetchone()[0]
    t = token(client, f"/emr/patient/{pid}?eid={eid}")
    r = client.post(f"/emr/encounter/{eid}/notes", data={"_csrf": t, "entry": "1", "notes": "Seen", "complete": "1",
                                                         "follow_up": "Yes"}, follow_redirects=True)
    assert "Choose when the patient should come back." in r.get_data(as_text=True)
    client.post(f"/emr/encounter/{eid}/notes", data={"_csrf": t, "entry": "1", "notes": "Seen", "complete": "1",
                                                     "follow_up": "Yes", "follow_up_interval": "1 week",
                                                     "follow_up_advice": "Recheck BP"})
    with app.app_context():
        e_ = get_db().execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone()
        assert e_["emr_completed_at"] and (e_["follow_up"], e_["follow_up_interval"]) == ("Yes", "1 week")
        week = (date.fromisoformat(e_["encounter_at"][:10]) + timedelta(days=7)).isoformat()
    day = date.today().isoformat()
    listed = client.get(f"/encounters/?date={day}&stage=completed").get_data(as_text=True)
    assert enc_no in listed and 'value="completed" selected' in listed
    # the front-office actions appear on the visit once the doctor has completed the note
    view = client.get(f"/encounters/{eid}").get_data(as_text=True)
    assert "After the doctor" in view and "Doctor completed" in view and "Bill services" in view
    assert f"/billing/new?pid={pid}" in view and "Book follow-up" in view and f"appt_date={week}" in view
    # admission only when the doctor asked for it; prescription only with medicines; orders only when ordered
    assert "Admit patient" not in view and "Print prescription" not in view
    assert "Print order details" not in view  # no services ordered yet
    client.post(f"/emr/orders/encounter/{eid}", data={"_csrf": t, "svc_id": svc, "svc_qty": "1",
                                                      "svc_priority": "Routine", "svc_note": ""})
    view = client.get(f"/encounters/{eid}").get_data(as_text=True)
    assert "Print order details" in view
    orders = client.get(f"/encounters/{eid}/orders-print").get_data(as_text=True)
    assert "Service orders" in orders and enc_no in orders
    rx = client.get(f"/encounters/{eid}/prescription-print")
    assert rx.status_code == 200 and "Prescription" in rx.get_data(as_text=True)


def test_mobile_number_input_blocks_letters_and_explains_format(client, app):
    login(client)
    html = client.get("/appointments/new").get_data(as_text=True)
    assert 'pattern="[+0-9() -]{5,20}"' in html and "05XXXXXXXX" in html
    t = token(client, "/appointments/new")
    r = client.post("/appointments/new", data={"_csrf": t, "patient_mode": "new", "guest_name": "Bad Mobile",
                                               "guest_phone": "05abc1234", "doctor_id": 2,
                                               "appt_date": TOMORROW, "appt_time": "10:00"},
                    follow_redirects=True)
    assert "Enter the mobile number in digits, e.g. 05XXXXXXXX" in r.get_data(as_text=True)
    html = client.get("/patients/new").get_data(as_text=True)
    assert 'pattern="[+0-9() -]{5,20}"' in html
    t = token(client, "/patients/new")
    r = client.post("/patients/new", data={"_csrf": t, **BASIC, "phone": "not-a-phone"},
                    follow_redirects=True)
    assert "must be digits" in r.get_data(as_text=True)


def test_pharmacy_prescription_print_from_both_panels(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        db = get_db()
        pid = db.execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
        db.execute("""INSERT INTO medications (patient_id, encounter_id, drug, dose, route, frequency,
                      duration, status, dispense_status) VALUES (?, ?, 'Paracetamol 500 mg', '1 tablet',
                      'Oral', 'TDS', '5 days', 'Active', 'Pending')""", (pid, eid))
        db.commit()
    dispense = client.get(f"/pharmacy/encounter/{eid}").get_data(as_text=True)
    assert "Print prescription" in dispense and f"/pharmacy/encounter/{eid}/prescription" in dispense
    rx = client.get(f"/pharmacy/encounter/{eid}/prescription")
    assert rx.status_code == 200 and "Prescription" in rx.get_data(as_text=True)
    # the inpatient panel has its own URL and privilege
    iprx = client.get(f"/pharmacy/ip/admission/{eid}/prescription")
    assert iprx.status_code == 200 and "Prescription" in iprx.get_data(as_text=True)
    # a user without pharmacy access cannot print from either panel
    emp = make_employee(client, app, "Front Desk Rx", "Normal User")
    make_login(client, emp, "frontdeskrx", FRONT_DESK)
    relogin(client, "frontdeskrx")
    assert client.get(f"/pharmacy/encounter/{eid}/prescription").status_code == 403
    assert client.get(f"/pharmacy/ip/admission/{eid}/prescription").status_code == 403


def test_nurse_token_call_allergy_and_intake_from_vitals_page(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        db = get_db()
        pid, tok = db.execute("SELECT patient_id, token_no FROM encounters WHERE id = ?", (eid,)).fetchone()
        tok = tok or 1
    # both users are made by the administrator first
    emp = make_employee(client, app, "Front Desk Call", "Normal User")
    make_login(client, emp, "frontdeskcall", FRONT_DESK)
    nurse = make_employee(client, app, "Nurse Rita", "Nurse")
    make_login(client, nurse, "nurserita", ["nursing_triage:view", "nursing_triage:create", "encounters:view"])
    # a front-desk-only user cannot use the nursing call
    relogin(client, "frontdeskcall")
    assert client.post(f"/nursing/encounter/{eid}/call", data={"_csrf": token(client, "/encounters/")}).status_code == 403
    # a nurse (Nursing → Vitals view/create) can call the token, record NKA, an allergy and the intake
    relogin(client, "nurserita")
    page = client.get(f"/nursing/encounter/{eid}").get_data(as_text=True)
    assert "Personal &amp; social history" in page and "Record allergy" in page
    t = token(client, f"/nursing/encounter/{eid}")
    r = client.post(f"/nursing/encounter/{eid}/call", data={"_csrf": t, "next": f"/nursing/encounter/{eid}"},
                    follow_redirects=True)
    assert f"Token {tok} called" in r.get_data(as_text=True)
    r = client.post(f"/nursing/encounter/{eid}/nka", data={"_csrf": t, "next": f"/nursing/encounter/{eid}"},
                    follow_redirects=True)
    assert "no known allergies" in r.get_data(as_text=True)
    r = client.post(f"/nursing/encounter/{eid}/allergy",
                    data={"_csrf": t, "next": f"/nursing/encounter/{eid}", "allergen_type": "Drug",
                          "allergen": "Paracetamol", "reaction": "Rash", "severity": "Moderate", "notes": ""},
                    follow_redirects=True)
    body = r.get_data(as_text=True)
    assert "Allergy to Paracetamol recorded." in body and "Paracetamol" in body
    r = client.post(f"/nursing/encounter/{eid}/intake",
                    data={"_csrf": t, "next": f"/nursing/encounter/{eid}", "marital_status": "Married",
                          "occupation": "Teacher", "smoking": "Never", "alcohol": "Never",
                          "substance_use": "Never", "activity": "Moderate", "social_notes": "Lives with family"},
                    follow_redirects=True)
    assert "Personal and social history recorded." in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        i = db.execute("SELECT marital_status, occupation, smoking, recorded_by FROM nursing_intake WHERE encounter_id = ?",
                       (eid,)).fetchone()
        assert i["marital_status"] == "Married" and i["occupation"] == "Teacher" and i["smoking"] == "Never"
        assert i["recorded_by"] is not None
        a = db.execute("SELECT allergen FROM patient_allergies WHERE patient_id = ? AND status = 'Active'", (pid,)).fetchall()
        assert [r["allergen"] for r in a] == ["Paracetamol"]
        e = get_db().execute("SELECT call_count FROM encounters WHERE id = ?", (eid,)).fetchone()
        assert e["call_count"] == 1
    # an invalid marital status is refused and nothing is written
    r = client.post(f"/nursing/encounter/{eid}/intake",
                    data={"_csrf": t, "next": f"/nursing/encounter/{eid}", "marital_status": "Bogus"},
                    follow_redirects=True)
    assert "Choose a valid marital status." in r.get_data(as_text=True)
    # the front office sees the intake on the visit
    relogin(client, "admin", "admin-pass-123")
    view = client.get(f"/encounters/{eid}").get_data(as_text=True)
    assert "Teacher" in view and "Married" in view


def test_doctor_follow_up_recommendation_saved_and_shown_to_front_office(client, app):
    login(client)
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        pid = get_db().execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
    t = token(client, f"/emr/patient/{pid}?eid={eid}")
    # follow-up "Yes" needs a when; the note is not saved otherwise
    r = client.post(f"/emr/encounter/{eid}/notes",
                    data={"_csrf": t, "entry": "1", "notes": "Seen", "follow_up": "Yes"})
    assert r.status_code == 302
    with app.app_context():
        assert get_db().execute("SELECT follow_up FROM encounters WHERE id = ?", (eid,)).fetchone()[0] is None
    client.post(f"/emr/encounter/{eid}/notes",
                data={"_csrf": t, "entry": "1", "notes": "Seen", "follow_up": "Yes",
                      "follow_up_interval": "1 week", "follow_up_advice": "Recheck blood pressure",
                      "complete": "1"})
    with app.app_context():
        e = get_db().execute("SELECT follow_up, follow_up_interval, follow_up_advice FROM encounters WHERE id = ?",
                             (eid,)).fetchone()
        assert e["follow_up"] == "Yes" and e["follow_up_interval"] == "1 week"
        assert e["follow_up_advice"] == "Recheck blood pressure"
    view = client.get(f"/encounters/{eid}").get_data(as_text=True)
    assert "Follow-up recommendation" in view and "Recheck blood pressure" in view and "1 week" in view
    assert "/appointments/new?" in view and "patient_id=" in view and "doctor_id=" in view and "Recheck" in view


def test_front_office_intake_migration_old_db(app):
    """An older database gains the intake table and follow-up columns (idempotent)."""
    import sqlite3
    from hms.db import migrate
    path = app.config["DATABASE"]
    con = sqlite3.connect(path)
    cur = con.cursor()
    cur.execute("DROP TABLE IF EXISTS nursing_intake")
    cols = {r[1] for r in cur.execute("PRAGMA table_info(encounters)")}
    for c in ("follow_up", "follow_up_interval", "follow_up_advice", "follow_up_by", "follow_up_at"):
        if c in cols:
            cur.execute(f"ALTER TABLE encounters DROP COLUMN {c}")
    con.commit()
    con.close()
    with app.app_context():
        db = get_db()
        migrate()
        migrate()
        assert db.execute("SELECT 1 FROM sqlite_master WHERE name = 'nursing_intake'").fetchone()
        cols = {r["name"] for r in db.execute("PRAGMA table_info(encounters)")}
        assert {"follow_up", "follow_up_interval", "follow_up_advice", "follow_up_by", "follow_up_at"} <= cols


# ---------------- M1: Obstetrics / antenatal care ----------------

def test_anc_pregnancy_and_visits_workflow(client, app):
    """A pregnancy episode is started once, ANC visits are recorded and edited, then the episode is closed."""
    login(client)
    assert "Antenatal Care" in client.get("/obstetrics/").get_data(as_text=True)
    assert "Select patient" in client.get("/obstetrics/find-patient?q=Test").get_data(as_text=True)
    lmp = (date.today() - timedelta(days=70)).isoformat()
    t = token(client, "/obstetrics/patient/1/new")
    r = client.post("/obstetrics/patient/1/new",
                    data={"_csrf": t, "lmp_date": lmp, "gravida": "2", "para": "1", "notes": "Booking visit"},
                    follow_redirects=True)
    assert "Pregnancy episode created." in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        p = db.execute("SELECT * FROM ob_pregnancies WHERE patient_id = 1").fetchone()
        assert p["status"] == "Active" and p["edd_date"] == (date.today() + timedelta(days=210)).isoformat()
        pid = p["id"]
    page = client.get(f"/obstetrics/pregnancy/{pid}").get_data(as_text=True)
    assert "10w" not in page  # no visits yet
    assert "No antenatal visits recorded." in page
    # a second active episode is refused
    duplicate = client.post("/obstetrics/patient/1/new",
                            data={"_csrf": t, "lmp_date": lmp}, follow_redirects=True).get_data(as_text=True)
    assert "already has an active pregnancy episode" in duplicate
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM ob_pregnancies WHERE patient_id = 1").fetchone()[0] == 1
    # the gestational age is derived from the LMP when it is not typed in
    vt = token(client, f"/obstetrics/pregnancy/{pid}/visit/new")
    r = client.post(f"/obstetrics/pregnancy/{pid}/visit/new",
                    data={"_csrf": vt, "visit_date": date.today().isoformat(), "weight_kg": "62.5",
                          "bp_systolic": "110", "bp_diastolic": "70", "fundal_height_cm": "20",
                          "fetal_heart": "Audible", "plan": "Repeat in 4 weeks"},
                    follow_redirects=True)
    assert "ANC visit recorded." in r.get_data(as_text=True)
    with app.app_context():
        v = get_db().execute("SELECT * FROM ob_anc_visits WHERE pregnancy_id = ?", (pid,)).fetchone()
        assert (v["gest_weeks"], v["gest_days"]) == (10, 0) and v["weight_kg"] == 62.5
        vid = v["id"]
    page = client.get(f"/obstetrics/pregnancy/{pid}").get_data(as_text=True)
    assert "10w 0d" in page and "Repeat in 4 weeks" in page
    et = token(client, f"/obstetrics/visit/{vid}/edit")
    r = client.post(f"/obstetrics/visit/{vid}/edit",
                    data={"_csrf": et, "visit_date": date.today().isoformat(), "gest_weeks": "11",
                          "plan": " ultrasound and bloods "}, follow_redirects=True)
    assert "ANC visit updated." in r.get_data(as_text=True)
    with app.app_context():
        v = get_db().execute("SELECT * FROM ob_anc_visits WHERE id = ?", (vid,)).fetchone()
        assert v["gest_weeks"] == 11 and v["plan"] == "ultrasound and bloods"
    printed = client.get(f"/obstetrics/pregnancy/{pid}/print").get_data(as_text=True)
    assert "Antenatal record" in printed and "ultrasound and bloods" in printed
    ct = token(client, f"/obstetrics/pregnancy/{pid}")
    r = client.post(f"/obstetrics/pregnancy/{pid}/close",
                    data={"_csrf": ct, "closed_reason": "Delivered"}, follow_redirects=True)
    assert "Pregnancy episode closed." in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        p = db.execute("SELECT * FROM ob_pregnancies WHERE id = ?", (pid,)).fetchone()
        assert p["status"] == "Closed" and p["closed_reason"] == "Delivered"
        actions = [(r["action"], r["entity"]) for r in db.execute(
            "SELECT action, entity FROM audit_log WHERE entity IN ('ob_pregnancy', 'ob_anc_visit') ORDER BY id")]
    assert ("create", "ob_pregnancy") in actions and ("create", "ob_anc_visit") in actions
    assert ("update", "ob_anc_visit") in actions and ("print", "ob_pregnancy") in actions
    assert ("close", "ob_pregnancy") in actions
    # a closed episode cannot take another visit
    client.post(f"/obstetrics/pregnancy/{pid}/visit/new",
                data={"_csrf": vt, "visit_date": date.today().isoformat()}, follow_redirects=True)
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM ob_anc_visits WHERE pregnancy_id = ?", (pid,)).fetchone()[0] == 1
    # the patient can start a new episode once the previous one is closed
    client.post("/obstetrics/patient/1/new", data={"_csrf": t, "lmp_date": lmp}, follow_redirects=True)
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM ob_pregnancies WHERE patient_id = 1 AND status = 'Active'"
                                ).fetchone()[0] == 1


def test_anc_access_and_form_validation(client, app):
    """Anonymous → login, no privilege → 403, view-only cannot write, and invalid input keeps what was typed."""
    assert client.get("/obstetrics/").status_code == 302 and "/login" in client.get("/obstetrics/").headers["Location"]
    login(client)
    make_user(client, app, "noanc", ["fo_dashboard:view"])
    make_user(client, app, "ancviewer", ["anc:view"])
    relogin(client, "noanc")
    assert client.get("/obstetrics/").status_code == 403
    relogin(client, "ancviewer")
    assert client.get("/obstetrics/").status_code == 200
    assert client.post("/obstetrics/patient/1/new", data={"_csrf": token(client, "/obstetrics/")}).status_code == 403
    relogin(client, "admin", "admin-pass-123")
    bad = client.post("/obstetrics/patient/1/new",
                      data={"_csrf": token(client, "/obstetrics/patient/1/new"), "lmp_date": "not-a-date",
                            "gravida": "many"}, follow_redirects=True).get_data(as_text=True)
    assert "Enter a valid last menstrual period (LMP) date." in bad
    assert "Gravida must be a whole number." in bad
    assert 'value="not-a-date"' in bad
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM ob_pregnancies").fetchone()[0] == 0


def test_anc_schema_and_privilege_migration(client, app):
    """An older database gets the ANC tables back and its EMR users get the new menu actions, idempotently."""
    from hms.db import migrate
    login(client)
    make_user(client, app, "ancconsult", ["emr_patients:consult"])
    with app.app_context():
        db = get_db()
        uid = db.execute("SELECT id FROM users WHERE username = 'ancconsult'").fetchone()[0]
        db.execute("DROP TABLE IF EXISTS ob_anc_visits")
        db.execute("DROP TABLE IF EXISTS ob_pregnancies")
        db.execute("DELETE FROM user_privileges WHERE menu = 'anc'")
        db.commit()
        migrate()
        migrate()
        assert db.execute("SELECT 1 FROM sqlite_master WHERE name = 'ob_pregnancies'").fetchone()
        assert db.execute("SELECT 1 FROM sqlite_master WHERE name = 'ob_anc_visits'").fetchone()
        actions = {r["action"] for r in db.execute("SELECT action FROM user_privileges WHERE user_id = ? AND menu = 'anc'",
                                                   (uid,))}
        assert actions == {"view", "create", "edit", "print"}
        assert db.execute("SELECT COUNT(*) FROM user_privileges WHERE user_id = ? AND menu = 'anc'", (uid,)
                          ).fetchone()[0] == 4



def test_m2_risk_assessment_investigations_and_overdue_visits(client, app):
    """M2: recorded and derived risk factors give the level; antenatal tests are ordered on the open visit through the
    EMR order engine and tracked on the pregnancy; a missed next visit shows as overdue."""
    login(client)
    eid = enc_id(check_in(client, 1))
    with app.app_context():
        db = get_db()
        ptid = db.execute("SELECT patient_id FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
        db.execute("UPDATE patients SET date_of_birth = ?, gender = 'Female' WHERE id = ?",
                   ((date.today() - timedelta(days=365 * 41 + 20)).isoformat(), ptid))
        svc = db.execute("SELECT id FROM services WHERE code = 'L001'").fetchone()[0]
        cbc = db.execute("SELECT id FROM ob_anc_tests WHERE name = 'Complete blood count (booking)'").fetchone()[0]
        ogtt = db.execute("SELECT id FROM ob_anc_tests WHERE name = 'Oral glucose tolerance test'").fetchone()[0]
        assert db.execute("SELECT COUNT(*) FROM ob_anc_tests").fetchone()[0] == 15  # seeded schedule
        db.commit()
    # map the booking CBC to a lab service on the test schedule; a bad window is refused
    t = token(client, "/obstetrics/test-schedule")
    r = client.post("/obstetrics/test-schedule", data={"_csrf": t, "test_id": cbc, "name": "Complete blood count (booking)",
                                                      "from_week": "20", "to_week": "10", "service_id": svc, "active": "1"},
                    follow_redirects=True)
    assert "Weeks: from 0 to 42, and the start not after the end." in r.get_data(as_text=True)
    client.post("/obstetrics/test-schedule", data={"_csrf": t, "test_id": cbc, "name": "Complete blood count (booking)",
                                                  "from_week": "0", "to_week": "16", "service_id": svc, "active": "1"})
    lmp = (date.today() - timedelta(days=70)).isoformat()  # 10 weeks
    client.post(f"/obstetrics/patient/{ptid}/new", data={"_csrf": t, "lmp_date": lmp, "gravida": "6", "para": "5"})
    with app.app_context():
        pid = get_db().execute("SELECT id FROM ob_pregnancies WHERE patient_id = ?", (ptid,)).fetchone()[0]
    page = client.get(f"/obstetrics/pregnancy/{pid}").get_data(as_text=True)
    # derived from the record: age 41 (High) and para 5 → High risk before anything is ticked
    assert "Maternal age 40 or over" in page and "Para 5 or more" in page and "High risk" in page
    assert "Complete blood count (booking)" in page and "Due now" in page and "Not due yet" in page
    assert "No service mapped" in page
    # a recorded assessment (latest counts)
    client.post(f"/obstetrics/pregnancy/{pid}/risk", data={"_csrf": t, "factor": ["Previous caesarean section", "Bogus"],
                                                          "other": "Short cervix"})
    page = client.get(f"/obstetrics/pregnancy/{pid}").get_data(as_text=True)
    assert "Previous caesarean section" in page and "Short cervix" in page and "Bogus" not in page
    # order the due CBC on the open visit: one EMR order, linked to the pregnancy
    r = client.post(f"/obstetrics/pregnancy/{pid}/investigations",
                    data={"_csrf": t, "encounter_id": eid, "test_id": [cbc, ogtt]}, follow_redirects=True)
    assert "1 antenatal test, to be billed at the front office." in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        inv = db.execute("""SELECT i.*, o.encounter_id, o.service_id, o.note FROM ob_investigations i
                            JOIN service_orders o ON o.id = i.service_order_id WHERE i.pregnancy_id = ?""", (pid,)).fetchall()
        assert [(x["test_id"], x["encounter_id"], x["service_id"], x["gest_weeks"]) for x in inv] == [(cbc, eid, svc, 10)]
        assert inv[0]["note"] == "ANC: Complete blood count (booking)"
    page = client.get(f"/obstetrics/pregnancy/{pid}").get_data(as_text=True)
    assert "Ordered" in page
    # the order is visible to the EMR too, and ordering again finds nothing orderable
    r = client.post(f"/obstetrics/pregnancy/{pid}/investigations", data={"_csrf": t, "encounter_id": eid, "test_id": cbc},
                    follow_redirects=True)
    assert "Tick at least one test that can be ordered." in r.get_data(as_text=True)
    # a visit asking for a return in the past makes the pregnancy overdue
    client.post(f"/obstetrics/pregnancy/{pid}/visit/new",
                data={"_csrf": t, "visit_date": (date.today() - timedelta(days=10)).isoformat(),
                      "bp_systolic": "150", "bp_diastolic": "95",
                      "next_visit_date": (date.today() - timedelta(days=3)).isoformat()})
    page = client.get(f"/obstetrics/pregnancy/{pid}").get_data(as_text=True)
    assert "and has not been recorded." in page and "Raised BP at the last visit (140/90 or more)" in page
    listed = client.get("/obstetrics/?view=overdue").get_data(as_text=True)
    assert f"/obstetrics/pregnancy/{pid}" in listed and "Missed" in listed
    assert f"/obstetrics/pregnancy/{pid}" in client.get("/obstetrics/?view=high").get_data(as_text=True)
    printed = client.get(f"/obstetrics/pregnancy/{pid}/print").get_data(as_text=True)
    assert "High risk" in printed and "Complete blood count (booking) (Ordered)" in printed
    # a visit still Open from 3 days ago (e.g. an admission) is offered; a pregnancy without dates pre-ticks nothing
    with app.app_context():
        db = get_db()
        db.execute("UPDATE encounters SET encounter_at = ? WHERE id = ?",
                   ((datetime.now() - timedelta(days=3)).strftime("%Y-%m-%d %H:%M:%S"), eid))
        enc_no = db.execute("SELECT encounter_no FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
        db.execute("UPDATE ob_pregnancies SET lmp_date = NULL, edd_date = NULL WHERE id = ?", (pid,))
        other = db.execute("SELECT id FROM services WHERE id != ? AND active = 1 ORDER BY id LIMIT 1", (svc,)).fetchone()[0]
        db.execute("UPDATE ob_anc_tests SET service_id = ? WHERE id = ?", (other, ogtt))  # an orderable, unordered test
        db.commit()
    page = client.get(f"/obstetrics/pregnancy/{pid}").get_data(as_text=True)
    assert f'<option value="{eid}">{enc_no}' in page and "Gestation unknown" in page
    assert f'name="test_id" value="{ogtt}"' in page  # orderable by hand …
    assert not re.search(r'name="test_id" value="\d+" checked', page)  # … but nothing pre-ticked
    # ordering needs the EMR consult privilege as well as ANC
    make_user(client, app, "ancnurse", privs=("anc:view", "anc:create"))
    relogin(client, "ancnurse")
    nt = token(client, f"/obstetrics/pregnancy/{pid}")
    assert "Order ticked tests" not in client.get(f"/obstetrics/pregnancy/{pid}").get_data(as_text=True)
    assert client.post(f"/obstetrics/pregnancy/{pid}/investigations",
                       data={"_csrf": nt, "encounter_id": eid, "test_id": ogtt}).status_code == 403
    assert client.post("/obstetrics/test-schedule", data={"_csrf": nt, "name": "X", "from_week": "1",
                                                         "to_week": "2"}).status_code == 403  # schedule needs anc:edit


def test_m3_labour_partograph_alerts_and_end(client, app):
    """M3-1: labour is started on the active pregnancy, partograph observations are checked and flagged by the WHO
    Labour Care Guide limits, slow progress is detected, and a labour can be ended as transferred."""
    from hms.labour import progress, entry_alerts
    login(client)
    t = token(client, "/obstetrics/labour/start")
    client.post("/obstetrics/patient/1/new", data={"_csrf": t, "lmp_date": (date.today() - timedelta(days=275)).isoformat(),
                                                   "gravida": "1", "para": "0"})
    with app.app_context():
        db = get_db()
        pid = db.execute("SELECT id FROM ob_pregnancies WHERE patient_id = 1").fetchone()[0]
        mrn = db.execute("SELECT mrn FROM patients WHERE id = 1").fetchone()[0]
    found = client.get(f"/obstetrics/labour/start?q={mrn}").get_data(as_text=True)
    assert f'name="pregnancy_id" value="{pid}"' in found
    future = (datetime.now() + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
    r = client.post("/obstetrics/labour/start", data={"_csrf": t, "pregnancy_id": pid, "onset_at": future}, follow_redirects=True)
    assert "The onset time can&#39;t be in the future." in r.get_data(as_text=True)
    onset = (datetime.now() - timedelta(hours=8)).strftime("%Y-%m-%dT%H:%M")
    r = client.post("/obstetrics/labour/start", data={"_csrf": t, "pregnancy_id": pid, "onset_at": onset,
                                                     "membranes": "Ruptured", "companion": "Husband"}, follow_redirects=True)
    assert "Labour started." in r.get_data(as_text=True)
    with app.app_context():
        lid = get_db().execute("SELECT id FROM ob_labours WHERE pregnancy_id = ?", (pid,)).fetchone()[0]
    again = client.post("/obstetrics/labour/start", data={"_csrf": t, "pregnancy_id": pid}, follow_redirects=True)
    assert "This pregnancy already has a labour in progress." in again.get_data(as_text=True)
    assert f"/obstetrics/labour/{lid}" in client.get(f"/obstetrics/pregnancy/{pid}").get_data(as_text=True)

    def obs(hours_ago, **v):
        at = (datetime.now() - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M")
        return client.post(f"/obstetrics/labour/{lid}/entry", data={"_csrf": t, "observed_at": at, **v}, follow_redirects=True)
    assert "Enter at least one observation." in obs(5).get_data(as_text=True)
    assert "Cervical dilatation (cm): enter a whole number from 0 to 10." in obs(5, dilatation_cm="12").get_data(as_text=True)
    assert "Observation recorded." in obs(4, dilatation_cm="7", fhr="140", contractions_10min="4", pulse="88",
                                         bp_systolic="120", bp_diastolic="80").get_data(as_text=True)
    assert "The observation time can&#39;t be before the last observation." in obs(5, dilatation_cm="7").get_data(as_text=True)
    r = obs(1, dilatation_cm="7", fhr="170", liquor="Meconium (thick)")
    assert "Check the flagged values." in r.get_data(as_text=True)
    page = client.get(f"/obstetrics/labour/{lid}").get_data(as_text=True)
    # 7 cm unchanged for 3 h or more (Labour Care Guide limit 3 h) → progress alert; FHR 170 and thick meconium flagged
    assert "No progress from 7 cm for 3 h or longer" in page and "Fetal heart rate below 110 or 160 and over" in page
    assert "Meconium (thick) or blood-stained liquor" in page and '<svg class="cervicograph"' in page
    board = client.get("/obstetrics/labour/").get_data(as_text=True)
    assert f"/obstetrics/labour/{lid}" in board and "7 cm" in board
    # the second-stage limit depends on parity
    now = datetime.now()
    lab = {"status": "In labour"}
    second = [{"dilatation_cm": 10, "observed_at": (now - timedelta(hours=2, minutes=30)).isoformat(sep=" ")}]
    assert progress(lab, second, 0, now)["alert"] is None
    assert progress(lab, second, 2, now)["alert"] == "Second stage 2 h or longer"
    assert entry_alerts({"fhr": 120, "contractions_10min": 3, "pulse": 80, "bp_systolic": 118, "bp_diastolic": 76,
                         "temperature": 37.0, "liquor": "Clear", "moulding": "+"}) == []
    # Arabic shows the alert through the pattern catalogue
    with app.app_context():
        get_db().execute("UPDATE users SET language = 'ar' WHERE username = 'admin'")
        get_db().commit()
    assert "لا تقدم من 7 سم لمدة 3 ساعة أو أكثر" in client.get(f"/obstetrics/labour/{lid}").get_data(as_text=True)
    with app.app_context():
        get_db().execute("UPDATE users SET language = 'en' WHERE username = 'admin'")
        get_db().commit()
    # ended as transferred: no more observations
    r = client.post(f"/obstetrics/labour/{lid}/end", data={"_csrf": t, "status": "Transferred", "end_reason": ""},
                    follow_redirects=True)
    assert "Enter the reason." in r.get_data(as_text=True)
    client.post(f"/obstetrics/labour/{lid}/end", data={"_csrf": t, "status": "Transferred", "end_reason": "To tertiary centre"})
    assert "This labour is no longer in progress." in obs(0, dilatation_cm="8").get_data(as_text=True)
    with app.app_context():
        assert get_db().execute("SELECT status FROM ob_labours WHERE id = ?", (lid,)).fetchone()[0] == "Transferred"


def test_m3_delivery_babies_registration_and_neonatal_death(client, app):
    """M3-2: recording a twin delivery closes the pregnancy, registers the live-born baby (MRN, mergeable) but not the
    stillborn one, flags PPH / low APGAR / low weight, records a later neonatal death (early vs late) and prints."""
    login(client)
    t = token(client, "/obstetrics/labour/start")
    client.post("/obstetrics/patient/1/new", data={"_csrf": t, "lmp_date": (date.today() - timedelta(days=266)).isoformat(),
                                                   "gravida": "2", "para": "1"})
    with app.app_context():
        db = get_db()
        pid = db.execute("SELECT id FROM ob_pregnancies WHERE patient_id = 1").fetchone()[0]
        mother = db.execute("SELECT * FROM patients WHERE id = 1").fetchone()
        patients_before = db.execute("SELECT COUNT(*) FROM patients").fetchone()[0]
    client.post("/obstetrics/labour/start", data={"_csrf": t, "pregnancy_id": pid})
    with app.app_context():
        lid = get_db().execute("SELECT id FROM ob_labours WHERE pregnancy_id = ?", (pid,)).fetchone()[0]
    at = (datetime.now() - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    apgar = lambda i, m, vals: {f"apgar{m}_{j}_{i}": str(v) for j, v in enumerate(vals)}
    base = {"_csrf": t, "delivered_at": at, "mode": "Emergency caesarean", "blood_loss_ml": "1100",
            "placenta": "Complete", "delivered_by": "Dr Obs",
            "sex_1": "Female", "outcome_1": "Live birth", "weight_g_1": "2300", **apgar(1, 1, [1, 1, 1, 1, 1]),
            **apgar(1, 5, [1, 2, 1, 1, 1]),
            "sex_2": "Male", "outcome_2": "Stillbirth", "weight_g_2": "1900"}
    # missing indication for a caesarean, stillbirth without its type, an incomplete APGAR row
    r = client.post(f"/obstetrics/labour/{lid}/delivery?babies=2", data={**base, **apgar(2, 1, [0, 0, 0, "", ""])},
                    follow_redirects=True)
    html = r.get_data(as_text=True)
    assert "Enter the indication for an instrumental or caesarean delivery." in html
    assert "Baby 2: choose fresh or macerated for a stillbirth." in html
    assert "Baby 2: score every APGAR sign at 1 minutes (0, 1 or 2)." in html
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM ob_deliveries").fetchone()[0] == 0
    r = client.post(f"/obstetrics/labour/{lid}/delivery?babies=2",
                    data={**base, "indication": "Fetal distress", "stillbirth_type_2": "Macerated"}, follow_redirects=True)
    assert "Delivery recorded; 1 baby registered." in r.get_data(as_text=True)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM patients").fetchone()[0] == patients_before + 1  # stillbirth: none
        babies = db.execute("SELECT * FROM ob_babies ORDER BY birth_order").fetchall()
        assert [(b["outcome"], b["apgar1"], b["apgar5"], b["stillbirth_type"]) for b in babies] == [
            ("Live birth", 5, 6, None), ("Stillbirth", None, None, "Macerated")]
        baby = db.execute("SELECT * FROM patients WHERE id = ?", (babies[0]["baby_patient_id"],)).fetchone()
        assert baby["full_name"] == f"Baby of {mother['full_name']}" and baby["gender"] == "Female"
        assert baby["date_of_birth"] == at[:10] and baby["mrn"]
        p = db.execute("SELECT * FROM ob_pregnancies WHERE id = ?", (pid,)).fetchone()
        assert (p["status"], p["closed_reason"]) == ("Closed", "Delivered")
        assert db.execute("SELECT status FROM ob_labours WHERE id = ?", (lid,)).fetchone()[0] == "Delivered"
        bid = babies[0]["id"]
    page = client.get(f"/obstetrics/labour/{lid}").get_data(as_text=True)
    assert "Postpartum haemorrhage" in page and "APGAR below 7 at 5 minutes" in page  # 1100 mL ≥ 1000 caesarean
    assert "Low birth weight (below 2500 g)" in page and baby["mrn"] in page and "Macerated" in page
    # no second delivery
    r = client.get(f"/obstetrics/labour/{lid}/delivery", follow_redirects=True)
    assert "This labour is no longer in progress." in r.get_data(as_text=True)
    # a later neonatal death of the live-born baby (within 7 days → early)
    death = (datetime.now() - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M")
    r = client.post(f"/obstetrics/labour/{lid}/baby/{bid}/death", data={"_csrf": t, "died_at": death, "death_cause": ""},
                    follow_redirects=True)
    assert "Enter the cause of death." in r.get_data(as_text=True)
    early = (datetime.now() - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
    r = client.post(f"/obstetrics/labour/{lid}/baby/{bid}/death", data={"_csrf": t, "died_at": early, "death_cause": "x"},
                    follow_redirects=True)
    assert "The time of death can&#39;t be before the birth." in r.get_data(as_text=True)
    client.post(f"/obstetrics/labour/{lid}/baby/{bid}/death", data={"_csrf": t, "died_at": death,
                                                                     "death_cause": "Respiratory distress"})
    page = client.get(f"/obstetrics/labour/{lid}").get_data(as_text=True)
    assert "Early neonatal death (first 7 days)" in page and "Respiratory distress" in page
    from hms.labour import death_kind
    assert death_kind({"outcome": "Neonatal death", "born_at": "2026-01-01 08:00:00",
                       "died_at": "2026-01-09 08:00:00"}) == "Late neonatal death (7–27 days)"
    # prints (audited): labour record and the bilingual birth notification
    assert "Labour record" in client.get(f"/obstetrics/labour/{lid}/print").get_data(as_text=True)
    note = client.get(f"/obstetrics/labour/{lid}/baby/{bid}/notification").get_data(as_text=True)
    assert "Birth notification" in note and "إشعار الولادة" in note and baby["mrn"] in note
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM audit_log WHERE action = 'print_birth_notification'").fetchone()[0] == 1
    # the newborn's record follows a merge
    from hms.merge import MOVE
    assert ("ob_babies", "baby_patient_id", "newborn records") in MOVE
