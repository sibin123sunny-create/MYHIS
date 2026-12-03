# CareDesk HMS — Hospital Management Information System

A web-based HMIS, first release: **patients & appointments** (OPD front desk + doctor queue).
Python / Flask + SQLite. No external services; runs on one machine or a LAN server.

## Modules

After login the home page shows the modules the user may open; a top bar switches module
and the side menu shows that module's pages.

| Module | Menus |
|---|---|
| **Front Office** | Patient Registration, Appointment |
| **Master** | Settings (registration fields, dropdown lists), Department, Clinics (Specialty) |
| **Personnel** | Doctors, Users |

Every staff member is a **user** with a type: *Doctor*, *Non MD*, *Nurse* or *Normal User*.
Choosing *Doctor* adds a doctor profile (clinic/specialty, department, qualification, fee,
OPD hours, slot length) that appointments are booked against. Each user is given access to
one or more modules; *Administrator* gives every module and is the only one who can manage
other administrators.

## Features

- **Staff login with roles**
  - *Admin* – everything, incl. doctors, users, deleting records
  - *Receptionist* – register/edit patients, book/reschedule/cancel, check patients in
  - *Doctor* – sees only their own queue; check-in, complete, no-show; writes consultation notes
- **Patients** – registration with auto MRN (`MRN<year><seq>`), demographics, contact,
  emergency contact, blood group, allergies (shown as a warning banner); search by name/phone/MRN;
  duplicate-registration warning; full visit history.
- **Configurable registration** – ~90 fields across Personal details (photo, title, names in
  English + Arabic, DOB with age, nationality, religion, status…), Identification documents
  (multiple rows), Home/Business contact, Next of kin (with addresses, "same as patient"),
  Insurance policies (multiple rows) and Medical. Under **Settings → Registration fields** an
  admin sets each field Visible / Mandatory, renames its label and sets a default value;
  for document/insurance lists "mandatory" means at least one row. First name is always required.
  **Settings → Dropdown lists** edits the values of every dropdown.
  To add a brand-new field, append one line to `hms/fields.py`; its column is created on next start.
- **Doctors** – department, specialization, consultation fee, OPD hours and slot length.
- **Appointments** – slot-based booking from each doctor's hours, live free-slot picker,
  double-booking prevented in the database, status flow
  `Scheduled → Checked-in → Completed` (plus Cancelled / No-show / Restore), reschedule,
  day / doctor / status filters, "all upcoming" view.
- **Dashboard** – today's queue and counts; doctors see their own queue.
- **Security basics** – hashed passwords, CSRF tokens on every form, session timeout (8 h),
  role checks on every route, audit log table of who created/changed what.

## Run it

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\flask --app hms init-db        # prints the admin password (also in instance\initial_admin_password.txt)
.venv\Scripts\flask --app hms seed-demo      # optional: fictional sample doctors/patients/appointments
.venv\Scripts\flask --app hms run --debug
```

Open http://127.0.0.1:5000, sign in as `admin`, then change the password under **My account**.
Next: add doctors (**Doctors**), then staff logins (**Users**; link each doctor login to a doctor profile).

Tests: `.venv\Scripts\python -m pytest -q`

## Going to production

- Set `HMS_SECRET_KEY` to a long random value and run behind a real WSGI server
  (`pip install waitress` → `waitress-serve --call hms:create_app`) with HTTPS in front.
- Back up `instance\hms.sqlite` regularly (or move to PostgreSQL for multi-site use).
- Patient data is sensitive health information: follow your local rules
  (e.g. India DPDP Act / ABDM, HIPAA, GDPR) for access, retention and hosting.

## Project layout

```
hms/
  __init__.py      app factory, CSRF, template helpers
  db.py            SQLite access, init-db / seed-demo commands, audit log
  schema.sql       tables + indexes (unique slot index blocks double-booking)
  auth.py          login, logout, roles, change password
  dashboard.py     home page
  patients.py      registration, search, profile
  doctors.py       doctor profiles and OPD schedules
  appointments.py  booking, slots, status flow, consultation notes
  users.py         staff accounts (admin)
  templates/, static/style.css
tests/test_app.py
```

## Suggested next modules

Admissions & bed management (IPD), billing & payments, pharmacy & inventory, lab orders/results,
reports, SMS/WhatsApp appointment reminders.
