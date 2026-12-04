PRAGMA foreign_keys = ON;

-- Employees (shown as "Employees" in the app). An employee may or may not have a system
-- login: username/password_hash are NULL when can_login = 0.
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT    UNIQUE,
    full_name     TEXT    NOT NULL,
    password_hash TEXT,
    role          TEXT    NOT NULL CHECK (role IN ('admin', 'receptionist', 'doctor')),
    doctor_id     INTEGER REFERENCES doctors(id) ON DELETE SET NULL,
    active        INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT    NOT NULL DEFAULT (datetime('now')),
    user_type     TEXT,              -- Doctor | Non MD | Nurse | Normal User
    modules       TEXT,              -- comma list: front_office,master,personnel
    employee_no   TEXT,
    designation   TEXT,
    phone         TEXT,
    email         TEXT,
    can_login     INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS departments (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE
);

-- Clinics / specialties (OPD units) belong to a department.
CREATE TABLE IF NOT EXISTS clinics (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT    NOT NULL UNIQUE,
    code          TEXT,
    department_id INTEGER NOT NULL REFERENCES departments(id),
    description   TEXT,
    active        INTEGER NOT NULL DEFAULT 1
);

-- Doctor profile (scheduling details). Linked to a login via users.doctor_id.
-- More columns (clinic_id) are added by db.migrate().
CREATE TABLE IF NOT EXISTS doctors (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name         TEXT    NOT NULL,
    department_id     INTEGER REFERENCES departments(id) ON DELETE SET NULL,
    specialization    TEXT,
    phone             TEXT,
    email             TEXT,
    slot_minutes      INTEGER NOT NULL DEFAULT 15,
    work_start        TEXT    NOT NULL DEFAULT '09:00',
    work_end          TEXT    NOT NULL DEFAULT '17:00',
    consultation_fee  REAL    NOT NULL DEFAULT 0,
    active            INTEGER NOT NULL DEFAULT 1
);

-- Patient demographic columns are declared in hms/fields.py and added automatically
-- (ALTER TABLE) at start-up; only the fixed columns live here.
CREATE TABLE IF NOT EXISTS patients (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    mrn               TEXT    NOT NULL UNIQUE,          -- medical record number
    full_name         TEXT    NOT NULL,                 -- computed from the name parts
    full_name_ar      TEXT,
    photo             TEXT,                             -- file name under instance/uploads
    created_at        TEXT    NOT NULL DEFAULT (datetime('now')),
    created_by        INTEGER REFERENCES users(id),
    updated_at        TEXT
);

-- Admin choices per registration field (absent row = factory default from fields.py).
CREATE TABLE IF NOT EXISTS field_settings (
    field_key     TEXT PRIMARY KEY,
    visible       INTEGER NOT NULL,
    mandatory     INTEGER NOT NULL,
    label         TEXT,
    default_value TEXT
);

-- Editable dropdown values (title, religion, document type, ...).
CREATE TABLE IF NOT EXISTS lookups (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    category  TEXT    NOT NULL,
    value     TEXT    NOT NULL,
    sort      INTEGER NOT NULL DEFAULT 0,
    active    INTEGER NOT NULL DEFAULT 1,
    UNIQUE (category, value)
);

CREATE TABLE IF NOT EXISTS appointments (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id    INTEGER REFERENCES patients(id) ON DELETE CASCADE,  -- NULL: not registered yet
    doctor_id     INTEGER NOT NULL REFERENCES doctors(id),
    appt_date     TEXT    NOT NULL,   -- YYYY-MM-DD
    appt_time     TEXT    NOT NULL,   -- HH:MM
    status        TEXT    NOT NULL DEFAULT 'Scheduled'
                  CHECK (status IN ('Scheduled', 'Checked-in', 'Completed', 'Cancelled', 'No-show')),
    reason        TEXT,
    notes         TEXT,               -- consultation notes (doctor)
    created_at    TEXT    NOT NULL DEFAULT (datetime('now')),
    created_by    INTEGER REFERENCES users(id),
    guest_name    TEXT,               -- caller's details while not registered
    guest_phone   TEXT,
    guest_gender  TEXT,
    guest_age     INTEGER
);

