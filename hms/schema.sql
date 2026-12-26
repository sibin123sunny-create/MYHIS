-- Structure of the hospital group (stage E2-1). Owned tables (hms/facility_map.py) carry `facility_id`; PostgreSQL shows only the working facility's rows.
CREATE TABLE IF NOT EXISTS org_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    name_ar TEXT
);
CREATE TABLE IF NOT EXISTS legal_entities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER NOT NULL REFERENCES org_groups(id),
    name TEXT NOT NULL UNIQUE,
    name_ar TEXT,
    cr_number TEXT,                              -- commercial registration
    vat_number TEXT,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS facilities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    legal_entity_id INTEGER NOT NULL REFERENCES legal_entities(id),
    code TEXT NOT NULL UNIQUE,                   -- short, used in document numbers
    name TEXT NOT NULL UNIQUE,
    name_ar TEXT,
    kind TEXT NOT NULL DEFAULT 'Hospital',
    licence_no TEXT,                             -- MOH licence
    address TEXT,
    city TEXT,
    phone TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

﻿PRAGMA foreign_keys = ON;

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
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    user_type     TEXT,              -- Doctor | Non MD | Nurse | Normal User
    modules       TEXT,              -- comma list: front_office,master,personnel
    employee_no   TEXT,
    designation   TEXT,
    phone         TEXT,
    email         TEXT,
    can_login     INTEGER NOT NULL DEFAULT 1,
    group_editor  INTEGER NOT NULL DEFAULT 0   -- may change the masters all facilities share (E2-4)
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
    active        INTEGER NOT NULL DEFAULT 1,
    facility_id INTEGER NOT NULL DEFAULT 1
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

-- Master → Encounter Types (Normal, Emergency, Follow Up, Dental, ...): each runs as an OP or ER visit
CREATE TABLE IF NOT EXISTS encounter_types (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL UNIQUE,
    base_type   TEXT    NOT NULL DEFAULT 'OP' CHECK (base_type IN ('OP', 'ER')),
    follow_up   INTEGER NOT NULL DEFAULT 0,     -- offered first for a follow-up visit
    sort_order  INTEGER NOT NULL DEFAULT 0,
    active      INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- IVF couples: two registered patients linked (IVF Management → Couples); one active couple per patient
CREATE TABLE IF NOT EXISTS ivf_couples (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    couple_no      TEXT    NOT NULL UNIQUE,                -- CPL2026000001
    female_id      INTEGER NOT NULL REFERENCES patients(id),  -- the treatment patient
    male_id        INTEGER NOT NULL REFERENCES patients(id),
    married_since  TEXT,
    notes          TEXT,
    status         TEXT    NOT NULL DEFAULT 'Active' CHECK (status IN ('Active', 'Unlinked')),
    created_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by     INTEGER REFERENCES users(id),
    unlinked_at    TEXT,
    unlinked_by    INTEGER REFERENCES users(id),
    unlink_reason  TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_ivf_couples_female ON ivf_couples(female_id) WHERE status = 'Active';
CREATE UNIQUE INDEX IF NOT EXISTS ux_ivf_couples_male ON ivf_couples(male_id) WHERE status = 'Active';

-- IVF treatment cycles of a couple (IVF Management → Treatment Cycles)
CREATE TABLE IF NOT EXISTS ivf_cycles (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_no           TEXT    NOT NULL UNIQUE,            -- IVF2026000001
    couple_id          INTEGER NOT NULL REFERENCES ivf_couples(id),
    female_id          INTEGER NOT NULL REFERENCES patients(id),
    male_id            INTEGER NOT NULL REFERENCES patients(id),
    doctor_id          INTEGER NOT NULL REFERENCES doctors(id),
    cycle_type         TEXT    NOT NULL CHECK (cycle_type IN ('IVF', 'ICSI', 'IVF + ICSI', 'FET', 'IUI')),
    protocol           TEXT,                               -- dropdown list ivf_protocol
    lmp_date           TEXT,
    start_date         TEXT,                               -- stimulation / preparation day 1
    plan_notes         TEXT,
    status             TEXT    NOT NULL DEFAULT 'Planned'
                       CHECK (status IN ('Planned', 'Stimulation', 'Culture', 'Transferred', 'Completed', 'Cancelled')),
    trigger_at         TEXT,
    trigger_drug       TEXT,
    opu_at             TEXT,                               -- egg retrieval
    opu_doctor_id      INTEGER REFERENCES doctors(id),
    oocytes            INTEGER,
    mii                INTEGER,
    mi                 INTEGER,
    gv                 INTEGER,
    degenerated        INTEGER,
    sperm_source       TEXT,
    sperm_count        REAL,                               -- million / mL
    sperm_motility     REAL,                               -- % progressive
    opu_notes          TEXT,
    et_at              TEXT,                               -- embryo transfer (IUI: insemination)
    et_doctor_id       INTEGER REFERENCES doctors(id),
    et_count           INTEGER,
    et_difficulty      TEXT,
    et_notes           TEXT,
    beta_date          TEXT,
    beta_value         REAL,                               -- beta hCG mIU/mL
    beta_result        TEXT    CHECK (beta_result IN ('Positive', 'Negative')),
    clinical_pregnancy TEXT    CHECK (clinical_pregnancy IN ('Yes', 'No')),
    sacs               INTEGER,
    outcome_notes      TEXT,
    no_transfer_reason TEXT,                               -- closed without transfer (freeze-all, no embryos)
    completed_at       TEXT,
    cancel_reason      TEXT,
    cancelled_at       TEXT,
    created_at         TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by         INTEGER REFERENCES users(id),
    updated_at         TEXT,
    updated_by         INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ivf_cycles_couple_id ON ivf_cycles(couple_id);

-- Stimulation / endometrial preparation monitoring (scan + hormones) of a cycle
CREATE TABLE IF NOT EXISTS ivf_scans (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id         INTEGER NOT NULL REFERENCES ivf_cycles(id),
    scan_date        TEXT    NOT NULL,
    stim_day         INTEGER,
    e2               REAL,                                 -- pg/mL
    lh               REAL,                                 -- IU/L
    p4               REAL,                                 -- ng/mL
    endometrium_mm   REAL,
    follicles_right  TEXT,                                 -- sizes in mm, comma separated
    follicles_left   TEXT,
    medication       TEXT,
    notes            TEXT,
    recorded_by      INTEGER REFERENCES users(id),
    recorded_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    deleted          INTEGER NOT NULL DEFAULT 0,
    deleted_by       INTEGER REFERENCES users(id),
    deleted_at       TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ivf_scans_cycle_id ON ivf_scans(cycle_id);

-- Embryos: made in a cycle (cycle_id), used in a cycle (current_cycle_id: the same, or the FET cycle that thawed it)
CREATE TABLE IF NOT EXISTS ivf_embryos (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id          INTEGER NOT NULL REFERENCES ivf_cycles(id),
    current_cycle_id  INTEGER NOT NULL REFERENCES ivf_cycles(id),
    couple_id         INTEGER NOT NULL REFERENCES ivf_couples(id),
    embryo_no         INTEGER NOT NULL,
    insemination      TEXT    NOT NULL CHECK (insemination IN ('IVF', 'ICSI')),
    day1              TEXT,                                -- 2PN / 1PN / 3PN / 0PN
    day3              TEXT,                                -- e.g. 8-cell G1
    day5              TEXT,                                -- e.g. 4AA
    status            TEXT    NOT NULL DEFAULT 'Culture'
                      CHECK (status IN ('Culture', 'Transferred', 'Frozen', 'Discarded', 'Arrested')),
    frozen_at         TEXT,
    device_label      TEXT,                                -- straw / cryotop label
    tank              TEXT,
    canister          TEXT,
    position          TEXT,                                -- goblet / cane position
    thawed_at         TEXT,
    discard_reason    TEXT,
    notes             TEXT,
    created_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at        TEXT,
    updated_by        INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (cycle_id, embryo_no)
);
CREATE INDEX IF NOT EXISTS ix_ivf_embryos_cycle_id ON ivf_embryos(cycle_id);
CREATE INDEX IF NOT EXISTS ix_ivf_embryos_current_cycle_id ON ivf_embryos(current_cycle_id);
CREATE INDEX IF NOT EXISTS ix_ivf_embryos_couple_status ON ivf_embryos(couple_id, status);

-- IVF packages: stage prices of a cycle type (IVF Management → Packages)
CREATE TABLE IF NOT EXISTS ivf_packages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL UNIQUE,
    cycle_type  TEXT    NOT NULL,
    notes       TEXT,
    active      INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS ivf_package_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    package_id  INTEGER NOT NULL REFERENCES ivf_packages(id),
    stage       TEXT    NOT NULL CHECK (stage IN ('Start', 'Retrieval', 'Transfer', 'Freezing', 'Thaw')),
    description TEXT    NOT NULL,
    amount      REAL    NOT NULL DEFAULT 0,
    per_embryo  INTEGER NOT NULL DEFAULT 0,               -- Freezing / Thaw: charged per embryo
    UNIQUE (package_id, stage)
);
-- Package charges posted on a cycle's IVF bill (one per stage, or per embryo)
CREATE TABLE IF NOT EXISTS ivf_charges (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id        INTEGER NOT NULL REFERENCES ivf_cycles(id),
    package_item_id INTEGER NOT NULL REFERENCES ivf_package_items(id),
    embryo_id       INTEGER REFERENCES ivf_embryos(id),
    bill_id         INTEGER NOT NULL REFERENCES bills(id),
    bill_item_id    INTEGER NOT NULL REFERENCES bill_items(id),
    stage           TEXT    NOT NULL,
    amount          REAL    NOT NULL,
    posted_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    posted_by       INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_ivf_charges_once ON ivf_charges(cycle_id, package_item_id, COALESCE(embryo_id, 0));
CREATE INDEX IF NOT EXISTS ix_ivf_charges_bill_id ON ivf_charges(bill_id);
CREATE INDEX IF NOT EXISTS ix_ivf_package_items_package_id ON ivf_package_items(package_id);

-- IVF donors (egg / sperm), anonymous to recipients (IVF Management → Donors)
CREATE TABLE IF NOT EXISTS ivf_donors (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    donor_code            TEXT    NOT NULL UNIQUE,         -- DNR2026000001, the only identity recipients see
    donor_type            TEXT    NOT NULL CHECK (donor_type IN ('Oocyte', 'Sperm')),
    full_name             TEXT    NOT NULL,                -- confidential
    phone                 TEXT,
    id_number             TEXT,
    date_of_birth         TEXT    NOT NULL,
    blood_group           TEXT,
    height_cm             REAL,
    weight_kg             REAL,
    complexion            TEXT,
    eye_colour            TEXT,
    hair_colour           TEXT,
    ethnicity             TEXT,
    education             TEXT,
    occupation            TEXT,
    notes                 TEXT,
    use_limit             INTEGER NOT NULL DEFAULT 1,      -- cycles that may use this donor
    status                TEXT    NOT NULL DEFAULT 'Screening'
                          CHECK (status IN ('Screening', 'Eligible', 'Not eligible', 'Retired')),
    status_reason         TEXT,
    screening_valid_until TEXT,
    created_at            TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by            INTEGER REFERENCES users(id),
    updated_at            TEXT,
    updated_by            INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS ivf_donor_tests (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    donor_id     INTEGER NOT NULL REFERENCES ivf_donors(id),
    test         TEXT    NOT NULL,                         -- dropdown list ivf_donor_test
    tested_on    TEXT    NOT NULL,
    abnormal     INTEGER NOT NULL DEFAULT 0,
    result       TEXT,
    recorded_by  INTEGER REFERENCES users(id),
    recorded_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ivf_donor_tests_donor_id ON ivf_donor_tests(donor_id);
-- Frozen donor sperm vials
CREATE TABLE IF NOT EXISTS ivf_donor_samples (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    donor_id       INTEGER NOT NULL REFERENCES ivf_donors(id),
    label          TEXT    NOT NULL UNIQUE,                -- DNR2026000001-V3
    collected_on   TEXT    NOT NULL,
    tank           TEXT,
    canister       TEXT,
    position       TEXT,
    count_m        REAL,                                   -- million / mL before freezing
    motility       REAL,                                   -- % progressive
    status         TEXT    NOT NULL DEFAULT 'Frozen' CHECK (status IN ('Frozen', 'Used', 'Discarded')),
    used_cycle_id  INTEGER REFERENCES ivf_cycles(id),
    used_at        TEXT,
    discard_reason TEXT,
    created_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by     INTEGER REFERENCES users(id),
    updated_by     INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ivf_donor_samples_donor_id ON ivf_donor_samples(donor_id);

-- IVF consent form templates, one per kind (IVF Management → Consent Forms)
CREATE TABLE IF NOT EXISTS ivf_consent_templates (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT    NOT NULL UNIQUE,      -- treatment, retrieval, transfer, cryo, donor_use, iui, fet, donor
    title       TEXT    NOT NULL,
    body        TEXT    NOT NULL,             -- placeholders {female}, {male}, {cycle_no}, {donor_code}, …
    version     INTEGER NOT NULL DEFAULT 1,
    required    INTEGER NOT NULL DEFAULT 1,   -- its step is refused until signed
    active      INTEGER NOT NULL DEFAULT 1,
    updated_at  TEXT,
    updated_by  INTEGER REFERENCES users(id)
);
-- Consents prepared, signed or withdrawn on a cycle (couple) or a donor; the text is a copy
CREATE TABLE IF NOT EXISTS ivf_consents (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    kind            TEXT    NOT NULL,
    cycle_id        INTEGER REFERENCES ivf_cycles(id),
    couple_id       INTEGER REFERENCES ivf_couples(id),
    donor_id        INTEGER REFERENCES ivf_donors(id),
    title           TEXT    NOT NULL,
    version         INTEGER NOT NULL,
    body            TEXT    NOT NULL,
    embryos_max     INTEGER,                  -- transfer: embryos agreed
    storage_years   INTEGER,                  -- cryo: storage period agreed
    status          TEXT    NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending', 'Signed', 'Withdrawn')),
    signed_on       TEXT,
    signed_female   INTEGER NOT NULL DEFAULT 0,
    signed_male     INTEGER NOT NULL DEFAULT 0,
    signed_donor    INTEGER NOT NULL DEFAULT 0,
    witness         TEXT,
    doctor_id       INTEGER REFERENCES doctors(id),
    file            TEXT,                     -- scan of the signed copy under instance/uploads
    original_name   TEXT,
    recorded_by     INTEGER REFERENCES users(id),
    recorded_at     TEXT,
    withdrawn_at    TEXT,
    withdrawn_by    INTEGER REFERENCES users(id),
    withdraw_reason TEXT,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by      INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ivf_consents_cycle_id ON ivf_consents(cycle_id);
CREATE INDEX IF NOT EXISTS ix_ivf_consents_donor_id ON ivf_consents(donor_id);

-- Dental chart masters (Master → Dental Setup)
CREATE TABLE IF NOT EXISTS dental_diagnoses (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL UNIQUE,
    icd_code    TEXT,
    sort_order  INTEGER NOT NULL DEFAULT 0,
    active      INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS dental_treatments (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT    NOT NULL UNIQUE,
    service_id    INTEGER REFERENCES services(id),     -- billed service
    per_tooth     INTEGER NOT NULL DEFAULT 1,          -- qty = teeth (else 1 per entry)
    lab_work      INTEGER NOT NULL DEFAULT 0,          -- can be sent to the Dental Lab
    marks_missing INTEGER NOT NULL DEFAULT 0,          -- done: the tooth shows as missing (extraction)
    sort_order    INTEGER NOT NULL DEFAULT 0,
    active        INTEGER NOT NULL DEFAULT 1
);
-- Dental chart entries: a diagnosis or a treatment for a set of teeth (FDI numbers)
CREATE TABLE IF NOT EXISTS dental_entries (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id         INTEGER NOT NULL REFERENCES patients(id),
    encounter_id       INTEGER NOT NULL REFERENCES encounters(id),
    kind               TEXT    NOT NULL CHECK (kind IN ('Diagnosis', 'Treatment')),
    teeth              TEXT    NOT NULL,              -- '16,17' (FDI, chart order)
    scope              TEXT    NOT NULL,              -- Teeth / Full mouth / Upper arch / Lower arch / Quadrant n
    surfaces           TEXT,                          -- 'MOD'
    diagnosis_id       INTEGER REFERENCES dental_diagnoses(id),
    diagnosis_name     TEXT,
    treatment_id       INTEGER REFERENCES dental_treatments(id),
    treatment_name     TEXT,
    per_tooth          INTEGER,
    lab_work           INTEGER NOT NULL DEFAULT 0,
    marks_missing      INTEGER NOT NULL DEFAULT 0,
    diagnosis_entry_id INTEGER REFERENCES dental_entries(id),
    qty                INTEGER,
    estimate           REAL,
    status             TEXT    NOT NULL CHECK (status IN ('Active', 'Resolved', 'Planned', 'Done', 'Cancelled')),
    notes              TEXT,
    done_at            TEXT,
    done_by            INTEGER REFERENCES users(id),
    done_encounter_id  INTEGER REFERENCES encounters(id),
    service_order_id   INTEGER REFERENCES service_orders(id),
    closed_reason      TEXT,
    closed_by          INTEGER REFERENCES users(id),
    closed_at          TEXT,
    created_at         TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by         INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_dental_entries_patient_id ON dental_entries(patient_id);

-- Dental lab cases (lab prescriptions) and their work
CREATE TABLE IF NOT EXISTS dental_lab_orders (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    order_no         TEXT    NOT NULL UNIQUE,            -- DLO2026000001
    patient_id       INTEGER NOT NULL REFERENCES patients(id),
    encounter_id     INTEGER REFERENCES encounters(id),
    doctor_id        INTEGER NOT NULL REFERENCES doctors(id),
    entry_id         INTEGER REFERENCES dental_entries(id),  -- the lab-work treatment
    work_type        TEXT    NOT NULL,                   -- dropdown list dental_lab_work
    teeth            TEXT,
    material         TEXT,
    shade            TEXT,
    impression       TEXT    NOT NULL,                   -- Physical impression / Digital scan / Models
    items_sent       TEXT    NOT NULL,
    instructions     TEXT,
    priority         TEXT    NOT NULL DEFAULT 'Routine',
    due_date         TEXT,
    status           TEXT    NOT NULL DEFAULT 'Ordered' CHECK (status IN ('Ordered', 'Received', 'Acknowledged',
                         'In progress', 'Try-in', 'Dispatched', 'Fitted', 'Returned', 'Cancelled')),
    received_at      TEXT,
    received_by      INTEGER REFERENCES users(id),
    items_received   TEXT,
    receipt_note     TEXT,
    acknowledged_at  TEXT,
    acknowledged_by  INTEGER REFERENCES users(id),
    promised_date    TEXT,
    returned_reason  TEXT,
    remakes          INTEGER NOT NULL DEFAULT 0,
    dispatched_at    TEXT,
    dispatched_by    INTEGER REFERENCES users(id),
    dispatch_note    TEXT,
    fitted_at        TEXT,
    fitted_by        INTEGER REFERENCES users(id),
    fit_note         TEXT,
    cancel_reason    TEXT,
    created_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by       INTEGER REFERENCES users(id),
    updated_at       TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_dental_lab_orders_patient_id ON dental_lab_orders(patient_id);
CREATE INDEX IF NOT EXISTS ix_dental_lab_orders_status ON dental_lab_orders(status);
CREATE TABLE IF NOT EXISTS dental_lab_assignments (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id      INTEGER NOT NULL REFERENCES dental_lab_orders(id),
    technician_id INTEGER NOT NULL REFERENCES users(id),
    task          TEXT    NOT NULL,                      -- dropdown list dental_lab_task
    note          TEXT,
    status        TEXT    NOT NULL DEFAULT 'Assigned' CHECK (status IN ('Assigned', 'Done')),
    assigned_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    assigned_by   INTEGER REFERENCES users(id),
    done_at       TEXT,
    done_note     TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_dental_lab_assignments_order_id ON dental_lab_assignments(order_id);
CREATE INDEX IF NOT EXISTS ix_dental_lab_assignments_technician ON dental_lab_assignments(technician_id, status);
CREATE TABLE IF NOT EXISTS dental_lab_tryins (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id     INTEGER NOT NULL REFERENCES dental_lab_orders(id),
    round        INTEGER NOT NULL,
    stage        TEXT    NOT NULL,                       -- framework / bisque / wax try-in …
    note         TEXT,
    sent_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    sent_by      INTEGER REFERENCES users(id),
    result       TEXT    CHECK (result IN ('Approved', 'Adjust', 'Remake')),
    doctor_note  TEXT,
    result_at    TEXT,
    result_by    INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (order_id, round)
);
CREATE TABLE IF NOT EXISTS dental_lab_events (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id  INTEGER NOT NULL REFERENCES dental_lab_orders(id),
    event     TEXT    NOT NULL,
    note      TEXT,
    at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    by_user   INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_dental_lab_events_order_id ON dental_lab_events(order_id);

-- IVF Lab: sperm samples received and prepared, and inseminations (IVF / ICSI), each double-witnessed
CREATE TABLE IF NOT EXISTS ivf_sperm_samples (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id        INTEGER NOT NULL REFERENCES ivf_cycles(id),
    sample_no       TEXT    NOT NULL UNIQUE,               -- SPM2026000001
    source          TEXT    NOT NULL,                      -- Fresh ejaculate / Partner frozen / Surgical / Donor vial
    donor_sample_id INTEGER REFERENCES ivf_donor_samples(id),
    collected_at    TEXT    NOT NULL,
    abstinence_days INTEGER,
    volume_ml       REAL,
    conc_m          REAL,                                  -- million / mL before preparation
    motility_pre    REAL,
    morphology_pct  REAL,                                  -- normal forms %
    prep_method     TEXT,                                  -- Density gradient / Swim-up / Wash only
    conc_post       REAL,
    motility_post   REAL,
    notes           TEXT,
    status          TEXT    NOT NULL DEFAULT 'Prepared' CHECK (status IN ('Prepared', 'Used', 'Discarded')),
    embryologist_id INTEGER REFERENCES users(id),
    witness_id      INTEGER REFERENCES users(id),
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ivf_sperm_samples_cycle_id ON ivf_sperm_samples(cycle_id);
CREATE TABLE IF NOT EXISTS ivf_inseminations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id        INTEGER NOT NULL REFERENCES ivf_cycles(id),
    inseminated_at  TEXT    NOT NULL,
    ivf_count       INTEGER NOT NULL DEFAULT 0,
    icsi_count      INTEGER NOT NULL DEFAULT 0,
    sperm_sample_id INTEGER REFERENCES ivf_sperm_samples(id),
    embryologist_id INTEGER REFERENCES users(id),
    witness_id      INTEGER REFERENCES users(id),
    notes           TEXT,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ivf_inseminations_cycle_id ON ivf_inseminations(cycle_id);

-- IVF procedure-room bookings (egg collection, embryo transfer, IUI)
CREATE TABLE IF NOT EXISTS ivf_room_bookings (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id      INTEGER NOT NULL REFERENCES ivf_cycles(id),
    room          TEXT    NOT NULL,                       -- dropdown list ivf_procedure_room
    kind          TEXT    NOT NULL CHECK (kind IN ('Egg collection', 'Embryo transfer', 'IUI')),
    start_at      TEXT    NOT NULL,                       -- YYYY-MM-DD HH:MM:SS local
    end_at        TEXT    NOT NULL,
    status        TEXT    NOT NULL DEFAULT 'Booked' CHECK (status IN ('Booked', 'Done', 'Cancelled')),
    notes         TEXT,
    cancel_reason TEXT,
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by    INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ivf_room_bookings_cycle_id ON ivf_room_bookings(cycle_id);
CREATE INDEX IF NOT EXISTS ix_ivf_room_bookings_room_start ON ivf_room_bookings(room, start_at);

-- Periodontal charts: one exam per recording, one row per tooth (six sites: MB B DB DL L ML)
CREATE TABLE IF NOT EXISTS perio_exams (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id    INTEGER NOT NULL REFERENCES patients(id),
    encounter_id  INTEGER REFERENCES encounters(id),
    notes         TEXT,
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by    INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_perio_exams_patient_id ON perio_exams(patient_id);
CREATE TABLE IF NOT EXISTS perio_teeth (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    exam_id    INTEGER NOT NULL REFERENCES perio_exams(id),
    tooth      INTEGER NOT NULL,                          -- FDI, permanent teeth
    pd1 INTEGER, pd2 INTEGER, pd3 INTEGER, pd4 INTEGER, pd5 INTEGER, pd6 INTEGER,   -- probing depth mm per site
    gm1 INTEGER, gm2 INTEGER, gm3 INTEGER, gm4 INTEGER, gm5 INTEGER, gm6 INTEGER,   -- gingival margin mm (recession +)
    bop        TEXT,                                      -- '010000': bleeding on probing per site
    plaque     TEXT,                                      -- '000100'
    mobility   INTEGER,                                   -- 0-3
    furcation  INTEGER,
    facility_id INTEGER NOT NULL DEFAULT 1,                                   -- 0-3 (grade)
    UNIQUE (exam_id, tooth)
);
CREATE INDEX IF NOT EXISTS ix_perio_teeth_exam_id ON perio_teeth(exam_id);

-- Dental images: X-rays and clinical photos (files under instance/uploads), soft-deleted via recycle
CREATE TABLE IF NOT EXISTS dental_images (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id    INTEGER NOT NULL REFERENCES patients(id),
    encounter_id  INTEGER REFERENCES encounters(id),
    kind          TEXT    NOT NULL,                      -- dropdown list dental_image_type
    teeth         TEXT,                                  -- FDI numbers, ascending
    taken_on      TEXT    NOT NULL,
    notes         TEXT,
    file          TEXT    NOT NULL,
    original_name TEXT,
    uploaded_by   INTEGER REFERENCES users(id),
    uploaded_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    deleted       INTEGER NOT NULL DEFAULT 0,
    deleted_at    TEXT,
    deleted_by    INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_dental_images_patient_id ON dental_images(patient_id);

-- Dental lab rate card: in-house (vendor_id NULL) or an external lab, per work type and material
CREATE TABLE IF NOT EXISTS dental_lab_rates (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    vendor_id  INTEGER REFERENCES vendors(id),
    work_type  TEXT    NOT NULL,
    material   TEXT,                                     -- NULL: any material
    rate       REAL    NOT NULL CHECK (rate >= 0),
    per_unit   INTEGER NOT NULL DEFAULT 1,               -- per tooth / unit on the order
    active     INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_dental_lab_rates ON dental_lab_rates(COALESCE(vendor_id, 0), work_type, COALESCE(material, ''));

-- Operation theatre: tariff (one row), theatres, anaesthesia types; surgery requests and their procedures
CREATE TABLE IF NOT EXISTS ot_tariff (
    id                INTEGER PRIMARY KEY CHECK (id = 1),
    assistant_pct     REAL NOT NULL DEFAULT 20,
    multi_second_pct  REAL NOT NULL DEFAULT 50,
    multi_other_pct   REAL NOT NULL DEFAULT 25,
    bilateral_pct     REAL NOT NULL DEFAULT 150,
    emergency_pct     REAL NOT NULL DEFAULT 25,
    asa_high_pct      REAL NOT NULL DEFAULT 20,
    recovery_rate     REAL NOT NULL DEFAULT 0,
    room_applies      TEXT,                               -- parts the room-category % applies to (comma list)
    emergency_applies TEXT,
    updated_at        TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS ot_theatres (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    theatre_type    TEXT    NOT NULL DEFAULT 'Major',
    first_hour_rate REAL    NOT NULL DEFAULT 0 CHECK (first_hour_rate >= 0),
    extra_30_rate   REAL    NOT NULL DEFAULT 0 CHECK (extra_30_rate >= 0),
    active          INTEGER NOT NULL DEFAULT 1,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS ot_anaesthesia_types (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    NOT NULL,
    basis      TEXT    NOT NULL CHECK (basis IN ('Fixed', 'Percent')),
    value      REAL    NOT NULL DEFAULT 0 CHECK (value >= 0),
    sort_order INTEGER NOT NULL DEFAULT 0,
    active     INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS ot_requests (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    request_no          TEXT    NOT NULL UNIQUE,         -- SRQ2026000001
    patient_id          INTEGER NOT NULL REFERENCES patients(id),
    encounter_id        INTEGER REFERENCES encounters(id),
    surgeon_id          INTEGER NOT NULL REFERENCES doctors(id),
    assistant_id        INTEGER REFERENCES doctors(id),
    urgency             TEXT    NOT NULL DEFAULT 'Elective' CHECK (urgency IN ('Elective', 'Urgent', 'Emergency')),
    planned_date        TEXT    NOT NULL,
    planned_minutes     INTEGER NOT NULL,
    diagnosis           TEXT    NOT NULL,
    anaesthesia_type_id INTEGER REFERENCES ot_anaesthesia_types(id),  -- planned
    theatre_id          INTEGER REFERENCES ot_theatres(id),           -- preferred
    room_category_id    INTEGER REFERENCES ip_bed_categories(id),     -- expected room (estimate)
    blood_units         INTEGER,
    implants_note       TEXT,
    equipment_note      TEXT,
    notes               TEXT,
    status              TEXT    NOT NULL DEFAULT 'Requested' CHECK (status IN ('Requested', 'PAC done', 'Scheduled',
                                'In OT', 'Recovery', 'Completed', 'Postponed', 'Cancelled')),
    cancel_reason       TEXT,
    estimate_total      REAL,
    estimate_json       TEXT,                            -- lines + tariff values used
    estimated_at        TEXT,
    created_at          TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by          INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ot_requests_patient_id ON ot_requests(patient_id);
CREATE INDEX IF NOT EXISTS ix_ot_requests_status ON ot_requests(status, planned_date);
CREATE TABLE IF NOT EXISTS ot_request_procedures (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL REFERENCES ot_requests(id),
    service_id INTEGER NOT NULL REFERENCES services(id),
    code       TEXT    NOT NULL,
    name       TEXT    NOT NULL,
    side       TEXT    NOT NULL DEFAULT 'N/A' CHECK (side IN ('N/A', 'Left', 'Right', 'Bilateral')),
    is_primary INTEGER NOT NULL DEFAULT 0,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ot_request_procedures_request_id ON ot_request_procedures(request_id);

-- Pre-anaesthesia check-ups (history kept; the latest counts) and OT consents
CREATE TABLE IF NOT EXISTS ot_pac (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id          INTEGER NOT NULL REFERENCES ot_requests(id),
    anaesthetist_id     INTEGER NOT NULL REFERENCES doctors(id),
    decision            TEXT    NOT NULL CHECK (decision IN ('Fit', 'Fit with high risk', 'Deferred', 'Unfit')),
    decision_reason     TEXT,
    asa                 INTEGER NOT NULL CHECK (asa BETWEEN 1 AND 6),
    asa_emergency       INTEGER NOT NULL DEFAULT 0,
    comorbidities       TEXT,
    history             TEXT,
    current_meds        TEXT,
    mallampati          TEXT,
    mouth_opening       TEXT,
    neck_movement       TEXT,
    dentition           TEXT,
    vitals              TEXT,
    investigations      TEXT,
    anaesthesia_type_id INTEGER REFERENCES ot_anaesthesia_types(id),
    npo                 TEXT,
    premedication       TEXT,
    notes               TEXT,
    created_at          TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by          INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ot_pac_request_id ON ot_pac(request_id);
CREATE TABLE IF NOT EXISTS ot_consent_templates (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    kind       TEXT    NOT NULL UNIQUE,
    title      TEXT    NOT NULL,
    body       TEXT    NOT NULL,
    version    INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT,
    updated_by INTEGER REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS ot_consents (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id      INTEGER NOT NULL REFERENCES ot_requests(id),
    kind            TEXT    NOT NULL CHECK (kind IN ('surgery', 'anaesthesia', 'blood')),
    title           TEXT    NOT NULL,
    version         INTEGER NOT NULL DEFAULT 1,
    body            TEXT    NOT NULL,                    -- copied when prepared
    status          TEXT    NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending', 'Signed', 'Withdrawn')),
    signer_name     TEXT,
    signer_relation TEXT,
    witness         TEXT,
    doctor_id       INTEGER REFERENCES doctors(id),
    signed_on       TEXT,
    recorded_by     INTEGER REFERENCES users(id),
    recorded_at     TEXT,
    withdraw_reason TEXT,
    withdrawn_by    INTEGER REFERENCES users(id),
    withdrawn_at    TEXT,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by      INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ot_consents_request_id ON ot_consents(request_id);

-- Ward pre-op checklist of a scheduled operation (one per request), and when the patient was sent to OT
CREATE TABLE IF NOT EXISTS ot_preop (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id     INTEGER NOT NULL UNIQUE REFERENCES ot_requests(id),
    id_band        INTEGER NOT NULL DEFAULT 0,
    site_marked    INTEGER NOT NULL DEFAULT 0,
    npo            INTEGER NOT NULL DEFAULT 0,
    jewellery      INTEGER NOT NULL DEFAULT 0,
    investigations INTEGER NOT NULL DEFAULT 0,
    premedication  INTEGER NOT NULL DEFAULT 0,
    bladder        INTEGER NOT NULL DEFAULT 0,
    gown           INTEGER NOT NULL DEFAULT 0,
    vitals         TEXT,
    note           TEXT,
    checked_by     INTEGER REFERENCES users(id),
    checked_at     TEXT,
    sent_at        TEXT,
    sent_by        INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);

-- The operation in theatre: WHO checklist (JSON per step), anaesthesia record, operation note, recovery
CREATE TABLE IF NOT EXISTS ot_cases (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id          INTEGER NOT NULL UNIQUE REFERENCES ot_requests(id),
    sign_in             TEXT, sign_in_by INTEGER REFERENCES users(id), in_room_at TEXT,
    time_out            TEXT, time_out_by INTEGER REFERENCES users(id), incision_at TEXT,
    anaesthesia_type_id INTEGER REFERENCES ot_anaesthesia_types(id),     -- given
    airway              TEXT, airway_detail TEXT, agents TEXT,
    anaesthesia_start   TEXT, anaesthesia_end TEXT,
    crystalloid_ml      INTEGER, colloid_ml INTEGER, blood_units_given INTEGER, blood_loss_ml INTEGER, urine_ml INTEGER,
    anaesthesia_note    TEXT, anaesthesia_by INTEGER REFERENCES users(id),
    findings            TEXT, details TEXT, complications TEXT, implants TEXT, specimens TEXT, drains TEXT,
    surgery_end_at      TEXT, op_note_by INTEGER REFERENCES users(id), op_note_at TEXT,
    sign_out            TEXT, sign_out_by INTEGER REFERENCES users(id), out_of_room_at TEXT,
    recovery_in_at      TEXT, recovery_out_at TEXT, destination TEXT, recovery_note TEXT,
    recovery_by         INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS ot_case_procedures (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id    INTEGER NOT NULL REFERENCES ot_cases(id),
    service_id INTEGER NOT NULL REFERENCES services(id),
    code       TEXT    NOT NULL,
    name       TEXT    NOT NULL,
    side       TEXT    NOT NULL DEFAULT 'N/A',
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ot_case_procedures_case_id ON ot_case_procedures(case_id);
CREATE TABLE IF NOT EXISTS ot_case_vitals (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id     INTEGER NOT NULL REFERENCES ot_cases(id),
    phase       TEXT    NOT NULL CHECK (phase IN ('Intra-op', 'Recovery')),
    at          TEXT    NOT NULL,
    bp TEXT, pulse INTEGER, spo2 INTEGER, etco2 INTEGER, pain INTEGER, aldrete INTEGER, note TEXT,
    recorded_by INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ot_case_vitals_case_id ON ot_case_vitals(case_id);

-- The final surgery charge (posted once per operation) and implants / consumables issued for it
CREATE TABLE IF NOT EXISTS ot_charges (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id     INTEGER NOT NULL UNIQUE REFERENCES ot_requests(id),
    bill_id        INTEGER NOT NULL REFERENCES bills(id),
    total          REAL    NOT NULL,
    computed_total REAL    NOT NULL,                     -- the tariff's total before any change
    lines          TEXT    NOT NULL,                     -- JSON: description, computed, amount, bill_item_id
    snapshot       TEXT    NOT NULL,                     -- tariff values used
    adjust_reason  TEXT,
    posted_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    posted_by      INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS ot_charge_items (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id   INTEGER NOT NULL REFERENCES ot_requests(id),
    bill_item_id INTEGER NOT NULL REFERENCES bill_items(id),
    item_id      INTEGER NOT NULL REFERENCES drug_items(id),
    store_id     INTEGER NOT NULL REFERENCES inv_stores(id),
    qty          INTEGER NOT NULL,
    note         TEXT,
    issued_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    issued_by    INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ot_charge_items_request_id ON ot_charge_items(request_id);

-- Practitioner licences (SCFHS …) per employee; a renewal is a new row (history kept)
CREATE TABLE IF NOT EXISTS practitioner_licences (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL REFERENCES users(id),
    authority      TEXT    NOT NULL DEFAULT 'SCFHS',
    licence_no     TEXT    NOT NULL,
    classification TEXT,
    specialty      TEXT,
    valid_from     TEXT,
    valid_to       TEXT,
    verified_by    INTEGER REFERENCES users(id),
    verified_at    TEXT,
    active         INTEGER NOT NULL DEFAULT 1            -- 0 = removed (entered in error)
);
CREATE INDEX IF NOT EXISTS ix_practitioner_licences_user_id ON practitioner_licences(user_id);
-- Hospital-wide compliance switches (one row)
CREATE TABLE IF NOT EXISTS compliance_settings (
    id                     INTEGER PRIMARY KEY CHECK (id = 1),
    require_doctor_licence INTEGER NOT NULL DEFAULT 0,   -- 1: a doctor without a licence on record can't be booked
    licence_warn_days      INTEGER NOT NULL DEFAULT 60
);

-- National code lists imported from the licensed files (SBS, SFDA, LOINC); masters keep the code as text
CREATE TABLE IF NOT EXISTS code_catalogue (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    system  TEXT    NOT NULL,                  -- SBS | SFDA | LOINC
    code    TEXT    NOT NULL,
    display TEXT    NOT NULL,
    active  INTEGER NOT NULL DEFAULT 1,
    UNIQUE (system, code)
);

-- ZATCA e-invoicing: seller details (one row) and issued invoices / credit notes (never changed: triggers)
CREATE TABLE IF NOT EXISTS einvoice_settings (
    id             INTEGER PRIMARY KEY CHECK (id = 1),
    enabled        INTEGER NOT NULL DEFAULT 0,
    seller_name    TEXT, seller_name_ar TEXT, vat_number TEXT, cr_number TEXT,
    building_no    TEXT, street TEXT, district TEXT, city TEXT, postal_code TEXT, additional_no TEXT,
    vat_rate       REAL    NOT NULL DEFAULT 15,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS einvoices (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    bill_id         INTEGER NOT NULL REFERENCES bills(id),
    doc_type        TEXT    NOT NULL CHECK (doc_type IN ('388', '381')),   -- tax invoice | credit note
    kind            TEXT    NOT NULL CHECK (kind IN ('Simplified', 'Standard')),
    number          TEXT    NOT NULL UNIQUE,                               -- TIN… / CRN…
    uuid            TEXT    NOT NULL UNIQUE,
    icv             INTEGER NOT NULL UNIQUE,                               -- invoice counter value, no gaps
    pih             TEXT    NOT NULL,                                      -- previous invoice hash
    hash            TEXT    NOT NULL,
    xml             TEXT    NOT NULL,
    qr              TEXT    NOT NULL,                                      -- TLV base64
    totals          TEXT    NOT NULL,                                      -- JSON: lines, VAT subtotals, bill totals
    buyer           TEXT    NOT NULL,                                      -- JSON copy (name, MRN, ID / VAT number)
    reason          TEXT,
    ref_einvoice_id INTEGER REFERENCES einvoices(id),
    issued_at       TEXT    NOT NULL,
    issued_by       INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_einvoices_bill_id ON einvoices(bill_id);

-- Patient merges: the duplicate's rows moved to the kept record (ids per table.column as JSON, for a manual reversal)
CREATE TABLE IF NOT EXISTS patient_merges (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    keep_id    INTEGER NOT NULL REFERENCES patients(id),
    dup_id     INTEGER NOT NULL REFERENCES patients(id),
    keep_mrn   TEXT    NOT NULL,
    dup_mrn    TEXT    NOT NULL,
    reason     TEXT    NOT NULL,
    moved      TEXT    NOT NULL,
    merged_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    merged_by  INTEGER REFERENCES users(id)
);

-- ER Code Blue log: called (time, place) → ended (outcome, team)
CREATE TABLE IF NOT EXISTS er_code_blue (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    encounter_id INTEGER NOT NULL REFERENCES encounters(id),
    location     TEXT,
    called_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    ended_at     TEXT,
    outcome      TEXT,
    team_leader  TEXT,
    team         TEXT,
    notes        TEXT,
    created_by   INTEGER REFERENCES users(id),
    ended_by     INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_er_code_blue_encounter_id ON er_code_blue(encounter_id);

-- Which encounter types a doctor sees, and the consultation fee for each
CREATE TABLE IF NOT EXISTS doctor_fees (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    doctor_id          INTEGER NOT NULL REFERENCES doctors(id),
    encounter_type_id  INTEGER NOT NULL REFERENCES encounter_types(id),
    fee                REAL    NOT NULL DEFAULT 0,
    UNIQUE (doctor_id, encounter_type_id)
);

-- Patient demographic columns are declared in hms/fields.py and added automatically
-- (ALTER TABLE) at start-up; only the fixed columns live here.
CREATE TABLE IF NOT EXISTS patients (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    mrn               TEXT    NOT NULL UNIQUE,          -- medical record number
    full_name         TEXT    NOT NULL,                 -- computed from the name parts
    full_name_ar      TEXT,
    photo             TEXT,                             -- file name under instance/uploads
    created_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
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
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by    INTEGER REFERENCES users(id),
    guest_name    TEXT,               -- caller's details while not registered
    guest_phone   TEXT,
    guest_gender  TEXT,
    guest_age     INTEGER,
    facility_id INTEGER NOT NULL DEFAULT 1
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
    at         TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- sign-in attempts, for the lockout after repeated failures (kept 30 days)
CREATE TABLE IF NOT EXISTS login_attempts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    username   TEXT NOT NULL,
    ip         TEXT,
    ok         INTEGER NOT NULL DEFAULT 0,
    at         TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_login_attempts_user ON login_attempts(username, at);
CREATE INDEX IF NOT EXISTS idx_login_attempts_ip ON login_attempts(ip, at);

-- Photos removed or replaced on a patient record (kept for restore; deleted = 1).
CREATE TABLE IF NOT EXISTS patient_photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
    photo TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- What each login may do: one row per side menu and action (view, create, edit, ...).
CREATE TABLE IF NOT EXISTS user_privileges (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    menu TEXT NOT NULL,
    action TEXT NOT NULL,
    facility_id INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (user_id, menu, action)
);
CREATE TABLE IF NOT EXISTS user_facilities (          -- where a login may work (E2-2); administrators everywhere
    user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    facility INTEGER NOT NULL REFERENCES facilities(id),
    PRIMARY KEY (user_id, facility)
);

-- Masters per location (stage SM): the chosen locations of a record; no row = all locations
CREATE TABLE IF NOT EXISTS master_sites (
    table_name TEXT    NOT NULL,
    row_id     INTEGER NOT NULL,
    facility   INTEGER NOT NULL REFERENCES facilities(id),
    PRIMARY KEY (table_name, row_id, facility)
);
-- the value one location has instead of the common one (a service's price, a doctor's fee)
CREATE TABLE IF NOT EXISTS master_values (
    table_name TEXT    NOT NULL,
    row_id     INTEGER NOT NULL,
    field      TEXT    NOT NULL,
    facility   INTEGER NOT NULL REFERENCES facilities(id),
    value      REAL    NOT NULL,
    PRIMARY KEY (table_name, row_id, field, facility)
);
-- the same for texts (SM-2): one JSON value holds the location's dose times, or its usual route / dose / frequency / duration
CREATE TABLE IF NOT EXISTS master_texts (
    table_name TEXT    NOT NULL,
    row_id     INTEGER NOT NULL,
    field      TEXT    NOT NULL,
    facility   INTEGER NOT NULL REFERENCES facilities(id),
    value      TEXT    NOT NULL,
    PRIMARY KEY (table_name, row_id, field, facility)
);
-- a location's own consent text (SM-2); the common ones stay in ivf_consent_templates / ot_consent_templates, one per kind
CREATE TABLE IF NOT EXISTS consent_versions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    area       TEXT    NOT NULL CHECK (area IN ('IVF', 'OT')),
    kind       TEXT    NOT NULL,
    title      TEXT    NOT NULL,
    body       TEXT    NOT NULL,
    body_ar    TEXT,
    version    INTEGER NOT NULL DEFAULT 1,
    required   INTEGER NOT NULL DEFAULT 1,
    valid_days INTEGER,
    active     INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT,
    updated_by INTEGER REFERENCES users(id)
);
-- named groups of locations ("Branches 1-3"): a shortcut on the selection box, the ticked locations are what is stored
CREATE TABLE IF NOT EXISTS facility_sets (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT    NOT NULL UNIQUE COLLATE NOCASE
);
CREATE TABLE IF NOT EXISTS facility_set_members (
    set_id   INTEGER NOT NULL REFERENCES facility_sets(id) ON DELETE CASCADE,
    facility INTEGER NOT NULL REFERENCES facilities(id),
    PRIMARY KEY (set_id, facility)
);

-- Encounters (visits): created when a patient arrives, from a checked-in appointment or as a walk-in.
CREATE TABLE IF NOT EXISTS encounters (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    encounter_no    TEXT    NOT NULL UNIQUE,        -- OP2026000001 / ER2026000001 / IP2026000001
    encounter_type  TEXT    NOT NULL DEFAULT 'OP' CHECK (encounter_type IN ('OP', 'ER', 'IP')),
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
    doctor_note_at  TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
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
    created_by    INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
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
    amount      REAL    NOT NULL DEFAULT 0,
    facility_id INTEGER NOT NULL DEFAULT 1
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
    received_by INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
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
    created_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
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
    created_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_report_patient ON clinical_reports(patient_id, report_date);

-- Nursing intake: the structured personal / social history taken once per visit (one row kept and
-- updated). Values are copied as recorded; the marital status comes from the Settings dropdown list.
CREATE TABLE IF NOT EXISTS nursing_intake (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    encounter_id   INTEGER NOT NULL UNIQUE REFERENCES encounters(id),
    patient_id     INTEGER NOT NULL REFERENCES patients(id),
    marital_status TEXT,
    occupation     TEXT,
    smoking        TEXT,                    -- Never | Former | Current | Unknown
    alcohol        TEXT,                    -- Never | Former | Current | Unknown
    substance_use  TEXT,                    -- Never | Former | Current | Unknown
    activity       TEXT,                    -- Sedentary | Light | Moderate | Active | Unknown
    social_notes   TEXT,
    recorded_by    INTEGER REFERENCES users(id),
    recorded_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_by     INTEGER REFERENCES users(id),
    updated_at     TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_nursing_intake_patient ON nursing_intake(patient_id);

-- Nursing triage: a set of vital signs recorded for a patient's encounter (repeatable; the latest is
-- shown). Values are in vital_values; the value columns below are from before the Vitals master.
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
    recorded_by   INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_vitals_encounter ON vitals(encounter_id);
-- Master → Vitals: the vital signs nurses can record (built-in codes are used for BP pair, °F, BMI).
CREATE TABLE IF NOT EXISTS vital_params (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    code           TEXT    NOT NULL UNIQUE,          -- lower-case letters, digits, underscore
    name           TEXT    NOT NULL,
    short_name     TEXT,                             -- for one-line summaries, e.g. "P", "SpO₂"
    unit           TEXT,
    input_type     TEXT    NOT NULL DEFAULT 'number', -- number | select | text
    decimals       INTEGER NOT NULL DEFAULT 0,       -- number: 0 whole, 1 one decimal
    min_value      REAL,                             -- number: accepted range
    max_value      REAL,
    normal_low     REAL,                             -- number: flagged ▼ below / ▲ above
    normal_high    REAL,
    critical_low   REAL,                             -- number: critical ‼ below / at or above
    critical_high  REAL,
    options        TEXT,                             -- select: values separated by |
    abnormal_options TEXT,                           -- select: values flagged, separated by |
    sort_order     INTEGER NOT NULL DEFAULT 0,
    builtin        INTEGER NOT NULL DEFAULT 0,
    is_mandatory   INTEGER NOT NULL DEFAULT 0,       -- must be entered when in the category's form
    active         INTEGER NOT NULL DEFAULT 1
);
-- Master → Vital Category: which vitals are recorded, e.g. General (OP) or Emergency (ER, triage).
CREATE TABLE IF NOT EXISTS vital_categories (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    name           TEXT    NOT NULL UNIQUE,
    triage         INTEGER NOT NULL DEFAULT 0,       -- triage level recorded with this category
    encounter_type TEXT,                             -- OP | ER | NULL (any): chosen by default for it
    department_id  INTEGER REFERENCES departments(id), -- NULL = any department
    is_default     INTEGER NOT NULL DEFAULT 0,
    sort_order     INTEGER NOT NULL DEFAULT 0,
    active         INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS vital_category_params (
    category_id    INTEGER NOT NULL REFERENCES vital_categories(id),
    param_id       INTEGER NOT NULL REFERENCES vital_params(id),
    PRIMARY KEY (category_id, param_id)
);
-- One value per vital in a recorded set.
CREATE TABLE IF NOT EXISTS vital_values (
    vitals_id      INTEGER NOT NULL REFERENCES vitals(id),
    param_id       INTEGER NOT NULL REFERENCES vital_params(id),
    value_num      REAL,
    value_text     TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (vitals_id, param_id)
);
CREATE INDEX IF NOT EXISTS idx_vitals_patient ON vitals(patient_id, recorded_at);

-- Master → Vital Templates: scored questionnaires (fall risk, pain, triage, …). Each question has
-- answers with a score; the total falls into a band that gives the result.
CREATE TABLE IF NOT EXISTS vital_templates (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT    NOT NULL UNIQUE,
    description  TEXT,
    sort_order   INTEGER NOT NULL DEFAULT 0,
    active       INTEGER NOT NULL DEFAULT 1,
    based_on_id INTEGER REFERENCES vital_templates(id)  -- a version for some locations (SM-2): of this common record
);
CREATE TABLE IF NOT EXISTS vital_template_questions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    template_id  INTEGER NOT NULL REFERENCES vital_templates(id),
    question     TEXT    NOT NULL,
    sort_order   INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS vital_template_answers (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    question_id  INTEGER NOT NULL REFERENCES vital_template_questions(id),
    answer       TEXT    NOT NULL,
    score        REAL    NOT NULL DEFAULT 0,
    sort_order   INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS vital_template_bands (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    template_id  INTEGER NOT NULL REFERENCES vital_templates(id),
    min_score    REAL,                                -- NULL = no lower limit
    max_score    REAL,                                -- NULL = no upper limit
    result       TEXT    NOT NULL,                    -- e.g. "High risk", "Triage level 2"
    flag         TEXT    NOT NULL DEFAULT ''          -- '' normal | high | critical
);
-- A template filled in for a patient's encounter. Questions and answers are copied, so later
-- changes to the template don't change what was recorded.
CREATE TABLE IF NOT EXISTS assessments (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id    INTEGER NOT NULL REFERENCES patients(id),
    encounter_id  INTEGER REFERENCES encounters(id),
    template_id   INTEGER REFERENCES vital_templates(id),
    template_name TEXT    NOT NULL,
    total_score   REAL    NOT NULL,
    result        TEXT,
    flag          TEXT    NOT NULL DEFAULT '',
    notes         TEXT,
    recorded_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    recorded_by   INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_assessments_encounter ON assessments(encounter_id);
CREATE INDEX IF NOT EXISTS idx_assessments_patient ON assessments(patient_id, recorded_at);
CREATE TABLE IF NOT EXISTS assessment_answers (
    assessment_id INTEGER NOT NULL REFERENCES assessments(id),
    sort_order    INTEGER NOT NULL,
    question      TEXT    NOT NULL,
    answer        TEXT    NOT NULL,
    score         REAL    NOT NULL,
    facility_id INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (assessment_id, sort_order)
);

-- Master → Templates: forms for doctor EMR entry, nurses notes, … A template has main headings;
-- each heading's layout (headers and rows of form elements) is JSON, built in the designer.
CREATE TABLE IF NOT EXISTS form_templates (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    name                  TEXT    NOT NULL UNIQUE,
    template_type         TEXT    NOT NULL,              -- doctor | nurse | discharge | procedure | consent
    visit_type            TEXT    NOT NULL DEFAULT 'ALL', -- ALL | OP | ER
    verification_required INTEGER NOT NULL DEFAULT 0,
    claim_applicable      INTEGER NOT NULL DEFAULT 0,
    copy_note             INTEGER NOT NULL DEFAULT 0,     -- "copy previous note" offered when filling
    genders               TEXT,                           -- pipe list; NULL = all
    age_from              INTEGER, age_from_unit TEXT,    -- Days | Months | Years; NULL = no limit
    age_to                INTEGER, age_to_unit   TEXT,
    active                INTEGER NOT NULL DEFAULT 1,
    created_by            INTEGER REFERENCES users(id),
    created_at            TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at            TEXT,
    based_on_id INTEGER REFERENCES form_templates(id)  -- a version for some locations (SM-2): of this common record
);
CREATE TABLE IF NOT EXISTS form_headings (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    template_id   INTEGER NOT NULL REFERENCES form_templates(id),
    heading       TEXT    NOT NULL,
    confidential  INTEGER NOT NULL DEFAULT 0,
    active        INTEGER NOT NULL DEFAULT 1,
    genders       TEXT,
    age_from      INTEGER, age_from_unit TEXT,
    age_to        INTEGER, age_to_unit   TEXT,
    layout        TEXT    NOT NULL DEFAULT '[]',
    sort_order    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_form_headings_template ON form_headings(template_id, sort_order);
-- A template filled in for an encounter. The headings and layout are copied (structure), so later
-- template changes don't change the note; values are JSON by element id.
CREATE TABLE IF NOT EXISTS clinical_notes (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id       INTEGER NOT NULL REFERENCES patients(id),
    encounter_id     INTEGER REFERENCES encounters(id),
    template_id      INTEGER REFERENCES form_templates(id),
    template_name    TEXT    NOT NULL,
    template_type    TEXT    NOT NULL,
    claim_applicable INTEGER NOT NULL DEFAULT 0,
    structure        TEXT    NOT NULL,
    vals             TEXT    NOT NULL DEFAULT '{}',
    status           TEXT    NOT NULL DEFAULT 'Saved',   -- Saved | Pending verification | Verified
    recorded_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    recorded_by      INTEGER REFERENCES users(id),
    updated_at       TEXT,
    verified_at      TEXT,
    verified_by      INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_clinical_notes_patient ON clinical_notes(patient_id, recorded_at);
CREATE INDEX IF NOT EXISTS idx_clinical_notes_encounter ON clinical_notes(encounter_id);
-- Master → Chief Complaints: the list the doctor picks from at the top of the EMR entry.
CREATE TABLE IF NOT EXISTS chief_complaints (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    code        TEXT,
    sort_order  INTEGER NOT NULL DEFAULT 0,
    active      INTEGER NOT NULL DEFAULT 1
);
-- Master → ICD-10: diagnosis codes (a common OPD subset is seeded; the full list can be imported).
CREATE TABLE IF NOT EXISTS icd10_codes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    code        TEXT    NOT NULL COLLATE NOCASE,
    description TEXT    NOT NULL,
    active      INTEGER NOT NULL DEFAULT 1,
    code_system TEXT    NOT NULL DEFAULT 'ICD-10',     -- ICD-10 (WHO) | ICD-10-AM (Saudi NPHIES)
    UNIQUE (code_system, code)
);
-- Complaints chosen for an encounter (name copied, so master changes don't alter the record).
CREATE TABLE IF NOT EXISTS encounter_complaints (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    encounter_id  INTEGER NOT NULL REFERENCES encounters(id),
    complaint_id  INTEGER REFERENCES chief_complaints(id),
    name          TEXT    NOT NULL,
    duration      INTEGER,
    duration_unit TEXT,                 -- Hours | Days | Weeks | Months | Years
    sort_order    INTEGER NOT NULL DEFAULT 0,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_enc_complaints ON encounter_complaints(encounter_id);
-- Diagnoses of an encounter (ICD-10 code and description copied).
CREATE TABLE IF NOT EXISTS encounter_diagnoses (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    encounter_id INTEGER NOT NULL REFERENCES encounters(id),
    patient_id   INTEGER NOT NULL REFERENCES patients(id),
    icd_id       INTEGER REFERENCES icd10_codes(id),
    code         TEXT    NOT NULL,
    description  TEXT    NOT NULL,
    dx_type      TEXT    NOT NULL DEFAULT 'Secondary',   -- Primary | Secondary
    certainty    TEXT    NOT NULL DEFAULT 'Provisional', -- Provisional | Final
    remark       TEXT,
    sort_order   INTEGER NOT NULL DEFAULT 0,
    created_by   INTEGER REFERENCES users(id),
    created_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_enc_diagnoses ON encounter_diagnoses(encounter_id);
CREATE INDEX IF NOT EXISTS idx_diagnoses_patient ON encounter_diagnoses(patient_id);
-- Master → Service Master: categories (Lab, Radiology, …), sub-categories and orderable services.
-- department_id maps each level to the department that performs it (the service's own wins,
-- then its sub-category's, then its category's).
CREATE TABLE IF NOT EXISTS service_categories (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    code          TEXT,
    department_id INTEGER REFERENCES departments(id),
    sort_order    INTEGER NOT NULL DEFAULT 0,
    active        INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS service_subcategories (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    category_id   INTEGER NOT NULL REFERENCES service_categories(id),
    name          TEXT    NOT NULL COLLATE NOCASE,
    code          TEXT,
    department_id INTEGER REFERENCES departments(id),
    sort_order    INTEGER NOT NULL DEFAULT 0,
    active        INTEGER NOT NULL DEFAULT 1,
    UNIQUE (category_id, name)
);
CREATE TABLE IF NOT EXISTS services (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    code           TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    name           TEXT    NOT NULL,
    category_id    INTEGER NOT NULL REFERENCES service_categories(id),
    subcategory_id INTEGER REFERENCES service_subcategories(id),
    department_id  INTEGER REFERENCES departments(id),
    price          REAL    NOT NULL DEFAULT 0,
    instructions   TEXT,                -- shown when ordering and on the requisition (e.g. fasting)
    active         INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_services_category ON services(category_id, subcategory_id);
-- Services ordered from the EMR. Names, category and price are copied at ordering time.
-- One requisition (order_no) can hold several services.
CREATE TABLE IF NOT EXISTS service_orders (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    order_no         TEXT    NOT NULL,          -- ORD2026000001
    encounter_id     INTEGER NOT NULL REFERENCES encounters(id),
    patient_id       INTEGER NOT NULL REFERENCES patients(id),
    service_id       INTEGER REFERENCES services(id),
    service_code     TEXT    NOT NULL,
    service_name     TEXT    NOT NULL,
    category_name    TEXT    NOT NULL,
    subcategory_name TEXT,
    department_id    INTEGER REFERENCES departments(id),
    qty              INTEGER NOT NULL DEFAULT 1,
    rate             REAL    NOT NULL DEFAULT 0,
    amount           REAL    NOT NULL DEFAULT 0,
    priority         TEXT    NOT NULL DEFAULT 'Routine',   -- Routine | Urgent | STAT
    note             TEXT,                                  -- clinical indication / instructions
    status           TEXT    NOT NULL DEFAULT 'Ordered',    -- Ordered | Cancelled
    bill_id          INTEGER REFERENCES bills(id),
    ordered_by       INTEGER REFERENCES users(id),
    ordered_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    cancelled_by     INTEGER REFERENCES users(id),
    cancelled_at     TEXT,
    cancel_reason    TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_orders_encounter ON service_orders(encounter_id);
CREATE INDEX IF NOT EXISTS idx_orders_patient ON service_orders(patient_id, ordered_at);
CREATE INDEX IF NOT EXISTS idx_orders_no ON service_orders(order_no);
-- Drug masters: Generic (Paracetamol) → Recommended Dose (Paracetamol 500 MG Tablet) → Item / brand
-- (Adol 500 Tablet). The doctor prescribes a generic and dose, optionally a brand.
CREATE TABLE IF NOT EXISTS drug_generics (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    code        TEXT,
    drug_class  TEXT,                   -- e.g. Analgesic / antipyretic
    active      INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS drug_doses (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    generic_id        INTEGER NOT NULL REFERENCES drug_generics(id),
    strength          TEXT    NOT NULL,     -- 500 MG, 120 MG/5 ML
    dosage_form       TEXT    NOT NULL,     -- Tablet, Syrup, IV Infusion, … (Settings → Dropdown lists)
    route             TEXT,                 -- default route
    default_dose      TEXT,                 -- 1 tablet, 10 ML
    default_frequency TEXT,
    default_duration  TEXT,
    sort_order        INTEGER NOT NULL DEFAULT 0,
    active            INTEGER NOT NULL DEFAULT 1,
    UNIQUE (generic_id, strength, dosage_form)
);
CREATE INDEX IF NOT EXISTS idx_drug_doses_generic ON drug_doses(generic_id, sort_order);
-- Item Master: every item that is bought, stocked or sold. Medicines are the brands of a recommended
-- dose (dose_id); other item types (consumables, surgical items, implants, …) have no dose.
CREATE TABLE IF NOT EXISTS drug_items (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    dose_id       INTEGER REFERENCES drug_doses(id),
    code          TEXT    UNIQUE COLLATE NOCASE,
    brand_name    TEXT    NOT NULL,          -- item name: Adol 500 Tablet, Surgical gloves 7.0
    manufacturer  TEXT,
    pack          TEXT,                      -- Strip of 10
    price         REAL    NOT NULL DEFAULT 0, -- selling price per unit
    active        INTEGER NOT NULL DEFAULT 1,
    item_type     TEXT    NOT NULL DEFAULT 'Medicine',
    uom           TEXT,                      -- unit of stock / issue: Tablet, Piece, Box
    tax_group_id  INTEGER REFERENCES tax_groups(id),
    hsn_code      TEXT,                      -- tax classification code (HSN / SAC / customs)
    reorder_level REAL    NOT NULL DEFAULT 0,
    track_expiry  INTEGER NOT NULL DEFAULT 1,
    barcode       TEXT                       -- item barcode / GTIN (for closed-loop MAR and receiving)
);
CREATE INDEX IF NOT EXISTS idx_drug_items_dose ON drug_items(dose_id);

-- ---------------- Service Management: Laboratory, Radiology, Cardiology ----------------
-- Lab test set-up: the result parameters of a lab service (Hb, WBC, … for a CBC) with reference ranges.
CREATE TABLE IF NOT EXISTS lab_parameters (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    service_id  INTEGER NOT NULL REFERENCES services(id),
    name        TEXT    NOT NULL,
    unit        TEXT,
    value_type  TEXT    NOT NULL DEFAULT 'Numeric',   -- Numeric | Text | Option
    options     TEXT,                                 -- Option: choices separated by |
    ref_low     REAL,
    ref_high    REAL,
    ref_text    TEXT,                                 -- shown instead of low–high (e.g. "Negative")
    sort_order  INTEGER NOT NULL DEFAULT 0,
    active      INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_lab_params_service ON lab_parameters(service_id, sort_order);
-- Rooms and machines that perform imaging / cardiology services (X-Ray Room 1, CT, MRI, Echo room).
CREATE TABLE IF NOT EXISTS diag_resources (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    section     TEXT    NOT NULL,                     -- Radiology | Cardiology
    name        TEXT    NOT NULL COLLATE NOCASE,
    modality    TEXT,
    sort_order  INTEGER NOT NULL DEFAULT 0,
    active      INTEGER NOT NULL DEFAULT 1,
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (section, name)
);
-- Workflow settings per section: authorisation levels and the PACS viewer link.
CREATE TABLE IF NOT EXISTS diag_settings (
    section         TEXT    PRIMARY KEY,              -- Laboratory | Radiology | Cardiology
    auth_levels     INTEGER NOT NULL DEFAULT 1,
    level1_name     TEXT,
    level2_name     TEXT,
    level3_name     TEXT,
    distinct_users  INTEGER NOT NULL DEFAULT 1,       -- each level signed by a different user
    pacs_url        TEXT,                             -- viewer link, {accession} and {mrn} are filled in
    label_size      TEXT    NOT NULL DEFAULT '50x25',
    facility_id INTEGER NOT NULL DEFAULT 1  -- Laboratory: sample label size (lab.LABEL_SIZES)
);
-- Lab samples: one per sample type per collection.
CREATE TABLE IF NOT EXISTS lab_samples (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    sample_no     TEXT    NOT NULL UNIQUE,            -- SMP2026000001
    patient_id    INTEGER NOT NULL REFERENCES patients(id),
    encounter_id  INTEGER REFERENCES encounters(id),
    sample_type   TEXT,
    status        TEXT    NOT NULL DEFAULT 'Collected', -- Collected | Dispatched | Accepted | Rejected
    collected_by  INTEGER REFERENCES users(id),
    collected_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    dispatched_by INTEGER REFERENCES users(id),
    dispatched_at TEXT,
    accepted_by   INTEGER REFERENCES users(id),
    accepted_at   TEXT,
    rejected_by   INTEGER REFERENCES users(id),
    rejected_at   TEXT,
    reject_reason TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_lab_samples_status ON lab_samples(status, collected_at);
-- Every test that was in a sample, kept after a rejection (service_orders.sample_id then moves on to the new sample).
CREATE TABLE IF NOT EXISTS lab_sample_tests (
    sample_id INTEGER NOT NULL REFERENCES lab_samples(id),
    order_id  INTEGER NOT NULL REFERENCES service_orders(id),
    facility_id INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (sample_id, order_id)
);
CREATE INDEX IF NOT EXISTS idx_lab_sample_tests_order ON lab_sample_tests(order_id);
-- The result of a service order (lab values and/or a report), authorised level by level.
CREATE TABLE IF NOT EXISTS diag_results (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id        INTEGER NOT NULL UNIQUE REFERENCES service_orders(id),
    section         TEXT    NOT NULL,
    source          TEXT    NOT NULL DEFAULT 'Manual', -- Manual | PACS
    findings        TEXT,
    impression      TEXT,
    comment         TEXT,
    status          TEXT    NOT NULL DEFAULT 'Draft',  -- Draft | Pending | Authorised
    levels_required INTEGER NOT NULL DEFAULT 1,
    level_done      INTEGER NOT NULL DEFAULT 0,
    returned_reason TEXT,
    entered_by      INTEGER REFERENCES users(id),
    entered_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    submitted_at    TEXT,
    authorised_at   TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_diag_results_status ON diag_results(section, status);
CREATE TABLE IF NOT EXISTS diag_result_values (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    result_id    INTEGER NOT NULL REFERENCES diag_results(id),
    parameter_id INTEGER REFERENCES lab_parameters(id),
    name         TEXT    NOT NULL,
    unit         TEXT,
    value        TEXT,
    ref_range    TEXT,
    flag         TEXT,                                 -- H | L
    sort_order   INTEGER NOT NULL DEFAULT 0,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_diag_values_result ON diag_result_values(result_id);
-- A lab result with critical values (flag HH / LL / C), raised when the result is authorised:
-- the laboratory records whom it informed, the doctor acknowledges with the action taken.
CREATE TABLE IF NOT EXISTS critical_alerts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    result_id       INTEGER NOT NULL UNIQUE REFERENCES diag_results(id),
    order_id        INTEGER NOT NULL REFERENCES service_orders(id),
    patient_id      INTEGER NOT NULL REFERENCES patients(id),
    encounter_id    INTEGER REFERENCES encounters(id),
    doctor_id       INTEGER REFERENCES doctors(id),          -- doctor of the visit
    summary         TEXT    NOT NULL,                        -- "Potassium 6.9 mmol/L (critical high)"
    status          TEXT    NOT NULL DEFAULT 'Open',         -- Open | Notified | Acknowledged
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    notified_by     INTEGER REFERENCES users(id),
    notified_at     TEXT,
    notified_to     TEXT,                                    -- who was told (name / role)
    notify_method   TEXT,                                    -- Phone | In person | Message
    read_back       INTEGER NOT NULL DEFAULT 0,              -- the receiver read the values back
    notify_note     TEXT,
    acknowledged_by INTEGER REFERENCES users(id),
    acknowledged_at TEXT,
    ack_note        TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1                                     -- action taken
);
CREATE INDEX IF NOT EXISTS idx_critical_status ON critical_alerts(status, created_at);
CREATE INDEX IF NOT EXISTS idx_critical_patient ON critical_alerts(patient_id, status);
CREATE TABLE IF NOT EXISTS diag_result_auth (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    result_id INTEGER NOT NULL REFERENCES diag_results(id),
    level     INTEGER NOT NULL,
    action    TEXT    NOT NULL,                        -- Authorised | Returned
    remark    TEXT,
    user_id   INTEGER NOT NULL REFERENCES users(id),
    at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_diag_auth_result ON diag_result_auth(result_id);
CREATE TABLE IF NOT EXISTS diag_result_files (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    result_id     INTEGER NOT NULL REFERENCES diag_results(id),
    file          TEXT    NOT NULL,                    -- name under instance/uploads
    original_name TEXT,
    kind          TEXT    NOT NULL DEFAULT 'image',    -- image | report
    uploaded_by   INTEGER REFERENCES users(id),
    uploaded_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);

-- ---------------- Purchase & Inventory ----------------
CREATE TABLE IF NOT EXISTS inv_stores (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    code          TEXT,
    store_type    TEXT    NOT NULL DEFAULT 'Sub',    -- Main (receives purchases) | Sub
    is_pharmacy   INTEGER NOT NULL DEFAULT 0,        -- the OP Panel dispenses from this store
    department_id INTEGER REFERENCES departments(id),
    active        INTEGER NOT NULL DEFAULT 1,
    facility_id INTEGER NOT NULL DEFAULT 1
);
-- Taxes: a group (GST 18%, VAT 15%) is made of components (CGST 9% + SGST 9%).
CREATE TABLE IF NOT EXISTS tax_groups (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    active     INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS tax_components (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id   INTEGER NOT NULL REFERENCES tax_groups(id),
    name       TEXT    NOT NULL,
    rate       REAL    NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS vendors (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    code               TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    name               TEXT    NOT NULL,
    contact_person     TEXT,
    phone              TEXT,
    email              TEXT,
    address            TEXT,
    tax_no             TEXT,                 -- GSTIN / VAT number
    payment_terms_days INTEGER NOT NULL DEFAULT 30,
    bank_details       TEXT,
    active             INTEGER NOT NULL DEFAULT 1,
    created_at         TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS vendor_contracts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    vendor_id   INTEGER NOT NULL REFERENCES vendors(id),
    contract_no TEXT,
    title       TEXT    NOT NULL,
    start_date  TEXT    NOT NULL,
    end_date    TEXT    NOT NULL,
    terms       TEXT,
    file        TEXT,
    active      INTEGER NOT NULL DEFAULT 1,
    created_by  INTEGER REFERENCES users(id),
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
-- Price agreements: the agreed rate of an item with a vendor, offered when ordering.
CREATE TABLE IF NOT EXISTS vendor_prices (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    vendor_id    INTEGER NOT NULL REFERENCES vendors(id),
    item_id      INTEGER NOT NULL REFERENCES drug_items(id),
    rate         REAL    NOT NULL,
    discount_pct REAL    NOT NULL DEFAULT 0,
    valid_from   TEXT    NOT NULL,
    valid_to     TEXT,
    active       INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_vendor_prices ON vendor_prices(item_id, vendor_id);
CREATE TABLE IF NOT EXISTS vendor_evaluations (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    vendor_id    INTEGER NOT NULL REFERENCES vendors(id),
    period_from  TEXT    NOT NULL,
    period_to    TEXT    NOT NULL,
    quality      INTEGER NOT NULL,   -- 1–5
    delivery     INTEGER NOT NULL,
    price        INTEGER NOT NULL,
    service      INTEGER NOT NULL,
    remarks      TEXT,
    evaluated_by INTEGER REFERENCES users(id),
    evaluated_at TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
-- Purchase documents. Status flows: PR Draft → Pending → Approved / Rejected (→ Closed);
-- PO Draft → Pending → Approved → Partly received → Received (or Rejected / Cancelled);
-- GRN Draft → Approved (stock posted); returns Draft → Approved (stock out);
-- supplier invoice Pending → Approved → Partly paid → Paid (or Cancelled).
CREATE TABLE IF NOT EXISTS purchase_requests (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    pr_no         TEXT    NOT NULL UNIQUE,
    store_id      INTEGER NOT NULL REFERENCES inv_stores(id),
    required_by   TEXT,
    priority      TEXT    NOT NULL DEFAULT 'Normal',
    remarks       TEXT,
    status        TEXT    NOT NULL DEFAULT 'Draft',
    decision_note TEXT,
    created_by    INTEGER REFERENCES users(id),
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    approved_by   INTEGER REFERENCES users(id),
    approved_at   TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS pr_lines (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    pr_id   INTEGER NOT NULL REFERENCES purchase_requests(id),
    item_id INTEGER NOT NULL REFERENCES drug_items(id),
    qty     REAL    NOT NULL,
    remarks TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS rfqs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    rfq_no     TEXT    NOT NULL UNIQUE,
    pr_id      INTEGER REFERENCES purchase_requests(id),
    store_id   INTEGER NOT NULL REFERENCES inv_stores(id),
    due_date   TEXT,
    remarks    TEXT,
    status     TEXT    NOT NULL DEFAULT 'Open',   -- Open | Closed (POs made) | Cancelled
    created_by INTEGER REFERENCES users(id),
    created_at TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS rfq_lines (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    rfq_id     INTEGER NOT NULL REFERENCES rfqs(id),
    item_id    INTEGER NOT NULL REFERENCES drug_items(id),
    qty        REAL    NOT NULL,
    pr_line_id INTEGER REFERENCES pr_lines(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS rfq_vendors (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    rfq_id        INTEGER NOT NULL REFERENCES rfqs(id),
    vendor_id     INTEGER NOT NULL REFERENCES vendors(id),
    quote_ref     TEXT,
    quoted_at     TEXT,
    delivery_days INTEGER,
    remarks       TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (rfq_id, vendor_id)
);
CREATE TABLE IF NOT EXISTS rfq_quotes (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    rfq_line_id  INTEGER NOT NULL REFERENCES rfq_lines(id),
    vendor_id    INTEGER NOT NULL REFERENCES vendors(id),
    rate         REAL    NOT NULL,
    discount_pct REAL    NOT NULL DEFAULT 0,
    tax_group_id INTEGER REFERENCES tax_groups(id),
    selected     INTEGER NOT NULL DEFAULT 0,
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (rfq_line_id, vendor_id)
);
CREATE TABLE IF NOT EXISTS purchase_orders (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    po_no         TEXT    NOT NULL UNIQUE,
    vendor_id     INTEGER NOT NULL REFERENCES vendors(id),
    store_id      INTEGER NOT NULL REFERENCES inv_stores(id),
    pr_id         INTEGER REFERENCES purchase_requests(id),
    rfq_id        INTEGER REFERENCES rfqs(id),
    order_date    TEXT    NOT NULL DEFAULT (date('now', 'localtime')),
    expected_date TEXT,
    terms         TEXT,
    remarks       TEXT,
    status        TEXT    NOT NULL DEFAULT 'Draft',
    gross         REAL    NOT NULL DEFAULT 0,
    discount      REAL    NOT NULL DEFAULT 0,
    tax           REAL    NOT NULL DEFAULT 0,
    net           REAL    NOT NULL DEFAULT 0,
    decision_note TEXT,
    created_by    INTEGER REFERENCES users(id),
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    approved_by   INTEGER REFERENCES users(id),
    approved_at   TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS po_lines (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    po_id        INTEGER NOT NULL REFERENCES purchase_orders(id),
    item_id      INTEGER NOT NULL REFERENCES drug_items(id),
    qty          REAL    NOT NULL,
    rate         REAL    NOT NULL DEFAULT 0,
    discount_pct REAL    NOT NULL DEFAULT 0,
    tax_group_id INTEGER REFERENCES tax_groups(id),
    tax_rate     REAL    NOT NULL DEFAULT 0,
    tax_amount   REAL    NOT NULL DEFAULT 0,
    tax_detail   TEXT,                          -- JSON: [{"name": "CGST", "rate": 9, "amount": 4.5}, …]
    amount       REAL    NOT NULL DEFAULT 0,    -- after discount and tax
    received_qty REAL    NOT NULL DEFAULT 0,
    pr_line_id   INTEGER REFERENCES pr_lines(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS grns (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    grn_no            TEXT    NOT NULL UNIQUE,
    po_id             INTEGER REFERENCES purchase_orders(id),
    vendor_id         INTEGER NOT NULL REFERENCES vendors(id),
    store_id          INTEGER NOT NULL REFERENCES inv_stores(id),
    supplier_doc_no   TEXT,                     -- supplier's delivery challan / invoice no.
    supplier_doc_date TEXT,
    received_date     TEXT    NOT NULL DEFAULT (date('now', 'localtime')),
    remarks           TEXT,
    status            TEXT    NOT NULL DEFAULT 'Draft',
    gross             REAL    NOT NULL DEFAULT 0,
    discount          REAL    NOT NULL DEFAULT 0,
    tax               REAL    NOT NULL DEFAULT 0,
    net               REAL    NOT NULL DEFAULT 0,
    invoice_id        INTEGER REFERENCES supplier_invoices(id),
    created_by        INTEGER REFERENCES users(id),
    created_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    approved_by       INTEGER REFERENCES users(id),
    approved_at       TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS grn_lines (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    grn_id       INTEGER NOT NULL REFERENCES grns(id),
    po_line_id   INTEGER REFERENCES po_lines(id),
    item_id      INTEGER NOT NULL REFERENCES drug_items(id),
    batch_no     TEXT,
    expiry_date  TEXT,
    qty          REAL    NOT NULL,              -- accepted quantity (billed)
    free_qty     REAL    NOT NULL DEFAULT 0,
    rejected_qty REAL    NOT NULL DEFAULT 0,
    rate         REAL    NOT NULL DEFAULT 0,
    discount_pct REAL    NOT NULL DEFAULT 0,
    tax_group_id INTEGER REFERENCES tax_groups(id),
    tax_rate     REAL    NOT NULL DEFAULT 0,
    tax_amount   REAL    NOT NULL DEFAULT 0,
    tax_detail   TEXT,
    amount       REAL    NOT NULL DEFAULT 0,
    mrp          REAL,
    batch_id     INTEGER REFERENCES stock_batches(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
-- Stock: quantity per store, item and batch; every change is a movement.
CREATE TABLE IF NOT EXISTS stock_batches (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id    INTEGER NOT NULL REFERENCES inv_stores(id),
    item_id     INTEGER NOT NULL REFERENCES drug_items(id),
    batch_no    TEXT,
    expiry_date TEXT,
    qty         REAL    NOT NULL DEFAULT 0,
    cost_rate   REAL    NOT NULL DEFAULT 0,    -- landed cost per unit (after discount, with tax)
    mrp         REAL,
    vendor_id   INTEGER REFERENCES vendors(id),
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_stock_batches ON stock_batches(store_id, item_id, expiry_date);
CREATE TABLE IF NOT EXISTS stock_moves (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    store_id INTEGER NOT NULL REFERENCES inv_stores(id),
    item_id  INTEGER NOT NULL REFERENCES drug_items(id),
    batch_id INTEGER REFERENCES stock_batches(id),
    qty      REAL    NOT NULL,                 -- + in, − out
    kind     TEXT    NOT NULL,                 -- GRN | Purchase return | Transfer out | Transfer in | Dispense | Dispense return | Adjustment
    ref_no   TEXT,
    ref_id   INTEGER,
    note     TEXT,
    user_id  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_stock_moves ON stock_moves(item_id, store_id, at);
CREATE TABLE IF NOT EXISTS purchase_returns (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    return_no   TEXT    NOT NULL UNIQUE,
    vendor_id   INTEGER NOT NULL REFERENCES vendors(id),
    store_id    INTEGER NOT NULL REFERENCES inv_stores(id),
    grn_id      INTEGER REFERENCES grns(id),
    reason      TEXT    NOT NULL,
    status      TEXT    NOT NULL DEFAULT 'Draft',
    tax         REAL    NOT NULL DEFAULT 0,
    net         REAL    NOT NULL DEFAULT 0,
    invoice_id  INTEGER REFERENCES supplier_invoices(id),   -- adjusted against this invoice (debit note)
    created_by  INTEGER REFERENCES users(id),
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    approved_by INTEGER REFERENCES users(id),
    approved_at TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS purchase_return_lines (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    return_id   INTEGER NOT NULL REFERENCES purchase_returns(id),
    batch_id    INTEGER NOT NULL REFERENCES stock_batches(id),
    item_id     INTEGER NOT NULL REFERENCES drug_items(id),
    qty         REAL    NOT NULL,
    rate        REAL    NOT NULL DEFAULT 0,
    tax_rate    REAL    NOT NULL DEFAULT 0,
    tax_amount  REAL    NOT NULL DEFAULT 0,
    tax_detail  TEXT,
    amount      REAL    NOT NULL DEFAULT 0,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS supplier_invoices (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_no              TEXT    NOT NULL UNIQUE,      -- SIN2026000001
    vendor_id           INTEGER NOT NULL REFERENCES vendors(id),
    supplier_invoice_no TEXT    NOT NULL,
    invoice_date        TEXT    NOT NULL,
    due_date            TEXT,
    grn_total           REAL    NOT NULL DEFAULT 0,   -- what was received (GRNs)
    invoice_amount      REAL    NOT NULL DEFAULT 0,   -- what the supplier billed
    returns_total       REAL    NOT NULL DEFAULT 0,   -- purchase returns adjusted (debit notes)
    payable             REAL    NOT NULL DEFAULT 0,
    paid                REAL    NOT NULL DEFAULT 0,
    status              TEXT    NOT NULL DEFAULT 'Pending',
    remarks             TEXT,
    decision_note       TEXT,
    created_by          INTEGER REFERENCES users(id),
    created_at          TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    approved_by         INTEGER REFERENCES users(id),
    approved_at         TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS supplier_payments (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    pay_no     TEXT    NOT NULL UNIQUE,
    invoice_id INTEGER NOT NULL REFERENCES supplier_invoices(id),
    vendor_id  INTEGER NOT NULL REFERENCES vendors(id),
    amount     REAL    NOT NULL,
    mode       TEXT    NOT NULL,
    reference  TEXT,
    paid_on    TEXT    NOT NULL DEFAULT (date('now', 'localtime')),
    created_by INTEGER REFERENCES users(id),
    created_at TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS stock_transfers (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    transfer_no   TEXT    NOT NULL UNIQUE,
    from_store_id INTEGER NOT NULL REFERENCES inv_stores(id),
    to_store_id   INTEGER NOT NULL REFERENCES inv_stores(id),
    remarks       TEXT,
    created_by    INTEGER REFERENCES users(id),
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS stock_adjustments (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    adj_no     TEXT    NOT NULL UNIQUE,
    store_id   INTEGER NOT NULL REFERENCES inv_stores(id),
    reason     TEXT    NOT NULL,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
-- Batches a dispensed bill line was taken from (put back if the pharmacy invoice is cancelled).
CREATE TABLE IF NOT EXISTS dispense_batches (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    bill_item_id INTEGER NOT NULL REFERENCES bill_items(id),
    batch_id     INTEGER NOT NULL REFERENCES stock_batches(id),
    qty          REAL    NOT NULL,
    facility_id INTEGER NOT NULL DEFAULT 1
);

-- Manual stock entry (stock received outside a purchase order, e.g. opening stock or a local buy).
CREATE TABLE IF NOT EXISTS stock_entries (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_no   TEXT    NOT NULL UNIQUE,
    store_id   INTEGER NOT NULL REFERENCES inv_stores(id),
    vendor_id  INTEGER REFERENCES vendors(id),
    reference  TEXT,
    remarks    TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
-- A sub-store asks its main store for items; the main store issues them (a stock transfer).
-- Status: Pending → Partly issued → Issued (or Closed with the rest not issued, Rejected, Cancelled).
CREATE TABLE IF NOT EXISTS store_requests (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    req_no        TEXT    NOT NULL UNIQUE,
    from_store_id INTEGER NOT NULL REFERENCES inv_stores(id),   -- the requesting sub-store
    to_store_id   INTEGER NOT NULL REFERENCES inv_stores(id),   -- the main store asked
    priority      TEXT    NOT NULL DEFAULT 'Normal',
    remarks       TEXT,
    status        TEXT    NOT NULL DEFAULT 'Pending',
    decision_note TEXT,
    created_by    INTEGER REFERENCES users(id),
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    closed_by     INTEGER REFERENCES users(id),
    closed_at     TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS store_request_lines (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL REFERENCES store_requests(id),
    item_id    INTEGER NOT NULL REFERENCES drug_items(id),
    qty        REAL    NOT NULL,
    issued_qty REAL    NOT NULL DEFAULT 0,
    remarks    TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);

-- ---------------- Allergies (Clinical Decision Support) ----------------
-- A patient's allergies: to a generic (generic_id), a drug class (drug_class, matched against the
-- Generic Master's class), a food or anything else. Only Active ones are checked and shown.
CREATE TABLE IF NOT EXISTS patient_allergies (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id    INTEGER NOT NULL REFERENCES patients(id),
    allergen_type TEXT    NOT NULL CHECK (allergen_type IN ('Drug', 'Drug class', 'Food', 'Other')),
    allergen      TEXT    NOT NULL,                 -- the name as recorded (generic, class, food, ...)
    generic_id    INTEGER REFERENCES drug_generics(id),
    drug_class    TEXT,
    severity      TEXT    NOT NULL CHECK (severity IN ('Mild', 'Moderate', 'Severe', 'Life-threatening')),
    reaction      TEXT,
    notes         TEXT,
    status        TEXT    NOT NULL DEFAULT 'Active' CHECK (status IN ('Active', 'Resolved', 'Entered in error')),
    status_reason TEXT,
    status_by     INTEGER REFERENCES users(id),
    status_at     TEXT,
    created_by    INTEGER REFERENCES users(id),
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_allergy_patient ON patient_allergies(patient_id, status);
-- Going ahead with a medicine that matches an allergy: who, why, where (prescribing or dispensing).
CREATE TABLE IF NOT EXISTS allergy_overrides (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id    INTEGER NOT NULL REFERENCES patients(id),
    allergy_id    INTEGER NOT NULL REFERENCES patient_allergies(id),
    context       TEXT    NOT NULL CHECK (context IN ('Prescribe', 'Dispense')),
    medication_id INTEGER REFERENCES medications(id),
    bill_id       INTEGER REFERENCES bills(id),
    drug          TEXT    NOT NULL,
    allergy       TEXT    NOT NULL,                 -- the allergy as it read then
    reason        TEXT    NOT NULL,
    created_by    INTEGER REFERENCES users(id),
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_allergy_override_patient ON allergy_overrides(patient_id);
-- The reactions of an allergy: one allergen (generic / class / food) can cause several reactions,
-- each with its own severity. patient_allergies.severity holds the worst active one.
CREATE TABLE IF NOT EXISTS allergy_reactions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    allergy_id    INTEGER NOT NULL REFERENCES patient_allergies(id),
    reaction      TEXT    NOT NULL,
    severity      TEXT    NOT NULL CHECK (severity IN ('Mild', 'Moderate', 'Severe', 'Life-threatening')),
    status        TEXT    NOT NULL DEFAULT 'Active' CHECK (status IN ('Active', 'Entered in error')),
    status_reason TEXT,
    status_by     INTEGER REFERENCES users(id),
    status_at     TEXT,
    created_by    INTEGER REFERENCES users(id),
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_allergy_reactions ON allergy_reactions(allergy_id, status);
-- Drug interactions (Master → Drug Interactions): each side is a generic (matched by name, also inside a
-- combination) or a drug class (matched as part of drug_generics.drug_class). Checked when prescribing.
CREATE TABLE IF NOT EXISTS drug_interactions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    a_type        TEXT    NOT NULL CHECK (a_type IN ('Generic', 'Drug class')),
    a_value       TEXT    NOT NULL,
    b_type        TEXT    NOT NULL CHECK (b_type IN ('Generic', 'Drug class')),
    b_value       TEXT    NOT NULL,
    severity      TEXT    NOT NULL CHECK (severity IN ('Minor', 'Moderate', 'Major', 'Contraindicated')),
    effect        TEXT    NOT NULL,
    advice        TEXT,
    active        INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
-- Prescribing despite an interaction or duplicate therapy: who, why, against which medicine.
CREATE TABLE IF NOT EXISTS prescribing_overrides (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id    INTEGER NOT NULL REFERENCES patients(id),
    medication_id INTEGER REFERENCES medications(id),
    kind          TEXT    NOT NULL CHECK (kind IN ('Interaction', 'Duplicate')),
    severity      TEXT    NOT NULL,
    drug          TEXT    NOT NULL,                 -- the medicine prescribed
    with_drug     TEXT    NOT NULL,                 -- the active medicine it clashes with
    detail        TEXT    NOT NULL,
    reason        TEXT    NOT NULL,
    created_by    INTEGER REFERENCES users(id),
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_rx_override_med ON prescribing_overrides(medication_id);
CREATE INDEX IF NOT EXISTS idx_rx_override_patient ON prescribing_overrides(patient_id);

-- ================= Inpatients (IPD) =================
-- Bed categories (Master → IP Setup): how the bed is charged and whether a deposit is needed at admission.
CREATE TABLE IF NOT EXISTS ip_bed_categories (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT    NOT NULL UNIQUE,         -- General ward, Private room, ICU, ...
    charge_basis    TEXT    NOT NULL DEFAULT 'Per day' CHECK (charge_basis IN ('Per day', 'Per hour')),
    rate            REAL    NOT NULL DEFAULT 0,      -- per day or per hour
    min_hours       INTEGER NOT NULL DEFAULT 1,      -- per hour: hours charged at least
    deposit_required INTEGER NOT NULL DEFAULT 0,     -- self-pay admissions need a deposit
    deposit_amount  REAL    NOT NULL DEFAULT 0,
    active          INTEGER NOT NULL DEFAULT 1
);
-- Bed Master hierarchy: Building → Floor → Nursing Station → Unit / Ward → Bed (e.g. ICU, general wards)
--                                                       or → Room → Bed (single / dual / triple occupancy rooms).
CREATE TABLE IF NOT EXISTS ip_buildings (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    name    TEXT    NOT NULL UNIQUE,
    code    TEXT,
    active  INTEGER NOT NULL DEFAULT 1,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS ip_floors (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    building_id INTEGER NOT NULL REFERENCES ip_buildings(id),
    name        TEXT    NOT NULL,                    -- Ground floor, 1st floor, ...
    sort_order  INTEGER NOT NULL DEFAULT 0,
    active      INTEGER NOT NULL DEFAULT 1,
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (building_id, name)
);
CREATE TABLE IF NOT EXISTS ip_stations (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    name    TEXT    NOT NULL UNIQUE,                 -- nursing station
    code    TEXT,
    floor_id INTEGER REFERENCES ip_floors(id),
    active  INTEGER NOT NULL DEFAULT 1,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS ip_wards (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT    NOT NULL UNIQUE,
    station_id    INTEGER NOT NULL REFERENCES ip_stations(id),
    department_id INTEGER REFERENCES departments(id),
    floor         TEXT,
    active        INTEGER NOT NULL DEFAULT 1,
    facility_id INTEGER NOT NULL DEFAULT 1
);
-- A room of a nursing station (no unit / ward): its beds are the occupancy (Single 1, Dual 2, Triple 3, Multi more).
CREATE TABLE IF NOT EXISTS ip_rooms (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    station_id    INTEGER NOT NULL REFERENCES ip_stations(id),
    room_no       TEXT    NOT NULL,
    occupancy     TEXT    NOT NULL DEFAULT 'Single' CHECK (occupancy IN ('Single', 'Dual', 'Triple', 'Multi')),
    capacity      INTEGER NOT NULL DEFAULT 1,
    department_id INTEGER REFERENCES departments(id),
    active        INTEGER NOT NULL DEFAULT 1,
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (station_id, room_no)
);
-- A bed is in a unit / ward (ward_id) or in a room (room_id), never both.
CREATE TABLE IF NOT EXISTS ip_beds (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    ward_id        INTEGER REFERENCES ip_wards(id),
    room_id        INTEGER REFERENCES ip_rooms(id),
    bed_no         TEXT    NOT NULL,
    room_no        TEXT,                             -- legacy room label (moved into ip_rooms)
    category_id    INTEGER NOT NULL REFERENCES ip_bed_categories(id),
    blocked_reason TEXT,                             -- not available (cleaning, maintenance); NULL = usable
    active         INTEGER NOT NULL DEFAULT 1,
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (ward_id, bed_no)
);
-- The doctor asks for an admission from the EMR; ADT admits the patient.
CREATE TABLE IF NOT EXISTS admission_requests (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id    INTEGER NOT NULL REFERENCES patients(id),
    encounter_id  INTEGER REFERENCES encounters(id),  -- the OP / ER visit it was asked from
    doctor_id     INTEGER NOT NULL REFERENCES doctors(id),  -- admitting doctor
    department_id INTEGER REFERENCES departments(id),
    category_id   INTEGER REFERENCES ip_bed_categories(id),
    priority      TEXT    NOT NULL DEFAULT 'Routine' CHECK (priority IN ('Routine', 'Urgent', 'Emergency')),
    expected_date TEXT,
    reason        TEXT    NOT NULL,                  -- reason / provisional diagnosis
    notes         TEXT,
    status        TEXT    NOT NULL DEFAULT 'Requested' CHECK (status IN ('Requested', 'Admitted', 'Cancelled')),
    cancel_reason TEXT,
    admission_id  INTEGER REFERENCES admissions(id),
    requested_by  INTEGER REFERENCES users(id),
    requested_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_adm_req_status ON admission_requests(status, requested_at);
-- An admission is an IP encounter (EMR, orders, medicines, vitals and notes work on it) plus these details.
-- IPD: orders the doctor writes with the admission request, placed on the IP visit when the patient is admitted
-- (services onto the IP account, medicines to the Inpatient Panel). Names copied when written.
CREATE TABLE IF NOT EXISTS admission_request_orders (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id         INTEGER NOT NULL REFERENCES admission_requests(id),
    kind               TEXT    NOT NULL CHECK (kind IN ('service', 'medicine')),
    service_id         INTEGER REFERENCES services(id),
    service_code       TEXT,
    service_name       TEXT,
    category_name      TEXT,
    qty                INTEGER NOT NULL DEFAULT 1,
    priority           TEXT,
    note               TEXT,
    generic_id         INTEGER REFERENCES drug_generics(id),
    dose_id            INTEGER REFERENCES drug_doses(id),
    item_id            INTEGER REFERENCES drug_items(id),
    drug               TEXT,
    dose               TEXT,
    route              TEXT,
    frequency          TEXT,
    duration           TEXT,
    instructions       TEXT,
    allergy_reason     TEXT,
    interaction_reason TEXT,
    status             TEXT    NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending', 'Placed', 'Removed', 'Not placed')),
    order_id           INTEGER REFERENCES service_orders(id),
    medication_id      INTEGER REFERENCES medications(id),
    status_note        TEXT,
    executed_at        TEXT,                    -- executed by the ward nurse after the patient arrived
    executed_by        INTEGER REFERENCES users(id),
    created_by         INTEGER REFERENCES users(id),
    created_at         TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_adm_req_orders ON admission_request_orders(request_id, status);

CREATE TABLE IF NOT EXISTS admissions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    encounter_id    INTEGER NOT NULL UNIQUE REFERENCES encounters(id),
    patient_id      INTEGER NOT NULL REFERENCES patients(id),
    request_id      INTEGER REFERENCES admission_requests(id),
    bill_id         INTEGER REFERENCES bills(id),    -- the running IP account
    admission_type  TEXT    NOT NULL DEFAULT 'Planned' CHECK (admission_type IN ('Planned', 'Emergency', 'Day care')),
    reason          TEXT,
    status          TEXT    NOT NULL DEFAULT 'Admitted'
                    CHECK (status IN ('Admitted', 'Discharge advised', 'Discharged', 'Cancelled')),
    admitted_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    admitted_by     INTEGER REFERENCES users(id),
    arrived_at      TEXT,                            -- the ward nurse received the patient in the bed
    arrived_by      INTEGER REFERENCES users(id),
    advised_at      TEXT,                            -- discharge advised (doctor or ADT)
    advised_by      INTEGER REFERENCES users(id),
    discharge_type  TEXT,                            -- Normal, LAMA, Referred, Death, Absconded
    discharge_note  TEXT,
    final_at        TEXT,                            -- final bill prepared (bed charges posted up to then)
    final_by        INTEGER REFERENCES users(id),
    cleared_at      TEXT,                            -- billing clearance
    cleared_by      INTEGER REFERENCES users(id),
    clearance_note  TEXT,
    discharged_at   TEXT,
    discharged_by   INTEGER REFERENCES users(id),
    cancel_reason   TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_admissions_status ON admissions(status);
-- Bed occupancy: one row per bed the patient was in; the charge basis and rate are copied when allocated.
CREATE TABLE IF NOT EXISTS bed_stays (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id  INTEGER NOT NULL REFERENCES admissions(id),
    bed_id        INTEGER NOT NULL REFERENCES ip_beds(id),
    category      TEXT    NOT NULL,
    charge_basis  TEXT    NOT NULL,
    rate          REAL    NOT NULL,
    min_hours     INTEGER NOT NULL DEFAULT 1,
    from_at       TEXT    NOT NULL,
    to_at         TEXT,                              -- NULL: current bed
    reason        TEXT,                              -- Admission / transfer reason
    created_by    INTEGER REFERENCES users(id),
    -- how the stay began: NULL admission, Permanent / Hold (the new bed) / Return (back to a held bed) transfer;
    -- Held = the bed kept for the patient during a Hold (charged too), Temporary = OT / procedure bed (not charged)
    transfer_type TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_bed_stays_adm ON bed_stays(admission_id);
CREATE INDEX IF NOT EXISTS idx_bed_stays_bed ON bed_stays(bed_id, to_at);

-- Housekeeping: a bed left by a patient (discharge, transfer, cancelled admission after arrival) is cleaned before
-- it can be allocated again. One open job per bed; the bed is "Cleaning" until the job is Done.
CREATE TABLE IF NOT EXISTS bed_cleaning (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    bed_id        INTEGER NOT NULL REFERENCES ip_beds(id),
    admission_id  INTEGER REFERENCES admissions(id),     -- the stay that ended
    reason        TEXT    NOT NULL CHECK (reason IN ('Discharge', 'Transfer', 'Cancelled admission')),
    status        TEXT    NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending', 'In progress', 'Done')),
    requested_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    started_at    TEXT,
    started_by    INTEGER REFERENCES users(id),
    done_at       TEXT,
    done_by       INTEGER REFERENCES users(id),
    note          TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_bed_cleaning_status ON bed_cleaning(status, bed_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_bed_cleaning_open ON bed_cleaning(bed_id) WHERE status != 'Done';

-- Transfer requests: the ward (doctor or nurse) asks, ADT does the transfer (closes it) or rejects it
CREATE TABLE IF NOT EXISTS transfer_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id INTEGER NOT NULL REFERENCES admissions(id),
    from_bed_id INTEGER NOT NULL REFERENCES ip_beds(id),
    to_category_id INTEGER REFERENCES ip_bed_categories(id),
    to_station_id INTEGER REFERENCES ip_stations(id),
    reason TEXT NOT NULL,
    transfer_type TEXT NOT NULL DEFAULT 'Permanent' CHECK (transfer_type IN ('Permanent', 'Hold', 'Temporary')),
    priority TEXT NOT NULL DEFAULT 'Routine' CHECK (priority IN ('Routine', 'Urgent', 'Emergency')),
    status TEXT NOT NULL DEFAULT 'Requested' CHECK (status IN ('Requested', 'Done', 'Rejected', 'Cancelled')),
    requested_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    requested_by INTEGER REFERENCES users(id),
    decided_at TEXT,
    decided_by INTEGER REFERENCES users(id),
    decision_note TEXT,
    bed_stay_id INTEGER REFERENCES bed_stays(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_transfer_requests_status ON transfer_requests(status, requested_at);
CREATE INDEX IF NOT EXISTS idx_transfer_requests_adm ON transfer_requests(admission_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_transfer_requests_open ON transfer_requests(admission_id) WHERE status = 'Requested';

-- IP nursing: patients assigned to staff nurses, shift notes and handovers between nurses
CREATE TABLE IF NOT EXISTS nursing_handovers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    from_nurse_id INTEGER NOT NULL REFERENCES users(id),
    to_nurse_id INTEGER NOT NULL REFERENCES users(id),
    shift TEXT NOT NULL,
    shift_date TEXT NOT NULL,
    note TEXT,
    handed_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    received_at TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1              -- the incoming nurse acknowledged it
);
CREATE INDEX IF NOT EXISTS idx_nursing_handovers_to ON nursing_handovers(to_nurse_id, received_at);
CREATE TABLE IF NOT EXISTS nurse_assignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id INTEGER NOT NULL REFERENCES admissions(id),
    nurse_id INTEGER NOT NULL REFERENCES users(id),
    assigned_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    assigned_by INTEGER REFERENCES users(id),
    handover_id INTEGER REFERENCES nursing_handovers(id),   -- set when it came by a handover
    ended_at TEXT,
    ended_by INTEGER REFERENCES users(id),
    end_reason TEXT CHECK (end_reason IN ('Reassigned', 'Unassigned', 'Handover', 'Discharged', 'Cancelled')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_nurse_assignments_nurse ON nurse_assignments(nurse_id, ended_at);
CREATE INDEX IF NOT EXISTS idx_nurse_assignments_adm ON nurse_assignments(admission_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_nurse_assignments_open ON nurse_assignments(admission_id) WHERE ended_at IS NULL;
CREATE TABLE IF NOT EXISTS nursing_shift_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id INTEGER NOT NULL REFERENCES admissions(id),
    shift TEXT NOT NULL,           -- Morning / Evening / Night (lookups nursing_shift)
    shift_date TEXT NOT NULL,      -- a night shift after midnight belongs to the day it began
    condition TEXT NOT NULL,       -- condition and events this shift
    pending TEXT,                  -- to watch / do next shift
    written_by INTEGER NOT NULL REFERENCES users(id),
    written_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT,
    deleted INTEGER NOT NULL DEFAULT 0,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_nursing_shift_notes_adm ON nursing_shift_notes(admission_id, shift_date);
CREATE UNIQUE INDEX IF NOT EXISTS uq_nursing_shift_notes ON nursing_shift_notes(admission_id, shift_date, shift, written_by)
    WHERE deleted = 0;

-- Medication administration record (MAR): dose times per frequency, and each dose's outcome
CREATE TABLE IF NOT EXISTS med_frequency_times (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    frequency TEXT NOT NULL UNIQUE,   -- a value of the med_frequency list
    kind TEXT NOT NULL DEFAULT 'Scheduled' CHECK (kind IN ('Scheduled', 'PRN', 'STAT')),
    times TEXT,                       -- 'HH:MM|HH:MM' (Scheduled)
    every_days INTEGER NOT NULL DEFAULT 1,  -- 7 = weekly, from the start day
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS med_administrations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    medication_id INTEGER NOT NULL REFERENCES medications(id),
    admission_id INTEGER NOT NULL REFERENCES admissions(id),
    scheduled_at TEXT NOT NULL,       -- the dose time (PRN: when given)
    status TEXT NOT NULL CHECK (status IN ('Given', 'Held', 'Refused', 'Missed')),
    given_at TEXT,
    dose TEXT,
    route TEXT,
    reason TEXT,                      -- held / refused / missed, or a note
    allergy_note TEXT,                -- given despite a matching allergy: which, and why
    patient_scanned INTEGER NOT NULL DEFAULT 0,
    patient_scan_code TEXT,
    med_scanned INTEGER NOT NULL DEFAULT 0,
    med_scan_code TEXT,
    scanned_item_id INTEGER REFERENCES drug_items(id),
    five_rights TEXT,                 -- JSON summary of five-rights verification
    barcode_warnings TEXT,            -- closed-loop MAR warnings raised
    override_reason TEXT,             -- nurse reason for giving despite a barcode warning
    recorded_by INTEGER REFERENCES users(id),
    recorded_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    deleted INTEGER NOT NULL DEFAULT 0,
    deleted_at TEXT,
    deleted_by INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_med_administrations_adm ON med_administrations(admission_id, scheduled_at);
CREATE INDEX IF NOT EXISTS idx_med_administrations_med ON med_administrations(medication_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_med_administrations_dose ON med_administrations(medication_id, scheduled_at)
    WHERE deleted = 0;

-- Intake / output chart of an admission: each measured intake (oral, IV, feeds…) or output (urine, drain…) in mL
-- at the time it was measured; totals per shift and fluid day (from the first nursing shift's start) are computed.
CREATE TABLE IF NOT EXISTS io_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id INTEGER NOT NULL REFERENCES admissions(id),
    measured_at TEXT NOT NULL,
    direction TEXT NOT NULL CHECK (direction IN ('Intake', 'Output')),
    category TEXT NOT NULL,           -- from the io_intake / io_output dropdown lists
    detail TEXT,                      -- e.g. "NS 0.9%", "left ICD"
    volume_ml REAL NOT NULL CHECK (volume_ml >= 0),
    note TEXT,
    recorded_by INTEGER REFERENCES users(id),
    recorded_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    deleted INTEGER NOT NULL DEFAULT 0,
    deleted_at TEXT,
    deleted_by INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_io_entries_adm ON io_entries(admission_id, measured_at);

-- Verbal (telephone) orders: a nurse orders services / medicines for an inpatient on a doctor's word; the order
-- takes effect at once and waits for that doctor's verification (counter-signature).
CREATE TABLE IF NOT EXISTS verbal_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id INTEGER REFERENCES admissions(id),         -- NULL: an ER visit's verbal order
    encounter_id INTEGER NOT NULL REFERENCES encounters(id),
    patient_id INTEGER NOT NULL REFERENCES patients(id),
    doctor_id INTEGER NOT NULL REFERENCES doctors(id),     -- who gave the order
    kind TEXT NOT NULL CHECK (kind IN ('Service', 'Medicine')),
    service_order_id INTEGER REFERENCES service_orders(id),
    medication_id INTEGER REFERENCES medications(id),
    description TEXT NOT NULL,                            -- copied when ordered
    read_back INTEGER NOT NULL DEFAULT 1,                 -- the nurse read the order back to the doctor
    ordered_by INTEGER REFERENCES users(id),
    ordered_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    status TEXT NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending', 'Verified')),
    verified_by INTEGER REFERENCES users(id),
    verified_at TEXT,
    verify_note TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_verbal_orders_doctor ON verbal_orders(doctor_id, status);
CREATE INDEX IF NOT EXISTS idx_verbal_orders_adm ON verbal_orders(admission_id);

-- Patient indent: consumables issued to an inpatient from the nursing station's sub-store and charged to the IP
-- account; each indent raises a store request to the main store for the same items (replacement).
CREATE TABLE IF NOT EXISTS patient_indents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    indent_no TEXT NOT NULL UNIQUE,
    admission_id INTEGER NOT NULL REFERENCES admissions(id),
    patient_id INTEGER NOT NULL REFERENCES patients(id),
    station_id INTEGER NOT NULL REFERENCES ip_stations(id),
    store_id INTEGER NOT NULL REFERENCES inv_stores(id),
    bill_id INTEGER REFERENCES bills(id),
    request_id INTEGER REFERENCES store_requests(id),    -- the replacement request
    remarks TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_patient_indents_adm ON patient_indents(admission_id);
CREATE TABLE IF NOT EXISTS patient_indent_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    indent_id INTEGER NOT NULL REFERENCES patient_indents(id),
    item_id INTEGER NOT NULL REFERENCES drug_items(id),
    qty REAL NOT NULL,
    bill_item_id INTEGER REFERENCES bill_items(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_patient_indent_lines_indent ON patient_indent_lines(indent_id);

-- Discharge summary of an admission: sections pre-filled from the chart (copied, so later chart changes don't
-- alter it), completed and verified by a doctor; a verified summary is needed to discharge.
CREATE TABLE IF NOT EXISTS discharge_summaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id INTEGER NOT NULL UNIQUE REFERENCES admissions(id),
    status TEXT NOT NULL DEFAULT 'Draft' CHECK (status IN ('Draft', 'Verified')),
    diagnoses TEXT,
    presenting TEXT,           -- reason for admission, presenting complaints
    course TEXT,               -- course in hospital
    procedures TEXT,
    investigations TEXT,       -- key results
    condition TEXT,            -- condition at discharge
    medications TEXT,          -- medicines on discharge
    advice TEXT,               -- diet, activity, warning signs
    follow_up TEXT,
    follow_up_date TEXT,
    prepared_by INTEGER REFERENCES users(id),
    prepared_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_by INTEGER REFERENCES users(id),
    updated_at TEXT,
    verified_by INTEGER REFERENCES users(id),
    verified_at TEXT,
    reopen_reason TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);

-- Price lists per payer: service and item prices agreed with an insurance company (or for all of a payer type);
-- a charge uses the encounter's list in force that day, else the master price (price_lists.resolve).
CREATE TABLE IF NOT EXISTS price_lists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    payer_type TEXT NOT NULL,             -- a value of the payer_type list (Insurance, Corporate, ...)
    insurance_company TEXT,               -- Insurance: one company (insurance_company list); NULL = every company
    valid_from TEXT,
    valid_to TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    notes TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT,
    based_on_id INTEGER REFERENCES price_lists(id)   -- a version for some locations: the list it was made from
);
CREATE TABLE IF NOT EXISTS price_list_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    list_id INTEGER NOT NULL REFERENCES price_lists(id),
    service_id INTEGER REFERENCES services(id),
    item_id INTEGER REFERENCES drug_items(id),
    price REAL NOT NULL CHECK (price >= 0),
    CHECK ((service_id IS NULL) != (item_id IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_price_list_items_list ON price_list_items(list_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_price_list_service ON price_list_items(list_id, service_id) WHERE service_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_price_list_item ON price_list_items(list_id, item_id) WHERE item_id IS NOT NULL;
-- IVF package stage prices of a price list (the payer's price for a package stage; else the package amount)
-- A payer's flat price for an operation (one procedure): covers surgeon, assistant, anaesthesia, OT time, recovery
-- and their surcharges; implants, consumables, medicines, investigations and the stay are charged as usual
CREATE TABLE IF NOT EXISTS price_list_surgery_packages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    list_id    INTEGER NOT NULL REFERENCES price_lists(id),
    service_id INTEGER NOT NULL REFERENCES services(id),
    price      REAL    NOT NULL CHECK (price >= 0),
    UNIQUE (list_id, service_id)
);
-- Payer prices for the consultation (per encounter type) and the bed day (per bed category)
CREATE TABLE IF NOT EXISTS price_list_consultations (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    list_id           INTEGER NOT NULL REFERENCES price_lists(id),
    encounter_type_id INTEGER NOT NULL REFERENCES encounter_types(id),
    price             REAL    NOT NULL CHECK (price >= 0),
    UNIQUE (list_id, encounter_type_id)
);
CREATE TABLE IF NOT EXISTS price_list_beds (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    list_id         INTEGER NOT NULL REFERENCES price_lists(id),
    bed_category_id INTEGER NOT NULL REFERENCES ip_bed_categories(id),
    price           REAL    NOT NULL CHECK (price >= 0),
    UNIQUE (list_id, bed_category_id)
);
CREATE TABLE IF NOT EXISTS price_list_packages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    list_id         INTEGER NOT NULL REFERENCES price_lists(id),
    package_item_id INTEGER NOT NULL REFERENCES ivf_package_items(id),
    price           REAL    NOT NULL CHECK (price >= 0),
    UNIQUE (list_id, package_item_id)
);

-- Insurance & Claims: pre-authorisations (from OT estimates, IVF package estimates, admissions or encounters)
CREATE TABLE IF NOT EXISTS insurance_preauths (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    preauth_no        TEXT    NOT NULL UNIQUE,             -- PA2026000001
    patient_id        INTEGER NOT NULL REFERENCES patients(id),
    insurance_id      INTEGER NOT NULL REFERENCES patient_insurance(id),
    ins_company       TEXT    NOT NULL,
    ins_policy_number TEXT    NOT NULL,
    ins_plan          TEXT,
    ins_membership_no TEXT,
    source_type       TEXT    NOT NULL DEFAULT 'Manual'
                      CHECK (source_type IN ('OT', 'IVF', 'Admission', 'Encounter', 'Manual')),
    ot_request_id     INTEGER REFERENCES ot_requests(id),
    ivf_cycle_id      INTEGER REFERENCES ivf_cycles(id),
    admission_id      INTEGER REFERENCES admissions(id),
    encounter_id      INTEGER REFERENCES encounters(id),
    diagnosis         TEXT    NOT NULL,
    clinical_summary  TEXT,
    items_json        TEXT,                                -- JSON breakdown of estimated lines
    requested_amount  REAL    NOT NULL DEFAULT 0,
    status            TEXT    NOT NULL DEFAULT 'Draft'
                      CHECK (status IN ('Draft', 'Submitted', 'Info requested', 'Approved',
                                        'Partly approved', 'Rejected', 'Cancelled')),
    payer_ref         TEXT,
    submitted_at      TEXT,
    submitted_by      INTEGER REFERENCES users(id),
    approval_no       TEXT,
    approved_amount   REAL,
    valid_from        TEXT,
    valid_to          TEXT,
    decision_note     TEXT,
    decision_at       TEXT,
    decision_by       INTEGER REFERENCES users(id),
    cancel_reason     TEXT,
    cancelled_at      TEXT,
    cancelled_by      INTEGER REFERENCES users(id),
    created_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by        INTEGER REFERENCES users(id),
    updated_at        TEXT,
    updated_by        INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_insurance_preauths_patient_id ON insurance_preauths(patient_id);
CREATE INDEX IF NOT EXISTS ix_insurance_preauths_status ON insurance_preauths(status);
CREATE INDEX IF NOT EXISTS ix_insurance_preauths_ot_request_id ON insurance_preauths(ot_request_id);
CREATE INDEX IF NOT EXISTS ix_insurance_preauths_ivf_cycle_id ON insurance_preauths(ivf_cycle_id);

-- Insurance claims submitted to payers (each groups one or more Insurance bills)
CREATE TABLE IF NOT EXISTS insurance_claims (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_no          TEXT    NOT NULL UNIQUE,             -- CLM2026000001
    patient_id        INTEGER NOT NULL REFERENCES patients(id),
    insurance_id      INTEGER NOT NULL REFERENCES patient_insurance(id),
    ins_company       TEXT    NOT NULL,
    ins_policy_number TEXT    NOT NULL,
    ins_plan          TEXT,
    ins_membership_no TEXT,
    preauth_id        INTEGER REFERENCES insurance_preauths(id),
    approval_no       TEXT,
    diagnosis_codes   TEXT,
    clinical_notes    TEXT,
    total_bill_net    REAL    NOT NULL DEFAULT 0,
    total_claimed     REAL    NOT NULL DEFAULT 0,
    total_approved    REAL    NOT NULL DEFAULT 0,
    total_disallowed  REAL    NOT NULL DEFAULT 0,
    total_paid        REAL    NOT NULL DEFAULT 0,
    status            TEXT    NOT NULL DEFAULT 'Draft'
                      CHECK (status IN ('Draft', 'Submitted', 'Partly settled', 'Settled', 'Denied', 'Cancelled')),
    submission_ref    TEXT,
    submitted_on      TEXT,
    submitted_at      TEXT,
    submitted_by      INTEGER REFERENCES users(id),
    settled_at        TEXT,
    settled_by        INTEGER REFERENCES users(id),
    denial_reason     TEXT,
    denied_at         TEXT,
    denied_by         INTEGER REFERENCES users(id),
    cancel_reason     TEXT,
    cancelled_at      TEXT,
    cancelled_by      INTEGER REFERENCES users(id),
    created_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by        INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_insurance_claims_patient_id ON insurance_claims(patient_id);
CREATE INDEX IF NOT EXISTS ix_insurance_claims_status ON insurance_claims(status);
CREATE INDEX IF NOT EXISTS ix_insurance_claims_ins_company ON insurance_claims(ins_company, status);

CREATE TABLE IF NOT EXISTS insurance_claim_bills (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_id           INTEGER NOT NULL REFERENCES insurance_claims(id),
    bill_id            INTEGER NOT NULL REFERENCES bills(id),
    bill_no            TEXT    NOT NULL,
    bill_type          TEXT    NOT NULL,
    bill_net           REAL    NOT NULL DEFAULT 0,
    patient_paid       REAL    NOT NULL DEFAULT 0,
    claimed_amount     REAL    NOT NULL DEFAULT 0,
    approved_amount    REAL    NOT NULL DEFAULT 0,
    disallowed_amount  REAL    NOT NULL DEFAULT 0,
    paid_amount        REAL    NOT NULL DEFAULT 0,
    written_off_amount REAL    NOT NULL DEFAULT 0,
    denial_reason      TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (claim_id, bill_id)
);
CREATE INDEX IF NOT EXISTS ix_insurance_claim_bills_bill_id ON insurance_claim_bills(bill_id);

CREATE TABLE IF NOT EXISTS insurance_remittances (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_id         INTEGER NOT NULL REFERENCES insurance_claims(id),
    remittance_no    TEXT    NOT NULL,
    received_on      TEXT    NOT NULL,
    mode             TEXT    NOT NULL,
    total_paid       REAL    NOT NULL DEFAULT 0,
    total_disallowed REAL    NOT NULL DEFAULT 0,
    notes            TEXT,
    is_final         INTEGER NOT NULL DEFAULT 0,
    recorded_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    recorded_by      INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_insurance_remittances_claim_id ON insurance_remittances(claim_id);

CREATE TABLE IF NOT EXISTS insurance_remittance_lines (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    remittance_id     INTEGER NOT NULL REFERENCES insurance_remittances(id),
    claim_bill_id     INTEGER NOT NULL REFERENCES insurance_claim_bills(id),
    bill_id           INTEGER NOT NULL REFERENCES bills(id),
    payment_id        INTEGER REFERENCES payments(id),
    paid_amount       REAL    NOT NULL DEFAULT 0,
    disallowed_amount REAL    NOT NULL DEFAULT 0,
    denial_reason     TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_insurance_remittance_lines_remittance_id ON insurance_remittance_lines(remittance_id);

-- ---------------- NPHIES foundation (plan phase 50) ----------------
CREATE TABLE IF NOT EXISTS nphies_settings (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    enabled       INTEGER NOT NULL DEFAULT 0,
    mode          TEXT    NOT NULL DEFAULT 'Mock' CHECK (mode IN ('Mock', 'Sandbox', 'Production')),
    provider_name TEXT,
    provider_id   TEXT,       -- NPHIES / CHI Facility Licence or Organization ID
    chi_id        TEXT,       -- CHI facility identifier
    endpoint_url  TEXT,       -- CHI sandbox or production endpoint URL
    timeout_sec   INTEGER NOT NULL DEFAULT 20,
    updated_at    TEXT,
    updated_by    INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS nphies_payers (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    company     TEXT    NOT NULL UNIQUE,    -- matches ins_company / insurance_company dropdown
    payer_id    TEXT    NOT NULL,           -- NPHIES Payer Organization ID
    payer_name  TEXT,
    vat_number  TEXT,
    active      INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by  INTEGER REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS nphies_messages (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    message_no    TEXT    NOT NULL UNIQUE,  -- NPH2026000001
    bundle_id     TEXT    NOT NULL UNIQUE,  -- UUID of outbound FHIR Bundle
    msg_type      TEXT    NOT NULL CHECK (msg_type IN ('Eligibility', 'Preauth', 'Claim', 'Communication', 'Reconciliation', 'Poll')),
    direction     TEXT    NOT NULL DEFAULT 'Outbound' CHECK (direction IN ('Outbound', 'Inbound')),
    patient_id    INTEGER REFERENCES patients(id),
    encounter_id  INTEGER REFERENCES encounters(id),
    preauth_id    INTEGER REFERENCES insurance_preauths(id),
    claim_id      INTEGER REFERENCES insurance_claims(id),
    payer_id      TEXT,
    status        TEXT    NOT NULL DEFAULT 'Validated' CHECK (status IN ('Draft', 'Validated', 'Sent', 'Acknowledged', 'Error')),
    http_status   INTEGER,
    outcome_code  TEXT,
    outcome_text  TEXT,
    request_json  TEXT    NOT NULL,
    response_json TEXT,
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by    INTEGER REFERENCES users(id),
    sent_at       TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_nphies_messages_patient_id ON nphies_messages(patient_id);
CREATE INDEX IF NOT EXISTS ix_nphies_messages_preauth_id ON nphies_messages(preauth_id);
CREATE INDEX IF NOT EXISTS ix_nphies_messages_claim_id ON nphies_messages(claim_id);
CREATE INDEX IF NOT EXISTS ix_nphies_messages_created_at ON nphies_messages(created_at);

-- ---------------- NPHIES transactions (plan phase 51) ----------------
CREATE TABLE IF NOT EXISTS insurance_eligibilities (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    eligibility_no    TEXT    NOT NULL UNIQUE,   -- ELG2026000001
    patient_id        INTEGER NOT NULL REFERENCES patients(id),
    insurance_id      INTEGER NOT NULL REFERENCES patient_insurance(id),
    encounter_id      INTEGER REFERENCES encounters(id),
    ins_company       TEXT    NOT NULL,
    ins_policy_number TEXT    NOT NULL,
    purpose           TEXT    NOT NULL DEFAULT 'benefits' CHECK (purpose IN ('benefits', 'discovery', 'validation')),
    status            TEXT    NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending', 'Eligible', 'Ineligible', 'Error')),
    inforce           INTEGER,
    response_ref      TEXT,
    benefit_summary   TEXT,
    message_id        INTEGER REFERENCES nphies_messages(id),
    checked_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    checked_by        INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_insurance_eligibilities_patient_id ON insurance_eligibilities(patient_id);
CREATE INDEX IF NOT EXISTS ix_insurance_eligibilities_encounter_id ON insurance_eligibilities(encounter_id);

-- ---------------- Closed-loop MAR barcode scan & five-rights log (plan phase 52) ----------------
CREATE TABLE IF NOT EXISTS mar_scan_logs (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id          INTEGER NOT NULL REFERENCES admissions(id),
    patient_id            INTEGER NOT NULL REFERENCES patients(id),
    medication_id         INTEGER REFERENCES medications(id),
    med_administration_id INTEGER REFERENCES med_administrations(id),
    scan_stage            TEXT    NOT NULL CHECK (scan_stage IN ('Wristband', 'Medicine', 'Record')),
    wristband_code        TEXT,
    medicine_code         TEXT,
    matched_item_id       INTEGER REFERENCES drug_items(id),
    outcome               TEXT    NOT NULL CHECK (outcome IN ('Verified', 'Warning', 'Blocked', 'Overridden')),
    warnings              TEXT,
    override_reason       TEXT,
    scanned_by            INTEGER REFERENCES users(id),
    scanned_at            TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_mar_scan_logs_adm ON mar_scan_logs(admission_id, scanned_at);
CREATE INDEX IF NOT EXISTS idx_mar_scan_logs_pat ON mar_scan_logs(patient_id);

-- Early warning (plan phase 53a): one alert per vitals set whose NEWS2 calls for a doctor's response
-- (Low-medium, Medium, High) or whose sepsis screen is positive. Open → Acknowledged | Superseded.
CREATE TABLE IF NOT EXISTS ews_alerts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    vitals_id       INTEGER NOT NULL UNIQUE REFERENCES vitals(id),
    patient_id      INTEGER NOT NULL REFERENCES patients(id),
    encounter_id    INTEGER REFERENCES encounters(id),
    doctor_id       INTEGER REFERENCES doctors(id),          -- the visit's doctor when raised
    score           INTEGER,
    risk            TEXT    NOT NULL,                         -- Low | Low-medium | Medium | High
    sepsis          INTEGER NOT NULL DEFAULT 0,
    summary         TEXT    NOT NULL,
    status          TEXT    NOT NULL DEFAULT 'Open' CHECK (status IN ('Open', 'Acknowledged', 'Superseded')),
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    acknowledged_by INTEGER REFERENCES users(id),
    acknowledged_at TEXT,
    action_taken    TEXT,
    superseded_by   INTEGER REFERENCES ews_alerts(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_ews_alerts_status ON ews_alerts(status, doctor_id);
CREATE INDEX IF NOT EXISTS idx_ews_alerts_encounter ON ews_alerts(encounter_id);
CREATE INDEX IF NOT EXISTS idx_ews_alerts_patient ON ews_alerts(patient_id);

-- Order sets for CPOE (plan phase 53b): named bundles of services and medicines applied from the EMR; each line
-- goes through the normal ordering / prescribing checks. Never deleted (active flag); lines are definitions.
CREATE TABLE IF NOT EXISTS order_sets (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    description     TEXT,
    department_id   INTEGER REFERENCES departments(id),       -- suggested for this department's visits
    diagnosis_codes TEXT,                                     -- ICD-10 prefixes, comma separated: suggested for them
    active          INTEGER NOT NULL DEFAULT 1,
    created_by      INTEGER REFERENCES users(id),
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at      TEXT,
    based_on_id INTEGER REFERENCES order_sets(id)  -- a version for some locations (SM-2): of this common record
);
CREATE TABLE IF NOT EXISTS order_set_lines (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    set_id       INTEGER NOT NULL REFERENCES order_sets(id),
    kind         TEXT    NOT NULL CHECK (kind IN ('service', 'medicine')),
    service_id   INTEGER REFERENCES services(id),
    qty          INTEGER NOT NULL DEFAULT 1,
    priority     TEXT,
    note         TEXT,
    generic_id   INTEGER REFERENCES drug_generics(id),
    dose_id      INTEGER REFERENCES drug_doses(id),
    item_id      INTEGER REFERENCES drug_items(id),
    drug         TEXT,
    dose         TEXT,
    route        TEXT,
    frequency    TEXT,
    duration     TEXT,
    instructions TEXT,
    sort_order   INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_order_set_lines_set ON order_set_lines(set_id, sort_order);


-- Incident reporting (plan phase 54a): any staff member reports (anonymously if chosen: no reporter kept);
-- the quality team investigates and closes. Reported → Under investigation → Closed | Rejected.
CREATE TABLE IF NOT EXISTS incidents (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    incident_no          TEXT    NOT NULL UNIQUE,
    kind                 TEXT    NOT NULL CHECK (kind IN ('Incident', 'Near miss', 'Unsafe condition')),
    category             TEXT    NOT NULL,
    occurred_at          TEXT    NOT NULL,
    department_id        INTEGER REFERENCES departments(id),
    location             TEXT,
    patient_id           INTEGER REFERENCES patients(id),
    encounter_id         INTEGER REFERENCES encounters(id),
    harm                 TEXT    NOT NULL CHECK (harm IN ('No harm', 'Mild', 'Moderate', 'Severe', 'Death')),
    description          TEXT    NOT NULL,
    immediate_action     TEXT,
    people_involved      TEXT,
    anonymous            INTEGER NOT NULL DEFAULT 0,
    reported_by          INTEGER REFERENCES users(id),       -- NULL when anonymous
    reported_at          TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    status               TEXT    NOT NULL DEFAULT 'Reported'
                         CHECK (status IN ('Reported', 'Under investigation', 'Closed', 'Rejected')),
    sentinel             INTEGER NOT NULL DEFAULT 0,
    rca_due              TEXT,                               -- sentinel events: 45 days after the report
    investigator_id      INTEGER REFERENCES users(id),
    investigation_at     TEXT,
    contributing_factors TEXT,
    root_cause           TEXT,
    closure_summary      TEXT,
    lessons              TEXT,
    reject_reason        TEXT,
    closed_by            INTEGER REFERENCES users(id),
    closed_at            TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_incidents_status ON incidents(status, reported_at);
CREATE INDEX IF NOT EXISTS idx_incidents_patient ON incidents(patient_id);
CREATE INDEX IF NOT EXISTS idx_incidents_reporter ON incidents(reported_by);
CREATE TABLE IF NOT EXISTS incident_actions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    incident_id INTEGER NOT NULL REFERENCES incidents(id),
    kind        TEXT    NOT NULL CHECK (kind IN ('Corrective', 'Preventive')),
    action      TEXT    NOT NULL,
    owner       TEXT    NOT NULL,
    due_date    TEXT    NOT NULL,
    status      TEXT    NOT NULL DEFAULT 'Open' CHECK (status IN ('Open', 'Done', 'Cancelled')),
    note        TEXT,
    done_by     INTEGER REFERENCES users(id),
    done_at     TEXT,
    created_by  INTEGER REFERENCES users(id),
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_incident_actions_incident ON incident_actions(incident_id);

-- Infection control (plan phase 54b): isolation precautions (one active per patient and type) and the HAI log.
CREATE TABLE IF NOT EXISTS patient_isolations (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id  INTEGER NOT NULL REFERENCES patients(id),
    kind        TEXT    NOT NULL CHECK (kind IN ('Contact', 'Droplet', 'Airborne', 'Contact + Droplet', 'Protective')),
    reason      TEXT    NOT NULL,                      -- organism or reason, e.g. MRSA, suspected TB
    started_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    started_by  INTEGER REFERENCES users(id),
    ended_at    TEXT,
    ended_by    INTEGER REFERENCES users(id),
    end_reason  TEXT
);
CREATE INDEX IF NOT EXISTS idx_patient_isolations_patient ON patient_isolations(patient_id, ended_at);
CREATE UNIQUE INDEX IF NOT EXISTS uq_patient_isolations_active ON patient_isolations(patient_id, kind) WHERE ended_at IS NULL;
CREATE TABLE IF NOT EXISTS hai_cases (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id   INTEGER NOT NULL REFERENCES patients(id),
    admission_id INTEGER NOT NULL REFERENCES admissions(id),
    kind         TEXT    NOT NULL,                     -- CLABSI, CAUTI, VAP, SSI, C. difficile, MRSA bacteraemia, Other
    organism     TEXT,
    onset_date   TEXT    NOT NULL,
    device       TEXT,
    ward         TEXT,                                 -- station · ward at onset (copied)
    notes        TEXT,
    status       TEXT    NOT NULL DEFAULT 'Suspected' CHECK (status IN ('Suspected', 'Confirmed', 'Ruled out')),
    status_note  TEXT,
    reported_by  INTEGER REFERENCES users(id),
    reported_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    confirmed_by INTEGER REFERENCES users(id),
    confirmed_at TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_hai_cases_onset ON hai_cases(onset_date, status);
CREATE INDEX IF NOT EXISTS idx_hai_cases_patient ON hai_cases(patient_id);

-- PDPL (plan phase 56a): the patient privacy notice (versioned, English + Arabic), the purposes data is used for and
-- each patient's record of being informed / consenting per purpose.
CREATE TABLE IF NOT EXISTS privacy_notices (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    version     INTEGER NOT NULL UNIQUE,
    title       TEXT    NOT NULL,
    body        TEXT    NOT NULL,
    body_ar     TEXT,
    active      INTEGER NOT NULL DEFAULT 0,                -- exactly one: the notice given to patients now
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by  INTEGER REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS privacy_purposes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    code        TEXT    NOT NULL UNIQUE,
    name        TEXT    NOT NULL,
    name_ar     TEXT,
    legal_basis TEXT    NOT NULL,                          -- Healthcare provision, Legal obligation, Contract, Consent
    optional    INTEGER NOT NULL DEFAULT 0,                -- 1: needs the patient's consent and may be declined / withdrawn
    sort        INTEGER NOT NULL DEFAULT 0,
    active      INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS patient_privacy_consents (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id      INTEGER NOT NULL REFERENCES patients(id),
    notice_id       INTEGER NOT NULL REFERENCES privacy_notices(id),
    notice_version  INTEGER NOT NULL,                      -- copied
    purpose_id      INTEGER NOT NULL REFERENCES privacy_purposes(id),
    purpose_name    TEXT    NOT NULL,                      -- copied
    decision        TEXT    NOT NULL CHECK (decision IN ('Informed', 'Given', 'Declined')),
    method          TEXT    NOT NULL,                      -- Signed form, Verbal, Electronic
    given_by        TEXT    NOT NULL DEFAULT 'Patient',    -- Patient, Guardian
    guardian_name   TEXT,
    recorded_by     INTEGER REFERENCES users(id),
    recorded_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    withdrawn_at    TEXT,
    withdrawn_by    INTEGER REFERENCES users(id),
    withdraw_reason TEXT,
    superseded_at   TEXT                                   -- a later record for the same purpose replaced it
);
CREATE INDEX IF NOT EXISTS idx_patient_privacy_consents_patient ON patient_privacy_consents(patient_id, purpose_id);

-- PDPL retention (plan phase 56b): how long each kind of data is kept (every rule starts off, placeholder period)
-- and each run of the retention job (dry run or applied).
CREATE TABLE IF NOT EXISTS retention_rules (
    key         TEXT    PRIMARY KEY,                       -- patients, nphies_messages, login_attempts, downtime_files
    period      INTEGER NOT NULL,
    unit        TEXT    NOT NULL CHECK (unit IN ('years', 'days')),
    active      INTEGER NOT NULL DEFAULT 0,
    basis       TEXT,                                      -- the regulation or policy behind the period
    updated_at  TEXT,
    updated_by  INTEGER REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS retention_runs (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    run_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    run_by  INTEGER REFERENCES users(id),
    mode    TEXT    NOT NULL,                              -- Dry run, Applied
    source  TEXT    NOT NULL DEFAULT 'Screen',             -- Screen, CLI
    results TEXT                                           -- JSON {rule: {due, kept}}
);

-- Disaster recovery (phase 57a, hms/dr.py): every recovery bundle made on this (main) server
CREATE TABLE IF NOT EXISTS dr_bundles (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    name        TEXT,                                      -- hms-dr-YYYYMMDD-HHMMSS (NULL when it failed)
    ok          INTEGER NOT NULL DEFAULT 1,
    error       TEXT,
    size_bytes  INTEGER,
    code_commit TEXT,
    source      TEXT    NOT NULL DEFAULT 'Screen',         -- Screen, CLI, Worker
    created_by  INTEGER REFERENCES users(id)
);

-- Off-site copies of recovery bundles (phase 57b, hms/offsite.py): one row per attempt
CREATE TABLE IF NOT EXISTS dr_copies (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    bundle    TEXT    NOT NULL,                            -- hms-dr-YYYYMMDD-HHMMSS
    target    TEXT    NOT NULL,                            -- folder:<path> or s3:<bucket>/<prefix>
    ok        INTEGER NOT NULL,
    error     TEXT,
    bytes     INTEGER,
    copied_at TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS ix_dr_copies_bundle ON dr_copies(bundle, target);

-- Master → Number Series (hms/numbering.py): the look and the next value of every document number
CREATE TABLE IF NOT EXISTS number_series (
    key         TEXT    PRIMARY KEY,                       -- numbering.SERIES
    prefix      TEXT    NOT NULL DEFAULT '',
    date_part   TEXT    NOT NULL DEFAULT '' CHECK (date_part IN ('', 'YY', 'YYYY', 'YYMM', 'YYYYMM')),
    separator   TEXT    NOT NULL DEFAULT '',
    digits      INTEGER NOT NULL DEFAULT 6,
    reset_every TEXT    NOT NULL DEFAULT 'Never' CHECK (reset_every IN ('Never', 'Yearly', 'Monthly')),
    overflow    TEXT    NOT NULL DEFAULT 'Longer' CHECK (overflow IN ('Longer', 'Letter')),  -- after 99999: 100000 or A00001
    next_value  INTEGER,                                   -- NULL: found from the existing numbers at first use
    period      TEXT,                                      -- the year / month next_value belongs to
    updated_at  TEXT
);

-- Background job worker (phase 57b, hms/jobs.py)
CREATE TABLE IF NOT EXISTS scheduled_jobs (
    key           TEXT    PRIMARY KEY,                     -- jobs.JOBS
    active        INTEGER NOT NULL DEFAULT 1,
    every_minutes INTEGER NOT NULL,
    next_run_at   TEXT    NOT NULL,
    last_run_at   TEXT,
    last_ok       INTEGER,
    last_message  TEXT,
    lease_until   TEXT,                                    -- a worker holds the job until then
    lease_by      TEXT
);
CREATE TABLE IF NOT EXISTS job_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job_key     TEXT    NOT NULL,
    started_at  TEXT    NOT NULL,
    finished_at TEXT,
    ok          INTEGER NOT NULL,
    message     TEXT,
    source      TEXT    NOT NULL DEFAULT 'Worker',         -- Worker, Screen
    worker      TEXT
);
CREATE INDEX IF NOT EXISTS ix_job_runs_job_key ON job_runs(job_key);
-- HL7 v2 outbox (phase 57c, hms/hl7.py): one row per message per channel
CREATE TABLE IF NOT EXISTS hl7_messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    channel         TEXT    NOT NULL,                      -- HMS_HL7_CHANNELS name
    event           TEXT    NOT NULL,                      -- A01, A02, A03, A04, A11, A28, A31, O01
    msg_type        TEXT    NOT NULL,                      -- ADT^A01, ORM^O01
    control_id      TEXT    NOT NULL UNIQUE,               -- MSH-10
    patient_id      INTEGER REFERENCES patients(id),
    encounter_id    INTEGER REFERENCES encounters(id),
    admission_id    INTEGER REFERENCES admissions(id),
    payload         TEXT    NOT NULL,
    status          TEXT    NOT NULL DEFAULT 'Pending',    -- Pending, Sent, Error, Failed, Skipped
    attempts        INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT,
    ack_code        TEXT,                                  -- MSA-1
    last_error      TEXT,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    sent_at         TEXT
);
CREATE INDEX IF NOT EXISTS ix_hl7_messages_channel ON hl7_messages(channel, status);
CREATE INDEX IF NOT EXISTS ix_hl7_messages_patient_id ON hl7_messages(patient_id);
CREATE TABLE IF NOT EXISTS job_worker (
    id        INTEGER PRIMARY KEY CHECK (id = 1),
    last_seen TEXT    NOT NULL,
    worker    TEXT
);

-- Blood Bank (phase 58a): ISBT 128 products, conditional questionnaires, blood bag store links,
-- donors, permanent / temporary blocks, donation screening episodes and physical examination.
CREATE TABLE IF NOT EXISTS bb_isbt_products (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    product_code      TEXT    NOT NULL UNIQUE COLLATE NOCASE,  -- ISBT 128 code (E0312, E0154, …)
    name              TEXT    NOT NULL,
    name_ar           TEXT,
    category          TEXT    NOT NULL CHECK (category IN ('Whole Blood', 'Red Cells', 'Plasma', 'Platelets', 'Cryoprecipitate', 'Other')),
    is_whole_blood    INTEGER NOT NULL DEFAULT 0,
    shelf_life_days   INTEGER NOT NULL DEFAULT 35,
    shelf_life_hours  INTEGER NOT NULL DEFAULT 0,
    temp_min          REAL,
    temp_max          REAL,
    default_volume_ml INTEGER,
    service_id        INTEGER REFERENCES services(id),
    sort_order        INTEGER NOT NULL DEFAULT 0,
    active            INTEGER NOT NULL DEFAULT 1,
    created_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by        INTEGER REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS bb_questions (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    isbt_product_id    INTEGER NOT NULL REFERENCES bb_isbt_products(id),
    parent_question_id INTEGER REFERENCES bb_questions(id),  -- NULL = main question; else sub-question
    trigger_answer     TEXT,                                  -- parent answer showing this sub-question
    question_text      TEXT    NOT NULL,
    question_text_ar   TEXT,
    answer_type        TEXT    NOT NULL DEFAULT 'Yes/No' CHECK (answer_type IN ('Yes/No', 'Text', 'Choice')),
    choices            TEXT,                                  -- Choice options separated by |
    deferral_answer    TEXT,                                  -- answer that triggers deferral
    deferral_type      TEXT    NOT NULL DEFAULT 'None' CHECK (deferral_type IN ('None', 'Temporary', 'Permanent')),
    deferral_days      INTEGER,                               -- required when deferral_type = 'Temporary'
    deferral_reason    TEXT,
    required           INTEGER NOT NULL DEFAULT 1,
    sort_order         INTEGER NOT NULL DEFAULT 0,
    active             INTEGER NOT NULL DEFAULT 1,
    created_at         TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by         INTEGER REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS ix_bb_questions_product ON bb_questions(isbt_product_id, sort_order);

CREATE TABLE IF NOT EXISTS bb_bag_types (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    bag_system      TEXT    NOT NULL CHECK (bag_system IN ('Single', 'Double', 'Triple', 'Quadruple', 'Apheresis')),
    item_id         INTEGER NOT NULL REFERENCES drug_items(id),
    isbt_product_id INTEGER NOT NULL REFERENCES bb_isbt_products(id),
    volume_ml       INTEGER NOT NULL DEFAULT 450,
    anticoagulant   TEXT,
    active          INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by      INTEGER REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS bb_donors (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    donor_no         TEXT    NOT NULL UNIQUE,                 -- BBD2026000001
    patient_id       INTEGER REFERENCES patients(id),
    id_type          TEXT    NOT NULL,
    id_number        TEXT    NOT NULL,
    full_name        TEXT    NOT NULL,
    full_name_ar     TEXT,
    gender           TEXT    NOT NULL CHECK (gender IN ('Male', 'Female')),
    date_of_birth    TEXT    NOT NULL,
    phone            TEXT    NOT NULL,
    email            TEXT,
    nationality      TEXT,
    blood_group      TEXT,
    donor_type       TEXT    NOT NULL DEFAULT 'Voluntary' CHECK (donor_type IN ('Voluntary', 'Replacement', 'Directed', 'Autologous')),
    address          TEXT,
    notes            TEXT,
    status           TEXT    NOT NULL DEFAULT 'Eligible' CHECK (status IN ('Eligible', 'Temporary block', 'Permanent block')),
    block_reason     TEXT,
    blocked_until    TEXT,
    blocked_at       TEXT,
    blocked_by       INTEGER REFERENCES users(id),
    last_donation_at TEXT,
    created_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by       INTEGER REFERENCES users(id),
    updated_at       TEXT,
    updated_by       INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_bb_donors_id ON bb_donors(id_type, id_number);
CREATE INDEX IF NOT EXISTS ix_bb_donors_patient_id ON bb_donors(patient_id);

CREATE TABLE IF NOT EXISTS bb_donations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    donation_no     TEXT    NOT NULL UNIQUE,                  -- DON2026000001
    donor_id        INTEGER NOT NULL REFERENCES bb_donors(id),
    isbt_product_id INTEGER NOT NULL REFERENCES bb_isbt_products(id),
    bag_type_id     INTEGER REFERENCES bb_bag_types(id),
    status          TEXT    NOT NULL DEFAULT 'Registered'
                    CHECK (status IN ('Registered', 'Questionnaire sent', 'Questionnaire filled',
                                      'Questionnaire verified', 'Exam passed', 'Deferred', 'Collected', 'Cancelled')),
    deferral_type   TEXT    CHECK (deferral_type IN ('Temporary', 'Permanent')),
    deferral_until  TEXT,
    deferral_reason TEXT,
    cancel_reason   TEXT,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by      INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_bb_donations_donor ON bb_donations(donor_id, status);

CREATE TABLE IF NOT EXISTS bb_donor_blocks (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    donor_id       INTEGER NOT NULL REFERENCES bb_donors(id),
    donation_id    INTEGER REFERENCES bb_donations(id),
    block_type     TEXT    NOT NULL CHECK (block_type IN ('Temporary', 'Permanent')),
    reason         TEXT    NOT NULL,
    blocked_until  TEXT,
    source         TEXT    NOT NULL DEFAULT 'Manual' CHECK (source IN ('Questionnaire', 'Physical exam', 'TTI reactive', 'Manual')),
    active         INTEGER NOT NULL DEFAULT 1,
    blocked_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    blocked_by     INTEGER REFERENCES users(id),
    unblocked_at   TEXT,
    unblocked_by   INTEGER REFERENCES users(id),
    unblock_reason TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_bb_donor_blocks_donor ON bb_donor_blocks(donor_id, active);

CREATE TABLE IF NOT EXISTS bb_questionnaire_links (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    donation_id INTEGER NOT NULL REFERENCES bb_donations(id),
    token       TEXT    NOT NULL UNIQUE,
    expires_at  TEXT    NOT NULL,
    used_at     TEXT,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_bb_eq_links_donation ON bb_questionnaire_links(donation_id);

CREATE TABLE IF NOT EXISTS bb_questionnaires (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    donation_id        INTEGER NOT NULL UNIQUE REFERENCES bb_donations(id),
    donor_id           INTEGER NOT NULL REFERENCES bb_donors(id),
    isbt_product_id    INTEGER NOT NULL REFERENCES bb_isbt_products(id),
    mode               TEXT    NOT NULL CHECK (mode IN ('e-Questionnaire', 'Manual')),
    pdpl_consent       INTEGER NOT NULL DEFAULT 0,
    flagged_block_type TEXT    NOT NULL DEFAULT 'None' CHECK (flagged_block_type IN ('None', 'Temporary', 'Permanent')),
    flagged_days       INTEGER,
    flagged_reasons    TEXT,
    submitted_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    submitted_by       INTEGER REFERENCES users(id),
    status             TEXT    NOT NULL DEFAULT 'Pending verification'
                       CHECK (status IN ('Pending verification', 'Verified', 'Deferred')),
    verified_at        TEXT,
    verified_by        INTEGER REFERENCES users(id),
    verification_note  TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS bb_questionnaire_answers (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    questionnaire_id   INTEGER NOT NULL REFERENCES bb_questionnaires(id),
    question_id        INTEGER NOT NULL REFERENCES bb_questions(id),
    question_text      TEXT    NOT NULL,
    answer             TEXT,
    triggered_deferral TEXT    NOT NULL DEFAULT 'None' CHECK (triggered_deferral IN ('None', 'Temporary', 'Permanent')),
    deferral_days      INTEGER,
    deferral_reason    TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_bb_q_answers_qid ON bb_questionnaire_answers(questionnaire_id);

CREATE TABLE IF NOT EXISTS bb_physical_exams (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    donation_id     INTEGER NOT NULL UNIQUE REFERENCES bb_donations(id),
    donor_id        INTEGER NOT NULL REFERENCES bb_donors(id),
    bp_systolic     INTEGER NOT NULL,
    bp_diastolic    INTEGER NOT NULL,
    pulse           INTEGER NOT NULL,
    temperature     REAL    NOT NULL,
    weight_kg       REAL    NOT NULL,
    hemoglobin      REAL    NOT NULL,
    hematocrit      REAL,
    arm_inspection  TEXT    NOT NULL DEFAULT 'Clear' CHECK (arm_inspection IN ('Clear', 'Lesions', 'Scars')),
    notes           TEXT,
    result          TEXT    NOT NULL CHECK (result IN ('Fit', 'Deferred')),
    deferral_type   TEXT    CHECK (deferral_type IN ('Temporary', 'Permanent')),
    deferral_days   INTEGER,
    deferral_reason TEXT,
    examined_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    examined_by     INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);

-- Blood Bank (phase 58b): settings (ISBT 128 facility number), collection with the donation identification number (DIN),
-- and blood units / components (quarantine → release → stock; 58c reserves, issues and transfuses them).
CREATE TABLE IF NOT EXISTS bb_settings (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    facility_code TEXT    NOT NULL DEFAULT 'W0000',   -- ISBT 128 FIN assigned by ICCBBA (placeholder until entered)
    updated_at    TEXT,
    updated_by    INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS bb_collections (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    donation_id    INTEGER NOT NULL UNIQUE REFERENCES bb_donations(id),
    donor_id       INTEGER NOT NULL REFERENCES bb_donors(id),
    din            TEXT    NOT NULL UNIQUE,                  -- FIN (5) + year (2) + sequence (6)
    bag_type_id    INTEGER NOT NULL REFERENCES bb_bag_types(id),
    store_id       INTEGER NOT NULL REFERENCES inv_stores(id),
    bag_batch_id   INTEGER REFERENCES stock_batches(id),
    bag_batch_no   TEXT,
    started_at     TEXT    NOT NULL,
    ended_at       TEXT    NOT NULL,
    volume_ml      INTEGER NOT NULL,
    outcome        TEXT    NOT NULL CHECK (outcome IN ('Complete', 'Incomplete', 'Failed')),
    reaction       TEXT    NOT NULL DEFAULT 'None' CHECK (reaction IN ('None', 'Mild', 'Moderate', 'Severe')),
    reaction_note  TEXT,
    note           TEXT,
    collected_by   INTEGER REFERENCES users(id),
    created_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    abo_group      TEXT    CHECK (abo_group IN ('A', 'B', 'AB', 'O')),   -- confirmed grouping (58b-2)
    rh_d           TEXT    CHECK (rh_d IN ('Positive', 'Negative')),
    grouping_note  TEXT,
    grouped_at     TEXT,
    grouped_by     INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_bb_collections_donor ON bb_collections(donor_id);

CREATE TABLE IF NOT EXISTS bb_units (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    unit_no         TEXT    NOT NULL UNIQUE,                 -- DIN + ISBT product code
    din             TEXT    NOT NULL,
    collection_id   INTEGER NOT NULL REFERENCES bb_collections(id),
    donation_id     INTEGER NOT NULL REFERENCES bb_donations(id),
    parent_unit_id  INTEGER REFERENCES bb_units(id),
    isbt_product_id INTEGER NOT NULL REFERENCES bb_isbt_products(id),
    product_code    TEXT    NOT NULL,
    product_name    TEXT    NOT NULL,
    volume_ml       INTEGER,
    abo_group       TEXT,
    rh_d            TEXT,
    collected_at    TEXT    NOT NULL,
    expires_at      TEXT    NOT NULL,
    status          TEXT    NOT NULL DEFAULT 'Quarantine'
                    CHECK (status IN ('Quarantine', 'Available', 'Processed', 'Discarded',
                                      'Reserved', 'Issued', 'Transfused', 'Returned')),
    released_at     TEXT,
    released_by     INTEGER REFERENCES users(id),
    discarded_at    TEXT,
    discarded_by    INTEGER REFERENCES users(id),
    discard_reason  TEXT,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by      INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_bb_units_collection_id ON bb_units(collection_id);
CREATE INDEX IF NOT EXISTS ix_bb_units_status ON bb_units(status, isbt_product_id);

-- Blood Bank (phase 58b-2): infection (TTI) screening tests, results per attempt with the reactive decision
-- (block the donor / repeat the test), and two-person manual release from quarantine before testing is complete.
CREATE TABLE IF NOT EXISTS bb_tti_tests (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    code       TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    name       TEXT    NOT NULL,
    name_ar    TEXT,
    method     TEXT,
    sort_order INTEGER NOT NULL DEFAULT 0,
    active     INTEGER NOT NULL DEFAULT 1,
    created_at TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by INTEGER REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS bb_donation_tests (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    donation_id   INTEGER NOT NULL REFERENCES bb_donations(id),
    collection_id INTEGER NOT NULL REFERENCES bb_collections(id),
    test_id       INTEGER NOT NULL REFERENCES bb_tti_tests(id),
    test_code     TEXT    NOT NULL,
    test_name     TEXT    NOT NULL,
    result        TEXT    NOT NULL CHECK (result IN ('Non-reactive', 'Reactive', 'Indeterminate')),
    attempt       INTEGER NOT NULL DEFAULT 1,
    entered_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    entered_by    INTEGER REFERENCES users(id),
    decision      TEXT    CHECK (decision IN ('Block', 'Repeat')),
    decision_note TEXT,
    decided_at    TEXT,
    decided_by    INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (collection_id, test_id, attempt)
);
CREATE INDEX IF NOT EXISTS ix_bb_donation_tests_donation_id ON bb_donation_tests(donation_id);

CREATE TABLE IF NOT EXISTS bb_manual_releases (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    collection_id INTEGER NOT NULL REFERENCES bb_collections(id),
    reason        TEXT    NOT NULL,
    status        TEXT    NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending', 'Verified', 'Rejected', 'Withdrawn')),
    requested_by  INTEGER NOT NULL REFERENCES users(id),
    requested_at  TEXT    NOT NULL,
    verified_by   INTEGER REFERENCES users(id),
    verified_at   TEXT,
    verify_note   TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_bb_manual_releases_collection_id ON bb_manual_releases(collection_id);

-- Blood Bank (phase 58c): blood requests for patients, the patient's sample (group, antibody screen) and
-- cross-matches reserving units; issue, bedside check and transfusion follow in 58c-2.
CREATE TABLE IF NOT EXISTS bb_requests (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    request_no        TEXT    NOT NULL UNIQUE,                 -- BRQ2026000001
    patient_id        INTEGER NOT NULL REFERENCES patients(id),
    encounter_id      INTEGER REFERENCES encounters(id),
    ot_request_id     INTEGER REFERENCES ot_requests(id),
    doctor_id         INTEGER REFERENCES doctors(id),
    priority          TEXT    NOT NULL DEFAULT 'Routine' CHECK (priority IN ('Routine', 'Urgent', 'Emergency')),
    indication        TEXT    NOT NULL,
    hb                REAL,
    required_by       TEXT,
    consent_confirmed INTEGER NOT NULL DEFAULT 0,
    status            TEXT    NOT NULL DEFAULT 'Open' CHECK (status IN ('Open', 'Completed', 'Cancelled')),
    cancel_reason     TEXT,
    closed_at         TEXT,
    closed_by         INTEGER REFERENCES users(id),
    created_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by        INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_bb_requests_patient_id ON bb_requests(patient_id);
CREATE INDEX IF NOT EXISTS ix_bb_requests_status ON bb_requests(status, created_at);

CREATE TABLE IF NOT EXISTS bb_request_items (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL REFERENCES bb_requests(id),
    category   TEXT    NOT NULL CHECK (category IN ('Whole Blood', 'Red Cells', 'Plasma', 'Platelets', 'Cryoprecipitate')),
    units      INTEGER NOT NULL,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_bb_request_items_request_id ON bb_request_items(request_id);

CREATE TABLE IF NOT EXISTS bb_patient_samples (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    sample_no       TEXT    NOT NULL UNIQUE,                   -- BBS2026000001
    patient_id      INTEGER NOT NULL REFERENCES patients(id),
    request_id      INTEGER NOT NULL REFERENCES bb_requests(id),
    taken_at        TEXT    NOT NULL,
    taken_by_name   TEXT    NOT NULL,
    received_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    received_by     INTEGER REFERENCES users(id),
    abo_group       TEXT    CHECK (abo_group IN ('A', 'B', 'AB', 'O')),
    rh_d            TEXT    CHECK (rh_d IN ('Positive', 'Negative')),
    antibody_screen TEXT    CHECK (antibody_screen IN ('Negative', 'Positive')),
    status          TEXT    NOT NULL DEFAULT 'Received' CHECK (status IN ('Received', 'Entered', 'Authorised', 'Returned', 'Rejected')),
    entered_by      INTEGER REFERENCES users(id),
    entered_at      TEXT,
    authorised_by   INTEGER REFERENCES users(id),
    authorised_at   TEXT,
    note            TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_bb_patient_samples_patient_id ON bb_patient_samples(patient_id);
CREATE INDEX IF NOT EXISTS ix_bb_patient_samples_request_id ON bb_patient_samples(request_id);

CREATE TABLE IF NOT EXISTS bb_crossmatches (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id    INTEGER NOT NULL REFERENCES bb_requests(id),
    sample_id     INTEGER NOT NULL REFERENCES bb_patient_samples(id),
    unit_id       INTEGER NOT NULL REFERENCES bb_units(id),
    method        TEXT    CHECK (method IN ('Immediate spin', 'IAT', 'Electronic')),
    result        TEXT    CHECK (result IN ('Compatible', 'Incompatible')),
    status        TEXT    NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending', 'Entered', 'Authorised', 'Cancelled')),
    selected_by   INTEGER REFERENCES users(id),
    selected_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    entered_by    INTEGER REFERENCES users(id),
    entered_at    TEXT,
    authorised_by INTEGER REFERENCES users(id),
    authorised_at TEXT,
    note          TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_bb_crossmatches_request_id ON bb_crossmatches(request_id);
CREATE INDEX IF NOT EXISTS ix_bb_crossmatches_unit_id ON bb_crossmatches(unit_id);

-- Blood Bank (phase 58c-2): issue to the ward, bedside two-person check, transfusion monitoring, reactions, returns.
CREATE TABLE IF NOT EXISTS bb_issues (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    issue_no          TEXT    NOT NULL UNIQUE,                 -- BIS2026000001
    request_id        INTEGER NOT NULL REFERENCES bb_requests(id),
    unit_id           INTEGER NOT NULL REFERENCES bb_units(id),
    crossmatch_id     INTEGER REFERENCES bb_crossmatches(id),  -- NULL: emergency issue without cross-match
    patient_id        INTEGER NOT NULL REFERENCES patients(id),
    encounter_id      INTEGER REFERENCES encounters(id),
    emergency         INTEGER NOT NULL DEFAULT 0,
    emergency_reason  TEXT,
    untested_ack      INTEGER NOT NULL DEFAULT 0,
    received_by_name  TEXT    NOT NULL,
    issued_at         TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    issued_by         INTEGER REFERENCES users(id),
    order_id          INTEGER REFERENCES service_orders(id),
    charge_note       TEXT,
    status            TEXT    NOT NULL DEFAULT 'Issued'
                      CHECK (status IN ('Issued', 'In progress', 'Completed', 'Stopped', 'Returned')),
    returned_at       TEXT,
    returned_by       INTEGER REFERENCES users(id),
    return_reason     TEXT,
    returned_to_stock INTEGER,
    checked_at        TEXT,
    checked_by        INTEGER REFERENCES users(id),
    second_checker_id INTEGER REFERENCES users(id),
    started_at        TEXT,
    started_by        INTEGER REFERENCES users(id),
    ended_at          TEXT,
    ended_by          INTEGER REFERENCES users(id),
    volume_ml         INTEGER,
    over_time         INTEGER NOT NULL DEFAULT 0,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_bb_issues_request_id ON bb_issues(request_id);
CREATE INDEX IF NOT EXISTS ix_bb_issues_patient_id ON bb_issues(patient_id);
CREATE INDEX IF NOT EXISTS ix_bb_issues_status ON bb_issues(status, issued_at);

CREATE TABLE IF NOT EXISTS bb_transfusion_vitals (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    issue_id     INTEGER NOT NULL REFERENCES bb_issues(id),
    stage        TEXT    NOT NULL CHECK (stage IN ('Pre', '15 min', 'During', 'Post')),
    temperature  REAL,
    pulse        INTEGER,
    bp_systolic  INTEGER,
    bp_diastolic INTEGER,
    resp_rate    INTEGER,
    spo2         INTEGER,
    recorded_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    recorded_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_bb_transfusion_vitals_issue_id ON bb_transfusion_vitals(issue_id);

CREATE TABLE IF NOT EXISTS bb_reactions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    issue_id      INTEGER NOT NULL REFERENCES bb_issues(id),
    patient_id    INTEGER NOT NULL REFERENCES patients(id),
    reaction_type TEXT    NOT NULL,
    severity      TEXT    NOT NULL CHECK (severity IN ('Mild', 'Moderate', 'Severe', 'Life-threatening')),
    symptoms      TEXT    NOT NULL,
    actions       TEXT,
    reported_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    reported_by   INTEGER REFERENCES users(id),
    status        TEXT    NOT NULL DEFAULT 'Open' CHECK (status IN ('Open', 'Closed')),
    investigation TEXT,
    outcome       TEXT,
    closed_at     TEXT,
    closed_by     INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_bb_reactions_issue_id ON bb_reactions(issue_id);
CREATE INDEX IF NOT EXISTS ix_bb_reactions_patient_id ON bb_reactions(patient_id);

CREATE TABLE IF NOT EXISTS bb_bedside_logs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    issue_id     INTEGER NOT NULL REFERENCES bb_issues(id),
    user_id      INTEGER REFERENCES users(id),
    scanned_mrn  TEXT,
    scanned_unit TEXT,
    result       TEXT    NOT NULL,
    at           TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_bb_bedside_logs_issue_id ON bb_bedside_logs(issue_id);

-- CSSD (phase 59a): instrument sets, machines, packaging; set copies moving dirty → washed → packed → sterilized →
-- released → issued → used; sterilization loads with their monitoring; every step logged per copy.
CREATE TABLE IF NOT EXISTS cssd_packaging (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    shelf_life_days INTEGER NOT NULL DEFAULT 30,
    item_id         INTEGER REFERENCES drug_items(id),  -- pouch / wrap / filter taken from the CSSD sub-store per pack
    item_qty        INTEGER NOT NULL DEFAULT 1,
    active          INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS cssd_sets (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    code          TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    name          TEXT    NOT NULL,
    name_ar       TEXT,
    department_id INTEGER REFERENCES departments(id),
    packaging_id  INTEGER REFERENCES cssd_packaging(id),
    implant       INTEGER NOT NULL DEFAULT 0,          -- contains implants: the load waits for a negative BI
    notes         TEXT,
    active        INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by    INTEGER REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS cssd_set_items (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    set_id  INTEGER NOT NULL REFERENCES cssd_sets(id),
    name    TEXT    NOT NULL,
    qty     INTEGER NOT NULL DEFAULT 1,
    item_id INTEGER REFERENCES drug_items(id),          -- the instrument in Item Master (CSSD sub-store)
    sort    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_cssd_set_items_set_id ON cssd_set_items(set_id);

-- Where packs are sent: OT theatres, OPD clinics, procedure rooms, wards, ER … (seeded from those masters)
CREATE TABLE IF NOT EXISTS cssd_locations (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    kind          TEXT    NOT NULL CHECK (kind IN ('OT theatre', 'OPD clinic', 'Procedure room', 'Ward', 'ER', 'Dental',
                                                   'Other')),
    department_id INTEGER REFERENCES departments(id),
    theatre_id    INTEGER REFERENCES ot_theatres(id),
    clinic_id     INTEGER REFERENCES clinics(id),
    station_id    INTEGER REFERENCES ip_stations(id),
    active        INTEGER NOT NULL DEFAULT 1,
    facility_id INTEGER NOT NULL DEFAULT 1
);

-- Sets a surgery / procedure service needs (pick list when issuing for a case)
CREATE TABLE IF NOT EXISTS cssd_service_sets (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    service_id INTEGER NOT NULL REFERENCES services(id),
    set_id     INTEGER NOT NULL REFERENCES cssd_sets(id),
    qty        INTEGER NOT NULL DEFAULT 1,
    UNIQUE (service_id, set_id)
);
CREATE INDEX IF NOT EXISTS ix_cssd_service_sets_set_id ON cssd_service_sets(set_id);

CREATE TABLE IF NOT EXISTS cssd_machines (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    name     TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    kind     TEXT    NOT NULL CHECK (kind IN ('Steam', 'ETO', 'Plasma', 'Washer-disinfector', 'Ultrasonic', 'Sealer')),
    programs TEXT,                                     -- e.g. "134 °C 4 min|121 °C 20 min" (separated by |)
    bi_item_id INTEGER REFERENCES drug_items(id),      -- biological indicator taken from the CSSD sub-store per load
    location TEXT,
    active   INTEGER NOT NULL DEFAULT 1,
    facility_id INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS cssd_copies (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    barcode    TEXT    NOT NULL UNIQUE,                -- set code + "-" + copy number, e.g. LAP-MAJ-03
    set_id     INTEGER NOT NULL REFERENCES cssd_sets(id),
    status     TEXT    NOT NULL DEFAULT 'Dirty'
               CHECK (status IN ('Dirty', 'Washed', 'Packed', 'In load', 'Quarantine', 'Sterile', 'Issued', 'Retired')),
    pack_id    INTEGER,                                -- current pack (cssd_packs.id) while packed / sterile / issued
    last_wash_id INTEGER,                              -- the passed wash cycle before packing (cssd_washes.id)
    location   TEXT,
    updated_at TEXT,
    created_at TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_cssd_copies_set_id ON cssd_copies(set_id);
CREATE INDEX IF NOT EXISTS ix_cssd_copies_status ON cssd_copies(status);

CREATE TABLE IF NOT EXISTS cssd_washes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    machine_id  INTEGER NOT NULL REFERENCES cssd_machines(id),
    cycle_no    TEXT    NOT NULL,
    result      TEXT    NOT NULL CHECK (result IN ('Pass', 'Fail')),
    note        TEXT,
    done_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    done_by     INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS cssd_loads (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    load_no          TEXT    NOT NULL UNIQUE,          -- LD2026000001
    machine_id       INTEGER NOT NULL REFERENCES cssd_machines(id),
    program          TEXT,
    cycle_no         TEXT    NOT NULL,
    implant          INTEGER NOT NULL DEFAULT 0,
    bi_used          INTEGER NOT NULL DEFAULT 0,
    bi_lot           TEXT,
    store_id         INTEGER REFERENCES inv_stores(id),
    status           TEXT    NOT NULL DEFAULT 'Running'
                     CHECK (status IN ('Running', 'Released', 'Quarantine', 'Failed', 'Recalled')),
    physical_ok      INTEGER,
    external_ci_ok   INTEGER,
    internal_ci_ok   INTEGER,
    pcd_ok           INTEGER,
    bi_result        TEXT    CHECK (bi_result IN ('Pending', 'Negative', 'Positive')),
    bi_read_at       TEXT,
    bi_read_by       INTEGER REFERENCES users(id),
    result_note      TEXT,
    started_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    started_by       INTEGER REFERENCES users(id),
    checked_at       TEXT,
    checked_by       INTEGER REFERENCES users(id),
    released_at      TEXT,
    released_by      INTEGER REFERENCES users(id),
    early_release    INTEGER NOT NULL DEFAULT 0,
    early_reason     TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_cssd_loads_machine ON cssd_loads(machine_id, started_at);

CREATE TABLE IF NOT EXISTS cssd_packs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    pack_no       TEXT    NOT NULL UNIQUE,             -- PK2026000001
    copy_id       INTEGER NOT NULL REFERENCES cssd_copies(id),
    set_id        INTEGER NOT NULL REFERENCES cssd_sets(id),
    wash_id       INTEGER REFERENCES cssd_washes(id),
    packaging_id  INTEGER REFERENCES cssd_packaging(id),
    store_id      INTEGER REFERENCES inv_stores(id),   -- CSSD sub-store the packaging was taken from
    count_ok      INTEGER NOT NULL DEFAULT 1,
    count_note    TEXT,
    packed_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    packed_by     INTEGER REFERENCES users(id),
    checked_by    INTEGER REFERENCES users(id),        -- second person checking the count (CBAHI)
    load_id       INTEGER REFERENCES cssd_loads(id),
    sterilized_at TEXT,
    expires_at    TEXT,
    status        TEXT    NOT NULL DEFAULT 'Packed'
                  CHECK (status IN ('Packed', 'In load', 'Quarantine', 'Sterile', 'Failed', 'Issued', 'Used', 'Expired',
                                    'Recalled', 'Returned unused')),
    issued_to     INTEGER REFERENCES departments(id),
    location_id   INTEGER REFERENCES cssd_locations(id),
    ot_request_id INTEGER REFERENCES ot_requests(id),   -- issued for this surgery (patient known at issue)
    service_order_id INTEGER REFERENCES service_orders(id),  -- issued for this procedure order
    issued_at     TEXT,
    issued_by     INTEGER REFERENCES users(id),
    received_by_name TEXT,
    used_at       TEXT,
    used_by       INTEGER REFERENCES users(id),
    patient_id    INTEGER REFERENCES patients(id),
    encounter_id  INTEGER REFERENCES encounters(id),
    ot_case_id    INTEGER REFERENCES ot_cases(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_cssd_packs_copy_id ON cssd_packs(copy_id);
CREATE INDEX IF NOT EXISTS ix_cssd_packs_load_id ON cssd_packs(load_id);
CREATE INDEX IF NOT EXISTS ix_cssd_packs_patient_id ON cssd_packs(patient_id);
CREATE INDEX IF NOT EXISTS ix_cssd_packs_status ON cssd_packs(status);
CREATE INDEX IF NOT EXISTS ix_cssd_packs_ot_request_id ON cssd_packs(ot_request_id);
CREATE INDEX IF NOT EXISTS ix_cssd_packs_service_order_id ON cssd_packs(service_order_id);

CREATE TABLE IF NOT EXISTS cssd_events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    copy_id       INTEGER NOT NULL REFERENCES cssd_copies(id),
    pack_id       INTEGER REFERENCES cssd_packs(id),
    event         TEXT    NOT NULL,
    department_id INTEGER REFERENCES departments(id),
    note          TEXT,
    at            TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    by_user       INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_cssd_events_copy_id ON cssd_events(copy_id);

-- CSSD 59b-1: set composition versions, receipts, per-instrument inspection, checklist master
CREATE TABLE IF NOT EXISTS cssd_set_versions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    set_id     INTEGER NOT NULL REFERENCES cssd_sets(id),
    version_no INTEGER NOT NULL,
    items_json TEXT    NOT NULL,                       -- [{"name", "qty", "item_id"}] as standard composition
    note       TEXT,
    created_at TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by INTEGER REFERENCES users(id),
    UNIQUE (set_id, version_no)
);

CREATE TABLE IF NOT EXISTS cssd_receipts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_no    TEXT    NOT NULL UNIQUE,             -- CSR2026000001
    department_id INTEGER REFERENCES departments(id),
    location_id   INTEGER REFERENCES cssd_locations(id),
    note          TEXT,
    received_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    received_by   INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS cssd_receipt_lines (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_id INTEGER NOT NULL REFERENCES cssd_receipts(id),
    copy_id    INTEGER NOT NULL REFERENCES cssd_copies(id),
    pack_id    INTEGER REFERENCES cssd_packs(id),
    pack_outcome TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1                                  -- Used / Returned unused (the pack's status when received)
);
CREATE INDEX IF NOT EXISTS ix_cssd_receipt_lines_receipt_id ON cssd_receipt_lines(receipt_id);
CREATE INDEX IF NOT EXISTS ix_cssd_receipt_lines_copy_id ON cssd_receipt_lines(copy_id);

CREATE TABLE IF NOT EXISTS cssd_inspections (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    copy_id      INTEGER NOT NULL REFERENCES cssd_copies(id),
    version_id   INTEGER REFERENCES cssd_set_versions(id),
    wash_id      INTEGER REFERENCES cssd_washes(id),
    result       TEXT    NOT NULL CHECK (result IN ('Complete', 'Discrepancy')),
    dry          INTEGER NOT NULL DEFAULT 1,
    note         TEXT,
    inspected_at TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    inspected_by INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_cssd_inspections_copy_id ON cssd_inspections(copy_id);

CREATE TABLE IF NOT EXISTS cssd_inspection_lines (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    inspection_id INTEGER NOT NULL REFERENCES cssd_inspections(id),
    name          TEXT    NOT NULL,
    item_id       INTEGER REFERENCES drug_items(id),
    expected      INTEGER NOT NULL,
    found         INTEGER NOT NULL,
    damaged       INTEGER NOT NULL DEFAULT 0,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_cssd_inspection_lines_inspection_id ON cssd_inspection_lines(inspection_id);

CREATE TABLE IF NOT EXISTS cssd_checklist_items (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    stage  TEXT    NOT NULL CHECK (stage IN ('Inspection', 'Packing')),
    text   TEXT    NOT NULL,
    sort   INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1
);

-- CSSD 59b-2: machine QC log (Bowie-Dick daily gate, leak / soil / foil / seal tests) and instrument repairs
CREATE TABLE IF NOT EXISTS cssd_qc_tests (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    machine_id INTEGER NOT NULL REFERENCES cssd_machines(id),
    test       TEXT    NOT NULL CHECK (test IN ('Bowie-Dick', 'Leak test', 'Soil test', 'Foil test', 'Seal check')),
    result     TEXT    NOT NULL CHECK (result IN ('Pass', 'Fail')),
    cycle_no   TEXT,
    lot        TEXT,
    note       TEXT,
    done_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    done_by    INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_cssd_qc_tests_machine ON cssd_qc_tests(machine_id, test, done_at);

CREATE TABLE IF NOT EXISTS cssd_repairs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    set_id        INTEGER NOT NULL REFERENCES cssd_sets(id),
    copy_id       INTEGER REFERENCES cssd_copies(id),
    inspection_id INTEGER REFERENCES cssd_inspections(id),
    instrument    TEXT    NOT NULL,
    item_id       INTEGER REFERENCES drug_items(id),
    qty           INTEGER NOT NULL DEFAULT 1,
    reason        TEXT    NOT NULL CHECK (reason IN ('Damaged', 'Missing')),
    status        TEXT    NOT NULL DEFAULT 'Open'
                  CHECK (status IN ('Open', 'Sent for repair', 'Repaired', 'Replaced', 'Condemned', 'Found')),
    vendor        TEXT,
    note          TEXT,
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by    INTEGER REFERENCES users(id),
    updated_at    TEXT,
    updated_by    INTEGER REFERENCES users(id),
    closed_at     TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);

-- CSSD 59c-1: sterile store bins (rack / shelf / bin); packs carry bin_id and a surgery reservation (EXTRA_COLUMNS)
CREATE TABLE IF NOT EXISTS cssd_bins (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    code       TEXT    NOT NULL UNIQUE COLLATE NOCASE,   -- scanned at put-away, e.g. R1-S2-B03
    rack       TEXT    NOT NULL,
    shelf      TEXT,
    bin        TEXT,
    note       TEXT,
    active     INTEGER NOT NULL DEFAULT 1,
    created_at TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);

-- CSSD 59c-2: department requests for sets (packs issued for one carry cssd_packs.request_id; ack_at / ack_by when the
-- destination confirms receipt)
CREATE TABLE IF NOT EXISTS cssd_requests (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    request_no    TEXT    NOT NULL UNIQUE,              -- CRQ2026000001
    location_id   INTEGER NOT NULL REFERENCES cssd_locations(id),
    department_id INTEGER REFERENCES departments(id),
    priority      TEXT    NOT NULL DEFAULT 'Routine' CHECK (priority IN ('Routine', 'Urgent')),
    needed_by     TEXT,
    note          TEXT,
    status        TEXT    NOT NULL DEFAULT 'Requested'
                  CHECK (status IN ('Requested', 'Approved', 'Partly issued', 'Issued', 'Received', 'Rejected', 'Cancelled')),
    requested_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    requested_by  INTEGER REFERENCES users(id),
    decided_at    TEXT,
    decided_by    INTEGER REFERENCES users(id),
    reject_reason TEXT,
    received_at   TEXT,
    received_by   INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_cssd_requests_status ON cssd_requests(status);

CREATE TABLE IF NOT EXISTS cssd_request_lines (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL REFERENCES cssd_requests(id),
    set_id     INTEGER NOT NULL REFERENCES cssd_sets(id),
    qty        INTEGER NOT NULL DEFAULT 1,
    issued_qty INTEGER NOT NULL DEFAULT 0,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_cssd_request_lines_request_id ON cssd_request_lines(request_id);

-- CSSD 59c-3: loaner (vendor) sets – a temporary set (cssd_sets.vendor_id) and copy run the normal cycle
CREATE TABLE IF NOT EXISTS cssd_loaners (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    loaner_no       TEXT    NOT NULL UNIQUE,            -- LN2026000001 (also the temporary set's code)
    vendor_id       INTEGER NOT NULL REFERENCES vendors(id),
    ot_request_id   INTEGER REFERENCES ot_requests(id),
    set_id          INTEGER NOT NULL REFERENCES cssd_sets(id),
    copy_id         INTEGER NOT NULL REFERENCES cssd_copies(id),
    name            TEXT    NOT NULL,
    implant         INTEGER NOT NULL DEFAULT 1,
    due_back        TEXT,
    note            TEXT,
    status          TEXT    NOT NULL DEFAULT 'Received' CHECK (status IN ('Received', 'Returned')),
    received_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    received_by     INTEGER REFERENCES users(id),
    checked_by      INTEGER REFERENCES users(id),     -- second person counting the instruments on receipt
    returned_at     TEXT,
    returned_by     INTEGER REFERENCES users(id),
    return_count_ok INTEGER,
    return_note     TEXT,
    collected_by    TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_cssd_loaners_ot_request_id ON cssd_loaners(ot_request_id);

-- CSSD 59d-1: non-conformances (each opens a Quality incident) and load recalls with their notices
CREATE TABLE IF NOT EXISTS cssd_nonconformances (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    nc_no            TEXT    NOT NULL UNIQUE,           -- NC2026000001
    kind             TEXT    NOT NULL CHECK (kind IN ('Wet pack', 'Torn or damaged packaging', 'Indicator not changed',
                                                      'Failed load', 'Positive BI', 'Missing or wrong instrument',
                                                      'Soiled after cleaning', 'Expired pack issued', 'Other')),
    description      TEXT    NOT NULL,
    immediate_action TEXT,
    load_id          INTEGER REFERENCES cssd_loads(id),
    pack_id          INTEGER REFERENCES cssd_packs(id),
    copy_id          INTEGER REFERENCES cssd_copies(id),
    recall_id        INTEGER,                           -- cssd_recalls(id) when raised by a recall
    patient_id       INTEGER REFERENCES patients(id),
    incident_id      INTEGER NOT NULL REFERENCES incidents(id),
    raised_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    raised_by        INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_cssd_nonconformances_incident_id ON cssd_nonconformances(incident_id);
CREATE INDEX IF NOT EXISTS ix_cssd_nonconformances_patient_id ON cssd_nonconformances(patient_id);

CREATE TABLE IF NOT EXISTS cssd_recalls (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    recall_no      TEXT    NOT NULL UNIQUE,             -- RC2026000001
    load_id        INTEGER NOT NULL UNIQUE REFERENCES cssd_loads(id),
    reason         TEXT    NOT NULL,
    source_load_id INTEGER REFERENCES cssd_loads(id),   -- recalled because of another load's positive BI
    status         TEXT    NOT NULL DEFAULT 'Open' CHECK (status IN ('Open', 'Closed')),
    nc_id          INTEGER REFERENCES cssd_nonconformances(id),
    opened_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    opened_by      INTEGER REFERENCES users(id),
    close_note     TEXT,
    closed_at      TEXT,
    closed_by      INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS cssd_recall_notices (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    recall_id   INTEGER NOT NULL REFERENCES cssd_recalls(id),
    pack_id     INTEGER REFERENCES cssd_packs(id),
    patient_id  INTEGER REFERENCES patients(id),
    kind        TEXT    NOT NULL CHECK (kind IN ('Treating doctor', 'Infection control')),
    notify_whom TEXT,
    notified_to TEXT,
    note        TEXT,
    notified_at TEXT,
    notified_by INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_cssd_recall_notices_recall_id ON cssd_recall_notices(recall_id);
CREATE INDEX IF NOT EXISTS ix_cssd_recall_notices_patient_id ON cssd_recall_notices(patient_id);

-- CSSD 59d-2: how many sterile packs of a set each location keeps (shortfall → set request)
CREATE TABLE IF NOT EXISTS cssd_par_levels (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    location_id INTEGER NOT NULL REFERENCES cssd_locations(id),
    set_id      INTEGER NOT NULL REFERENCES cssd_sets(id),
    qty         INTEGER NOT NULL DEFAULT 1,
    updated_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (location_id, set_id)
);
CREATE INDEX IF NOT EXISTS ix_cssd_par_levels_set_id ON cssd_par_levels(set_id);

-- Implants placed in a patient (GS1 / UDI from the package), recorded on the OT case (SFDA traceability)
CREATE TABLE IF NOT EXISTS ot_implant_uses (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id     INTEGER NOT NULL REFERENCES ot_requests(id),
    ot_case_id     INTEGER REFERENCES ot_cases(id),
    patient_id     INTEGER NOT NULL REFERENCES patients(id),
    encounter_id   INTEGER REFERENCES encounters(id),
    item_id        INTEGER REFERENCES drug_items(id),
    description    TEXT    NOT NULL,
    gtin           TEXT,
    lot            TEXT,
    serial         TEXT,
    expiry         TEXT,
    sfda_code      TEXT,                             -- SFDA device registration (MDNR) from Item Master
    qty            INTEGER NOT NULL DEFAULT 1,
    site           TEXT,
    udi_raw        TEXT,
    loaner_id      INTEGER REFERENCES cssd_loaners(id),
    charge_item_id INTEGER REFERENCES ot_charge_items(id),
    recorded_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    recorded_by    INTEGER REFERENCES users(id),
    removed_at     TEXT,                             -- entered in error (kept, with the reason)
    removed_by     INTEGER REFERENCES users(id),
    removed_reason TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ot_implant_uses_request_id ON ot_implant_uses(request_id);
CREATE INDEX IF NOT EXISTS ix_ot_implant_uses_patient_id ON ot_implant_uses(patient_id);
CREATE INDEX IF NOT EXISTS ix_ot_implant_uses_gtin ON ot_implant_uses(gtin);
CREATE INDEX IF NOT EXISTS ix_cssd_repairs_copy_id ON cssd_repairs(copy_id);
CREATE INDEX IF NOT EXISTS ix_cssd_repairs_status ON cssd_repairs(status);



-- M1: Obstetrics (ANC) — pregnancy episodes and antenatal visits
CREATE TABLE IF NOT EXISTS ob_pregnancies (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id      INTEGER NOT NULL REFERENCES patients(id),
    status          TEXT    NOT NULL DEFAULT 'Active' CHECK (status IN ('Active', 'Closed')),
    lmp_date        TEXT,
    edd_date        TEXT,
    gravida         INTEGER,
    para            INTEGER,
    abortus         INTEGER,
    living          INTEGER,
    notes           TEXT,
    closed_reason   TEXT,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by      INTEGER REFERENCES users(id),
    closed_at       TEXT,
    closed_by       INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ob_pregnancies_patient_id ON ob_pregnancies(patient_id);
CREATE INDEX IF NOT EXISTS ix_ob_pregnancies_status ON ob_pregnancies(status);

CREATE TABLE IF NOT EXISTS ob_anc_visits (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    pregnancy_id      INTEGER NOT NULL REFERENCES ob_pregnancies(id),
    visit_date        TEXT    NOT NULL,
    gest_weeks        INTEGER,
    gest_days         INTEGER,
    weight_kg         REAL,
    bp_systolic       INTEGER,
    bp_diastolic      INTEGER,
    fundal_height_cm  REAL,
    fetal_heart       TEXT,
    complaints        TEXT,
    plan              TEXT,
    next_visit_date   TEXT,
    recorded_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    recorded_by       INTEGER REFERENCES users(id),
    updated_at        TEXT,
    updated_by        INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ob_anc_visits_pregnancy_id ON ob_anc_visits(pregnancy_id);
CREATE INDEX IF NOT EXISTS ix_ob_anc_visits_visit_date ON ob_anc_visits(visit_date);

-- M2 maternity: risk assessments (latest counts), antenatal test schedule and the investigations ordered from it
CREATE TABLE IF NOT EXISTS ob_risk_assessments (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    pregnancy_id  INTEGER NOT NULL REFERENCES ob_pregnancies(id),
    factors       TEXT    NOT NULL DEFAULT '[]',   -- JSON list of obstetrics.RISK_FACTORS names
    other         TEXT,
    note          TEXT,
    assessed_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    assessed_by   INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ob_risk_assessments_pregnancy_id ON ob_risk_assessments(pregnancy_id);
CREATE TABLE IF NOT EXISTS ob_anc_tests (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL UNIQUE,
    service_id  INTEGER REFERENCES services(id),
    from_week   INTEGER NOT NULL DEFAULT 0,
    to_week     INTEGER NOT NULL DEFAULT 42,
    sort_order  INTEGER NOT NULL DEFAULT 0,
    active      INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS ob_investigations (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    pregnancy_id      INTEGER NOT NULL REFERENCES ob_pregnancies(id),
    test_id           INTEGER NOT NULL REFERENCES ob_anc_tests(id),
    service_order_id  INTEGER NOT NULL UNIQUE REFERENCES service_orders(id),
    gest_weeks        INTEGER,
    ordered_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    ordered_by        INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ob_investigations_pregnancy_id ON ob_investigations(pregnancy_id);

-- M3-1 labour: one labour episode per pregnancy at a time, and its Labour Care Guide (partograph) observations
CREATE TABLE IF NOT EXISTS ob_labours (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    pregnancy_id  INTEGER NOT NULL REFERENCES ob_pregnancies(id),
    status        TEXT    NOT NULL DEFAULT 'In labour'
                  CHECK (status IN ('In labour', 'Delivered', 'Transferred', 'Cancelled')),
    admission_id  INTEGER REFERENCES admissions(id),
    encounter_id  INTEGER REFERENCES encounters(id),
    onset_at      TEXT,
    membranes     TEXT    NOT NULL DEFAULT 'Intact',
    rom_at        TEXT,
    companion     TEXT,
    notes         TEXT,
    started_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    started_by    INTEGER REFERENCES users(id),
    ended_at      TEXT,
    ended_by      INTEGER REFERENCES users(id),
    end_reason    TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ob_labours_pregnancy_id ON ob_labours(pregnancy_id);
CREATE INDEX IF NOT EXISTS ix_ob_labours_status ON ob_labours(status);
CREATE TABLE IF NOT EXISTS ob_partograph_entries (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    labour_id           INTEGER NOT NULL REFERENCES ob_labours(id),
    observed_at         TEXT    NOT NULL,
    dilatation_cm       INTEGER,
    descent_fifths      INTEGER,
    contractions_10min  INTEGER,
    contraction_seconds INTEGER,
    fhr                 INTEGER,
    liquor              TEXT,
    moulding            TEXT,
    pulse               INTEGER,
    bp_systolic         INTEGER,
    bp_diastolic        INTEGER,
    temperature         REAL,
    urine               TEXT,
    oxytocin            TEXT,
    medicine            TEXT,
    note                TEXT,
    recorded_at         TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    recorded_by         INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ob_partograph_entries_labour_id ON ob_partograph_entries(labour_id);

-- M3-2 delivery: one delivery per labour and its babies (a live-born baby gets a patient record)
CREATE TABLE IF NOT EXISTS ob_deliveries (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    labour_id      INTEGER NOT NULL UNIQUE REFERENCES ob_labours(id),
    delivered_at   TEXT    NOT NULL,
    mode           TEXT    NOT NULL,
    presentation   TEXT,
    indication     TEXT,
    placenta       TEXT,
    placenta_at    TEXT,
    third_stage    TEXT,
    blood_loss_ml  INTEGER,
    perineum       TEXT,
    complications  TEXT,
    delivered_by   TEXT,
    assisted_by    TEXT,
    notes          TEXT,
    recorded_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    recorded_by    INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS ob_babies (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    delivery_id      INTEGER NOT NULL REFERENCES ob_deliveries(id),
    birth_order      INTEGER NOT NULL DEFAULT 1,
    born_at          TEXT    NOT NULL,
    sex              TEXT    NOT NULL,
    weight_g         INTEGER,
    length_cm        REAL,
    head_cm          REAL,
    apgar_json       TEXT    NOT NULL DEFAULT '{}',   -- {"1": [A, P, G, A, R], "5": [...], "10": [...]}
    apgar1           INTEGER,
    apgar5           INTEGER,
    apgar10          INTEGER,
    resuscitation    TEXT,
    outcome          TEXT    NOT NULL,              -- Live birth / Stillbirth / Neonatal death (recorded later)
    stillbirth_type  TEXT,                           -- Fresh / Macerated (stillbirths)
    died_at          TEXT,                           -- neonatal death: time of death (within 28 days)
    death_cause      TEXT,
    death_recorded_by INTEGER REFERENCES users(id),
    notes            TEXT,
    baby_patient_id  INTEGER REFERENCES patients(id),
    created_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ob_babies_delivery_id ON ob_babies(delivery_id);
CREATE INDEX IF NOT EXISTS ix_ob_babies_baby_patient_id ON ob_babies(baby_patient_id);

-- M3-3 MTP: a termination request decided by the hospital's medical committee (Saudi Art. 22), consents, performance
CREATE TABLE IF NOT EXISTS ob_mtp_requests (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    pregnancy_id       INTEGER NOT NULL REFERENCES ob_pregnancies(id),
    status             TEXT    NOT NULL DEFAULT 'Requested'
                       CHECK (status IN ('Requested', 'Approved', 'Rejected', 'Performed', 'Cancelled')),
    gest_days          INTEGER NOT NULL,              -- at the request (from LMP / EDD or ultrasound)
    indication         TEXT    NOT NULL,
    clinical_summary   TEXT    NOT NULL,
    requested_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    requested_by       INTEGER REFERENCES users(id),
    committee          TEXT,                          -- JSON [{"name", "specialty"}] (3 or more)
    decision_date      TEXT,
    director           TEXT,                          -- hospital director (or designee) who authenticated it
    decision_note      TEXT,
    decided_at         TEXT,
    decided_by         INTEGER REFERENCES users(id),
    woman_consent_at   TEXT,
    guardian_name      TEXT,
    guardian_relation  TEXT,
    guardian_consent_at TEXT,
    consent_by         INTEGER REFERENCES users(id),
    method             TEXT,
    performed_at       TEXT,
    performed_by       INTEGER REFERENCES users(id),
    performed_note     TEXT,
    cancel_reason      TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ob_mtp_requests_pregnancy_id ON ob_mtp_requests(pregnancy_id);

-- M4 postnatal care: the mother's postnatal visits (per delivery) and the newborn checks (per baby)
CREATE TABLE IF NOT EXISTS ob_postnatal_visits (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    delivery_id      INTEGER NOT NULL REFERENCES ob_deliveries(id),
    visit_at         TEXT    NOT NULL,
    bp_systolic      INTEGER,
    bp_diastolic     INTEGER,
    pulse            INTEGER,
    temperature      REAL,
    uterus           TEXT,
    lochia           TEXT,
    wound            TEXT,
    breastfeeding    TEXT,
    breast_problem   TEXT,
    epds             INTEGER,
    contraception    TEXT,
    notes            TEXT,
    next_visit_date  TEXT,
    recorded_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    recorded_by      INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ob_postnatal_visits_delivery_id ON ob_postnatal_visits(delivery_id);
CREATE TABLE IF NOT EXISTS ob_newborn_checks (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    baby_id          INTEGER NOT NULL REFERENCES ob_babies(id),
    check_at         TEXT    NOT NULL,
    weight_g         INTEGER,
    temperature      REAL,
    feeding          TEXT,
    jaundice         TEXT,
    cord             TEXT,
    metabolic_screen TEXT,
    hearing_screen   TEXT,
    cchd_screen      TEXT,
    bcg              INTEGER NOT NULL DEFAULT 0,
    hepb             INTEGER NOT NULL DEFAULT 0,
    notes            TEXT,
    recorded_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    recorded_by      INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_ob_newborn_checks_baby_id ON ob_newborn_checks(baby_id);

-- N1 neonatal ICU: the clinical episode on a baby's ADT admission and its flowsheet observations
CREATE TABLE IF NOT EXISTS nicu_episodes (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id        INTEGER NOT NULL REFERENCES patients(id),
    admission_id      INTEGER NOT NULL REFERENCES admissions(id),
    baby_id           INTEGER REFERENCES ob_babies(id),
    status            TEXT    NOT NULL DEFAULT 'Active'
                      CHECK (status IN ('Active', 'Discharged', 'Transferred', 'Died')),
    reason            TEXT    NOT NULL,
    birth_gest_weeks  INTEGER,
    birth_gest_days   INTEGER,
    birth_weight_g    INTEGER,
    started_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    started_by        INTEGER REFERENCES users(id),
    ended_at          TEXT,
    ended_by          INTEGER REFERENCES users(id),
    end_note          TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_nicu_episodes_patient_id ON nicu_episodes(patient_id);
CREATE INDEX IF NOT EXISTS ix_nicu_episodes_status ON nicu_episodes(status);
CREATE TABLE IF NOT EXISTS nicu_obs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id    INTEGER NOT NULL REFERENCES nicu_episodes(id),
    observed_at   TEXT    NOT NULL,
    temperature   REAL,
    heart_rate    INTEGER,
    resp_rate     INTEGER,
    spo2          INTEGER,
    mean_bp       INTEGER,
    glucose       REAL,
    resp_support  TEXT,
    fio2          INTEGER,
    peep          REAL,
    pip           REAL,
    vent_rate     INTEGER,
    feed_type     TEXT,
    feed_ml       REAL,
    iv_ml_h       REAL,
    urine_ml      REAL,
    stool         TEXT,
    phototherapy  INTEGER NOT NULL DEFAULT 0,
    bilirubin     INTEGER,
    note          TEXT,
    recorded_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    recorded_by   INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_nicu_obs_episode_id ON nicu_obs(episode_id);

-- N2 neonatal ICU: growth measurements and screening results (due dates are computed)
CREATE TABLE IF NOT EXISTS nicu_growth (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id   INTEGER NOT NULL REFERENCES nicu_episodes(id),
    measured_on  TEXT    NOT NULL,
    weight_g     INTEGER,
    length_cm    REAL,
    head_cm      REAL,
    recorded_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    recorded_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_nicu_growth_episode_id ON nicu_growth(episode_id);
CREATE TABLE IF NOT EXISTS nicu_screens (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id   INTEGER NOT NULL REFERENCES nicu_episodes(id),
    kind         TEXT    NOT NULL,
    done_on      TEXT    NOT NULL,
    result       TEXT    NOT NULL,
    finding      TEXT,
    follow_up    TEXT,
    recorded_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    recorded_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_nicu_screens_episode_id ON nicu_screens(episode_id);

-- Rooming-in cradle: a live-born baby shown with the mother's bed for nurses (no admission, bed or charge of its own);
-- active while the mother's admission is current and the baby has no admission of its own (computed).
CREATE TABLE IF NOT EXISTS ob_rooming_in (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    baby_id              INTEGER NOT NULL REFERENCES ob_babies(id),
    mother_admission_id  INTEGER NOT NULL REFERENCES admissions(id),
    created_at           TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by           INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (baby_id, mother_admission_id)
);
CREATE INDEX IF NOT EXISTS ix_ob_rooming_in_mother_admission_id ON ob_rooming_in(mother_admission_id);

-- Newborn IP referral: the baby's visit to Neonatal / Pediatrics (no admission) and its two running accounts – the
-- insurance account (mother's policy, first 30 days, as a dependent policy on the baby); the rest is billed as OPD
CREATE TABLE IF NOT EXISTS nb_referrals (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    baby_id              INTEGER NOT NULL REFERENCES ob_babies(id),
    patient_id           INTEGER NOT NULL REFERENCES patients(id),
    encounter_id         INTEGER NOT NULL UNIQUE REFERENCES encounters(id),
    mother_insurance_id  INTEGER REFERENCES patient_insurance(id),
    baby_insurance_id    INTEGER REFERENCES patient_insurance(id),
    cover_until          TEXT,
    ins_bill_id          INTEGER REFERENCES bills(id),
    created_at           TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by           INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_nb_referrals_patient_id ON nb_referrals(patient_id);

-- I1 adult ICU: the clinical episode on the patient's ADT admission, the flowsheet and invasive devices
CREATE TABLE IF NOT EXISTS icu_episodes (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id    INTEGER NOT NULL REFERENCES patients(id),
    admission_id  INTEGER NOT NULL REFERENCES admissions(id),
    source        TEXT    NOT NULL,
    reason        TEXT    NOT NULL,
    weight_kg     REAL,
    status        TEXT    NOT NULL DEFAULT 'Active',
    started_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    started_by    INTEGER REFERENCES users(id),
    ended_at      TEXT,
    ended_by      INTEGER REFERENCES users(id),
    end_note      TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_icu_episodes_patient_id ON icu_episodes(patient_id);
CREATE TABLE IF NOT EXISTS icu_obs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id    INTEGER NOT NULL REFERENCES icu_episodes(id),
    observed_at   TEXT    NOT NULL,
    temperature   REAL, heart_rate INTEGER, resp_rate INTEGER, sbp INTEGER, dbp INTEGER, map INTEGER, spo2 INTEGER,
    gcs_e INTEGER, gcs_v INTEGER, gcs_m INTEGER, rass INTEGER, cpot INTEGER,
    resp_support TEXT, vent_mode TEXT, fio2 INTEGER, peep REAL, tidal_ml INTEGER, vent_rate INTEGER, plateau REAL,
    ph REAL, pao2 REAL, paco2 REAL, hco3 REAL, lactate REAL,
    vasopressor TEXT, vaso_dose REAL, glucose REAL, intake_ml REAL, urine_ml REAL,
    note          TEXT,
    recorded_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    recorded_by   INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_icu_obs_episode_id ON icu_obs(episode_id);
CREATE TABLE IF NOT EXISTS icu_devices (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id    INTEGER NOT NULL REFERENCES icu_episodes(id),
    kind          TEXT    NOT NULL,
    site          TEXT,
    inserted_at   TEXT    NOT NULL,
    removed_at    TEXT,
    note          TEXT,
    recorded_by   INTEGER REFERENCES users(id),
    removed_by    INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_icu_devices_episode_id ON icu_devices(episode_id);

-- I2 adult ICU scores: APACHE II on admission (worst values of the first 24 h) and daily SOFA; scores are computed
CREATE TABLE IF NOT EXISTS icu_apache (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id    INTEGER NOT NULL UNIQUE REFERENCES icu_episodes(id),
    temperature REAL, map INTEGER, heart_rate INTEGER, resp_rate INTEGER, fio2 INTEGER, pao2 REAL, paco2 REAL, ph REAL,
    sodium REAL, potassium REAL, creatinine REAL, acute_renal_failure INTEGER NOT NULL DEFAULT 0, hematocrit REAL,
    wbc REAL, gcs INTEGER, age INTEGER, chronic_health TEXT NOT NULL DEFAULT 'None',
    recorded_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    recorded_by   INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS icu_sofa (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id    INTEGER NOT NULL REFERENCES icu_episodes(id),
    day           TEXT    NOT NULL,
    pf_ratio INTEGER, ventilated INTEGER NOT NULL DEFAULT 0, platelets REAL, bilirubin REAL, map INTEGER,
    dopamine REAL, dobutamine REAL, adrenaline REAL, noradrenaline REAL, gcs INTEGER, creatinine REAL, urine_ml REAL,
    recorded_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    recorded_by   INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (episode_id, day)
);
CREATE INDEX IF NOT EXISTS ix_icu_sofa_episode_id ON icu_sofa(episode_id);

-- CP1 clinical pharmacy: pharmacist interventions recorded while verifying a medicine order
CREATE TABLE IF NOT EXISTS pharm_interventions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    medication_id   INTEGER NOT NULL REFERENCES medications(id),
    patient_id      INTEGER NOT NULL REFERENCES patients(id),
    kind            TEXT    NOT NULL,
    recommendation  TEXT    NOT NULL,
    response        TEXT    NOT NULL DEFAULT 'Pending',
    response_note   TEXT,
    responded_at    TEXT,
    responded_by    INTEGER REFERENCES users(id),
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by      INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_pharm_interventions_medication_id ON pharm_interventions(medication_id);
CREATE INDEX IF NOT EXISTS ix_pharm_interventions_patient_id ON pharm_interventions(patient_id);

-- CP2 patient's own medicines (POM): recorded by the doctor on admission (= admission reconciliation), verified by the
-- pharmacist; a continued, verified medicine becomes an IP medication with supply 'Patient''s own'
CREATE TABLE IF NOT EXISTS pom_items (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id    INTEGER NOT NULL REFERENCES admissions(id),
    patient_id      INTEGER NOT NULL REFERENCES patients(id),
    drug            TEXT    NOT NULL,
    generic_id      INTEGER REFERENCES drug_generics(id),
    strength        TEXT,
    form            TEXT,
    dose            TEXT,
    route           TEXT,
    frequency       TEXT,
    qty             REAL,
    expiry_date     TEXT,
    condition       TEXT,
    decision        TEXT    NOT NULL,
    decision_note   TEXT,
    recorded_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    recorded_by     INTEGER REFERENCES users(id),
    pharm_status    TEXT,
    pharm_note      TEXT,
    storage         TEXT,
    verified_at     TEXT,
    verified_by     INTEGER REFERENCES users(id),
    medication_id   INTEGER REFERENCES medications(id),
    disposition     TEXT,
    disposed_note   TEXT,
    witness_id      INTEGER REFERENCES users(id),
    disposed_at     TEXT,
    disposed_by     INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_pom_items_admission_id ON pom_items(admission_id);
CREATE INDEX IF NOT EXISTS ix_pom_items_patient_id ON pom_items(patient_id);

-- CP3 controlled drugs: witnessed wastage of an issued part dose and two-signature shift counts (the register itself is
-- read from stock_moves)
CREATE TABLE IF NOT EXISTS cd_wastage (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id      INTEGER NOT NULL REFERENCES drug_items(id),
    patient_id   INTEGER REFERENCES patients(id),
    amount       TEXT    NOT NULL,
    reason       TEXT    NOT NULL,
    note         TEXT,
    witness_id   INTEGER NOT NULL REFERENCES users(id),
    recorded_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    recorded_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_cd_wastage_patient_id ON cd_wastage(patient_id);
CREATE TABLE IF NOT EXISTS cd_counts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id     INTEGER NOT NULL REFERENCES inv_stores(id),
    item_id      INTEGER NOT NULL REFERENCES drug_items(id),
    shift        TEXT    NOT NULL,
    counted      REAL    NOT NULL,
    system_qty   REAL    NOT NULL,
    note         TEXT,
    counted_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    counted_by   INTEGER REFERENCES users(id),
    witness_id   INTEGER NOT NULL REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);

-- CP4 compounding: IV admixture (for an IP IV medication) and TPN (the doctor's order per kg); figures are computed
CREATE TABLE IF NOT EXISTS cmp_orders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    kind            TEXT    NOT NULL,
    patient_id      INTEGER NOT NULL REFERENCES patients(id),
    encounter_id    INTEGER NOT NULL REFERENCES encounters(id),
    medication_id   INTEGER REFERENCES medications(id),
    status          TEXT    NOT NULL DEFAULT 'Requested',
    drug_dose       TEXT, diluent TEXT, final_volume_ml REAL, rate_ml_h REAL,
    weight_kg REAL, fluid_ml_kg REAL, aa_g_kg REAL, dextrose_g_kg REAL, lipid_g_kg REAL, na_mmol_kg REAL,
    k_mmol_kg REAL, ca_mmol_kg REAL, mg_mmol_kg REAL, po4_mmol_kg REAL, trace_elements INTEGER NOT NULL DEFAULT 0,
    vitamins INTEGER NOT NULL DEFAULT 0, route TEXT,
    infusion_hours  REAL,
    bud_hours       REAL,
    note            TEXT,
    requested_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    requested_by    INTEGER REFERENCES users(id),
    verified_at TEXT, verified_by INTEGER REFERENCES users(id), verify_note TEXT,
    prepared_at TEXT, prepared_by INTEGER REFERENCES users(id), prep_note TEXT,
    checked_at TEXT, checked_by INTEGER REFERENCES users(id),
    expires_at      TEXT,
    cancel_reason   TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_cmp_orders_patient_id ON cmp_orders(patient_id);
CREATE INDEX IF NOT EXISTS ix_cmp_orders_encounter_id ON cmp_orders(encounter_id);

-- CP5 protocols and stewardship: PCA order + nursing monitoring, stewardship decisions, ADR reports (Saudi Vigilance)
CREATE TABLE IF NOT EXISTS pca_orders (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id  INTEGER NOT NULL REFERENCES admissions(id),
    patient_id    INTEGER NOT NULL REFERENCES patients(id),
    drug          TEXT    NOT NULL,
    drug_other    TEXT,
    unit          TEXT    NOT NULL,
    concentration REAL    NOT NULL,
    bolus         REAL    NOT NULL,
    lockout_min   REAL    NOT NULL,
    basal_rate    REAL    NOT NULL DEFAULT 0,
    limit_kind    TEXT    NOT NULL,
    limit_dose    REAL    NOT NULL,
    loading_dose  REAL,
    note          TEXT,
    status        TEXT    NOT NULL DEFAULT 'Active',
    ordered_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    ordered_by    INTEGER REFERENCES users(id),
    stop_reason   TEXT,
    stopped_at    TEXT,
    stopped_by    INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_pca_orders_admission_id ON pca_orders(admission_id);
CREATE INDEX IF NOT EXISTS ix_pca_orders_patient_id ON pca_orders(patient_id);
CREATE TABLE IF NOT EXISTS pca_obs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    pca_id       INTEGER NOT NULL REFERENCES pca_orders(id),
    observed_at  TEXT    NOT NULL,
    pain REAL, sedation TEXT, resp_rate REAL, spo2 REAL, attempts REAL, delivered REAL, amount_used REAL,
    note         TEXT,
    recorded_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    recorded_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_pca_obs_pca_id ON pca_obs(pca_id);
CREATE TABLE IF NOT EXISTS amr_reviews (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    medication_id  INTEGER NOT NULL REFERENCES medications(id),
    kind           TEXT    NOT NULL,
    decision       TEXT    NOT NULL,
    note           TEXT,
    created_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by     INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_amr_reviews_medication_id ON amr_reviews(medication_id);
CREATE TABLE IF NOT EXISTS adr_reports (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id      INTEGER NOT NULL REFERENCES patients(id),
    suspect_drug    TEXT    NOT NULL,
    dose_route      TEXT,
    reaction        TEXT    NOT NULL,
    onset_date      TEXT    NOT NULL,
    seriousness     TEXT    NOT NULL,
    outcome         TEXT    NOT NULL,
    action_taken    TEXT    NOT NULL,
    causality       TEXT    NOT NULL,
    concomitant     TEXT,
    sfda_reference  TEXT,
    sent_at         TEXT,
    reported_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    reported_by     INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_adr_reports_patient_id ON adr_reports(patient_id);

-- HP histopathology and cytology: a case per billed pathology order, its specimens (parts), blocks and slides,
-- frozen sections, addenda after sign-out and block / slide loans; the signed-out report goes to diag_results
CREATE TABLE IF NOT EXISTS path_cases (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    case_no           TEXT    NOT NULL UNIQUE,
    kind              TEXT    NOT NULL,
    order_id          INTEGER NOT NULL UNIQUE REFERENCES service_orders(id),
    patient_id        INTEGER NOT NULL REFERENCES patients(id),
    ot_case_id        INTEGER REFERENCES ot_cases(id),
    clinical_history  TEXT,
    status            TEXT    NOT NULL DEFAULT 'Received',
    received_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    received_by       INTEGER REFERENCES users(id),
    gross_description TEXT,
    grossed_at TEXT, grossed_by INTEGER REFERENCES users(id),
    processing_at TEXT, slides_ready_at TEXT,
    microscopic       TEXT,
    diagnosis         TEXT,
    synoptic          TEXT,
    adequacy          TEXT,
    category          TEXT,
    signed_out_at     TEXT,
    signed_out_by     INTEGER REFERENCES users(id),
    result_id         INTEGER REFERENCES diag_results(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_path_cases_patient_id ON path_cases(patient_id);
CREATE TABLE IF NOT EXISTS path_specimens (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id        INTEGER NOT NULL REFERENCES path_cases(id),
    part           TEXT    NOT NULL,
    site           TEXT    NOT NULL,
    description    TEXT,
    container      TEXT,
    fixative       TEXT,
    fixation_start TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_path_specimens_case_id ON path_specimens(case_id);
CREATE TABLE IF NOT EXISTS path_blocks (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    specimen_id  INTEGER NOT NULL REFERENCES path_specimens(id),
    block_no     TEXT    NOT NULL,
    description  TEXT,
    location     TEXT,
    created_by   INTEGER REFERENCES users(id),
    created_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_path_blocks_specimen_id ON path_blocks(specimen_id);
CREATE TABLE IF NOT EXISTS path_slides (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id       INTEGER NOT NULL REFERENCES path_cases(id),
    block_id      INTEGER REFERENCES path_blocks(id),
    slide_no      TEXT    NOT NULL,
    kind          TEXT    NOT NULL,
    stain         TEXT    NOT NULL,
    status        TEXT    NOT NULL DEFAULT 'Requested',
    location      TEXT,
    requested_by  INTEGER REFERENCES users(id),
    requested_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    ready_by      INTEGER REFERENCES users(id),
    ready_at      TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_path_slides_case_id ON path_slides(case_id);
CREATE TABLE IF NOT EXISTS path_frozen (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id       INTEGER NOT NULL REFERENCES path_cases(id),
    specimen_id   INTEGER REFERENCES path_specimens(id),
    received_at   TEXT    NOT NULL,
    diagnosis     TEXT,
    reported_at   TEXT,
    reported_by   INTEGER REFERENCES users(id),
    called_to     TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_path_frozen_case_id ON path_frozen(case_id);
CREATE TABLE IF NOT EXISTS path_addenda (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id     INTEGER NOT NULL REFERENCES path_cases(id),
    kind        TEXT    NOT NULL,
    text        TEXT    NOT NULL,
    reason      TEXT,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_path_addenda_case_id ON path_addenda(case_id);
CREATE TABLE IF NOT EXISTS path_loans (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id      INTEGER NOT NULL REFERENCES path_cases(id),
    item         TEXT    NOT NULL,
    lent_to      TEXT    NOT NULL,
    reason       TEXT,
    lent_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    lent_by      INTEGER REFERENCES users(id),
    returned_at  TEXT,
    returned_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_path_loans_case_id ON path_loans(case_id);

-- MB microbiology: organisms, antibiotics, a case per billed Microbiology order, isolates and susceptibility tests
CREATE TABLE IF NOT EXISTS micro_organisms (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    name    TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    gram    TEXT    NOT NULL DEFAULT 'Other',
    active  INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS micro_antibiotics (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    drug_class  TEXT,
    sort_order  INTEGER NOT NULL DEFAULT 0,
    active      INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS micro_cases (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    case_no          TEXT    NOT NULL UNIQUE,
    order_id         INTEGER NOT NULL UNIQUE REFERENCES service_orders(id),
    patient_id       INTEGER NOT NULL REFERENCES patients(id),
    specimen         TEXT    NOT NULL,
    source           TEXT,
    status           TEXT    NOT NULL DEFAULT 'Received',
    received_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    received_by      INTEGER REFERENCES users(id),
    plated_at        TEXT,
    gram_stain       TEXT,
    no_growth_hours  INTEGER,
    comment          TEXT,
    preliminary_at   TEXT,
    called_to        TEXT,
    final_at         TEXT,
    final_by         INTEGER REFERENCES users(id),
    result_id        INTEGER REFERENCES diag_results(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_micro_cases_patient_id ON micro_cases(patient_id);
CREATE TABLE IF NOT EXISTS micro_isolates (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id       INTEGER NOT NULL REFERENCES micro_cases(id),
    organism_id   INTEGER NOT NULL REFERENCES micro_organisms(id),
    colony_count  TEXT,
    significance  TEXT    NOT NULL,
    markers       TEXT,
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by    INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_micro_isolates_case_id ON micro_isolates(case_id);
CREATE TABLE IF NOT EXISTS micro_ast (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    isolate_id     INTEGER NOT NULL REFERENCES micro_isolates(id),
    antibiotic_id  INTEGER NOT NULL REFERENCES micro_antibiotics(id),
    method         TEXT,
    value          TEXT,
    result         TEXT    NOT NULL CHECK (result IN ('S', 'I', 'R')),
    reported       INTEGER NOT NULL DEFAULT 1,
    entered_by     INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (isolate_id, antibiotic_id)
);
CREATE INDEX IF NOT EXISTS ix_micro_ast_isolate_id ON micro_ast(isolate_id);

-- MO deaths and mortuary: one death record per patient (cause-of-death certificate, medico-legal, autopsy), fridge
-- slots, the body (tag, slot, identification, release) and certificate corrections
CREATE TABLE IF NOT EXISTS mort_deaths (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    death_no            TEXT    NOT NULL UNIQUE,
    patient_id          INTEGER NOT NULL UNIQUE REFERENCES patients(id),
    died_at             TEXT    NOT NULL,
    place               TEXT    NOT NULL,
    source              TEXT,
    source_id           INTEGER,
    encounter_id        INTEGER REFERENCES encounters(id),
    admission_id        INTEGER REFERENCES admissions(id),
    status              TEXT    NOT NULL DEFAULT 'Registered',
    cause_a TEXT, interval_a TEXT, icd_a TEXT,
    cause_b TEXT, interval_b TEXT, icd_b TEXT,
    cause_c TEXT, interval_c TEXT, icd_c TEXT,
    cause_d TEXT, interval_d TEXT, icd_d TEXT,
    contributing        TEXT,
    underlying          TEXT,
    manner              TEXT,
    pregnancy           TEXT,
    medico_legal        INTEGER NOT NULL DEFAULT 0,
    police_report       TEXT,
    police_hold         INTEGER NOT NULL DEFAULT 0,
    hold_lifted_at      TEXT,
    hold_lifted_ref     TEXT,
    hold_lifted_by      INTEGER REFERENCES users(id),
    autopsy             TEXT    NOT NULL DEFAULT 'Not required',
    autopsy_findings    TEXT,
    certified_doctor_id INTEGER REFERENCES doctors(id),
    certified_at        TEXT,
    certified_by        INTEGER REFERENCES users(id),
    registered_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    registered_by       INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS mort_corrections (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    death_id    INTEGER NOT NULL REFERENCES mort_deaths(id),
    previous    TEXT,
    reason      TEXT    NOT NULL,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_mort_corrections_death_id ON mort_corrections(death_id);
CREATE TABLE IF NOT EXISTS mort_slots (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    code      TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    location  TEXT,
    active    INTEGER NOT NULL DEFAULT 1,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS mort_bodies (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    death_id           INTEGER NOT NULL UNIQUE REFERENCES mort_deaths(id),
    tag_no             TEXT    NOT NULL UNIQUE,
    slot_id            INTEGER REFERENCES mort_slots(id),
    status             TEXT    NOT NULL DEFAULT 'In mortuary',
    received_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    received_by        INTEGER REFERENCES users(id),
    received_from      TEXT,
    identified_by      TEXT,
    belongings         TEXT,
    preparation        TEXT,
    released_at        TEXT,
    released_by        INTEGER REFERENCES users(id),
    release_to         TEXT,
    receiver_name      TEXT,
    receiver_relation  TEXT,
    receiver_id        TEXT,
    receiver_phone     TEXT,
    destination        TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_mort_bodies_slot_in ON mort_bodies(slot_id) WHERE status = 'In mortuary';

-- MR medical records: the coder's abstract per visit, coder queries to the doctor, release-of-information requests
CREATE TABLE IF NOT EXISTS mr_coding (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    encounter_id  INTEGER NOT NULL UNIQUE REFERENCES encounters(id),
    patient_id    INTEGER NOT NULL REFERENCES patients(id),
    principal     TEXT    NOT NULL,
    secondary     TEXT,
    procedures    TEXT,
    note          TEXT,
    status        TEXT    NOT NULL DEFAULT 'Coded',
    coded_by      INTEGER REFERENCES users(id),
    coded_at      TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_mr_coding_patient_id ON mr_coding(patient_id);
CREATE TABLE IF NOT EXISTS mr_queries (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    encounter_id  INTEGER NOT NULL REFERENCES encounters(id),
    patient_id    INTEGER NOT NULL REFERENCES patients(id),
    doctor_id     INTEGER REFERENCES doctors(id),
    question      TEXT    NOT NULL,
    status        TEXT    NOT NULL DEFAULT 'Open',
    asked_by      INTEGER REFERENCES users(id),
    asked_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    answer        TEXT,
    answered_by   INTEGER REFERENCES users(id),
    answered_at   TEXT,
    closed_by     INTEGER REFERENCES users(id),
    closed_at     TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_mr_queries_encounter_id ON mr_queries(encounter_id);
CREATE INDEX IF NOT EXISTS ix_mr_queries_patient_id ON mr_queries(patient_id);
CREATE INDEX IF NOT EXISTS ix_mr_queries_doctor ON mr_queries(doctor_id, status);
CREATE TABLE IF NOT EXISTS mr_roi_requests (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    request_no         TEXT    NOT NULL UNIQUE,
    patient_id         INTEGER NOT NULL REFERENCES patients(id),
    requester_type     TEXT    NOT NULL,
    requester_name     TEXT    NOT NULL,
    requester_id_no    TEXT,
    relation           TEXT,
    purpose            TEXT    NOT NULL,
    items              TEXT    NOT NULL,
    authorisation_ref  TEXT,
    status             TEXT    NOT NULL DEFAULT 'Received',
    received_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    received_by        INTEGER REFERENCES users(id),
    due_date           TEXT    NOT NULL,
    decided_by         INTEGER REFERENCES users(id),
    decided_at         TEXT,
    decision_note      TEXT,
    delivery           TEXT,
    pages              INTEGER,
    released_by        INTEGER REFERENCES users(id),
    released_at        TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_mr_roi_requests_patient_id ON mr_roi_requests(patient_id);

-- RH rehabilitation: referral with session-wise service lines (each line one service order, qty = units × sessions),
-- assessments, goals, sessions (lines delivered), rooms and appointments
CREATE TABLE IF NOT EXISTS rehab_rooms (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    discipline  TEXT    NOT NULL,
    capacity    INTEGER NOT NULL DEFAULT 1,
    active      INTEGER NOT NULL DEFAULT 1,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS rehab_referrals (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    referral_no     TEXT    NOT NULL UNIQUE,
    patient_id      INTEGER NOT NULL REFERENCES patients(id),
    encounter_id    INTEGER NOT NULL REFERENCES encounters(id),
    doctor_id       INTEGER REFERENCES doctors(id),
    discipline      TEXT    NOT NULL,
    reason          TEXT    NOT NULL,
    precautions     TEXT,
    urgency         TEXT    NOT NULL DEFAULT 'Routine',
    status          TEXT    NOT NULL DEFAULT 'Referred',
    referred_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    referred_by     INTEGER REFERENCES users(id),
    therapist_id    INTEGER REFERENCES users(id),
    accepted_at     TEXT,
    summary         TEXT,
    home_programme  TEXT,
    closed_at       TEXT,
    closed_by       INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_rehab_referrals_patient_id ON rehab_referrals(patient_id);
CREATE TABLE IF NOT EXISTS rehab_lines (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    referral_id  INTEGER NOT NULL REFERENCES rehab_referrals(id),
    service_id   INTEGER NOT NULL REFERENCES services(id),
    units        INTEGER NOT NULL,
    sessions     INTEGER NOT NULL,
    order_id     INTEGER REFERENCES service_orders(id),    -- NULL while waiting for the insurer's approval
    requested_sessions INTEGER,                            -- as referred (before the insurer's decision)
    approval_status   TEXT,                                -- NULL (not insured) | Awaiting | Approved | Partly approved | Rejected
    approved_sessions INTEGER,
    approved_amount   REAL,                                -- amount approved by the payer for the approved sessions
    approval_no       TEXT,
    approved_by       INTEGER REFERENCES users(id),
    approved_at       TEXT,
    cash_order_id     INTEGER REFERENCES service_orders(id),
    facility_id INTEGER NOT NULL DEFAULT 1 -- sessions not approved, paid by the patient
);
CREATE INDEX IF NOT EXISTS ix_rehab_lines_referral_id ON rehab_lines(referral_id);
CREATE TABLE IF NOT EXISTS rehab_assessments (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    referral_id    INTEGER NOT NULL REFERENCES rehab_referrals(id),
    kind           TEXT    NOT NULL,
    pain           INTEGER,
    barthel        TEXT,
    barthel_total  INTEGER,
    fois           TEXT,
    findings       TEXT    NOT NULL,
    plan           TEXT,
    created_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by     INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_rehab_assessments_referral_id ON rehab_assessments(referral_id);
CREATE TABLE IF NOT EXISTS rehab_goals (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    referral_id  INTEGER NOT NULL REFERENCES rehab_referrals(id),
    goal         TEXT    NOT NULL,
    target_date  TEXT,
    status       TEXT    NOT NULL DEFAULT 'Not met',
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_rehab_goals_referral_id ON rehab_goals(referral_id);
CREATE TABLE IF NOT EXISTS rehab_appointments (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    referral_id   INTEGER NOT NULL REFERENCES rehab_referrals(id),
    line_id       INTEGER REFERENCES rehab_lines(id),
    room_id       INTEGER REFERENCES rehab_rooms(id),
    therapist_id  INTEGER REFERENCES users(id),
    start_at      TEXT    NOT NULL,
    minutes       INTEGER NOT NULL DEFAULT 30,
    status        TEXT    NOT NULL DEFAULT 'Booked',
    booked_by     INTEGER REFERENCES users(id),
    booked_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_rehab_appointments_referral_id ON rehab_appointments(referral_id);
CREATE INDEX IF NOT EXISTS ix_rehab_appointments_room ON rehab_appointments(room_id, start_at);
CREATE TABLE IF NOT EXISTS rehab_sessions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    referral_id     INTEGER NOT NULL REFERENCES rehab_referrals(id),
    appointment_id  INTEGER REFERENCES rehab_appointments(id),
    at              TEXT    NOT NULL,
    attendance      TEXT    NOT NULL,
    minutes         INTEGER,
    interventions   TEXT,
    pain_before     INTEGER,
    pain_after      INTEGER,
    response        TEXT,
    therapist_id    INTEGER REFERENCES users(id),
    recorded_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_rehab_sessions_referral_id ON rehab_sessions(referral_id);
CREATE TABLE IF NOT EXISTS rehab_session_lines (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER NOT NULL REFERENCES rehab_sessions(id),
    line_id     INTEGER NOT NULL REFERENCES rehab_lines(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_rehab_session_lines_session_id ON rehab_session_lines(session_id);
CREATE INDEX IF NOT EXISTS ix_rehab_session_lines_line_id ON rehab_session_lines(line_id);

-- PC payer contracts: per insurer (and plan) the services that need prior approval or are not covered; per-item
-- pre-authorisation decisions
CREATE TABLE IF NOT EXISTS payer_contracts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    company     TEXT    NOT NULL,
    plan        TEXT,
    valid_from  TEXT,
    valid_to    TEXT,
    notes       TEXT,
    active      INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by  INTEGER REFERENCES users(id),
    based_on_id INTEGER REFERENCES payer_contracts(id)
);
CREATE TABLE IF NOT EXISTS payer_contract_rules (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id  INTEGER NOT NULL REFERENCES payer_contracts(id),
    scope        TEXT    NOT NULL,
    scope_id     INTEGER,
    min_amount   REAL,
    action       TEXT    NOT NULL,
    applies_op   INTEGER NOT NULL DEFAULT 1,
    applies_ip   INTEGER NOT NULL DEFAULT 1,
    applies_er   INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_payer_contract_rules_contract_id ON payer_contract_rules(contract_id);
CREATE TABLE IF NOT EXISTS insurance_preauth_items (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    preauth_id        INTEGER NOT NULL REFERENCES insurance_preauths(id),
    order_id          INTEGER REFERENCES service_orders(id),
    medication_id     INTEGER REFERENCES medications(id),
    description       TEXT    NOT NULL,
    requested_qty     REAL    NOT NULL DEFAULT 1,
    requested_amount  REAL    NOT NULL DEFAULT 0,
    approved_qty      REAL,
    approved_amount   REAL,
    status            TEXT    NOT NULL DEFAULT 'Pending',
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_insurance_preauth_items_preauth_id ON insurance_preauth_items(preauth_id);

-- MB2-1 microbiology over days: report versions, readings, blood culture bottles, critical calls, incubation rules
CREATE TABLE IF NOT EXISTS micro_reports (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id     INTEGER NOT NULL REFERENCES micro_cases(id),
    version     INTEGER NOT NULL,
    kind        TEXT    NOT NULL,
    text        TEXT    NOT NULL,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (case_id, version)
);
CREATE TABLE IF NOT EXISTS micro_bottles (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id      INTEGER NOT NULL REFERENCES micro_cases(id),
    bottle_type  TEXT    NOT NULL,
    site         TEXT,
    loaded_at    TEXT    NOT NULL,
    status       TEXT    NOT NULL DEFAULT 'Incubating',
    flagged_at   TEXT,
    created_by   INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_micro_bottles_case_id ON micro_bottles(case_id);
CREATE TABLE IF NOT EXISTS micro_readings (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id    INTEGER NOT NULL REFERENCES micro_cases(id),
    bottle_id  INTEGER REFERENCES micro_bottles(id),
    finding    TEXT    NOT NULL,
    note       TEXT,
    read_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    read_by    INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_micro_readings_case_id ON micro_readings(case_id);
CREATE TABLE IF NOT EXISTS micro_calls (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id    INTEGER NOT NULL REFERENCES micro_cases(id),
    called_to  TEXT    NOT NULL,
    result     TEXT    NOT NULL,
    read_back  INTEGER NOT NULL DEFAULT 0,
    called_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    called_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_micro_calls_case_id ON micro_calls(case_id);
CREATE TABLE IF NOT EXISTS micro_incubation (
    specimen  TEXT    PRIMARY KEY,
    hours     INTEGER NOT NULL
);

-- MB2-2 organism-group panels, intrinsic resistance, cascade (selective) reporting rules
CREATE TABLE IF NOT EXISTS micro_panels (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    group_name     TEXT    NOT NULL,
    antibiotic_id  INTEGER NOT NULL REFERENCES micro_antibiotics(id),
    tier           INTEGER NOT NULL DEFAULT 1,
    UNIQUE (group_name, antibiotic_id)
);
CREATE TABLE IF NOT EXISTS micro_intrinsic (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    organism_id    INTEGER NOT NULL REFERENCES micro_organisms(id),
    antibiotic_id  INTEGER NOT NULL REFERENCES micro_antibiotics(id),
    UNIQUE (organism_id, antibiotic_id)
);
CREATE TABLE IF NOT EXISTS micro_cascade (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    group_name     TEXT    NOT NULL,
    antibiotic_id  INTEGER NOT NULL REFERENCES micro_antibiotics(id),
    trigger_id     INTEGER NOT NULL REFERENCES micro_antibiotics(id),
    UNIQUE (group_name, antibiotic_id)
);

-- HP2 histopathology to Saudi / CAP practice: organ templates, second review, calls, images, cancer log, TAT targets
CREATE TABLE IF NOT EXISTS path_templates (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    code    TEXT    NOT NULL UNIQUE,
    name    TEXT    NOT NULL,
    active  INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS path_template_fields (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    template_id  INTEGER NOT NULL REFERENCES path_templates(id),
    label        TEXT    NOT NULL,
    requirement  TEXT    NOT NULL DEFAULT 'Required',
    answers      TEXT,
    sort_order   INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_path_template_fields_template_id ON path_template_fields(template_id);
CREATE TABLE IF NOT EXISTS path_tat_targets (
    case_type  TEXT    PRIMARY KEY,
    days       INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS path_reviews (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id      INTEGER NOT NULL REFERENCES path_cases(id),
    decision     TEXT    NOT NULL,
    note         TEXT,
    reviewed_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    reviewed_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_path_reviews_case_id ON path_reviews(case_id);
CREATE TABLE IF NOT EXISTS path_calls (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id    INTEGER NOT NULL REFERENCES path_cases(id),
    called_to  TEXT    NOT NULL,
    result     TEXT    NOT NULL,
    read_back  INTEGER NOT NULL DEFAULT 0,
    called_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    called_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_path_calls_case_id ON path_calls(case_id);
CREATE TABLE IF NOT EXISTS path_images (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id      INTEGER NOT NULL REFERENCES path_cases(id),
    kind         TEXT    NOT NULL,
    file         TEXT    NOT NULL,
    caption      TEXT,
    uploaded_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    uploaded_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_path_images_case_id ON path_images(case_id);
CREATE TABLE IF NOT EXISTS path_cancer_cases (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id         INTEGER NOT NULL UNIQUE REFERENCES path_cases(id),
    patient_id      INTEGER NOT NULL REFERENCES patients(id),
    topography      TEXT,
    morphology      TEXT,
    diagnosis_date  TEXT    NOT NULL,
    notified_at     TEXT,
    notified_by     INTEGER REFERENCES users(id),
    registry_ref    TEXT,
    board_status    TEXT    NOT NULL DEFAULT 'To discuss',
    board_date      TEXT,
    board_decision  TEXT,
    board_by        INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_path_cancer_cases_patient_id ON path_cancer_cases(patient_id);

-- ONC oncology: episodes, regimen library, cycles with doses, administration, oral chemotherapy, toxicity, response
CREATE TABLE IF NOT EXISTS onc_episodes (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id       INTEGER NOT NULL REFERENCES patients(id),
    cancer_case_id   INTEGER REFERENCES path_cancer_cases(id),
    primary_site     TEXT    NOT NULL,
    histology        TEXT,
    icdo_topography  TEXT,
    icdo_morphology  TEXT,
    stage_basis      TEXT,
    t_stage          TEXT,
    n_stage          TEXT,
    m_stage          TEXT,
    stage_group      TEXT,
    ecog             TEXT,
    intent           TEXT,
    mdt_decision     TEXT,
    status           TEXT    NOT NULL DEFAULT 'Active',
    closed_at        TEXT,
    created_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by       INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_onc_episodes_patient_id ON onc_episodes(patient_id);
CREATE TABLE IF NOT EXISTS onc_regimens (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    code           TEXT    NOT NULL UNIQUE,
    name           TEXT    NOT NULL,
    cancer_type    TEXT,
    cycle_days     INTEGER NOT NULL,
    cycles         INTEGER NOT NULL,
    emetogenic     TEXT,
    min_anc        REAL,
    min_platelets  REAL,
    min_crcl       REAL,
    max_bilirubin  REAL,
    active         INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS onc_regimen_drugs (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    regimen_id        INTEGER NOT NULL REFERENCES onc_regimens(id),
    role              TEXT    NOT NULL,
    generic_name      TEXT    NOT NULL,
    generic_id        INTEGER REFERENCES drug_generics(id),
    dose              REAL    NOT NULL,
    basis             TEXT    NOT NULL,
    route             TEXT    NOT NULL,
    days              TEXT    NOT NULL DEFAULT '1',
    frequency         TEXT,
    infusion_min      INTEGER,
    diluent           TEXT,
    max_dose          REAL,
    cumulative_limit  REAL,
    cumulative_basis  TEXT,
    vesicant          INTEGER NOT NULL DEFAULT 0,
    sort_order        INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_onc_regimen_drugs_regimen_id ON onc_regimen_drugs(regimen_id);
CREATE TABLE IF NOT EXISTS onc_plans (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id      INTEGER NOT NULL REFERENCES onc_episodes(id),
    regimen_id      INTEGER NOT NULL REFERENCES onc_regimens(id),
    regimen_name    TEXT    NOT NULL,
    cycles_planned  INTEGER NOT NULL,
    status          TEXT    NOT NULL DEFAULT 'Active',
    stop_reason     TEXT,
    stopped_at      TEXT,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by      INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_onc_plans_episode_id ON onc_plans(episode_id);
CREATE TABLE IF NOT EXISTS onc_cycles (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id          INTEGER NOT NULL REFERENCES onc_plans(id),
    cycle_no         INTEGER NOT NULL,
    encounter_id     INTEGER REFERENCES encounters(id),
    status           TEXT    NOT NULL DEFAULT 'Ordered',
    height_cm        REAL,
    weight_kg        REAL,
    bsa              REAL,
    scr              REAL,
    crcl             REAL,
    age              INTEGER,
    anc              REAL,
    platelets        REAL,
    bilirubin        REAL,
    lab_date         TEXT,
    dose_pct         REAL    NOT NULL DEFAULT 100,
    mod_reason       TEXT,
    override_reason  TEXT,
    consent_ok       INTEGER NOT NULL DEFAULT 0,
    ordered_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    ordered_by       INTEGER REFERENCES users(id),
    verified_at      TEXT,
    verified_by      INTEGER REFERENCES users(id),
    pharmacist_bsa   REAL,
    given_at         TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_onc_cycles_plan_id ON onc_cycles(plan_id);
CREATE TABLE IF NOT EXISTS onc_cycle_drugs (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id         INTEGER NOT NULL REFERENCES onc_cycles(id),
    regimen_drug_id  INTEGER REFERENCES onc_regimen_drugs(id),
    role             TEXT    NOT NULL,
    generic_name     TEXT    NOT NULL,
    generic_id       INTEGER REFERENCES drug_generics(id),
    route            TEXT    NOT NULL,
    days             TEXT    NOT NULL,
    frequency        TEXT,
    calc_dose        REAL    NOT NULL,
    final_dose       REAL    NOT NULL,
    unit             TEXT    NOT NULL,
    capped           INTEGER NOT NULL DEFAULT 0,
    vesicant         INTEGER NOT NULL DEFAULT 0,
    medication_id    INTEGER REFERENCES medications(id),
    sort_order       INTEGER NOT NULL DEFAULT 0,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_onc_cycle_drugs_cycle_id ON onc_cycle_drugs(cycle_id);
CREATE TABLE IF NOT EXISTS onc_admins (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_drug_id  INTEGER NOT NULL REFERENCES onc_cycle_drugs(id),
    day_no         INTEGER NOT NULL,
    given_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    given_by       INTEGER REFERENCES users(id),
    second_by      INTEGER REFERENCES users(id),
    reaction       TEXT,
    note           TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (cycle_drug_id, day_no)
);
CREATE TABLE IF NOT EXISTS onc_education (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id   INTEGER NOT NULL REFERENCES onc_episodes(id),
    given_to     TEXT,
    educated_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    educated_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_onc_education_episode_id ON onc_education(episode_id);
CREATE TABLE IF NOT EXISTS onc_adherence (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id  INTEGER NOT NULL REFERENCES onc_episodes(id),
    missed      INTEGER NOT NULL DEFAULT 0,
    reason      TEXT,
    checked_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    checked_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_onc_adherence_episode_id ON onc_adherence(episode_id);
CREATE TABLE IF NOT EXISTS onc_toxicities (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id   INTEGER NOT NULL REFERENCES onc_episodes(id),
    term         TEXT    NOT NULL,
    grade        INTEGER NOT NULL,
    note         TEXT,
    recorded_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    recorded_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_onc_toxicities_episode_id ON onc_toxicities(episode_id);
CREATE TABLE IF NOT EXISTS onc_responses (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id   INTEGER NOT NULL REFERENCES onc_episodes(id),
    assessed_on  TEXT    NOT NULL,
    method       TEXT,
    response     TEXT    NOT NULL,
    note         TEXT,
    recorded_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_onc_responses_episode_id ON onc_responses(episode_id);

-- PS patient share (deductible / co-payment) per payer contract and type of care
CREATE TABLE IF NOT EXISTS payer_contract_shares (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id  INTEGER NOT NULL REFERENCES payer_contracts(id),
    care_type    TEXT    NOT NULL,
    pct          REAL    NOT NULL,
    max_amount   REAL,
    UNIQUE (contract_id, care_type)
);

-- BC line cancellation / refund of outpatient bills; CS cashier shifts and payment-method changes
CREATE TABLE IF NOT EXISTS bill_line_cancellations (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    bill_id        INTEGER NOT NULL REFERENCES bills(id),
    bill_item_id   INTEGER,
    description    TEXT    NOT NULL,
    qty            REAL,
    rate           REAL,
    amount         REAL    NOT NULL,
    order_id       INTEGER REFERENCES service_orders(id),
    medication_id  INTEGER REFERENCES medications(id),
    reason         TEXT    NOT NULL,
    note           TEXT,
    refund_mode    TEXT,
    refund_amount  REAL,
    status         TEXT    NOT NULL DEFAULT 'Pending',
    reject_reason  TEXT,
    requested_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    requested_by   INTEGER REFERENCES users(id),
    approved_by    INTEGER REFERENCES users(id),
    done_at        TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_bill_line_cancellations_bill_id ON bill_line_cancellations(bill_id);
CREATE TABLE IF NOT EXISTS cashier_shifts (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id          INTEGER NOT NULL REFERENCES users(id),
    status           TEXT    NOT NULL DEFAULT 'Open',
    opened_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    opening_float    REAL    NOT NULL DEFAULT 0,
    closed_at        TEXT,
    cash_counted     REAL,
    cash_expected    REAL,
    variance         REAL,
    note             TEXT,
    total_collected  REAL,
    total_refunded   REAL,
    received_by      INTEGER REFERENCES users(id),
    received_at      TEXT,
    finance_note     TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_cashier_shifts_user_id ON cashier_shifts(user_id);
CREATE TABLE IF NOT EXISTS payment_mode_changes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    payment_id  INTEGER NOT NULL REFERENCES payments(id),
    old_mode    TEXT,
    new_mode    TEXT    NOT NULL,
    reason      TEXT    NOT NULL,
    changed_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    changed_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_payment_mode_changes_payment_id ON payment_mode_changes(payment_id);

-- FA1 discount authority per user
CREATE TABLE IF NOT EXISTS discount_authority (
    user_id     INTEGER PRIMARY KEY REFERENCES users(id),
    max_pct     REAL,
    max_amount  REAL,
    set_by      INTEGER REFERENCES users(id),
    set_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- FA2 patient advances (deposits on account) and their application to bills
CREATE TABLE IF NOT EXISTS patient_advances (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    adv_no       TEXT    NOT NULL UNIQUE,
    patient_id   INTEGER NOT NULL REFERENCES patients(id),
    amount       REAL    NOT NULL,
    mode         TEXT,
    reference    TEXT,
    note         TEXT,
    status       TEXT    NOT NULL DEFAULT 'Done',
    shift_id     INTEGER REFERENCES cashier_shifts(id),
    print_count  INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by   INTEGER REFERENCES users(id),
    approved_by  INTEGER REFERENCES users(id),
    approved_at  TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_patient_advances_patient_id ON patient_advances(patient_id);
CREATE TABLE IF NOT EXISTS advance_allocations (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id  INTEGER NOT NULL REFERENCES patients(id),
    bill_id     INTEGER NOT NULL REFERENCES bills(id),
    payment_id  INTEGER REFERENCES payments(id),
    amount      REAL    NOT NULL,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_advance_allocations_patient_id ON advance_allocations(patient_id);
CREATE INDEX IF NOT EXISTS ix_advance_allocations_bill_id ON advance_allocations(bill_id);

-- FA3 corporate credit accounts, statements and receipts
CREATE TABLE IF NOT EXISTS corporate_accounts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    code          TEXT    NOT NULL UNIQUE,
    name          TEXT    NOT NULL,
    vat_number    TEXT,
    cr_number     TEXT,
    contact       TEXT,
    credit_limit  REAL,
    credit_days   INTEGER NOT NULL DEFAULT 30,
    on_hold       INTEGER NOT NULL DEFAULT 0,
    active        INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS corporate_statements (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    statement_no  TEXT    NOT NULL UNIQUE,
    account_id    INTEGER NOT NULL REFERENCES corporate_accounts(id),
    period_from   TEXT    NOT NULL,
    period_to     TEXT    NOT NULL,
    total         REAL    NOT NULL,
    paid          REAL    NOT NULL DEFAULT 0,
    due_date      TEXT    NOT NULL,
    status        TEXT    NOT NULL DEFAULT 'Issued',
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by    INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_corporate_statements_account_id ON corporate_statements(account_id);
CREATE TABLE IF NOT EXISTS corporate_statement_bills (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    statement_id  INTEGER NOT NULL REFERENCES corporate_statements(id),
    bill_id       INTEGER NOT NULL REFERENCES bills(id),
    amount        REAL    NOT NULL,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_corporate_statement_bills_statement_id ON corporate_statement_bills(statement_id);
CREATE INDEX IF NOT EXISTS ix_corporate_statement_bills_bill_id ON corporate_statement_bills(bill_id);
CREATE TABLE IF NOT EXISTS corporate_receipts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    statement_id  INTEGER NOT NULL REFERENCES corporate_statements(id),
    amount        REAL    NOT NULL,
    mode          TEXT,
    reference     TEXT,
    received_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    received_by   INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_corporate_receipts_statement_id ON corporate_receipts(statement_id);

-- FA4 card terminal settlements, bank accounts and bank deposits of the cashier hand-over
CREATE TABLE IF NOT EXISTS bank_accounts (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    name    TEXT    NOT NULL,
    iban    TEXT,
    active  INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS card_settlements (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    settle_day      TEXT    NOT NULL,
    terminal        TEXT    NOT NULL,
    batch_ref       TEXT,
    settled_amount  REAL    NOT NULL,
    fee             REAL    NOT NULL DEFAULT 0,
    system_amount   REAL    NOT NULL,
    variance        REAL    NOT NULL,
    status          TEXT    NOT NULL,
    note            TEXT,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by      INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS bank_deposits (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    deposit_no       TEXT    NOT NULL UNIQUE,
    bank_account_id  INTEGER NOT NULL REFERENCES bank_accounts(id),
    amount           REAL    NOT NULL,
    deposited_on     TEXT    NOT NULL,
    slip_ref         TEXT,
    status           TEXT    NOT NULL DEFAULT 'Deposited',
    credited_on      TEXT,
    bank_ref         TEXT,
    credited_by      INTEGER REFERENCES users(id),
    created_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by       INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);

-- FA5 petty cash: imprest funds, vouchers, replenishment claims, cash counts
CREATE TABLE IF NOT EXISTS petty_funds (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    name           TEXT    NOT NULL,
    custodian_id   INTEGER NOT NULL REFERENCES users(id),
    imprest        REAL    NOT NULL,
    voucher_limit  REAL,
    active         INTEGER NOT NULL DEFAULT 1,
    created_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by     INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS petty_replenishments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_no    TEXT    NOT NULL UNIQUE,
    fund_id     INTEGER NOT NULL REFERENCES petty_funds(id),
    amount      REAL    NOT NULL,
    status      TEXT    NOT NULL DEFAULT 'Submitted',
    note        TEXT,
    mode        TEXT,
    reference   TEXT,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by  INTEGER REFERENCES users(id),
    paid_at     TEXT,
    paid_by     INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_petty_replenishments_fund_id ON petty_replenishments(fund_id);
CREATE TABLE IF NOT EXISTS petty_vouchers (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    voucher_no        TEXT    NOT NULL UNIQUE,
    fund_id           INTEGER NOT NULL REFERENCES petty_funds(id),
    payee             TEXT    NOT NULL,
    category          TEXT    NOT NULL,
    amount            REAL    NOT NULL,
    vat               REAL    NOT NULL DEFAULT 0,
    receipt_ref       TEXT,
    description       TEXT,
    status            TEXT    NOT NULL,
    replenishment_id  INTEGER REFERENCES petty_replenishments(id),
    created_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by        INTEGER REFERENCES users(id),
    approved_by       INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_petty_vouchers_fund_id ON petty_vouchers(fund_id);
CREATE TABLE IF NOT EXISTS petty_counts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    fund_id     INTEGER NOT NULL REFERENCES petty_funds(id),
    expected    REAL    NOT NULL,
    counted     REAL    NOT NULL,
    difference  REAL    NOT NULL,
    note        TEXT,
    counted_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    counted_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_petty_counts_fund_id ON petty_counts(fund_id);

-- GL1 general ledger core: chart of accounts, cost centres, fiscal periods, journal vouchers
CREATE TABLE IF NOT EXISTS gl_accounts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    code       TEXT    NOT NULL UNIQUE,
    name       TEXT    NOT NULL,
    name_ar    TEXT,
    type       TEXT    NOT NULL,
    parent_id  INTEGER REFERENCES gl_accounts(id),
    postable   INTEGER NOT NULL DEFAULT 1,
    active     INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS gl_cost_centres (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    code           TEXT    NOT NULL UNIQUE,
    name           TEXT    NOT NULL,
    department_id  INTEGER REFERENCES departments(id),
    active         INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS gl_periods (
    period      TEXT PRIMARY KEY,
    status      TEXT NOT NULL DEFAULT 'Open',
    changed_by  INTEGER REFERENCES users(id),
    changed_at  TEXT
);
CREATE TABLE IF NOT EXISTS gl_journals (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    voucher_no      TEXT    NOT NULL UNIQUE,
    entry_date      TEXT    NOT NULL,
    narration       TEXT    NOT NULL,
    total           REAL    NOT NULL,
    source          TEXT,
    source_id       INTEGER,
    status          TEXT    NOT NULL DEFAULT 'Draft',
    reversed_by_id  INTEGER REFERENCES gl_journals(id),
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by      INTEGER REFERENCES users(id),
    posted_by       INTEGER REFERENCES users(id),
    posted_at       TEXT
);
CREATE INDEX IF NOT EXISTS ix_gl_journals_entry_date ON gl_journals(entry_date);
CREATE TABLE IF NOT EXISTS gl_lines (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    journal_id      INTEGER NOT NULL REFERENCES gl_journals(id),
    account_id      INTEGER NOT NULL REFERENCES gl_accounts(id),
    debit           REAL    NOT NULL DEFAULT 0,
    credit          REAL    NOT NULL DEFAULT 0,
    cost_centre_id  INTEGER REFERENCES gl_cost_centres(id),
    memo            TEXT
);
CREATE INDEX IF NOT EXISTS ix_gl_lines_journal_id ON gl_lines(journal_id);
CREATE INDEX IF NOT EXISTS ix_gl_lines_account_id ON gl_lines(account_id);

-- GL2 automatic postings: rules, per-document state (fingerprint of what was last posted), exceptions
CREATE TABLE IF NOT EXISTS gl_posting_rules (
    rule_key    TEXT PRIMARY KEY,
    account_id  INTEGER NOT NULL REFERENCES gl_accounts(id)
);
CREATE TABLE IF NOT EXISTS gl_doc_state (
    source       TEXT    NOT NULL,
    source_id    INTEGER NOT NULL,
    fingerprint  TEXT    NOT NULL,
    PRIMARY KEY (source, source_id)
);
CREATE TABLE IF NOT EXISTS gl_exceptions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    source     TEXT    NOT NULL,
    source_id  INTEGER NOT NULL,
    label      TEXT,
    problem    TEXT    NOT NULL,
    seen_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS ix_gl_exceptions_source ON gl_exceptions(source, source_id);
CREATE INDEX IF NOT EXISTS ix_gl_journals_source ON gl_journals(source, source_id);

-- GL3 bank reconciliation of a ledger bank account against the bank statement
CREATE TABLE IF NOT EXISTS gl_bank_recs (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id         INTEGER NOT NULL REFERENCES gl_accounts(id),
    statement_date     TEXT    NOT NULL,
    statement_balance  REAL    NOT NULL,
    cleared_balance    REAL    NOT NULL,
    difference         REAL    NOT NULL,
    note               TEXT,
    created_at         TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by         INTEGER REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS ix_gl_bank_recs_account_id ON gl_bank_recs(account_id);

-- HR1 staff file (one row per employee = users row), salary history, leave
CREATE TABLE IF NOT EXISTS hr_profiles (
    user_id          INTEGER PRIMARY KEY REFERENCES users(id),
    nationality      TEXT,
    is_saudi         INTEGER NOT NULL DEFAULT 0,
    id_type          TEXT,
    id_number        TEXT,
    id_expiry        TEXT,
    passport_no      TEXT,
    passport_expiry  TEXT,
    birth_date       TEXT,
    gender           TEXT,
    join_date        TEXT,
    department_id    INTEGER REFERENCES departments(id),
    cost_centre_id   INTEGER REFERENCES gl_cost_centres(id),
    contract_type    TEXT,
    contract_end     TEXT,
    gosi_number      TEXT,
    gosi_new_track   INTEGER NOT NULL DEFAULT 0,
    probation_end    TEXT,
    manager_id       INTEGER REFERENCES users(id),
    iban             TEXT,
    bank_name        TEXT,
    status           TEXT    NOT NULL DEFAULT 'Active',
    updated_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS hr_salaries (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER NOT NULL REFERENCES users(id),
    effective_from  TEXT    NOT NULL,
    basic           REAL    NOT NULL,
    housing         REAL    NOT NULL DEFAULT 0,
    transport       REAL    NOT NULL DEFAULT 0,
    other           REAL    NOT NULL DEFAULT 0,
    note            TEXT,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by      INTEGER REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS ix_hr_salaries_user_id ON hr_salaries(user_id);
CREATE TABLE IF NOT EXISTS hr_leave_types (
    code           TEXT PRIMARY KEY,
    name           TEXT    NOT NULL,
    days_per_year  INTEGER,
    paid_pct       INTEGER NOT NULL DEFAULT 100,
    annual         INTEGER NOT NULL DEFAULT 0,
    active         INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS hr_leaves (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL REFERENCES users(id),
    type_code      TEXT    NOT NULL REFERENCES hr_leave_types(code),
    start_date     TEXT    NOT NULL,
    end_date       TEXT    NOT NULL,
    days           REAL    NOT NULL,
    reason         TEXT,
    status         TEXT    NOT NULL DEFAULT 'Pending',
    decided_by     INTEGER REFERENCES users(id),
    decided_at     TEXT,
    decision_note  TEXT,
    created_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by     INTEGER REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS ix_hr_leaves_user_id ON hr_leaves(user_id);
CREATE TABLE IF NOT EXISTS hr_leave_adjustments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id),
    year        INTEGER NOT NULL,
    days        REAL    NOT NULL,
    note        TEXT    NOT NULL,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by  INTEGER REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS ix_hr_leave_adjustments_user_id ON hr_leave_adjustments(user_id);
-- HR approvals engine: one row per level of a request (leave, requisition, offer, payroll, separation)
CREATE TABLE IF NOT EXISTS hr_approvals (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    kind         TEXT    NOT NULL,
    ref_id       INTEGER NOT NULL,
    level        INTEGER NOT NULL,
    role         TEXT    NOT NULL,
    approver_id  INTEGER REFERENCES users(id),
    status       TEXT    NOT NULL,
    decided_by   INTEGER REFERENCES users(id),
    decided_at   TEXT,
    note         TEXT
);
CREATE INDEX IF NOT EXISTS ix_hr_approvals_ref ON hr_approvals(kind, ref_id);
CREATE INDEX IF NOT EXISTS ix_hr_approvals_approver_id ON hr_approvals(approver_id);

-- HR2 workforce plan: positions per department and yearly salary budgets
CREATE TABLE IF NOT EXISTS hr_positions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    department_id   INTEGER NOT NULL REFERENCES departments(id),
    title           TEXT    NOT NULL,
    grade           TEXT,
    fte             REAL    NOT NULL DEFAULT 1,
    min_salary      REAL,
    max_salary      REAL,
    monthly_cost    REAL,
    saudi_required  INTEGER NOT NULL DEFAULT 0,
    active          INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_hr_positions_department_id ON hr_positions(department_id);
CREATE TABLE IF NOT EXISTS hr_budgets (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    department_id  INTEGER NOT NULL REFERENCES departments(id),
    year           INTEGER NOT NULL,
    amount         REAL    NOT NULL,
    note           TEXT,
    status         TEXT    NOT NULL DEFAULT 'Draft',
    created_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by     INTEGER REFERENCES users(id),
    UNIQUE (department_id, year)
);

-- HR3 recruitment: requisitions, candidates, interviews and scorecards, offers, onboarding checklist
CREATE TABLE IF NOT EXISTS hr_requisitions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    req_no         TEXT    NOT NULL UNIQUE,
    position_id    INTEGER NOT NULL REFERENCES hr_positions(id),
    department_id  INTEGER NOT NULL REFERENCES departments(id),
    headcount      INTEGER NOT NULL DEFAULT 1,
    hired          INTEGER NOT NULL DEFAULT 0,
    reason         TEXT    NOT NULL,
    replacing      TEXT,
    justification  TEXT    NOT NULL,
    needed_by      TEXT,
    status         TEXT    NOT NULL DEFAULT 'Pending',
    created_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by     INTEGER REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS hr_candidates (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    requisition_id  INTEGER NOT NULL REFERENCES hr_requisitions(id),
    full_name       TEXT    NOT NULL,
    phone           TEXT,
    email           TEXT,
    nationality     TEXT,
    is_saudi        INTEGER NOT NULL DEFAULT 0,
    user_type       TEXT,
    source          TEXT,
    cv_note         TEXT,
    stage           TEXT    NOT NULL DEFAULT 'Applied',
    employee_id     INTEGER REFERENCES users(id),
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by      INTEGER REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS ix_hr_candidates_requisition_id ON hr_candidates(requisition_id);
CREATE TABLE IF NOT EXISTS hr_interviews (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id  INTEGER NOT NULL REFERENCES hr_candidates(id),
    scheduled_at  TEXT    NOT NULL,
    mode          TEXT,
    panel         TEXT    NOT NULL,
    status        TEXT    NOT NULL DEFAULT 'Scheduled',
    created_by    INTEGER REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS ix_hr_interviews_candidate_id ON hr_interviews(candidate_id);
CREATE TABLE IF NOT EXISTS hr_interview_scores (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    interview_id    INTEGER NOT NULL REFERENCES hr_interviews(id),
    interviewer_id  INTEGER NOT NULL REFERENCES users(id),
    scores          TEXT    NOT NULL,
    recommendation  TEXT    NOT NULL,
    comment         TEXT,
    scored_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE (interview_id, interviewer_id)
);
CREATE TABLE IF NOT EXISTS hr_offers (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id    INTEGER NOT NULL REFERENCES hr_candidates(id),
    basic           REAL    NOT NULL,
    housing         REAL    NOT NULL DEFAULT 0,
    transport       REAL    NOT NULL DEFAULT 0,
    other           REAL    NOT NULL DEFAULT 0,
    start_date      TEXT    NOT NULL,
    probation_days  INTEGER NOT NULL DEFAULT 0,
    contract_type   TEXT    NOT NULL,
    note            TEXT,
    status          TEXT    NOT NULL DEFAULT 'Pending',
    answered_at     TEXT,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by      INTEGER REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS ix_hr_offers_candidate_id ON hr_offers(candidate_id);
CREATE TABLE IF NOT EXISTS hr_onboarding (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id  INTEGER NOT NULL REFERENCES hr_candidates(id),
    item          TEXT    NOT NULL,
    reference     TEXT,
    done_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    done_by       INTEGER REFERENCES users(id),
    UNIQUE (candidate_id, item)
);

-- HR4 payroll: monthly runs, payslips, employee loans / advances
CREATE TABLE IF NOT EXISTS hr_payroll_runs (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    period         TEXT    NOT NULL UNIQUE,
    status         TEXT    NOT NULL DEFAULT 'Draft',
    employees      INTEGER NOT NULL DEFAULT 0,
    gross          REAL    NOT NULL DEFAULT 0,
    net            REAL    NOT NULL DEFAULT 0,
    gosi_employer  REAL    NOT NULL DEFAULT 0,
    paid_on        TEXT,
    pay_reference  TEXT,
    paid_by        INTEGER REFERENCES users(id),
    created_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by     INTEGER REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS hr_payslips (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id            INTEGER NOT NULL REFERENCES hr_payroll_runs(id),
    user_id           INTEGER NOT NULL REFERENCES users(id),
    department_id     INTEGER REFERENCES departments(id),
    basic             REAL NOT NULL DEFAULT 0,
    housing           REAL NOT NULL DEFAULT 0,
    transport         REAL NOT NULL DEFAULT 0,
    other             REAL NOT NULL DEFAULT 0,
    days              REAL NOT NULL DEFAULT 30,
    unpaid_days       REAL NOT NULL DEFAULT 0,
    unpaid_deduction  REAL NOT NULL DEFAULT 0,
    sick_deduction    REAL NOT NULL DEFAULT 0,
    overtime_hours    REAL NOT NULL DEFAULT 0,
    overtime_amount   REAL NOT NULL DEFAULT 0,
    loan_deduction    REAL NOT NULL DEFAULT 0,
    other_earnings    REAL NOT NULL DEFAULT 0,
    other_deductions  REAL NOT NULL DEFAULT 0,
    gosi_employee     REAL NOT NULL DEFAULT 0,
    gosi_employer     REAL NOT NULL DEFAULT 0,
    gross             REAL NOT NULL DEFAULT 0,
    deductions        REAL NOT NULL DEFAULT 0,
    net               REAL NOT NULL DEFAULT 0,
    iban              TEXT,
    id_number         TEXT,
    note              TEXT,
    UNIQUE (run_id, user_id)
);
CREATE INDEX IF NOT EXISTS ix_hr_payslips_user_id ON hr_payslips(user_id);
CREATE TABLE IF NOT EXISTS hr_loans (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL REFERENCES users(id),
    amount         REAL    NOT NULL,
    instalment     REAL    NOT NULL,
    balance        REAL    NOT NULL,
    start_period   TEXT    NOT NULL,
    reason         TEXT,
    status         TEXT    NOT NULL DEFAULT 'Pending',
    disbursed_on   TEXT,
    disbursed_by   INTEGER REFERENCES users(id),
    created_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by     INTEGER REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS ix_hr_loans_user_id ON hr_loans(user_id);

-- HR5 performance and development
CREATE TABLE IF NOT EXISTS hr_appraisal_cycles (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL,
    year        INTEGER NOT NULL,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by  INTEGER REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS hr_appraisals (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id          INTEGER NOT NULL REFERENCES hr_appraisal_cycles(id),
    user_id           INTEGER NOT NULL REFERENCES users(id),
    manager_id        INTEGER REFERENCES users(id),
    ratings           TEXT,
    average           REAL,
    overall           TEXT,
    goals             TEXT,
    manager_comment   TEXT,
    employee_comment  TEXT,
    status            TEXT    NOT NULL DEFAULT 'Draft',
    submitted_at      TEXT,
    acknowledged_at   TEXT,
    closed_by         INTEGER REFERENCES users(id),
    UNIQUE (cycle_id, user_id)
);
CREATE INDEX IF NOT EXISTS ix_hr_appraisals_manager_id ON hr_appraisals(manager_id);
CREATE TABLE IF NOT EXISTS hr_probation_reviews (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER NOT NULL REFERENCES users(id),
    recommendation  TEXT    NOT NULL,
    comment         TEXT    NOT NULL,
    status          TEXT    NOT NULL DEFAULT 'Recommended',
    recommended_by  INTEGER REFERENCES users(id),
    recommended_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    decided_by      INTEGER REFERENCES users(id),
    decided_at      TEXT
);
CREATE INDEX IF NOT EXISTS ix_hr_probation_reviews_user_id ON hr_probation_reviews(user_id);
CREATE TABLE IF NOT EXISTS hr_training (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL REFERENCES users(id),
    title        TEXT    NOT NULL,
    provider     TEXT,
    held_on      TEXT    NOT NULL,
    hours        REAL,
    cme_points   REAL,
    expires_on   TEXT,
    certificate  TEXT,
    created_by   INTEGER REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS ix_hr_training_user_id ON hr_training(user_id);
CREATE TABLE IF NOT EXISTS hr_disciplinary (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id           INTEGER NOT NULL REFERENCES users(id),
    level             TEXT    NOT NULL,
    incident_date     TEXT    NOT NULL,
    details           TEXT    NOT NULL,
    action            TEXT,
    issued_by         INTEGER REFERENCES users(id),
    issued_at         TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    acknowledged_at   TEXT,
    employee_comment  TEXT
);
CREATE INDEX IF NOT EXISTS ix_hr_disciplinary_user_id ON hr_disciplinary(user_id);
CREATE TABLE IF NOT EXISTS hr_letters (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id),
    kind        TEXT    NOT NULL,
    addressee   TEXT,
    status      TEXT    NOT NULL DEFAULT 'Requested',
    note        TEXT,
    issued_by   INTEGER REFERENCES users(id),
    issued_at   TEXT,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS ix_hr_letters_user_id ON hr_letters(user_id);

-- HR6 separation: resignation / termination, clearance, exit interview, end of service and final settlement
CREATE TABLE IF NOT EXISTS hr_separations (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id            INTEGER NOT NULL REFERENCES users(id),
    kind               TEXT    NOT NULL,
    notice_date        TEXT    NOT NULL,
    last_day           TEXT    NOT NULL,
    reason             TEXT    NOT NULL,
    notice_note        TEXT,
    full_award_reason  TEXT,
    status             TEXT    NOT NULL DEFAULT 'Pending',
    exit_reasons       TEXT,
    exit_feedback      TEXT,
    would_return       INTEGER,
    created_at         TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by         INTEGER REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS ix_hr_separations_user_id ON hr_separations(user_id);
CREATE TABLE IF NOT EXISTS hr_clearance (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    separation_id  INTEGER NOT NULL REFERENCES hr_separations(id),
    item           TEXT    NOT NULL,
    note           TEXT,
    cleared_by     INTEGER REFERENCES users(id),
    cleared_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE (separation_id, item)
);
CREATE TABLE IF NOT EXISTS hr_settlements (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    separation_id     INTEGER NOT NULL REFERENCES hr_separations(id),
    wage              REAL    NOT NULL,
    years             REAL    NOT NULL,
    award             REAL    NOT NULL,
    factor            REAL    NOT NULL,
    salary_days       REAL    NOT NULL DEFAULT 0,
    salary            REAL    NOT NULL DEFAULT 0,
    leave_days        REAL    NOT NULL DEFAULT 0,
    leave             REAL    NOT NULL DEFAULT 0,
    loans             REAL    NOT NULL DEFAULT 0,
    other_deductions  REAL    NOT NULL DEFAULT 0,
    gross             REAL    NOT NULL,
    net               REAL    NOT NULL,
    status            TEXT    NOT NULL DEFAULT 'Draft',
    paid_on           TEXT,
    pay_reference     TEXT,
    created_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by        INTEGER REFERENCES users(id),
    approved_by       INTEGER REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS ix_hr_settlements_separation_id ON hr_settlements(separation_id);

-- LQC laboratory quality control: control lots, QC runs and values, external quality assessment, settings
CREATE TABLE IF NOT EXISTS lab_qc_materials (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    parameter_id  INTEGER NOT NULL REFERENCES lab_parameters(id),
    level         TEXT    NOT NULL,
    lot_no        TEXT    NOT NULL,
    manufacturer  TEXT,
    expiry        TEXT,
    mean          REAL    NOT NULL,
    sd            REAL    NOT NULL,
    active        INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by    INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_lab_qc_materials_parameter_id ON lab_qc_materials(parameter_id);
CREATE TABLE IF NOT EXISTS lab_qc_runs (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    parameter_id       INTEGER NOT NULL REFERENCES lab_parameters(id),
    run_at             TEXT    NOT NULL,
    analyser           TEXT,
    status             TEXT    NOT NULL,
    rules              TEXT,
    corrective_action  TEXT,
    performed_by       INTEGER REFERENCES users(id),
    reviewed_by        INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_lab_qc_runs_parameter ON lab_qc_runs(parameter_id, run_at);
CREATE TABLE IF NOT EXISTS lab_qc_values (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id       INTEGER NOT NULL REFERENCES lab_qc_runs(id),
    material_id  INTEGER NOT NULL REFERENCES lab_qc_materials(id),
    value        REAL    NOT NULL,
    z            REAL    NOT NULL,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_lab_qc_values_run_id ON lab_qc_values(run_id);
CREATE INDEX IF NOT EXISTS ix_lab_qc_values_material_id ON lab_qc_values(material_id);
CREATE TABLE IF NOT EXISTS lab_eqa (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    scheme           TEXT    NOT NULL,
    event            TEXT    NOT NULL,
    sample_id        TEXT,
    parameter_id     INTEGER NOT NULL REFERENCES lab_parameters(id),
    result           REAL    NOT NULL,
    target           REAL    NOT NULL,
    sd               REAL,
    low              REAL,
    high             REAL,
    sdi              REAL,
    outcome          TEXT    NOT NULL,
    investigation    TEXT,
    investigated_by  INTEGER REFERENCES users(id),
    created_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by       INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS lab_qc_settings (
    id               INTEGER PRIMARY KEY CHECK (id = 1),
    validity_hours   INTEGER,
    stat_minutes     INTEGER,
    routine_minutes  INTEGER,
    facility_id INTEGER NOT NULL DEFAULT 1
);

-- Server-side session register (OWASP ASVS 3.3.1): signing out or the idle timeout ends the session here, so a copy
-- of the session cookie stops working; sessions also end 8 hours after sign-in.
CREATE TABLE IF NOT EXISTS user_sessions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    sid           TEXT    NOT NULL UNIQUE,
    user_id       INTEGER NOT NULL REFERENCES users(id),
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    last_seen     TEXT,
    ended_at      TEXT,
    ended_reason  TEXT,
    ip            TEXT,
    user_agent    TEXT
);
CREATE INDEX IF NOT EXISTS ix_user_sessions_user_id ON user_sessions(user_id);

-- Dietary & Nutrition: diet type master, inpatient diet orders, 24-hour nutritional screening, meal trays
CREATE TABLE IF NOT EXISTS diet_types (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    code          TEXT    NOT NULL UNIQUE,
    name          TEXT    NOT NULL,
    name_ar       TEXT,
    category      TEXT    NOT NULL DEFAULT 'Regular'
                  CHECK (category IN ('Regular', 'Texture', 'Therapeutic', 'NPO', 'Fluid', 'Enteral')),
    description   TEXT,
    default_kcal  INTEGER,
    active        INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS diet_orders (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id      INTEGER NOT NULL REFERENCES admissions(id),
    patient_id        INTEGER NOT NULL REFERENCES patients(id),
    diet_type_id      INTEGER NOT NULL REFERENCES diet_types(id),
    diet_name         TEXT    NOT NULL,
    consistency       TEXT    NOT NULL DEFAULT 'Regular',
    fluid_limit_ml    INTEGER,
    kcal_target       INTEGER,
    restrictions      TEXT,
    allergen_override TEXT,
    notes             TEXT,
    status            TEXT    NOT NULL DEFAULT 'Active' CHECK (status IN ('Active', 'Stopped')),
    started_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    ordered_by        INTEGER REFERENCES users(id),
    stopped_at        TEXT,
    stopped_by        INTEGER REFERENCES users(id),
    stop_reason       TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_diet_orders_admission_id ON diet_orders(admission_id);
CREATE INDEX IF NOT EXISTS ix_diet_orders_patient_id ON diet_orders(patient_id);
CREATE INDEX IF NOT EXISTS ix_diet_orders_status ON diet_orders(status);

CREATE TABLE IF NOT EXISTS nutrition_screens (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id     INTEGER NOT NULL REFERENCES admissions(id),
    patient_id       INTEGER NOT NULL REFERENCES patients(id),
    weight_kg        REAL,
    height_cm        REAL,
    bmi              REAL,
    weight_loss      TEXT    NOT NULL DEFAULT 'No',
    poor_intake      INTEGER NOT NULL DEFAULT 0,
    severe_illness   INTEGER NOT NULL DEFAULT 0,
    score            INTEGER NOT NULL DEFAULT 0,
    risk_level       TEXT    NOT NULL CHECK (risk_level IN ('Low', 'Moderate', 'High')),
    needs_dietitian  INTEGER NOT NULL DEFAULT 0,
    assessment_notes TEXT,
    plan             TEXT,
    follow_up_date   TEXT,
    screened_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    screened_by      INTEGER REFERENCES users(id),
    assessed_at      TEXT,
    assessed_by      INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_nutrition_screens_admission_id ON nutrition_screens(admission_id);
CREATE INDEX IF NOT EXISTS ix_nutrition_screens_patient_id ON nutrition_screens(patient_id);

CREATE TABLE IF NOT EXISTS diet_trays (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id      INTEGER NOT NULL REFERENCES diet_orders(id),
    admission_id  INTEGER NOT NULL REFERENCES admissions(id),
    patient_id    INTEGER NOT NULL REFERENCES patients(id),
    tray_no       TEXT    NOT NULL UNIQUE,
    meal_date     TEXT    NOT NULL,
    meal_slot     TEXT    NOT NULL CHECK (meal_slot IN ('Breakfast', 'Lunch', 'Dinner', 'Snack')),
    diet_name     TEXT    NOT NULL,
    consistency   TEXT    NOT NULL,
    allergens     TEXT,
    restrictions  TEXT,
    status        TEXT    NOT NULL DEFAULT 'Planned'
                  CHECK (status IN ('Planned', 'Prepared', 'Delivered', 'Held', 'Cancelled')),
    intake_pct    INTEGER,
    intake_note   TEXT,
    prepared_at   TEXT,
    prepared_by   INTEGER REFERENCES users(id),
    delivered_at  TEXT,
    delivered_by  INTEGER REFERENCES users(id),
    recorded_at   TEXT,
    recorded_by   INTEGER REFERENCES users(id),
    note          TEXT,
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (admission_id, meal_date, meal_slot)
);
CREATE INDEX IF NOT EXISTS ix_diet_trays_meal_date ON diet_trays(meal_date);
CREATE INDEX IF NOT EXISTS ix_diet_trays_patient_id ON diet_trays(patient_id);
CREATE INDEX IF NOT EXISTS ix_diet_trays_admission_id ON diet_trays(admission_id);

-- Dialysis / Nephrology: chairs (serology isolation), patients, vascular access, sessions, flowsheet, RO water QC
CREATE TABLE IF NOT EXISTS dialysis_chairs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    code        TEXT    NOT NULL UNIQUE,
    name        TEXT    NOT NULL,
    zone        TEXT    NOT NULL DEFAULT 'General'
                CHECK (zone IN ('General', 'Hep B isolation', 'Hep C isolation', 'HIV isolation')),
    machine_no  TEXT,
    active      INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS dialysis_patients (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id          INTEGER NOT NULL REFERENCES patients(id),
    diagnosis           TEXT,
    serology_status     TEXT    NOT NULL DEFAULT 'Unknown'
                        CHECK (serology_status IN ('Negative', 'Hep B positive', 'Hep C positive', 'HIV positive', 'Unknown')),
    serology_checked_on TEXT,
    dry_weight_kg       REAL,
    sessions_per_week   INTEGER NOT NULL DEFAULT 3,
    duration_min        INTEGER NOT NULL DEFAULT 240,
    dialyser            TEXT,
    heparin_protocol    TEXT,
    default_chair_id    INTEGER REFERENCES dialysis_chairs(id),
    status              TEXT    NOT NULL DEFAULT 'Active'
                        CHECK (status IN ('Active', 'On hold', 'Transplanted', 'Transferred', 'Deceased')),
    notes               TEXT,
    enrolled_at         TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    enrolled_by         INTEGER REFERENCES users(id),
    updated_at          TEXT,
    updated_by          INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_dialysis_patients_patient_id ON dialysis_patients(patient_id);
CREATE INDEX IF NOT EXISTS ix_dialysis_patients_status ON dialysis_patients(status);

CREATE TABLE IF NOT EXISTS dialysis_access (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    dp_id       INTEGER NOT NULL REFERENCES dialysis_patients(id),
    patient_id  INTEGER NOT NULL REFERENCES patients(id),
    kind        TEXT    NOT NULL,
    site        TEXT    NOT NULL,
    placed_on   TEXT,
    removed_on  TEXT,
    status      TEXT    NOT NULL DEFAULT 'Active'
                CHECK (status IN ('Active', 'Maturing', 'Failed', 'Removed')),
    note        TEXT,
    recorded_at TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    recorded_by INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_dialysis_access_dp_id ON dialysis_access(dp_id);
CREATE INDEX IF NOT EXISTS ix_dialysis_access_patient_id ON dialysis_access(patient_id);

CREATE TABLE IF NOT EXISTS dialysis_sessions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    session_no     TEXT    NOT NULL UNIQUE,
    dp_id          INTEGER NOT NULL REFERENCES dialysis_patients(id),
    patient_id     INTEGER NOT NULL REFERENCES patients(id),
    chair_id       INTEGER NOT NULL REFERENCES dialysis_chairs(id),
    access_id      INTEGER REFERENCES dialysis_access(id),
    session_date   TEXT    NOT NULL,
    shift          TEXT    NOT NULL CHECK (shift IN ('Morning', 'Afternoon', 'Evening')),
    status         TEXT    NOT NULL DEFAULT 'Scheduled'
                   CHECK (status IN ('Scheduled', 'In progress', 'Completed', 'Missed', 'Cancelled')),
    dialyser_lot   TEXT,
    consumables    TEXT,
    pre_weight_kg  REAL,
    target_uf_ml   INTEGER,
    pre_bp_sys     INTEGER,
    pre_bp_dia     INTEGER,
    pre_pulse      INTEGER,
    pre_temp       REAL,
    access_check   TEXT,
    post_weight_kg REAL,
    actual_uf_ml   INTEGER,
    post_bp_sys    INTEGER,
    post_bp_dia    INTEGER,
    post_pulse     INTEGER,
    ktv            REAL,
    urr_pct        REAL,
    started_at     TEXT,
    ended_at       TEXT,
    complications  TEXT,
    notes          TEXT,
    created_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by     INTEGER REFERENCES users(id),
    completed_by   INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_dialysis_sessions_date ON dialysis_sessions(session_date, shift);
CREATE INDEX IF NOT EXISTS ix_dialysis_sessions_dp_id ON dialysis_sessions(dp_id);
CREATE INDEX IF NOT EXISTS ix_dialysis_sessions_patient_id ON dialysis_sessions(patient_id);

CREATE TABLE IF NOT EXISTS dialysis_obs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    INTEGER NOT NULL REFERENCES dialysis_sessions(id),
    observed_at   TEXT    NOT NULL,
    bp_sys        INTEGER,
    bp_dia        INTEGER,
    pulse         INTEGER,
    bfr_ml_min    INTEGER,
    dfr_ml_min    INTEGER,
    uf_rate_ml_h  INTEGER,
    vp_mmhg       INTEGER,
    tmp_mmhg      INTEGER,
    heparin_given TEXT,
    note          TEXT,
    recorded_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    recorded_by   INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_dialysis_obs_session_id ON dialysis_obs(session_id);

CREATE TABLE IF NOT EXISTS dialysis_water_qc (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    tested_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    sample_point     TEXT    NOT NULL,
    hardness_ppm     REAL,
    chlorine_ppm     REAL,
    conductivity     REAL,
    endotoxin_eu_ml  REAL,
    bacteria_cfu_ml  REAL,
    status           TEXT    NOT NULL CHECK (status IN ('Pass', 'Fail')),
    action_taken     TEXT,
    tested_by        INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_dialysis_water_qc_tested_at ON dialysis_water_qc(tested_at);

-- Dietary: outpatient nutrition counselling (a doctor refers an OP visit; the dietitian records the counselling)
CREATE TABLE IF NOT EXISTS nutrition_consults (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    encounter_id    INTEGER NOT NULL REFERENCES encounters(id),
    patient_id      INTEGER NOT NULL REFERENCES patients(id),
    reason          TEXT    NOT NULL,
    status          TEXT    NOT NULL DEFAULT 'Referred' CHECK (status IN ('Referred', 'Completed', 'Cancelled')),
    referred_by     INTEGER REFERENCES users(id),
    referred_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    weight_kg       REAL,
    height_cm       REAL,
    bmi             REAL,
    assessment      TEXT,
    diet_advice     TEXT,
    goals           TEXT,
    follow_up_date  TEXT,
    counselled_by   INTEGER REFERENCES users(id),
    counselled_at   TEXT,
    cancel_reason   TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_nutrition_consults_encounter_id ON nutrition_consults(encounter_id);
CREATE INDEX IF NOT EXISTS ix_nutrition_consults_patient_id ON nutrition_consults(patient_id);

-- Dietary: extra food for the patient and companion (bystander) meals, requested by the doctor or the nurse
CREATE TABLE IF NOT EXISTS meal_requests (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id    INTEGER NOT NULL REFERENCES admissions(id),
    patient_id      INTEGER NOT NULL REFERENCES patients(id),
    kind            TEXT    NOT NULL CHECK (kind IN ('Extra for patient', 'Companion')),
    meal_date       TEXT    NOT NULL,
    meal_slot       TEXT    NOT NULL CHECK (meal_slot IN ('Breakfast', 'Lunch', 'Dinner', 'Snack')),
    qty             INTEGER NOT NULL DEFAULT 1,
    item            TEXT    NOT NULL,
    companion_name  TEXT,
    chargeable      INTEGER NOT NULL DEFAULT 0,
    diet_name       TEXT,
    exclusions      TEXT,
    allergens       TEXT,
    note            TEXT,
    status          TEXT    NOT NULL DEFAULT 'Requested'
                    CHECK (status IN ('Requested', 'Prepared', 'Delivered', 'Cancelled')),
    requested_by    INTEGER REFERENCES users(id),
    requester_role  TEXT    NOT NULL,
    requested_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_by      INTEGER REFERENCES users(id),
    updated_at      TEXT,
    cancel_reason   TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_meal_requests_admission_id ON meal_requests(admission_id);
CREATE INDEX IF NOT EXISTS ix_meal_requests_patient_id ON meal_requests(patient_id);
CREATE INDEX IF NOT EXISTS ix_meal_requests_meal ON meal_requests(meal_date, meal_slot);

-- Dietary: a nurse's diet order (for a named doctor) waits for the dietitian; a dietitian's change of an existing diet
-- waits for the doctor's confirmation (EMR, or by phone with read-back)
CREATE TABLE IF NOT EXISTS diet_order_requests (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id      INTEGER NOT NULL REFERENCES admissions(id),
    patient_id        INTEGER NOT NULL REFERENCES patients(id),
    kind              TEXT    NOT NULL CHECK (kind IN ('Nurse order', 'Dietitian change')),
    status            TEXT    NOT NULL DEFAULT 'Pending'
                      CHECK (status IN ('Pending', 'Accepted', 'Rejected', 'Confirmed', 'Declined', 'Cancelled')),
    diet_type_id      INTEGER NOT NULL REFERENCES diet_types(id),
    diet_name         TEXT    NOT NULL,
    default_kcal      INTEGER,
    consistency       TEXT    NOT NULL,
    kcal_target       INTEGER,
    fluid_limit_ml    INTEGER,
    restrictions      TEXT,
    notes             TEXT,
    allergen_override TEXT,
    exclusions        TEXT,
    source            TEXT    NOT NULL,
    doctor_id         INTEGER REFERENCES doctors(id),
    npo               INTEGER NOT NULL DEFAULT 0,
    requested_by      INTEGER REFERENCES users(id),
    requested_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    decided_by        INTEGER REFERENCES users(id),
    decided_at        TEXT,
    decision_note     TEXT,
    confirmed_via     TEXT,
    read_back         INTEGER NOT NULL DEFAULT 0,
    order_id          INTEGER REFERENCES diet_orders(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_diet_order_requests_admission_id ON diet_order_requests(admission_id);
CREATE INDEX IF NOT EXISTS ix_diet_order_requests_patient_id ON diet_order_requests(patient_id);

-- Dialysis: medicines given in a session (EPO, iron …) from the visit's prescriptions
CREATE TABLE IF NOT EXISTS dialysis_session_meds (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id     INTEGER NOT NULL REFERENCES dialysis_sessions(id),
    medication_id  INTEGER NOT NULL REFERENCES medications(id),
    drug           TEXT    NOT NULL,
    dose           TEXT,
    route          TEXT,
    given_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    given_by       INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (session_id, medication_id)
);
CREATE INDEX IF NOT EXISTS ix_dialysis_session_meds_session_id ON dialysis_session_meds(session_id);

-- Dialysis D1 (21 Dec): the nephrologist's dialysis order from the EMR (signed; a new order supersedes the old one)
CREATE TABLE IF NOT EXISTS dialysis_orders (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    order_no              TEXT    NOT NULL UNIQUE,              -- DO2026000001
    patient_id            INTEGER NOT NULL REFERENCES patients(id),
    dp_id                 INTEGER REFERENCES dialysis_patients(id),  -- NULL until the unit enrols the patient
    encounter_id          INTEGER REFERENCES encounters(id),    -- the visit it was ordered on (payer for the sessions)
    doctor_id             INTEGER REFERENCES doctors(id),
    modality              TEXT    NOT NULL DEFAULT 'HD' CHECK (modality IN ('HD', 'HDF', 'Acute HD', 'SLED')),
    setting               TEXT    NOT NULL DEFAULT 'OP' CHECK (setting IN ('OP', 'IP')),
    sessions_per_week     INTEGER NOT NULL DEFAULT 3,
    days                  TEXT,                                 -- Sat,Mon,Wed
    shift                 TEXT,
    duration_min          INTEGER NOT NULL DEFAULT 240,
    blood_flow_ml_min     INTEGER,
    dialysate_flow_ml_min INTEGER,
    dialyser              TEXT,
    dialysate             TEXT,
    anticoagulation       TEXT,
    dry_weight_kg         REAL,
    reason                TEXT,
    valid_from            TEXT    NOT NULL,
    valid_to              TEXT,
    status                TEXT    NOT NULL DEFAULT 'Active' CHECK (status IN ('Active', 'Superseded', 'Stopped')),
    supersedes_id         INTEGER REFERENCES dialysis_orders(id),
    stop_reason           TEXT,
    signed_by             INTEGER REFERENCES users(id),
    signed_at             TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    stopped_by            INTEGER REFERENCES users(id),
    stopped_at            TEXT,
    accepted_by           INTEGER REFERENCES users(id),
    accepted_at           TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_dialysis_orders_patient_id ON dialysis_orders(patient_id);
CREATE INDEX IF NOT EXISTS ix_dialysis_orders_dp_id ON dialysis_orders(dp_id);

-- standing session medicines of an order (EPO, iron …), copied onto each session's visit when due
CREATE TABLE IF NOT EXISTS dialysis_order_meds (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id     INTEGER NOT NULL REFERENCES dialysis_orders(id),
    drug         TEXT    NOT NULL,
    generic_id   INTEGER REFERENCES drug_generics(id),
    dose_id      INTEGER REFERENCES drug_doses(id),
    item_id      INTEGER REFERENCES drug_items(id),
    dose         TEXT,
    route        TEXT,
    schedule     TEXT    NOT NULL DEFAULT 'Every session',
    instructions TEXT,
    active       INTEGER NOT NULL DEFAULT 1,
    created_by   INTEGER REFERENCES users(id),
    created_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_dialysis_order_meds_order_id ON dialysis_order_meds(order_id);

-- Dialysis D2: the insurer's block approval of sessions (number approved, validity, amount per session)
CREATE TABLE IF NOT EXISTS dialysis_approvals (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    dp_id              INTEGER NOT NULL REFERENCES dialysis_patients(id),
    patient_id         INTEGER NOT NULL REFERENCES patients(id),
    insurance_id       INTEGER REFERENCES patient_insurance(id),
    approval_no        TEXT    NOT NULL,
    sessions_approved  INTEGER NOT NULL,
    valid_from         TEXT    NOT NULL,
    valid_to           TEXT    NOT NULL,
    amount_per_session REAL,
    status             TEXT    NOT NULL DEFAULT 'Active' CHECK (status IN ('Active', 'Cancelled')),
    note               TEXT,
    created_by         INTEGER REFERENCES users(id),
    created_at         TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_dialysis_approvals_dp_id ON dialysis_approvals(dp_id);
CREATE INDEX IF NOT EXISTS ix_dialysis_approvals_patient_id ON dialysis_approvals(patient_id);

-- consumables kit per modality (issued from the dialysis sub-store in one go)
CREATE TABLE IF NOT EXISTS dialysis_kit_items (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    modality  TEXT    NOT NULL,
    item_id   INTEGER NOT NULL REFERENCES drug_items(id),
    qty       REAL    NOT NULL,
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (modality, item_id)
);

-- consumables and medicines issued to a session (bill sections)
CREATE TABLE IF NOT EXISTS dialysis_session_items (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    INTEGER NOT NULL REFERENCES dialysis_sessions(id),
    kind          TEXT    NOT NULL CHECK (kind IN ('Consumable', 'Medicine')),
    item_id       INTEGER NOT NULL REFERENCES drug_items(id),
    qty           REAL    NOT NULL,
    bill_id       INTEGER REFERENCES bills(id),
    bill_item_id  INTEGER REFERENCES bill_items(id),
    medication_id INTEGER REFERENCES medications(id),
    issued_by     INTEGER REFERENCES users(id),
    issued_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_dialysis_session_items_session_id ON dialysis_session_items(session_id);

-- Ambulance & Fleet (AMB-1): the hospital's own vehicles, their shift readiness checks and the checklist master.
CREATE TABLE IF NOT EXISTS amb_vehicles (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    code               TEXT    NOT NULL UNIQUE COLLATE NOCASE,   -- AMB-01
    plate_no           TEXT    NOT NULL COLLATE NOCASE,
    vehicle_type       TEXT    NOT NULL CHECK (vehicle_type IN ('Ambulance', 'Support vehicle')),
    make               TEXT,
    model              TEXT,
    model_year         INTEGER,
    base               TEXT,
    capacity           INTEGER NOT NULL DEFAULT 1,
    service_level      TEXT    NOT NULL DEFAULT 'BLS'
                         CHECK (service_level IN ('BLS', 'ALS', 'Critical care')),
    has_incubator      INTEGER NOT NULL DEFAULT 0,                 -- AMB-3: neonatal transfers need the incubator
    status             TEXT    NOT NULL DEFAULT 'Available'
                       CHECK (status IN ('Available', 'On trip', 'Out of service', 'Decommissioned')),
    registration_expiry TEXT,
    insurance_expiry   TEXT,
    notes              TEXT,
    active             INTEGER NOT NULL DEFAULT 1,
    created_at         TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by         INTEGER REFERENCES users(id),
    updated_at         TEXT,
    updated_by         INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_amb_vehicles_status ON amb_vehicles(status, active);

CREATE TABLE IF NOT EXISTS amb_checklist_items (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    section       TEXT    NOT NULL CHECK (section IN ('Equipment', 'Medication', 'Safety', 'Documentation')),
    text          TEXT    NOT NULL,
    expected_qty  INTEGER NOT NULL DEFAULT 1 CHECK (expected_qty >= 0),
    sort          INTEGER NOT NULL DEFAULT 0,
    active        INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE (section, text)
);
CREATE INDEX IF NOT EXISTS ix_amb_checklist_items_active ON amb_checklist_items(active, section, sort);

CREATE TABLE IF NOT EXISTS amb_checks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    check_no    TEXT    NOT NULL UNIQUE,                        -- AMBC2026000001
    vehicle_id  INTEGER NOT NULL REFERENCES amb_vehicles(id),
    shift       TEXT    NOT NULL CHECK (shift IN ('Morning', 'Afternoon', 'Night')),
    checked_at  TEXT    NOT NULL,
    result      TEXT    NOT NULL CHECK (result IN ('Pass', 'Fail')),
    note        TEXT,                                           -- action taken when a line failed
    checked_by  INTEGER REFERENCES users(id),
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_amb_checks_vehicle_at ON amb_checks(vehicle_id, checked_at DESC);
CREATE INDEX IF NOT EXISTS ix_amb_checks_result ON amb_checks(result);

-- Each line snapshots the checklist text / quantity: an old check stays truthful after the master is edited.
CREATE TABLE IF NOT EXISTS amb_check_lines (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    check_id      INTEGER NOT NULL REFERENCES amb_checks(id),
    item_id       INTEGER REFERENCES amb_checklist_items(id),
    section       TEXT    NOT NULL,
    name          TEXT    NOT NULL,
    expected_qty  INTEGER NOT NULL DEFAULT 1,
    found_qty     INTEGER NOT NULL DEFAULT 0,
    result        TEXT    NOT NULL CHECK (result IN ('OK', 'Missing', 'Damaged', 'Expired', 'Not applicable')),
    seal_no       TEXT,
    lot_no        TEXT,
    expiry_date   TEXT,
    note          TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_amb_check_lines_check_id ON amb_check_lines(check_id);

-- AMB-2: transport requests and dispatch (trip timestamps move vehicle status).
CREATE TABLE IF NOT EXISTS amb_requests (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    request_no        TEXT    NOT NULL UNIQUE,                     -- AMR2026000001
    source            TEXT    NOT NULL CHECK (source IN ('ER transfer out', 'ICU transfer', 'NICU transfer', 'IP transfer', 'Inpatient discharge', 'Inbound referral', 'Intra-campus', 'Event standby')),
    urgency           TEXT    NOT NULL DEFAULT 'Routine' CHECK (urgency IN ('Life-saving < 24 h', 'Urgent', 'Routine')),
    level_needed      TEXT    NOT NULL DEFAULT 'BLS' CHECK (level_needed IN ('BLS', 'ALS', 'Critical care')),
    status            TEXT    NOT NULL DEFAULT 'Requested' CHECK (status IN ('Requested', 'Dispatched', 'Completed', 'Cancelled', 'Diverted')),
    patient_id        INTEGER REFERENCES patients(id),
    encounter_id      INTEGER REFERENCES encounters(id),
    admission_id      INTEGER REFERENCES admissions(id),
    icu_episode_id    INTEGER,
    nicu_episode_id   INTEGER,
    from_location     TEXT,
    to_location       TEXT,
    mrc_ehala_ref     TEXT,
    lifeline_1937     TEXT,
    receiving_physician TEXT,
    receiving_accepted_at TEXT,
    consent_by        TEXT,
    unstable_reason   TEXT,
    need_oxygen       INTEGER NOT NULL DEFAULT 0,
    need_ventilator   INTEGER NOT NULL DEFAULT 0,
    need_incubator    INTEGER NOT NULL DEFAULT 0,
    need_isolation    INTEGER NOT NULL DEFAULT 0,
    note              TEXT,
    requested_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    requested_by      INTEGER REFERENCES users(id),
    updated_at        TEXT,
    updated_by        INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_amb_requests_status ON amb_requests(status, urgency, requested_at);
CREATE INDEX IF NOT EXISTS ix_amb_requests_patient ON amb_requests(patient_id);

CREATE TABLE IF NOT EXISTS amb_trips (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_no         TEXT    NOT NULL UNIQUE,                       -- AMT2026000001
    request_id      INTEGER NOT NULL REFERENCES amb_requests(id),
    vehicle_id      INTEGER NOT NULL REFERENCES amb_vehicles(id),
    status          TEXT    NOT NULL DEFAULT 'Dispatched' CHECK (status IN ('Dispatched', 'At pick-up', 'Patient loaded', 'Arrived', 'Handover done', 'Back in service', 'Cancelled', 'Diverted')),
    dispatched_at   TEXT    NOT NULL,
    at_pickup_at    TEXT,
    loaded_at       TEXT,
    arrived_at      TEXT,
    handover_at     TEXT,
    back_in_service_at TEXT,
    cancelled_at    TEXT,
    diverted_at     TEXT,
    cancel_reason   TEXT,
    divert_reason   TEXT,
    divert_1937_ref TEXT,
    crew_note       TEXT,
    dispatched_by   INTEGER REFERENCES users(id),
    updated_at      TEXT,
    updated_by      INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_amb_trips_request ON amb_trips(request_id);
CREATE INDEX IF NOT EXISTS ix_amb_trips_vehicle ON amb_trips(vehicle_id, status);
CREATE INDEX IF NOT EXISTS ix_amb_trips_status ON amb_trips(status);

-- AMB-3: EMS staff profiles, shift crew rosters (one roster per vehicle / date / shift) and the crew snapshot
-- taken at dispatch. Competence is checked on the roster; an EMS supervisor may override with a reason.
CREATE TABLE IF NOT EXISTS amb_staff (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id               INTEGER NOT NULL UNIQUE REFERENCES users(id),
    ems_role              TEXT    NOT NULL CHECK (ems_role IN ('Driver', 'EMT', 'Paramedic', 'Nurse', 'Physician')),
    icu_nurse             INTEGER NOT NULL DEFAULT 0,
    nicu_nurse            INTEGER NOT NULL DEFAULT 0,
    driver_licence_no     TEXT,
    driver_licence_expiry TEXT,
    active                INTEGER NOT NULL DEFAULT 1,
    notes                 TEXT,
    created_at            TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by            INTEGER REFERENCES users(id),
    updated_at            TEXT,
    updated_by            INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_amb_staff_active ON amb_staff(active, ems_role);

CREATE TABLE IF NOT EXISTS amb_crew_shifts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    roster_no   TEXT    NOT NULL UNIQUE,                           -- AMCR2026000001
    vehicle_id  INTEGER NOT NULL REFERENCES amb_vehicles(id),
    shift_date  TEXT    NOT NULL,
    shift       TEXT    NOT NULL CHECK (shift IN ('Morning', 'Afternoon', 'Night')),
    status      TEXT    NOT NULL DEFAULT 'Active' CHECK (status IN ('Active', 'Cancelled')),
    note        TEXT,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by  INTEGER REFERENCES users(id),
    updated_at  TEXT,
    updated_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_amb_crew_shifts_slot ON amb_crew_shifts(vehicle_id, shift_date, shift)
    WHERE status = 'Active';
CREATE INDEX IF NOT EXISTS ix_amb_crew_shifts_lookup ON amb_crew_shifts(shift_date, shift, vehicle_id);

CREATE TABLE IF NOT EXISTS amb_crew_members (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    shift_id        INTEGER NOT NULL REFERENCES amb_crew_shifts(id),
    user_id         INTEGER NOT NULL REFERENCES users(id),
    staff_id        INTEGER REFERENCES amb_staff(id),
    full_name       TEXT    NOT NULL,                              -- snapshot at rostering
    crew_role       TEXT    NOT NULL CHECK (crew_role IN ('Driver', 'EMT', 'Paramedic', 'Nurse', 'Physician')),
    icu_nurse       INTEGER NOT NULL DEFAULT 0,
    nicu_nurse      INTEGER NOT NULL DEFAULT 0,
    override_reason TEXT,
    override_by     INTEGER REFERENCES users(id),
    override_at     TEXT,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_amb_crew_members_shift_id ON amb_crew_members(shift_id);

CREATE TABLE IF NOT EXISTS amb_trip_crew (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id        INTEGER NOT NULL REFERENCES amb_trips(id),
    crew_shift_id  INTEGER REFERENCES amb_crew_shifts(id),
    user_id        INTEGER REFERENCES users(id),
    full_name      TEXT    NOT NULL,
    crew_role      TEXT    NOT NULL,
    icu_nurse      INTEGER NOT NULL DEFAULT 0,
    nicu_nurse     INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_amb_trip_crew_trip_id ON amb_trip_crew(trip_id);

-- AMB-4: electronic patient care record (ePCR) per trip: pre-transfer checklist, en-route vitals,
-- interventions, medicines, events and the structured handover.
CREATE TABLE IF NOT EXISTS amb_transfer_records (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    record_no       TEXT    NOT NULL UNIQUE,                       -- AECR...
    trip_id         INTEGER NOT NULL UNIQUE REFERENCES amb_trips(id),
    status          TEXT    NOT NULL DEFAULT 'Started'
                    CHECK (status IN ('Started', 'In transit', 'Completed')),
    started_at      TEXT    NOT NULL,
    departed_at     TEXT,
    arrived_at      TEXT,
    handed_over_at  TEXT,
    closed_at       TEXT,
    checklist       TEXT,                                          -- JSON array of {item, result, note}
    checklist_complete INTEGER NOT NULL DEFAULT 0,
    rstp_score      INTEGER,
    rstp_level      TEXT,
    oxygen_flow_lpm REAL,
    oxygen_minutes  INTEGER,
    oxygen_sufficient INTEGER NOT NULL DEFAULT 0,
    incubator_temp_c REAL,                                         -- newborn transports
    isbar           TEXT,                                          -- JSON
    receiver_name   TEXT,
    receiver_role   TEXT,
    signed_at       TEXT,
    signed_by       INTEGER REFERENCES users(id),
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by      INTEGER REFERENCES users(id),
    updated_at      TEXT,
    updated_by      INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_amb_transfer_records_trip ON amb_transfer_records(trip_id);

CREATE TABLE IF NOT EXISTS amb_transfer_vitals (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id       INTEGER NOT NULL REFERENCES amb_transfer_records(id),
    recorded_at     TEXT    NOT NULL,
    resp_rate       INTEGER,
    spo2            INTEGER,
    oxygen          TEXT,                                          -- Air | Oxygen
    bp_systolic     INTEGER,
    pulse           INTEGER,
    consciousness   TEXT,                                          -- Alert | New confusion | Voice | Pain | Unresponsive
    temperature     REAL,
    incubator_temp_c REAL,
    news2_score     INTEGER,
    news2_risk      TEXT,
    recorded_by     INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_amb_transfer_vitals_record ON amb_transfer_vitals(record_id, recorded_at);

CREATE TABLE IF NOT EXISTS amb_transfer_medicines (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id       INTEGER NOT NULL REFERENCES amb_transfer_records(id),
    given_at        TEXT    NOT NULL,
    medicine        TEXT    NOT NULL,
    dose            TEXT,
    route           TEXT,
    given_by        INTEGER REFERENCES users(id),
    witnessed_by    INTEGER REFERENCES users(id),                -- controlled drugs need a witness
    note            TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_amb_transfer_medicines_record ON amb_transfer_medicines(record_id);

CREATE TABLE IF NOT EXISTS amb_transfer_events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id       INTEGER NOT NULL REFERENCES amb_transfer_records(id),
    occurred_at     TEXT    NOT NULL,
    kind            TEXT    NOT NULL,                              -- Intervention | Deterioration | Note
    detail          TEXT    NOT NULL,
    recorded_by     INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_amb_transfer_events_record ON amb_transfer_events(record_id);

-- AMB-6: fleet maintenance (preventive plans and work orders), fuel, accidents linked to a Quality incident,
-- and terminal disinfection after an infectious trip.
CREATE TABLE IF NOT EXISTS amb_maint_plans (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_id    INTEGER NOT NULL REFERENCES amb_vehicles(id),
    title         TEXT    NOT NULL,
    interval_km   INTEGER NOT NULL DEFAULT 0,
    interval_days INTEGER NOT NULL DEFAULT 0,
    last_km       INTEGER,
    last_at       TEXT,
    active        INTEGER NOT NULL DEFAULT 1,
    notes         TEXT,
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by    INTEGER REFERENCES users(id),
    updated_at    TEXT,
    updated_by    INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_amb_maint_plans_vehicle ON amb_maint_plans(vehicle_id, active);

CREATE TABLE IF NOT EXISTS amb_work_orders (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    wo_no               TEXT    NOT NULL UNIQUE,                  -- AMWO2026000001
    vehicle_id          INTEGER NOT NULL REFERENCES amb_vehicles(id),
    plan_id             INTEGER REFERENCES amb_maint_plans(id),
    kind                TEXT    NOT NULL CHECK (kind IN ('Preventive', 'Repair', 'Inspection')),
    title               TEXT    NOT NULL,
    opened_at           TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    odometer_km         INTEGER,
    vendor_name         TEXT,
    supplier_invoice_id INTEGER REFERENCES supplier_invoices(id),
    cost                REAL    NOT NULL DEFAULT 0,
    status              TEXT    NOT NULL DEFAULT 'Open' CHECK (status IN ('Open', 'Completed', 'Cancelled')),
    completed_at        TEXT,
    work_done           TEXT,
    notes               TEXT,
    created_by          INTEGER REFERENCES users(id),
    completed_by        INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_amb_work_orders_vehicle ON amb_work_orders(vehicle_id, status);

CREATE TABLE IF NOT EXISTS amb_fuel_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_id  INTEGER NOT NULL REFERENCES amb_vehicles(id),
    filled_at   TEXT    NOT NULL,
    litres      REAL    NOT NULL,
    cost        REAL    NOT NULL DEFAULT 0,
    odometer_km INTEGER,
    station     TEXT,
    card_ref    TEXT,
    filled_by   INTEGER REFERENCES users(id),
    note        TEXT,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_amb_fuel_log_vehicle ON amb_fuel_log(vehicle_id, filled_at);

CREATE TABLE IF NOT EXISTS amb_accidents (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    accident_no  TEXT    NOT NULL UNIQUE,                          -- AMAC2026000001
    vehicle_id   INTEGER NOT NULL REFERENCES amb_vehicles(id),
    occurred_at  TEXT    NOT NULL,
    najm_ref     TEXT,
    location     TEXT,
    description  TEXT    NOT NULL,
    damage       TEXT,
    injuries     TEXT,
    driver_id    INTEGER REFERENCES users(id),
    incident_id  INTEGER REFERENCES incidents(id),                -- the Quality incident opened for it
    created_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by   INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_amb_accidents_vehicle ON amb_accidents(vehicle_id, occurred_at);

CREATE TABLE IF NOT EXISTS amb_disinfections (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_id INTEGER NOT NULL REFERENCES amb_vehicles(id),
    trip_id    INTEGER REFERENCES amb_trips(id),
    done_at    TEXT    NOT NULL,
    method     TEXT,
    done_by    INTEGER REFERENCES users(id),
    note       TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_amb_disinfections_vehicle ON amb_disinfections(vehicle_id, done_at);

-- HHC-1: home healthcare enrolments, their care plan and the scheduled / completed home visits.
CREATE TABLE IF NOT EXISTS hc_enrolments (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_no    TEXT    NOT NULL UNIQUE,                         -- HHC2026000001
    patient_id    INTEGER NOT NULL REFERENCES patients(id),
    encounter_id  INTEGER REFERENCES encounters(id),
    referral_source TEXT,
    care_level    TEXT    NOT NULL
                  CHECK (care_level IN ('Skilled nursing', 'Physiotherapy', 'Palliative', 'Medical', 'Postpartum')),
    diagnosis     TEXT,
    address       TEXT,
    phone         TEXT,
    consent_signed INTEGER NOT NULL DEFAULT 0,
    consent_by    TEXT,
    doctor_id     INTEGER REFERENCES doctors(id),
    coordinator_id INTEGER REFERENCES users(id),
    status        TEXT    NOT NULL DEFAULT 'Active' CHECK (status IN ('Active', 'On hold', 'Discharged')),
    enrolled_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    closed_at     TEXT,
    close_reason  TEXT,
    notes         TEXT,
    created_by    INTEGER REFERENCES users(id),
    updated_at    TEXT,
    updated_by    INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_hc_enrolments_patient ON hc_enrolments(patient_id);
CREATE INDEX IF NOT EXISTS ix_hc_enrolments_status ON hc_enrolments(status);

CREATE TABLE IF NOT EXISTS hc_care_plans (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    enrolment_id      INTEGER NOT NULL REFERENCES hc_enrolments(id),
    goal              TEXT    NOT NULL,
    frequency_per_week INTEGER NOT NULL DEFAULT 1,
    service_id        INTEGER REFERENCES services(id),
    service_name      TEXT,
    instructions      TEXT,
    start_date        TEXT,
    end_date          TEXT,
    approved_by       INTEGER REFERENCES users(id),
    approved_at       TEXT,
    active            INTEGER NOT NULL DEFAULT 1,
    created_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by        INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_hc_care_plans_enrolment ON hc_care_plans(enrolment_id, active);

CREATE TABLE IF NOT EXISTS hc_visits (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    enrolment_id  INTEGER NOT NULL REFERENCES hc_enrolments(id),
    visit_no      TEXT    NOT NULL UNIQUE,                         -- HCV2026000001
    kind          TEXT    NOT NULL CHECK (kind IN ('Nurse', 'Doctor', 'Physiotherapist', 'Laboratory', 'Other')),
    scheduled_at  TEXT    NOT NULL,
    assigned_to   INTEGER REFERENCES users(id),
    status        TEXT    NOT NULL DEFAULT 'Scheduled'
                  CHECK (status IN ('Scheduled', 'In progress', 'Completed', 'Missed', 'Cancelled')),
    checked_in_at TEXT,
    checkin_note  TEXT,
    completed_at  TEXT,
    bp_systolic   INTEGER,
    bp_diastolic  INTEGER,
    pulse         INTEGER,
    temperature   REAL,
    resp_rate     INTEGER,
    spo2          INTEGER,
    oxygen        TEXT,
    consciousness TEXT,
    weight_kg     REAL,
    news2_score   INTEGER,
    news2_risk    TEXT,
    note          TEXT,
    next_visit    TEXT,
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by    INTEGER REFERENCES users(id),
    updated_at    TEXT,
    updated_by    INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_hc_visits_enrolment ON hc_visits(enrolment_id, scheduled_at);
CREATE INDEX IF NOT EXISTS ix_hc_visits_day ON hc_visits(scheduled_at, status);

-- HHC-3: pharmacy delivery of a dispensed invoice to a home-care patient (courier or team), with the
-- pre-payment / cash-on-delivery rules and the failed-delivery reversal (bill cancellation).
CREATE TABLE IF NOT EXISTS hc_deliveries (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    delivery_no         TEXT    NOT NULL UNIQUE,                   -- HCD2026000001
    enrolment_id        INTEGER NOT NULL REFERENCES hc_enrolments(id),
    bill_id             INTEGER NOT NULL REFERENCES bills(id),
    courier_id          INTEGER REFERENCES users(id),
    status              TEXT    NOT NULL DEFAULT 'Prepared'
                        CHECK (status IN ('Prepared', 'Out for delivery', 'Delivered', 'Failed', 'Cancelled')),
    cold_chain          INTEGER NOT NULL DEFAULT 0,
    id_verified         INTEGER NOT NULL DEFAULT 0,
    collect_on_delivery INTEGER NOT NULL DEFAULT 0,
    prepared_at         TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    prepared_by         INTEGER REFERENCES users(id),
    dispatched_at       TEXT,
    delivered_at        TEXT,
    received_by         TEXT,
    tracking_no         TEXT,                                    -- courier tracking number
    failure_reason      TEXT,
    note                TEXT,
    created_at          TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by          INTEGER REFERENCES users(id),
    updated_at          TEXT,
    updated_by          INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_hc_deliveries_enrolment ON hc_deliveries(enrolment_id, status);
CREATE INDEX IF NOT EXISTS ix_hc_deliveries_bill ON hc_deliveries(bill_id);

-- TM-1: teleconsultation sessions (video or phone), with the consent record and the consultation note.
CREATE TABLE IF NOT EXISTS tm_sessions (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    session_no       TEXT    NOT NULL UNIQUE,                       -- TM2026000001
    patient_id       INTEGER NOT NULL REFERENCES patients(id),
    encounter_id     INTEGER REFERENCES encounters(id),
    doctor_id        INTEGER REFERENCES doctors(id),
    mode             TEXT    NOT NULL DEFAULT 'Video' CHECK (mode IN ('Video', 'Phone')),
    scheduled_at     TEXT    NOT NULL,
    reason           TEXT,
    consent_recorded INTEGER NOT NULL DEFAULT 0,
    consent_by       TEXT,
    meeting_link     TEXT,
    status           TEXT    NOT NULL DEFAULT 'Scheduled'
                     CHECK (status IN ('Scheduled', 'In progress', 'Completed', 'Cancelled', 'No show')),
    started_at       TEXT,
    ended_at         TEXT,
    note             TEXT,
    recommendation   TEXT,
    follow_up        TEXT,
    created_by       INTEGER REFERENCES users(id),
    created_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at       TEXT,
    updated_by       INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_tm_sessions_patient ON tm_sessions(patient_id);
CREATE INDEX IF NOT EXISTS ix_tm_sessions_day ON tm_sessions(scheduled_at, status);

-- TM-3: readings from home devices (or reported by the patient), flagged against simple thresholds.
CREATE TABLE IF NOT EXISTS tm_monitor_readings (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id   INTEGER NOT NULL REFERENCES patients(id),
    session_id   INTEGER REFERENCES tm_sessions(id),
    parameter    TEXT    NOT NULL,                                -- SpO2, Systolic BP, …
    value        REAL    NOT NULL,
    read_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    source       TEXT,                                            -- device make / model or Patient reported
    alert        INTEGER NOT NULL DEFAULT 0,
    alert_reason TEXT,
    recorded_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_tm_monitor_readings_patient ON tm_monitor_readings(patient_id, read_at);

-- TM-2: the meeting-link messages queued for the patient (SMS / WhatsApp). The HIS has no gateway yet, so rows
-- wait as Queued for an integration; the printed slip always works.
CREATE TABLE IF NOT EXISTS tm_link_messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER NOT NULL REFERENCES tm_sessions(id),
    channel     TEXT    NOT NULL DEFAULT 'SMS' CHECK (channel IN ('SMS', 'WhatsApp')),
    recipient   TEXT,
    text        TEXT    NOT NULL,
    status      TEXT    NOT NULL DEFAULT 'Queued' CHECK (status IN ('Queued', 'Sent', 'Failed')),
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    sent_at     TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_tm_link_messages_session ON tm_link_messages(session_id);

-- P2: online payment links (mada / Apple Pay / STC Pay). The HIS records the link and the message to send;
-- a payment gateway sends and confirms it once one is integrated. A desk payment closes pending links.
CREATE TABLE IF NOT EXISTS payment_links (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    link_no      TEXT    NOT NULL UNIQUE,                          -- PL2026000001
    bill_id      INTEGER NOT NULL REFERENCES bills(id),
    amount       REAL    NOT NULL,
    channel      TEXT    NOT NULL CHECK (channel IN ('mada', 'Apple Pay', 'STC Pay')),
    status       TEXT    NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending', 'Paid', 'Expired', 'Cancelled')),
    phone        TEXT,
    text         TEXT,
    provider_ref TEXT,
    created_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by   INTEGER REFERENCES users(id),
    paid_at      TEXT,
    payment_id   INTEGER REFERENCES payments(id),
    cancelled_at TEXT,
    cancelled_by INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_payment_links_bill ON payment_links(bill_id, status);

-- P2: Nafath (Absher SSO) identity verification requests. The live SSO call needs the hospital's Nafath
-- agreement; the identity desk records the outcome until it exists.
CREATE TABLE IF NOT EXISTS nafath_requests (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    request_no     TEXT    NOT NULL UNIQUE,                        -- NAF2026000001
    patient_id     INTEGER NOT NULL REFERENCES patients(id),
    purpose        TEXT    NOT NULL,
    transaction_id TEXT,
    status         TEXT    NOT NULL DEFAULT 'Pending'
                   CHECK (status IN ('Pending', 'Verified', 'Rejected', 'Expired')),
    requested_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    requested_by   INTEGER REFERENCES users(id),
    completed_at   TEXT,
    completed_by   INTEGER REFERENCES users(id),
    note           TEXT
);
CREATE INDEX IF NOT EXISTS idx_nafath_requests_patient ON nafath_requests(patient_id, status);

-- P2: SFDA Drug Track & Trace (RSD) events queued when medicines are dispensed. Reporting needs the
-- establishment registration, so rows wait as Queued (Not applicable without a GTIN).
CREATE TABLE IF NOT EXISTS rsd_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    bill_item_id INTEGER REFERENCES bill_items(id) ON DELETE SET NULL,
    item_id      INTEGER REFERENCES drug_items(id),
    gtin         TEXT,
    batch_no     TEXT,
    expiry_date  TEXT,
    event        TEXT    NOT NULL DEFAULT 'Dispense' CHECK (event IN ('Dispense', 'Return', 'Deactivate')),
    qty          REAL    NOT NULL DEFAULT 1,
    status       TEXT    NOT NULL DEFAULT 'Queued'
                 CHECK (status IN ('Queued', 'Sent', 'Failed', 'Not applicable')),
    created_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    sent_at      TEXT,
    note         TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_rsd_events_status ON rsd_events(status, created_at);

-- P2: Fatoora clearance / reporting attempts. The issued invoice is immutable, so the outcome lives here.
CREATE TABLE IF NOT EXISTS einvoice_submissions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    einvoice_id  INTEGER NOT NULL REFERENCES einvoices(id),
    mode         TEXT    NOT NULL,                                -- reporting | clearance
    status       TEXT    NOT NULL,                                -- Not configured | Reported | Cleared | Error
    ref          TEXT,
    note         TEXT,
    submitted_at TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    submitted_by INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_einvoice_submissions_invoice ON einvoice_submissions(einvoice_id);

-- Track B: one-time recovery codes for two-step sign-in (shown once at enrolment, stored hashed).
CREATE TABLE IF NOT EXISTS mfa_recovery_codes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    code_hash  TEXT    NOT NULL,
    created_at TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    used_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_mfa_recovery_user ON mfa_recovery_codes(user_id, used_at);

-- ER: handover of a patient brought in by an outside ambulance (SRCA 997, another hospital, private EMS) – CBAHI PT.1.6
CREATE TABLE IF NOT EXISTS er_ems_handovers (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    encounter_id   INTEGER NOT NULL REFERENCES encounters(id),
    patient_id     INTEGER NOT NULL REFERENCES patients(id),
    service        TEXT    NOT NULL,
    unit_ref       TEXT,
    crew_lead      TEXT    NOT NULL,
    arrived_at     TEXT    NOT NULL,
    age_time       TEXT,
    mechanism      TEXT,
    injuries       TEXT    NOT NULL,
    signs          TEXT,
    treatment      TEXT,
    amb_request_id INTEGER REFERENCES amb_requests(id),
    received_by    INTEGER REFERENCES users(id),
    received_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_er_ems_handovers_encounter_id ON er_ems_handovers(encounter_id);
CREATE INDEX IF NOT EXISTS ix_er_ems_handovers_patient_id ON er_ems_handovers(patient_id);

-- TM-3: remote patient monitoring. Enrolment with the patient's consent (Governing Rules of Telehealth 3.1.17),
-- per-patient limits set by the doctor, and the alert queue (Warning / Critical, Open → Acknowledged → Closed).
CREATE TABLE IF NOT EXISTS tm_rpm_enrolments (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    enrol_no             TEXT    NOT NULL UNIQUE,                  -- RPM2026000001
    patient_id           INTEGER NOT NULL REFERENCES patients(id),
    doctor_id            INTEGER REFERENCES doctors(id),
    condition            TEXT    NOT NULL,
    start_date           TEXT    NOT NULL,
    end_date             TEXT,
    status               TEXT    NOT NULL DEFAULT 'Active' CHECK (status IN ('Active', 'Paused', 'Ended')),
    end_reason           TEXT,
    end_note             TEXT,
    consent_by           TEXT    NOT NULL,
    consent_method       TEXT    NOT NULL,
    consent_at           TEXT    NOT NULL,
    expected_every_hours INTEGER NOT NULL DEFAULT 24,
    device_note          TEXT,
    session_id           INTEGER REFERENCES tm_sessions(id),
    created_at           TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by           INTEGER REFERENCES users(id),
    updated_at           TEXT,
    updated_by           INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_tm_rpm_enrolments_patient ON tm_rpm_enrolments(patient_id, status);
CREATE TABLE IF NOT EXISTS tm_rpm_thresholds (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    enrolment_id  INTEGER NOT NULL REFERENCES tm_rpm_enrolments(id),
    parameter     TEXT    NOT NULL,
    low           REAL,
    high          REAL,
    critical_low  REAL,
    critical_high REAL,
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (enrolment_id, parameter)
);
CREATE TABLE IF NOT EXISTS tm_rpm_alerts (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    enrolment_id     INTEGER NOT NULL REFERENCES tm_rpm_enrolments(id),
    patient_id       INTEGER NOT NULL REFERENCES patients(id),
    parameter        TEXT    NOT NULL,
    level            TEXT    NOT NULL CHECK (level IN ('Warning', 'Critical')),
    reason           TEXT,
    first_value      REAL,
    latest_value     REAL,
    first_reading_id INTEGER REFERENCES tm_monitor_readings(id),
    reading_id       INTEGER REFERENCES tm_monitor_readings(id),
    readings_count   INTEGER NOT NULL DEFAULT 1,
    status           TEXT    NOT NULL DEFAULT 'Open' CHECK (status IN ('Open', 'Acknowledged', 'Closed')),
    raised_at        TEXT    NOT NULL,
    updated_at       TEXT,
    action           TEXT,
    action_note      TEXT,
    appointment_id   INTEGER REFERENCES appointments(id),
    acknowledged_by  INTEGER REFERENCES users(id),
    acknowledged_at  TEXT,
    outcome          TEXT,
    closed_by        INTEGER REFERENCES users(id),
    closed_at        TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_tm_rpm_alerts_enrolment ON tm_rpm_alerts(enrolment_id, status);
CREATE INDEX IF NOT EXISTS ix_tm_rpm_alerts_patient ON tm_rpm_alerts(patient_id, status);

-- HHC-4: the visit-bag checklist (master + ticks at check-in) and the home medication reconciliation.
CREATE TABLE IF NOT EXISTS hc_bag_items (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    item    TEXT    NOT NULL,
    kind    TEXT,                                                -- visit kind, NULL = every kind
    sort    INTEGER NOT NULL DEFAULT 0,
    active  INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS hc_visit_bag (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    visit_id    INTEGER NOT NULL REFERENCES hc_visits(id),
    item_id     INTEGER REFERENCES hc_bag_items(id),
    item        TEXT    NOT NULL,                                -- copied at check-in
    state       TEXT    NOT NULL CHECK (state IN ('OK', 'Missing')),
    note        TEXT,
    checked_by  INTEGER REFERENCES users(id),
    checked_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_hc_visit_bag_visit ON hc_visit_bag(visit_id);
CREATE TABLE IF NOT EXISTS hc_med_reconciliation (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    visit_id      INTEGER NOT NULL REFERENCES hc_visits(id),
    enrolment_id  INTEGER NOT NULL REFERENCES hc_enrolments(id),
    medicine      TEXT    NOT NULL,
    dose          TEXT,
    frequency     TEXT,
    source        TEXT    NOT NULL,
    action        TEXT    CHECK (action IN ('Continue', 'Stop', 'Change', 'New')),  -- the doctor's decision
    decision_note TEXT,
    medication_id INTEGER REFERENCES medications(id),            -- the prescription from the visit (Change / New)
    recorded_by   INTEGER REFERENCES users(id),
    recorded_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    decided_by    INTEGER REFERENCES users(id),
    decided_at    TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_hc_med_reconciliation_visit ON hc_med_reconciliation(visit_id);

-- BIT-1: Biomedical, IT & Asset register (CBAHI FMS.25/26, NCA ECC 2-1).
CREATE TABLE IF NOT EXISTS assets (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_no             TEXT    NOT NULL UNIQUE,                  -- AST2026000001
    asset_class          TEXT    NOT NULL CHECK (asset_class IN ('Medical equipment', 'IT hardware', 'Facility', 'Furniture & fittings')),
    asset_tag            TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    name                 TEXT    NOT NULL,
    manufacturer         TEXT,
    model                TEXT,
    serial_no            TEXT,
    department_id        INTEGER REFERENCES departments(id),
    location             TEXT,
    custodian_id         INTEGER REFERENCES users(id),
    purchase_date        TEXT,
    cost                 REAL,
    vendor_id            INTEGER REFERENCES vendors(id),
    po_id                INTEGER REFERENCES purchase_orders(id),
    grn_id               INTEGER REFERENCES grns(id),
    supplier_invoice_id  INTEGER REFERENCES supplier_invoices(id),
    warranty_end         TEXT,
    status               TEXT    NOT NULL DEFAULT 'Awaiting acceptance'
                         CHECK (status IN ('In store', 'Awaiting acceptance', 'In service', 'Out of service', 'Under repair', 'Condemned', 'Disposed')),
    capitalised          INTEGER NOT NULL DEFAULT 0,
    useful_life_years    INTEGER,
    ownership            TEXT    NOT NULL DEFAULT 'Owned' CHECK (ownership IN ('Owned', 'Demo', 'Loan', 'Leased')),
    return_date          TEXT,
    -- Medical equipment
    mdma_number          TEXT,
    udi_gtin             TEXT,
    device_type          TEXT,
    risk_function        INTEGER,
    risk_physical        INTEGER,
    risk_maintenance     INTEGER,
    risk_level           TEXT    CHECK (risk_level IN ('High', 'Medium', 'Low')),
    life_support         INTEGER NOT NULL DEFAULT 0,
    backup_asset_id      INTEGER REFERENCES assets(id),
    -- IT hardware
    it_kind              TEXT    CHECK (it_kind IN ('Desktop', 'Laptop', 'Server', 'Network', 'Printer', 'Mobile', 'Medical-IT interface', 'Other')),
    hostname             TEXT    COLLATE NOCASE,
    ip_address           TEXT,
    mac_address          TEXT,
    os_version           TEXT,
    assigned_user_id     INTEGER REFERENCES users(id),
    data_class           TEXT    CHECK (data_class IN ('Public', 'Restricted', 'Secret', 'Top Secret')),
    holds_patient_data   INTEGER NOT NULL DEFAULT 0,
    -- acceptance / PM summary (shown on tag)
    last_acceptance_at   TEXT,
    last_acceptance_result TEXT,
    last_electrical_safety_at TEXT,
    pm_due_date          TEXT,
    notes                TEXT,
    created_at           TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_by           INTEGER REFERENCES users(id),
    updated_at           TEXT,
    updated_by           INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_assets_class ON assets(asset_class, status);
CREATE INDEX IF NOT EXISTS ix_assets_department ON assets(department_id);
CREATE INDEX IF NOT EXISTS ix_assets_status ON assets(status);
CREATE INDEX IF NOT EXISTS ix_assets_warranty ON assets(warranty_end);
CREATE INDEX IF NOT EXISTS ix_assets_backup ON assets(backup_asset_id);
CREATE UNIQUE INDEX IF NOT EXISTS ux_assets_serial ON assets(manufacturer, model, serial_no)
    WHERE manufacturer IS NOT NULL AND manufacturer != '' AND model IS NOT NULL AND model != '' AND serial_no IS NOT NULL AND serial_no != '';
CREATE UNIQUE INDEX IF NOT EXISTS ux_assets_hostname ON assets(hostname) WHERE hostname IS NOT NULL AND hostname != '';

CREATE TABLE IF NOT EXISTS asset_acceptances (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_id           INTEGER NOT NULL REFERENCES assets(id),
    inspected_at       TEXT    NOT NULL,
    inspected_by       INTEGER REFERENCES users(id),
    checklist_physical INTEGER NOT NULL DEFAULT 0,
    checklist_labels   INTEGER NOT NULL DEFAULT 0,
    checklist_power    INTEGER NOT NULL DEFAULT 0,
    checklist_accessories INTEGER NOT NULL DEFAULT 0,
    electrical_safety  TEXT    NOT NULL CHECK (electrical_safety IN ('Pass', 'Fail', 'N/A')),
    training_done      INTEGER NOT NULL DEFAULT 0,
    result             TEXT    NOT NULL CHECK (result IN ('Pass', 'Fail')),
    note               TEXT,
    created_at         TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_asset_acceptances_asset ON asset_acceptances(asset_id, inspected_at DESC);

CREATE TABLE IF NOT EXISTS asset_moves (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_id        INTEGER NOT NULL REFERENCES assets(id),
    from_department_id INTEGER REFERENCES departments(id),
    to_department_id   INTEGER REFERENCES departments(id),
    from_location   TEXT,
    to_location     TEXT,
    reason          TEXT,
    moved_by        INTEGER REFERENCES users(id),
    moved_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_asset_moves_asset ON asset_moves(asset_id, moved_at DESC);

-- BIT-2: Warranty / AMC / CMC / lease / software support contracts.
CREATE TABLE IF NOT EXISTS asset_contracts (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_no       TEXT    NOT NULL UNIQUE,                     -- CTR2026...
    vendor_id         INTEGER NOT NULL REFERENCES vendors(id),
    kind              TEXT    NOT NULL CHECK (kind IN ('Warranty','AMC','CMC','Lease','Software support')),
    start_date        TEXT    NOT NULL,
    end_date          TEXT    NOT NULL,
    annual_cost       REAL,
    payment_terms     TEXT,
    coverage_text     TEXT,
    pm_visits_per_year INTEGER,
    response_hours    REAL,
    resolution_hours  REAL,
    uptime_pct        REAL,
    status            TEXT    NOT NULL DEFAULT 'Draft' CHECK (status IN ('Draft','Active','Terminated')),
    terminated_reason TEXT,
    approved_by       INTEGER REFERENCES users(id),
    approved_at       TEXT,
    created_by        INTEGER REFERENCES users(id),
    created_at        TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at        TEXT,
    updated_by        INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_asset_contracts_vendor ON asset_contracts(vendor_id);
CREATE INDEX IF NOT EXISTS ix_asset_contracts_end ON asset_contracts(end_date, status);

CREATE TABLE IF NOT EXISTS asset_contract_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL REFERENCES asset_contracts(id),
    asset_id    INTEGER NOT NULL REFERENCES assets(id),
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE(contract_id, asset_id)
);
CREATE INDEX IF NOT EXISTS ix_asset_contract_items_asset ON asset_contract_items(asset_id);
CREATE INDEX IF NOT EXISTS ix_asset_contract_items_contract ON asset_contract_items(contract_id);

CREATE TABLE IF NOT EXISTS asset_vendor_visits (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL REFERENCES asset_contracts(id),
    asset_id    INTEGER REFERENCES assets(id),
    work_order_id INTEGER REFERENCES asset_work_orders(id),
    visit_date  TEXT    NOT NULL,
    engineer_name TEXT,
    report_note TEXT,
    report_file TEXT,
    created_by  INTEGER REFERENCES users(id),
    created_at  TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_asset_vendor_visits_contract ON asset_vendor_visits(contract_id, visit_date DESC);

-- BIT-3: PM / calibration / safety plans and work orders.
CREATE TABLE IF NOT EXISTS asset_pm_plans (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_id        INTEGER NOT NULL REFERENCES assets(id),
    kind            TEXT    NOT NULL CHECK (kind IN ('Preventive maintenance','Calibration','Electrical safety','IT patching','IT backup check')),
    interval_days   INTEGER NOT NULL CHECK (interval_days > 0),
    checklist       TEXT,   -- JSON list of {text, criteria}
    method_text     TEXT,
    active          INTEGER NOT NULL DEFAULT 1,
    last_done_at    TEXT,
    created_by      INTEGER REFERENCES users(id),
    created_at      TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at      TEXT,
    updated_by      INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_asset_pm_plans_asset ON asset_pm_plans(asset_id, active);

CREATE TABLE IF NOT EXISTS asset_work_orders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    wo_no           TEXT    NOT NULL UNIQUE,                     -- WO2026...
    asset_id        INTEGER NOT NULL REFERENCES assets(id),
    plan_id         INTEGER REFERENCES asset_pm_plans(id),
    kind            TEXT    NOT NULL CHECK (kind IN ('Preventive','Calibration','Safety','Corrective','Recall')),
    status          TEXT    NOT NULL DEFAULT 'Open' CHECK (status IN ('Open','In progress','Completed','Closed','Cancelled')),
    assigned_to     INTEGER REFERENCES users(id),
    opened_at       TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
    opened_by       INTEGER REFERENCES users(id),
    due_date        TEXT,
    started_at      TEXT,
    completed_at    TEXT,
    completed_by    INTEGER REFERENCES users(id),
    result          TEXT    CHECK (result IN ('Pass','Fail')),
    test_equipment_asset_id INTEGER REFERENCES assets(id),
    certificate_file TEXT,
    labour_hours    REAL,
    labour_rate     REAL,
    vendor_cost     REAL,
    parts_cost      REAL    NOT NULL DEFAULT 0,
    downtime_start  TEXT,
    downtime_end    TEXT,
    failure_note    TEXT,
    root_cause      TEXT,
    note            TEXT,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at      TEXT,
    updated_by      INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_asset_work_orders_asset ON asset_work_orders(asset_id, status);
CREATE INDEX IF NOT EXISTS ix_asset_work_orders_plan ON asset_work_orders(plan_id, status);
CREATE INDEX IF NOT EXISTS ix_asset_work_orders_status ON asset_work_orders(status, kind);

CREATE TABLE IF NOT EXISTS asset_wo_lines (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_id INTEGER NOT NULL REFERENCES asset_work_orders(id),
    sort        INTEGER NOT NULL DEFAULT 0,
    item_text   TEXT    NOT NULL,
    criteria    TEXT,
    result      TEXT    CHECK (result IN ('Pass','Fail','N/A')),
    reading     TEXT,
    note        TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_asset_wo_lines_wo ON asset_wo_lines(work_order_id, sort);

CREATE TABLE IF NOT EXISTS asset_wo_parts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_id INTEGER NOT NULL REFERENCES asset_work_orders(id),
    item_id     INTEGER NOT NULL REFERENCES drug_items(id),
    batch_id    INTEGER REFERENCES stock_batches(id),
    qty         REAL    NOT NULL,
    cost        REAL    NOT NULL DEFAULT 0,
    issued_at   TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
    issued_by   INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_asset_wo_parts_wo ON asset_wo_parts(work_order_id);

-- BIT-4: Helpdesk / service desk.
CREATE TABLE IF NOT EXISTS helpdesk_tickets (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_no     TEXT    NOT NULL UNIQUE,                       -- HD2026...
    team          TEXT    NOT NULL CHECK (team IN ('Biomedical','IT','Facilities')),
    asset_id      INTEGER REFERENCES assets(id),
    category      TEXT    NOT NULL,
    description   TEXT    NOT NULL,
    location      TEXT,
    contact_phone TEXT,
    attachment    TEXT,
    priority      TEXT    NOT NULL CHECK (priority IN ('Critical','High','Medium','Low')),
    status        TEXT    NOT NULL DEFAULT 'New' CHECK (status IN ('New','Assigned','In progress','On hold','Resolved','Closed','Cancelled')),
    hold_reason   TEXT,
    requester_id  INTEGER NOT NULL REFERENCES users(id),
    assigned_to   INTEGER REFERENCES users(id),
    patient_id    INTEGER REFERENCES patients(id),
    patient_safety INTEGER NOT NULL DEFAULT 0,
    incident_id   INTEGER REFERENCES incidents(id),
    work_order_id INTEGER REFERENCES asset_work_orders(id),
    response_due_at   TEXT,
    resolution_due_at TEXT,
    responded_at  TEXT,
    resolved_at   TEXT,
    resolved_by   INTEGER REFERENCES users(id),
    resolution    TEXT,
    root_cause    TEXT,
    closed_at     TEXT,
    closed_by     INTEGER REFERENCES users(id),
    cancelled_at  TEXT,
    cancelled_by  INTEGER REFERENCES users(id),
    reopen_until  TEXT,
    ncmdr_ref     TEXT,
    paused_seconds INTEGER NOT NULL DEFAULT 0,
    last_hold_at  TEXT,
    created_at    TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at    TEXT,
    updated_by    INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_helpdesk_team_status ON helpdesk_tickets(team, status, priority);
CREATE INDEX IF NOT EXISTS ix_helpdesk_requester ON helpdesk_tickets(requester_id, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_helpdesk_asset ON helpdesk_tickets(asset_id);
CREATE INDEX IF NOT EXISTS ix_helpdesk_assigned ON helpdesk_tickets(assigned_to, status);

CREATE TABLE IF NOT EXISTS helpdesk_comments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id   INTEGER NOT NULL REFERENCES helpdesk_tickets(id),
    author_id   INTEGER REFERENCES users(id),
    body        TEXT    NOT NULL,
    internal    INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_helpdesk_comments_ticket ON helpdesk_comments(ticket_id, created_at);

CREATE TABLE IF NOT EXISTS helpdesk_sla (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    priority         TEXT    NOT NULL UNIQUE CHECK (priority IN ('Critical','High','Medium','Low')),
    response_hours   REAL    NOT NULL,
    resolution_hours REAL    NOT NULL,
    facility_id INTEGER NOT NULL DEFAULT 1
);

-- BIT-5: Software licences.
CREATE TABLE IF NOT EXISTS sw_licences (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    licence_no    TEXT    NOT NULL UNIQUE,                       -- LIC2026...
    product       TEXT    NOT NULL,
    publisher     TEXT,
    version       TEXT,
    licence_type  TEXT    NOT NULL CHECK (licence_type IN ('Per user','Per device','Concurrent','Site','Subscription','Open source')),
    seats         INTEGER,
    start_date    TEXT,
    expiry_date   TEXT,
    cost          REAL,
    contract_id   INTEGER REFERENCES asset_contracts(id),
    owner_user_id INTEGER REFERENCES users(id),
    approved_software INTEGER NOT NULL DEFAULT 0,
    key_reference TEXT,
    key_last4     TEXT,
    note          TEXT,
    active        INTEGER NOT NULL DEFAULT 1,
    created_by    INTEGER REFERENCES users(id),
    created_at    TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at    TEXT,
    updated_by    INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_sw_licences_expiry ON sw_licences(expiry_date, active);

CREATE TABLE IF NOT EXISTS sw_licence_assignments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    licence_id  INTEGER NOT NULL REFERENCES sw_licences(id),
    user_id     INTEGER REFERENCES users(id),
    asset_id    INTEGER REFERENCES assets(id),
    assigned_at TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
    assigned_by INTEGER REFERENCES users(id),
    ended_at    TEXT,
    ended_by    INTEGER REFERENCES users(id),
    trueup_reason TEXT,
    note        TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_sw_licence_assignments_lic ON sw_licence_assignments(licence_id, ended_at);
CREATE INDEX IF NOT EXISTS ix_sw_licence_assignments_user ON sw_licence_assignments(user_id, ended_at);
CREATE INDEX IF NOT EXISTS ix_sw_licence_assignments_asset ON sw_licence_assignments(asset_id, ended_at);

-- BIT-6: Recalls, condemnation, disposal, depreciation.
CREATE TABLE IF NOT EXISTS asset_recalls (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    recall_no       TEXT    NOT NULL UNIQUE,                     -- RCL2026...
    sfda_ref        TEXT,
    recall_date     TEXT    NOT NULL,
    manufacturer    TEXT    NOT NULL,
    model           TEXT,
    serial_range_start TEXT,
    serial_range_end   TEXT,
    serial_list     TEXT,
    hazard          TEXT,
    action_required TEXT,
    status          TEXT    NOT NULL DEFAULT 'Open' CHECK (status IN ('Open','Closed')),
    reviewed_at     TEXT,
    reviewed_by     INTEGER REFERENCES users(id),
    review_outcome  TEXT    CHECK (review_outcome IN ('Affected','Not affected')),
    note            TEXT,
    created_by      INTEGER REFERENCES users(id),
    created_at      TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_asset_recalls_status ON asset_recalls(status, recall_date DESC);

CREATE TABLE IF NOT EXISTS asset_recall_actions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    recall_id   INTEGER NOT NULL REFERENCES asset_recalls(id),
    asset_id    INTEGER NOT NULL REFERENCES assets(id),
    action      TEXT    CHECK (action IN ('Inspected','Updated','Removed','Not affected')),
    note        TEXT,
    acted_at    TEXT,
    acted_by    INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE(recall_id, asset_id)
);
CREATE INDEX IF NOT EXISTS ix_asset_recall_actions_recall ON asset_recall_actions(recall_id);

CREATE TABLE IF NOT EXISTS asset_disposals (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_id    INTEGER NOT NULL REFERENCES assets(id),
    requested_by INTEGER REFERENCES users(id),
    requested_at TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
    reason      TEXT    NOT NULL CHECK (reason IN ('Beyond economic repair','Obsolete','Unsafe','Lost / stolen')),
    repair_cost REAL,
    replacement_cost REAL,
    age_years   REAL,
    failure_count_12m INTEGER,
    note        TEXT,
    status      TEXT    NOT NULL DEFAULT 'Requested' CHECK (status IN ('Requested','Approved','Rejected','Disposed')),
    approved_by INTEGER REFERENCES users(id),
    approved_at TEXT,
    reject_reason TEXT,
    disposal_method TEXT CHECK (disposal_method IN ('Sold','Scrapped','Returned to vendor','Donated','Recycled')),
    disposal_value  REAL,
    disposal_date   TEXT,
    data_wipe_method TEXT,
    data_wipe_by    INTEGER REFERENCES users(id),
    data_wipe_at    TEXT,
    data_wipe_cert  TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_asset_disposals_asset ON asset_disposals(asset_id, status);

-- BIT-6: one row per asset and month in a depreciation run (accumulated depreciation per asset for disposal).
CREATE TABLE IF NOT EXISTS asset_depreciation_lines (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id   INTEGER NOT NULL REFERENCES asset_depreciation_runs(id),
    asset_id INTEGER NOT NULL REFERENCES assets(id),
    amount   REAL    NOT NULL,
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (run_id, asset_id)
);
CREATE INDEX IF NOT EXISTS ix_asset_depreciation_lines_asset ON asset_depreciation_lines(asset_id);

CREATE TABLE IF NOT EXISTS asset_depreciation_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    period      TEXT    NOT NULL UNIQUE,                         -- YYYY-MM
    run_at      TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
    run_by      INTEGER REFERENCES users(id),
    total_amount REAL   NOT NULL DEFAULT 0,
    lines_count INTEGER NOT NULL DEFAULT 0,
    note        TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);

-- FO-1: a doctor's weekly clinic sessions (weekday 0 = Sunday … 6 = Saturday); free slots come from these when a doctor has any.
CREATE TABLE IF NOT EXISTS doctor_sessions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    doctor_id     INTEGER NOT NULL REFERENCES doctors(id),
    weekday       INTEGER NOT NULL CHECK (weekday BETWEEN 0 AND 6),
    start_time    TEXT    NOT NULL,
    end_time      TEXT    NOT NULL,
    slot_minutes  INTEGER NOT NULL,
    clinic_id     INTEGER REFERENCES clinics(id),
    kind          TEXT    NOT NULL DEFAULT 'Clinic' CHECK (kind IN ('Clinic', 'Telemedicine', 'Procedure')),
    valid_from    TEXT,
    valid_to      TEXT,
    active        INTEGER NOT NULL DEFAULT 1,
    created_by    INTEGER REFERENCES users(id),
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_doctor_sessions_doctor ON doctor_sessions(doctor_id, weekday);

-- FO-2: periods a doctor (or, with doctor_id NULL, the whole hospital) can't be booked; approved HR leave blocks too (computed).
CREATE TABLE IF NOT EXISTS schedule_blocks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    doctor_id   INTEGER REFERENCES doctors(id),
    starts_at   TEXT    NOT NULL,
    ends_at     TEXT    NOT NULL,
    reason      TEXT    NOT NULL CHECK (reason IN ('Leave', 'Conference', 'Emergency', 'Public holiday', 'Other')),
    note        TEXT,
    active      INTEGER NOT NULL DEFAULT 1,
    created_by  INTEGER REFERENCES users(id),
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_schedule_blocks_doctor ON schedule_blocks(doctor_id, starts_at);

-- FO-3: patients waiting for an earlier slot with a doctor or a clinic.
CREATE TABLE IF NOT EXISTS appointment_waitlist (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id    INTEGER REFERENCES patients(id),
    guest_name    TEXT,
    guest_phone   TEXT,
    doctor_id     INTEGER REFERENCES doctors(id),
    clinic_id     INTEGER REFERENCES clinics(id),
    earliest_date TEXT    NOT NULL,
    latest_date   TEXT    NOT NULL,
    time_pref     TEXT    NOT NULL DEFAULT 'Any' CHECK (time_pref IN ('Any', 'Morning', 'Afternoon', 'Evening')),
    priority      TEXT    NOT NULL DEFAULT 'Routine' CHECK (priority IN ('Routine', 'Urgent')),
    urgent_reason TEXT,
    reason        TEXT,
    status        TEXT    NOT NULL DEFAULT 'Waiting' CHECK (status IN ('Waiting', 'Offered', 'Booked', 'Expired', 'Removed')),
    offered_date  TEXT,
    offered_time  TEXT,
    offered_doctor_id INTEGER REFERENCES doctors(id),
    offered_at    TEXT,
    appointment_id INTEGER REFERENCES appointments(id),
    removed_reason TEXT,
    created_by    INTEGER REFERENCES users(id),
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_appointment_waitlist_patient_id ON appointment_waitlist(patient_id);
CREATE INDEX IF NOT EXISTS ix_appointment_waitlist_doctor ON appointment_waitlist(doctor_id, status);

-- FO-4: family links between registered patients (stored once per pair, shown from both sides).
CREATE TABLE IF NOT EXISTS patient_family_links (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id         INTEGER NOT NULL REFERENCES patients(id),
    related_patient_id INTEGER NOT NULL REFERENCES patients(id),
    relation           TEXT    NOT NULL,          -- what the related patient is to the patient (e.g. Father)
    guarantor          INTEGER NOT NULL DEFAULT 0,
    created_by         INTEGER REFERENCES users(id),
    created_at         TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS ix_patient_family_links_patient_id ON patient_family_links(patient_id);
CREATE INDEX IF NOT EXISTS ix_patient_family_links_related_patient_id ON patient_family_links(related_patient_id);

-- FO-5: break-the-glass opening of a restricted (VIP / confidential) record by someone outside the care team.
CREATE TABLE IF NOT EXISTS patient_access_breaks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id  INTEGER NOT NULL REFERENCES patients(id),
    user_id     INTEGER NOT NULL REFERENCES users(id),
    reason      TEXT    NOT NULL,
    note        TEXT    NOT NULL,
    at          TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    scope       TEXT    NOT NULL DEFAULT 'Restricted record'  -- or 'Other facilities' (E2-3)
);
-- E2-3: the patient's numbers in earlier systems and at hospitals that joined the group; searchable.
CREATE TABLE IF NOT EXISTS patient_identifiers (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id  INTEGER NOT NULL REFERENCES patients(id),
    issuer      TEXT    NOT NULL,
    identifier  TEXT    NOT NULL,
    deleted     INTEGER NOT NULL DEFAULT 0,
    created_by  INTEGER REFERENCES users(id),
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS ix_patient_identifiers_patient_id ON patient_identifiers(patient_id);
CREATE INDEX IF NOT EXISTS ix_patient_access_breaks_patient_id ON patient_access_breaks(patient_id, at);

-- FO-6: referrals appointments are booked against (internal from a doctor, or external with the letter).
CREATE TABLE IF NOT EXISTS appointment_referrals (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    referral_no         TEXT    NOT NULL UNIQUE,
    patient_id          INTEGER NOT NULL REFERENCES patients(id),
    source              TEXT    NOT NULL CHECK (source IN ('Internal', 'External')),
    referring_doctor_id INTEGER REFERENCES doctors(id),
    referring_facility  TEXT,
    referring_doctor_name TEXT,
    external_ref        TEXT,
    to_doctor_id        INTEGER REFERENCES doctors(id),
    to_clinic_id        INTEGER REFERENCES clinics(id),
    reason              TEXT    NOT NULL,
    valid_until         TEXT    NOT NULL,
    max_bookings        INTEGER NOT NULL DEFAULT 1,
    letter_file         TEXT,
    status              TEXT    NOT NULL DEFAULT 'Active' CHECK (status IN ('Active', 'Cancelled')),
    cancel_reason       TEXT,
    created_by          INTEGER REFERENCES users(id),
    created_at          TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_appointment_referrals_patient_id ON appointment_referrals(patient_id);

-- FO-6: a supervisor lifting a patient's no-show booking block (covers the block in force at that time).
CREATE TABLE IF NOT EXISTS no_show_overrides (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id  INTEGER NOT NULL REFERENCES patients(id),
    reason      TEXT    NOT NULL,
    created_by  INTEGER REFERENCES users(id),
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_no_show_overrides_patient_id ON no_show_overrides(patient_id);

-- FO: front-desk rules (one row).
CREATE TABLE IF NOT EXISTS frontdesk_settings (
    id                    INTEGER PRIMARY KEY CHECK (id = 1),
    cancel_cutoff_hours   INTEGER NOT NULL DEFAULT 4,
    no_show_limit         INTEGER NOT NULL DEFAULT 2,
    no_show_window_days   INTEGER NOT NULL DEFAULT 60,
    no_show_block_days    INTEGER NOT NULL DEFAULT 30,
    waitlist_hold_minutes INTEGER NOT NULL DEFAULT 30,
    facility_id INTEGER NOT NULL DEFAULT 1
);

-- HK-1: cleaning areas and their daily cleaning rounds (risk-based frequency, GDIPC / CDC environmental cleaning).
CREATE TABLE IF NOT EXISTS hk_areas (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    name           TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    kind           TEXT,
    risk           TEXT    NOT NULL DEFAULT 'Moderate' CHECK (risk IN ('High', 'Moderate', 'Low')),
    cleans_per_day INTEGER NOT NULL DEFAULT 2 CHECK (cleans_per_day BETWEEN 1 AND 12),
    active         INTEGER NOT NULL DEFAULT 1,
    facility_id    INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS hk_tasks (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    area_id        INTEGER NOT NULL REFERENCES hk_areas(id),
    day            TEXT    NOT NULL,
    round          INTEGER NOT NULL,
    kind           TEXT    NOT NULL DEFAULT 'Routine' CHECK (kind IN ('Routine', 'Re-clean')),
    status         TEXT    NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending', 'Done', 'Missed')),
    done_by        INTEGER REFERENCES users(id),
    done_at        TEXT,
    checklist_json TEXT,
    note           TEXT,
    missed_reason  TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (area_id, day, round)
);
CREATE INDEX IF NOT EXISTS ix_hk_tasks_area_id ON hk_tasks(area_id, day);
CREATE TABLE IF NOT EXISTS hk_inspections (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id         INTEGER NOT NULL REFERENCES hk_tasks(id),
    inspector_id    INTEGER NOT NULL REFERENCES users(id),
    at              TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    items_json      TEXT    NOT NULL,
    score           REAL    NOT NULL,
    result          TEXT    NOT NULL CHECK (result IN ('Pass', 'Fail')),
    note            TEXT,
    reclean_task_id INTEGER REFERENCES hk_tasks(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_hk_inspections_task_id ON hk_inspections(task_id);

-- HK-2: linen items, par levels per area, stock movements and laundry batches (soiled in → clean / rejected out).
CREATE TABLE IF NOT EXISTS linen_items (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    name     TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    category TEXT,
    active   INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS linen_par (
    area_id  INTEGER NOT NULL REFERENCES hk_areas(id),
    item_id  INTEGER NOT NULL REFERENCES linen_items(id),
    qty      INTEGER NOT NULL CHECK (qty >= 0),
    facility_id INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (area_id, item_id)
);
CREATE TABLE IF NOT EXISTS linen_moves (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    kind      TEXT    NOT NULL CHECK (kind IN ('Purchase', 'Issue', 'Condemn')),
    area_id   INTEGER REFERENCES hk_areas(id),
    item_id   INTEGER NOT NULL REFERENCES linen_items(id),
    qty       INTEGER NOT NULL CHECK (qty > 0),
    reason    TEXT,
    batch_id  INTEGER REFERENCES linen_batches(id),
    by_user   INTEGER REFERENCES users(id),
    at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_linen_moves_item_id ON linen_moves(item_id);
CREATE TABLE IF NOT EXISTS linen_batches (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_no    TEXT    NOT NULL UNIQUE,
    area_id     INTEGER NOT NULL REFERENCES hk_areas(id),
    infectious  INTEGER NOT NULL DEFAULT 0,
    status      TEXT    NOT NULL DEFAULT 'Received' CHECK (status IN ('Received', 'Clean')),
    received_by INTEGER REFERENCES users(id),
    received_at TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    temp_c      REAL,
    minutes     INTEGER,
    cleaned_by  INTEGER REFERENCES users(id),
    cleaned_at  TEXT,
    note        TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS linen_batch_lines (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id     INTEGER NOT NULL REFERENCES linen_batches(id),
    item_id      INTEGER NOT NULL REFERENCES linen_items(id),
    soiled_qty   INTEGER NOT NULL CHECK (soiled_qty > 0),
    clean_qty    INTEGER,
    rejected_qty INTEGER,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_linen_batch_lines_batch_id ON linen_batch_lines(batch_id);

-- HK-3: healthcare waste (GCC Unified Law, Royal Decree M/53): bags by category, licensed (MWAN) transporters, manifests.
CREATE TABLE IF NOT EXISTS waste_contractors (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    name             TEXT    NOT NULL,
    licence_no       TEXT    NOT NULL,
    licence_valid_to TEXT    NOT NULL,
    phone            TEXT,
    active           INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS waste_manifests (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    manifest_no      TEXT    NOT NULL UNIQUE,
    contractor_id    INTEGER NOT NULL REFERENCES waste_contractors(id),
    vehicle_no       TEXT    NOT NULL,
    driver_name      TEXT    NOT NULL,
    handed_by        INTEGER NOT NULL REFERENCES users(id),
    handed_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    total_kg         REAL    NOT NULL,
    status           TEXT    NOT NULL DEFAULT 'Handed over' CHECK (status IN ('Handed over', 'Closed')),
    certificate_file TEXT,
    certificate_no   TEXT,
    treated_kg       REAL,
    difference_note  TEXT,
    closed_by        INTEGER REFERENCES users(id),
    closed_at        TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS waste_bags (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    bag_no          TEXT    NOT NULL UNIQUE,
    area_id         INTEGER NOT NULL REFERENCES hk_areas(id),
    category        TEXT    NOT NULL,
    weight_kg       REAL    NOT NULL CHECK (weight_kg > 0),
    sealed_labelled INTEGER NOT NULL DEFAULT 0,
    collected_by    INTEGER REFERENCES users(id),
    collected_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    manifest_id     INTEGER REFERENCES waste_manifests(id),
    note            TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_waste_bags_manifest_id ON waste_bags(manifest_id);

-- HK-4: facility monitoring points (HVAC, medical gases, power, water …) on Facility assets, their readings and
-- generator load tests (NFPA 110 / CBAHI FMS: monthly, ≥ 30 minutes, ≥ 30 % load, transfer ≤ 10 s).
CREATE TABLE IF NOT EXISTS fac_points (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_id  INTEGER NOT NULL REFERENCES assets(id),
    system    TEXT    NOT NULL,
    parameter TEXT    NOT NULL,
    unit      TEXT,
    low       REAL,
    high      REAL,
    frequency TEXT    NOT NULL DEFAULT 'Daily' CHECK (frequency IN ('Daily', 'Weekly', 'Monthly')),
    active    INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS fac_readings (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    point_id      INTEGER NOT NULL REFERENCES fac_points(id),
    value         REAL    NOT NULL,
    out_of_range  INTEGER NOT NULL DEFAULT 0,
    work_order_id INTEGER REFERENCES asset_work_orders(id),
    note          TEXT,
    by_user       INTEGER REFERENCES users(id),
    at            TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_fac_readings_point_id ON fac_readings(point_id, at);
CREATE TABLE IF NOT EXISTS fac_generator_tests (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_id         INTEGER NOT NULL REFERENCES assets(id),
    run_minutes      INTEGER NOT NULL,
    load_pct         REAL    NOT NULL,
    transfer_seconds REAL    NOT NULL,
    result           TEXT    NOT NULL CHECK (result IN ('Pass', 'Fail')),
    work_order_id    INTEGER REFERENCES asset_work_orders(id),
    note             TEXT,
    by_user          INTEGER REFERENCES users(id),
    at               TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_fac_generator_tests_asset_id ON fac_generator_tests(asset_id, at);

-- HK: rules (one row).
CREATE TABLE IF NOT EXISTS fac_settings (
    id                   INTEGER PRIMARY KEY CHECK (id = 1),
    waste_storage_hours  INTEGER NOT NULL DEFAULT 24,
    inspection_pass_pct  INTEGER NOT NULL DEFAULT 85,
    weight_tolerance_pct INTEGER NOT NULL DEFAULT 5,
    facility_id INTEGER NOT NULL DEFAULT 1
);

-- R-1: saved report-builder reports (definition = dataset, columns / group-by, measures, filters, period, sort, limit).
CREATE TABLE IF NOT EXISTS bi_reports (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT    NOT NULL,
    dataset         TEXT    NOT NULL,
    definition_json TEXT    NOT NULL,
    owner_id        INTEGER NOT NULL REFERENCES users(id),
    shared          INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at      TEXT
);

-- R-2: monthly MOH statistical return; figures frozen once approved.
CREATE TABLE IF NOT EXISTS moh_returns (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    period         TEXT    NOT NULL UNIQUE,                 -- YYYY-MM
    status         TEXT    NOT NULL DEFAULT 'Draft' CHECK (status IN ('Draft', 'Approved', 'Submitted')),
    figures_json   TEXT    NOT NULL,
    prepared_by    INTEGER REFERENCES users(id),
    prepared_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    approved_by    INTEGER REFERENCES users(id),
    approved_at    TEXT,
    submission_ref TEXT,
    submitted_by   INTEGER REFERENCES users(id),
    submitted_at   TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);

-- P-1: patient portal accounts (own sign-in, separate from staff logins) and one-time activation codes (hashed).
CREATE TABLE IF NOT EXISTS portal_accounts (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id        INTEGER NOT NULL REFERENCES patients(id),
    login_id          TEXT,
    password_hash     TEXT    NOT NULL,
    status            TEXT    NOT NULL DEFAULT 'Active' CHECK (status IN ('Active', 'Locked', 'Closed')),
    identity_method   TEXT    NOT NULL DEFAULT 'Activation code',
    nafath_ref        TEXT,
    failed_count      INTEGER NOT NULL DEFAULT 0,
    locked_until      TEXT,
    privacy_notice_id INTEGER REFERENCES privacy_notices(id),
    accepted_at       TEXT,
    last_login_at     TEXT,
    created_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS ix_portal_accounts_patient_id ON portal_accounts(patient_id);
CREATE TABLE IF NOT EXISTS portal_activation_codes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id  INTEGER NOT NULL REFERENCES patients(id),
    code_hash   TEXT    NOT NULL,
    expires_at  TEXT    NOT NULL,
    used_at     TEXT,
    created_by  INTEGER REFERENCES users(id),
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS ix_portal_activation_codes_patient_id ON portal_activation_codes(patient_id);
CREATE TABLE IF NOT EXISTS portal_settings (
    id                 INTEGER PRIMARY KEY CHECK (id = 1),
    result_delay_hours INTEGER NOT NULL DEFAULT 24,
    hold_subcategories TEXT    DEFAULT 'Histopathology, Cytology',
    allow_booking      INTEGER NOT NULL DEFAULT 1,
    identity_mode      TEXT    NOT NULL DEFAULT 'Activation code'
);

-- I3 ICU: daily device bundles (VAP / CLABSI / CAUTI), sedation holds with breathing trials, monitor readings to validate.
CREATE TABLE IF NOT EXISTS icu_bundle_checks (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id   INTEGER NOT NULL REFERENCES icu_episodes(id),
    day          TEXT    NOT NULL,
    bundle       TEXT    NOT NULL CHECK (bundle IN ('VAP', 'CLABSI', 'CAUTI')),
    answers_json TEXT    NOT NULL,
    compliant    INTEGER NOT NULL,
    note         TEXT,
    checked_by   INTEGER REFERENCES users(id),
    checked_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (episode_id, day, bundle)
);
CREATE TABLE IF NOT EXISTS icu_sedation_holds (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id  INTEGER NOT NULL REFERENCES icu_episodes(id),
    day         TEXT    NOT NULL,
    eligible    INTEGER NOT NULL,
    exclusion   TEXT,
    started_at  TEXT,
    rass_before INTEGER,
    rass_after  INTEGER,
    outcome     TEXT,
    failures    TEXT,
    sbt         TEXT,
    note        TEXT,
    recorded_by INTEGER REFERENCES users(id),
    recorded_at TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (episode_id, day)
);
CREATE TABLE IF NOT EXISTS icu_device_readings (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id  INTEGER NOT NULL REFERENCES icu_episodes(id),
    device      TEXT,
    observed_at TEXT    NOT NULL,
    values_json TEXT    NOT NULL,
    status      TEXT    NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending', 'Accepted', 'Rejected')),
    reason      TEXT,
    obs_id      INTEGER REFERENCES icu_obs(id),
    received_at TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    handled_by  INTEGER REFERENCES users(id),
    handled_at  TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_icu_device_readings_episode_id ON icu_device_readings(episode_id, status);

-- RAD-1 … RAD-4 radiology: machine bookings and downtime, safety screening, dose with reference levels, actionable findings.
CREATE TABLE IF NOT EXISTS rad_bookings (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id      INTEGER NOT NULL REFERENCES service_orders(id),
    resource_id   INTEGER NOT NULL REFERENCES diag_resources(id),
    starts_at     TEXT    NOT NULL,
    ends_at       TEXT    NOT NULL,
    minutes       INTEGER NOT NULL,
    status        TEXT    NOT NULL DEFAULT 'Booked' CHECK (status IN ('Booked', 'Cancelled')),
    cancel_reason TEXT,
    booked_by     INTEGER REFERENCES users(id),
    booked_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_rad_bookings_resource ON rad_bookings(resource_id, starts_at);
CREATE INDEX IF NOT EXISTS ix_rad_bookings_order_id ON rad_bookings(order_id);
CREATE TABLE IF NOT EXISTS rad_downtime (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    resource_id INTEGER NOT NULL REFERENCES diag_resources(id),
    starts_at   TEXT    NOT NULL,
    ends_at     TEXT    NOT NULL,
    reason      TEXT    NOT NULL,
    created_by  INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS rad_screenings (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id          INTEGER NOT NULL UNIQUE REFERENCES service_orders(id),
    pregnancy         TEXT    NOT NULL,
    lmp               TEXT,
    contrast          INTEGER NOT NULL DEFAULT 0,
    contrast_reaction INTEGER NOT NULL DEFAULT 0,
    egfr              REAL,
    metformin         INTEGER NOT NULL DEFAULT 0,
    mri_implant       INTEGER NOT NULL DEFAULT 0,
    mri_conditional   INTEGER NOT NULL DEFAULT 0,
    note              TEXT,
    screened_by       INTEGER REFERENCES users(id),
    screened_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    approved_by       INTEGER REFERENCES users(id),
    approved_at       TEXT,
    justification     TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS rad_drl (
    service_id INTEGER NOT NULL REFERENCES services(id),
    measure    TEXT    NOT NULL,
    value      REAL    NOT NULL,
    PRIMARY KEY (service_id, measure)
);
CREATE TABLE IF NOT EXISTS rad_doses (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id      INTEGER NOT NULL UNIQUE REFERENCES service_orders(id),
    patient_id    INTEGER NOT NULL REFERENCES patients(id),
    modality      TEXT    NOT NULL,
    measure       TEXT    NOT NULL,
    value         REAL    NOT NULL,
    unit          TEXT    NOT NULL,
    ctdivol       REAL,
    above_drl     INTEGER NOT NULL DEFAULT 0,
    justification TEXT,
    recorded_by   INTEGER REFERENCES users(id),
    recorded_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_rad_doses_patient_id ON rad_doses(patient_id);
CREATE TABLE IF NOT EXISTS rad_findings (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id    INTEGER NOT NULL UNIQUE REFERENCES service_orders(id),
    level       TEXT    NOT NULL CHECK (level IN ('Critical', 'Urgent', 'Incidental')),
    text        TEXT    NOT NULL,
    flagged_by  INTEGER REFERENCES users(id),
    flagged_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    called_to   TEXT,
    call_method TEXT,
    called_by   INTEGER REFERENCES users(id),
    called_at   TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);

-- ONC2: radiotherapy courses and fractions, tumour boards, survival follow-up.
CREATE TABLE IF NOT EXISTS onc_rt_courses (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    course_no         TEXT    NOT NULL UNIQUE,
    episode_id        INTEGER NOT NULL REFERENCES onc_episodes(id),
    intent            TEXT    NOT NULL,
    site              TEXT    NOT NULL,
    technique         TEXT    NOT NULL,
    total_dose_gy     REAL    NOT NULL,
    fractions         INTEGER NOT NULL,
    dose_per_fraction REAL    NOT NULL,
    energy            TEXT,
    twice_daily       INTEGER NOT NULL DEFAULT 0,
    status            TEXT    NOT NULL DEFAULT 'Referred' CHECK (status IN ('Referred', 'Simulated', 'Planned', 'Treating', 'Completed', 'Stopped')),
    consent_at TEXT, consent_by INTEGER REFERENCES users(id),
    sim_at TEXT, sim_note TEXT, sim_by INTEGER REFERENCES users(id),
    planned_by INTEGER REFERENCES users(id), planned_at TEXT, plan_note TEXT,
    approved_by INTEGER REFERENCES users(id), approved_at TEXT,
    physics_by INTEGER REFERENCES users(id), physics_at TEXT,
    started_at TEXT, ended_at TEXT, stop_reason TEXT,
    created_by        INTEGER REFERENCES users(id),
    created_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_onc_rt_courses_episode_id ON onc_rt_courses(episode_id);
CREATE TABLE IF NOT EXISTS onc_rt_fractions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id    INTEGER NOT NULL REFERENCES onc_rt_courses(id),
    number       INTEGER NOT NULL,
    delivered_on TEXT    NOT NULL,
    dose_gy      REAL    NOT NULL,
    imaging      TEXT    NOT NULL,
    machine      TEXT,
    therapist1   INTEGER NOT NULL REFERENCES users(id),
    therapist2   INTEGER NOT NULL REFERENCES users(id),
    note         TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (course_id, number)
);
CREATE TABLE IF NOT EXISTS onc_boards (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    board_no     TEXT    NOT NULL UNIQUE,
    meeting_date TEXT    NOT NULL,
    tumour_group TEXT    NOT NULL,
    status       TEXT    NOT NULL DEFAULT 'Scheduled' CHECK (status IN ('Scheduled', 'Held', 'Cancelled')),
    disciplines  TEXT,
    attendees    TEXT,
    chair_id     INTEGER REFERENCES users(id),
    created_by   INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS onc_board_cases (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    board_id         INTEGER NOT NULL REFERENCES onc_boards(id),
    episode_id       INTEGER NOT NULL REFERENCES onc_episodes(id),
    question         TEXT    NOT NULL,
    presented_by     INTEGER REFERENCES users(id),
    decision         TEXT,
    recommendation   TEXT,
    patient_informed INTEGER NOT NULL DEFAULT 0,
    decided_by       INTEGER REFERENCES users(id),
    decided_at       TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (board_id, episode_id)
);
CREATE TABLE IF NOT EXISTS onc_followups (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id      INTEGER NOT NULL REFERENCES onc_episodes(id),
    seen_on         TEXT    NOT NULL,
    status          TEXT    NOT NULL,
    recurrence      TEXT    NOT NULL DEFAULT 'None',
    recurrence_date TEXT,
    next_due        TEXT,
    note            TEXT,
    recorded_by     INTEGER REFERENCES users(id),
    recorded_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_onc_followups_episode_id ON onc_followups(episode_id);

-- PB: personal data breach register (PDPL, SDAIA 72-hour notification).
CREATE TABLE IF NOT EXISTS privacy_breaches (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    breach_no            TEXT    NOT NULL UNIQUE,
    discovered_at        TEXT    NOT NULL,
    description          TEXT    NOT NULL,
    how_found            TEXT,
    categories           TEXT    NOT NULL,
    subjects_estimate    INTEGER,
    status               TEXT    NOT NULL DEFAULT 'Reported' CHECK (status IN ('Reported', 'Assessed', 'Closed')),
    likelihood TEXT, severity TEXT, risk TEXT, notifiable INTEGER, assessment TEXT, contained INTEGER NOT NULL DEFAULT 0,
    assessed_by INTEGER REFERENCES users(id), assessed_at TEXT,
    sdaia_at TEXT, sdaia_ref TEXT, sdaia_by INTEGER REFERENCES users(id), late_reason TEXT,
    subjects_notified_at TEXT, subjects_method TEXT, subjects_count INTEGER, subjects_message TEXT,
    root_cause TEXT, actions TEXT, closed_by INTEGER REFERENCES users(id), closed_at TEXT,
    reported_by          INTEGER REFERENCES users(id),
    reported_at          TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- HH: WHO 5 Moments hand-hygiene observation audits.
CREATE TABLE IF NOT EXISTS hh_audits (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    area_id     INTEGER NOT NULL REFERENCES hk_areas(id),
    observed_on TEXT    NOT NULL,
    minutes     INTEGER NOT NULL,
    auditor_id  INTEGER REFERENCES users(id),
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS hh_observations (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    audit_id   INTEGER NOT NULL REFERENCES hh_audits(id),
    profession TEXT    NOT NULL,
    moment     TEXT    NOT NULL,
    action     TEXT    NOT NULL CHECK (action IN ('Hand rub', 'Hand wash', 'Missed')),
    gloves     INTEGER NOT NULL DEFAULT 0,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_hh_observations_audit_id ON hh_observations(audit_id);

-- AC: accreditation standards (imported) and self-assessments with evidence and action plans.
CREATE TABLE IF NOT EXISTS acc_standards (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    code    TEXT    NOT NULL UNIQUE,
    chapter TEXT    NOT NULL,
    text    TEXT    NOT NULL,
    esr     INTEGER NOT NULL DEFAULT 0,
    active  INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS acc_assessments (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    NOT NULL,
    started_on TEXT    NOT NULL,
    created_by INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS acc_scores (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    assessment_id INTEGER NOT NULL REFERENCES acc_assessments(id),
    standard_id   INTEGER NOT NULL REFERENCES acc_standards(id),
    result        TEXT    NOT NULL,
    note          TEXT,
    owner_id      INTEGER REFERENCES users(id),
    due_date      TEXT,
    evidence_file TEXT,
    closed_at     TEXT,
    scored_by     INTEGER REFERENCES users(id),
    scored_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (assessment_id, standard_id)
);
CREATE TABLE IF NOT EXISTS gov_settings (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    hh_target_pct INTEGER NOT NULL DEFAULT 80,
    facility_id INTEGER NOT NULL DEFAULT 1
);

-- P-8 / P-9 portal: patient satisfaction surveys and patient-reported outcome questionnaires.
CREATE TABLE IF NOT EXISTS patient_surveys (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    encounter_id      INTEGER NOT NULL UNIQUE REFERENCES encounters(id),
    patient_id        INTEGER NOT NULL REFERENCES patients(id),
    ratings_json      TEXT    NOT NULL,
    nps               INTEGER NOT NULL,
    comment           TEXT,
    low_score         INTEGER NOT NULL DEFAULT 0,
    portal_account_id INTEGER REFERENCES portal_accounts(id),
    submitted_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_patient_surveys_patient_id ON patient_surveys(patient_id);
CREATE TABLE IF NOT EXISTS pro_requests (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id   INTEGER NOT NULL REFERENCES patients(id),
    instrument   TEXT    NOT NULL,
    requested_by INTEGER REFERENCES users(id),
    requested_at TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    due_on       TEXT    NOT NULL,
    status       TEXT    NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending', 'Completed', 'Expired')),
    answers_json TEXT,
    score        INTEGER,
    severity     TEXT,
    alert        INTEGER NOT NULL DEFAULT 0,
    completed_at TEXT,
    alert_ack_by INTEGER REFERENCES users(id),
    alert_ack_at TEXT,
    alert_action TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_pro_requests_patient_id ON pro_requests(patient_id);

-- HRA: shift types, rosters, attendance (clock-in / out, overtime approval), holidays, settings.
CREATE TABLE IF NOT EXISTS hr_shift_types (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    code          TEXT    NOT NULL UNIQUE,
    name          TEXT    NOT NULL,
    start_time    TEXT    NOT NULL,
    end_time      TEXT    NOT NULL,
    break_minutes INTEGER NOT NULL DEFAULT 0,
    active        INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS hr_rosters (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER NOT NULL REFERENCES users(id),
    day             TEXT    NOT NULL,
    shift_type_id   INTEGER REFERENCES hr_shift_types(id),
    is_rest         INTEGER NOT NULL DEFAULT 0,
    override_reason TEXT,
    created_by      INTEGER REFERENCES users(id),
    UNIQUE (user_id, day)
);
CREATE INDEX IF NOT EXISTS ix_hr_rosters_day ON hr_rosters(day);
CREATE TABLE IF NOT EXISTS hr_attendance (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id           INTEGER NOT NULL REFERENCES users(id),
    day               TEXT    NOT NULL,
    roster_id         INTEGER REFERENCES hr_rosters(id),
    clock_in          TEXT,
    clock_out         TEXT,
    source            TEXT    NOT NULL DEFAULT 'Self' CHECK (source IN ('Self', 'Manual')),
    correction_reason TEXT,
    corrected_by      INTEGER REFERENCES users(id),
    late_minutes      INTEGER NOT NULL DEFAULT 0,
    early_minutes     INTEGER NOT NULL DEFAULT 0,
    worked_minutes    INTEGER NOT NULL DEFAULT 0,
    overtime_minutes  INTEGER NOT NULL DEFAULT 0,
    ot_status         TEXT    CHECK (ot_status IN ('Pending', 'Approved', 'Rejected')),
    ot_decided_by     INTEGER REFERENCES users(id),
    ot_decided_at     TEXT,
    ot_note           TEXT,
    UNIQUE (user_id, day)
);
CREATE TABLE IF NOT EXISTS hr_holidays (
    day        TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS hr_attendance_settings (
    id             INTEGER PRIMARY KEY CHECK (id = 1),
    grace_minutes  INTEGER NOT NULL DEFAULT 10,
    ot_min_minutes INTEGER NOT NULL DEFAULT 30,
    ramadan_start  TEXT,
    ramadan_end    TEXT
);

-- ICU2: continuous infusions (rate from dose, weight and strength) and CCU STEMI times.
CREATE TABLE IF NOT EXISTS icu_infusions (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id       INTEGER NOT NULL REFERENCES icu_episodes(id),
    drug             TEXT    NOT NULL,
    amount           REAL    NOT NULL,
    amount_unit      TEXT    NOT NULL,
    volume_ml        REAL    NOT NULL,
    dose             REAL    NOT NULL,
    dose_unit        TEXT    NOT NULL,
    weight_kg        REAL,
    rate_ml_h        REAL    NOT NULL,
    above_max_reason TEXT,
    started_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    started_by       INTEGER REFERENCES users(id),
    stopped_at       TEXT,
    stopped_by       INTEGER REFERENCES users(id),
    stop_reason      TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_icu_infusions_episode_id ON icu_infusions(episode_id);
CREATE TABLE IF NOT EXISTS icu_stemi (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id  INTEGER NOT NULL UNIQUE REFERENCES icu_episodes(id),
    door_at     TEXT    NOT NULL,
    ecg_at      TEXT    NOT NULL,
    balloon_at  TEXT,
    needle_at   TEXT,
    recorded_by INTEGER REFERENCES users(id),
    facility_id INTEGER NOT NULL DEFAULT 1
);

-- Dialysis follow-ups: peritoneal dialysis prescription and home exchange diary (peritonitis / exit-site alerts).
CREATE TABLE IF NOT EXISTS dialysis_pd_prescriptions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    dp_id        INTEGER NOT NULL REFERENCES dialysis_patients(id),
    kind         TEXT    NOT NULL CHECK (kind IN ('CAPD', 'APD')),
    exchanges    INTEGER NOT NULL,
    fill_ml      INTEGER NOT NULL,
    dextrose_pct REAL    NOT NULL,
    last_fill    TEXT,
    note         TEXT,
    active       INTEGER NOT NULL DEFAULT 1,
    signed_by    INTEGER REFERENCES users(id),
    signed_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    facility_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_dialysis_pd_prescriptions_dp_id ON dialysis_pd_prescriptions(dp_id);
CREATE TABLE IF NOT EXISTS dialysis_pd_logs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    dp_id         INTEGER NOT NULL REFERENCES dialysis_patients(id),
    log_date      TEXT    NOT NULL,
    exchanges     INTEGER NOT NULL,
    uf_ml         REAL,
    weight_kg     REAL,
    effluent      TEXT    NOT NULL,
    exit_site     TEXT    NOT NULL DEFAULT 'Normal',
    note          TEXT,
    source        TEXT    NOT NULL CHECK (source IN ('Unit', 'Patient')),
    alert         INTEGER NOT NULL DEFAULT 0,
    entered_by    INTEGER REFERENCES users(id),
    entered_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    reviewed_by   INTEGER REFERENCES users(id),
    reviewed_at   TEXT,
    review_action TEXT,
    facility_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (dp_id, log_date)
);

-- Finance follow-ups: monthly end-of-service provision runs and budgets.
CREATE TABLE IF NOT EXISTS hr_eos_provisions (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    period            TEXT    NOT NULL UNIQUE,
    total_liability   REAL    NOT NULL DEFAULT 0,
    opening_liability REAL    NOT NULL DEFAULT 0,
    awards_paid       REAL    NOT NULL DEFAULT 0,
    expense           REAL    NOT NULL DEFAULT 0,
    status            TEXT    NOT NULL DEFAULT 'Draft' CHECK (status IN ('Draft', 'Approved')),
    prepared_by       INTEGER REFERENCES users(id),
    prepared_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    approved_by       INTEGER REFERENCES users(id),
    approved_at       TEXT
);
CREATE TABLE IF NOT EXISTS hr_eos_provision_lines (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id    INTEGER NOT NULL REFERENCES hr_eos_provisions(id),
    user_id   INTEGER NOT NULL REFERENCES users(id),
    years     REAL    NOT NULL,
    wage      REAL    NOT NULL,
    liability REAL    NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_hr_eos_provision_lines_run_id ON hr_eos_provision_lines(run_id);
CREATE TABLE IF NOT EXISTS gl_budgets (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    period          TEXT    NOT NULL,
    account_id      INTEGER NOT NULL REFERENCES gl_accounts(id),
    cost_centre_id  INTEGER REFERENCES gl_cost_centres(id),
    cost_centre_key INTEGER GENERATED ALWAYS AS (COALESCE(cost_centre_id, 0)) STORED,
    amount          REAL    NOT NULL,
    updated_by      INTEGER REFERENCES users(id),
    UNIQUE (period, account_id, cost_centre_key)
);

-- One-time upgrade steps already run on this database (e.g. granting a new menu to the users who do that work).
CREATE TABLE IF NOT EXISTS upgrade_steps (
    step    TEXT PRIMARY KEY,
    done_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