CREATE INDEX IF NOT EXISTS idx_appt_doctor_day ON appointments(doctor_id, appt_date);
CREATE INDEX IF NOT EXISTS idx_appt_patient    ON appointments(patient_id);

-- Prevents double-booking a doctor's slot (cancelled/no-show slots can be rebooked).
CREATE UNIQUE INDEX IF NOT EXISTS uq_appt_slot
    ON appointments(doctor_id, appt_date, appt_time)
    WHERE status NOT IN ('Cancelled', 'No-show');

CREATE TABLE IF NOT EXISTS audit_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER REFERENCES users(id),
    action     TEXT NOT NULL,
    entity     TEXT NOT NULL,
    entity_id  INTEGER,
    at         TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Photos removed or replaced on a patient record (kept for restore; deleted = 1).
CREATE TABLE IF NOT EXISTS patient_photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
    photo TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- What each login may do: one row per side menu and action (view, create, edit, ...).
CREATE TABLE IF NOT EXISTS user_privileges (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    menu TEXT NOT NULL,
    action TEXT NOT NULL,
    PRIMARY KEY (user_id, menu, action)
);

-- Encounters (visits): created when a patient arrives, from a checked-in appointment or as a walk-in.
CREATE TABLE IF NOT EXISTS encounters (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    encounter_no    TEXT    NOT NULL UNIQUE,        -- OP2026000001 / ER2026000001
    encounter_type  TEXT    NOT NULL DEFAULT 'OP' CHECK (encounter_type IN ('OP', 'ER')),
    patient_id      INTEGER NOT NULL REFERENCES patients(id),
    appointment_id  INTEGER REFERENCES appointments(id),
    doctor_id       INTEGER NOT NULL REFERENCES doctors(id),
    department_id   INTEGER REFERENCES departments(id),
    clinic_id       INTEGER REFERENCES clinics(id),
    visit_type      TEXT    NOT NULL DEFAULT 'New' CHECK (visit_type IN ('New', 'Follow-up')),
    payer_type      TEXT,
    insurance_id    INTEGER REFERENCES patient_insurance(id),
    referral_source TEXT,
    referred_by     TEXT,
    chief_complaint TEXT,
    notes           TEXT,                           -- consultation notes
    status          TEXT    NOT NULL DEFAULT 'Open' CHECK (status IN ('Open', 'Closed', 'Cancelled')),
    cancel_reason   TEXT,
    encounter_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    closed_at       TEXT,
    created_by      INTEGER REFERENCES users(id),
    token_no        INTEGER,                        -- queue number, per doctor per day
    called_at       TEXT,                           -- last time the token was called
    call_count      INTEGER NOT NULL DEFAULT 0,
    doctor_note     TEXT,                           -- front office → doctor (e.g. needs a translator)
    doctor_note_by  INTEGER REFERENCES users(id),
    doctor_note_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_enc_patient ON encounters(patient_id);
CREATE INDEX IF NOT EXISTS idx_enc_doctor_day ON encounters(doctor_id, encounter_at);
-- One active encounter per appointment (a cancelled one doesn't block checking in again).
CREATE UNIQUE INDEX IF NOT EXISTS uq_enc_appointment ON encounters(appointment_id)
    WHERE appointment_id IS NOT NULL AND status != 'Cancelled';

-- Bills (invoices). One is generated with each encounter for the consultation fee.
CREATE TABLE IF NOT EXISTS bills (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    bill_no       TEXT    NOT NULL UNIQUE,          -- INV2026000001
    patient_id    INTEGER NOT NULL REFERENCES patients(id),
    encounter_id  INTEGER REFERENCES encounters(id),
    payer_type    TEXT,
    insurance_id  INTEGER REFERENCES patient_insurance(id),
    gross         REAL    NOT NULL DEFAULT 0,
    discount      REAL    NOT NULL DEFAULT 0,
    net           REAL    NOT NULL DEFAULT 0,
    paid          REAL    NOT NULL DEFAULT 0,       -- payments less refunds
    status        TEXT    NOT NULL DEFAULT 'Unpaid'
                  CHECK (status IN ('Unpaid', 'Partly paid', 'Paid', 'Cancelled')),
    cancel_reason TEXT,
    bill_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by    INTEGER REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS idx_bill_patient ON bills(patient_id);
CREATE INDEX IF NOT EXISTS idx_bill_encounter ON bills(encounter_id);
CREATE INDEX IF NOT EXISTS idx_bill_day ON bills(bill_at);

CREATE TABLE IF NOT EXISTS bill_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    bill_id     INTEGER NOT NULL REFERENCES bills(id) ON DELETE CASCADE,
    service     TEXT    NOT NULL,                   -- e.g. consultation
    description TEXT    NOT NULL,
    qty         REAL    NOT NULL DEFAULT 1,
    rate        REAL    NOT NULL DEFAULT 0,
    amount      REAL    NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_bill_items ON bill_items(bill_id);

-- Money received on a bill; refunds are negative amounts.
CREATE TABLE IF NOT EXISTS payments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    bill_id     INTEGER NOT NULL REFERENCES bills(id),
    amount      REAL    NOT NULL,
    mode        TEXT    NOT NULL,
    reference   TEXT,
    paid_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    received_by INTEGER REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS idx_pay_bill ON payments(bill_id);

-- EMR: medications prescribed or recorded for a patient. Active until stopped.
CREATE TABLE IF NOT EXISTS medications (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id   INTEGER NOT NULL REFERENCES patients(id),
    encounter_id INTEGER REFERENCES encounters(id),  -- NULL: recorded outside a visit (home medication)
    drug         TEXT    NOT NULL,
    dose         TEXT,
    route        TEXT,
    frequency    TEXT,
    duration     TEXT,
    instructions TEXT,
    start_date   TEXT    NOT NULL DEFAULT (date('now', 'localtime')),
    status       TEXT    NOT NULL DEFAULT 'Active' CHECK (status IN ('Active', 'Stopped')),
    stop_reason  TEXT,
    stopped_at   TEXT,
    stopped_by   INTEGER REFERENCES users(id),
    created_by   INTEGER REFERENCES users(id),
    created_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_med_patient ON medications(patient_id, status);

-- EMR: clinical reports (lab, radiology, ...) with the result text and/or a scanned file.
CREATE TABLE IF NOT EXISTS clinical_reports (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id   INTEGER NOT NULL REFERENCES patients(id),
    encounter_id INTEGER REFERENCES encounters(id),
    report_type  TEXT    NOT NULL,
    title        TEXT    NOT NULL,
    report_date  TEXT    NOT NULL,
    result       TEXT,
    abnormal     INTEGER NOT NULL DEFAULT 0,
    file         TEXT,                               -- file name under instance/uploads
    created_by   INTEGER REFERENCES users(id),
    created_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_report_patient ON clinical_reports(patient_id, report_date);

-- Nursing triage: vital signs recorded for a patient's encounter (repeatable; the latest is shown).
CREATE TABLE IF NOT EXISTS vitals (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id    INTEGER NOT NULL REFERENCES patients(id),
    encounter_id  INTEGER REFERENCES encounters(id),
    recorded_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    bp_systolic   INTEGER,                 -- mmHg
    bp_diastolic  INTEGER,
    pulse         INTEGER,                 -- beats/min
    temperature   REAL,                    -- °C
    resp_rate     INTEGER,                 -- breaths/min
    spo2          INTEGER,                 -- %
    weight_kg     REAL,
    height_cm     REAL,
    blood_sugar   INTEGER,                 -- random, mg/dL
    pain_score    INTEGER,                 -- 0–10
    fall_risk     TEXT,                    -- Low | Moderate | High
    triage_level  INTEGER,                 -- 1 (resuscitation) … 5 (non-urgent)
    notes         TEXT,
    recorded_by   INTEGER REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS idx_vitals_encounter ON vitals(encounter_id);
CREATE INDEX IF NOT EXISTS idx_vitals_patient ON vitals(patient_id, recorded_at);
