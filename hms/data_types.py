"""What every table holds, and the command that hands the HIS to a new client: masters stay, patient and user data go.

Kept: *master* (lists, prices, templates, rules – the group standards and contracts of `facility_map`) and *setup* (structure and settings).
Cleared: *patient* (everything about a patient or donor, clinical and billed), *staff* (logins, employees, doctors, HR), *business* (stock,
purchasing, money, equipment, daily running) and *system* (audit trail, sessions, jobs, messages).
A new table is in one of these lists (test `test_every_table_has_a_data_type`); one that is nowhere counts as patient data and is cleared.

`flask --app hms clear-client-data` never deletes inside the running database: it writes a checked backup, clears a copy of it, compares what must
have stayed, and only then puts the copy in place."""
import os
import secrets
import shutil

import click
from flask import current_app, g
from werkzeug.security import generate_password_hash

from . import dbapi
from .facility_map import WHY

SETUP = ("org_groups legal_entities facilities facility_sets facility_set_members master_sites master_values master_texts number_series field_settings "
         "compliance_settings portal_settings privacy_notices privacy_purposes retention_rules upgrade_steps "
         "clinics ip_buildings ip_floors ip_stations ip_wards ip_rooms ip_beds inv_stores ot_theatres ot_tariff rehab_rooms mort_slots "
         "dialysis_chairs dialysis_kit_items diag_resources diag_settings cssd_bins cssd_locations cssd_machines cssd_par_levels hk_areas linen_par "
         "helpdesk_sla frontdesk_settings gov_settings fac_settings lab_qc_settings bb_settings nphies_settings einvoice_settings "
         "gl_accounts gl_cost_centres gl_posting_rules hr_attendance_settings hr_holidays hr_leave_types hr_positions hr_shift_types").split()
STAFF = ("users user_facilities user_privileges mfa_recovery_codes doctors doctor_fees practitioner_licences discount_authority doctor_sessions "
         "schedule_blocks amb_staff hr_appraisal_cycles hr_appraisals hr_approvals hr_attendance hr_budgets hr_candidates hr_clearance hr_disciplinary "
         "hr_eos_provision_lines hr_eos_provisions hr_interview_scores hr_interviews hr_leave_adjustments hr_leaves hr_letters hr_loans hr_offers "
         "hr_onboarding hr_payroll_runs hr_payslips hr_probation_reviews hr_profiles hr_requisitions hr_rosters hr_salaries hr_separations "
         "hr_settlements hr_training").split()
BUSINESS = ("vendor_evaluations amb_vehicles amb_accidents amb_check_lines amb_checks amb_crew_members amb_crew_shifts amb_disinfections amb_fuel_log "
            "amb_maint_plans amb_work_orders asset_acceptances asset_contract_items asset_contracts asset_depreciation_lines asset_depreciation_runs "
            "asset_disposals asset_moves asset_pm_plans asset_recall_actions asset_recalls asset_vendor_visits asset_wo_lines asset_wo_parts "
            "asset_work_orders assets fac_points fac_generator_tests fac_readings bank_accounts bank_deposits card_settlements cashier_shifts "
            "gl_bank_recs gl_budgets gl_doc_state gl_exceptions gl_journals gl_lines gl_periods petty_counts petty_funds petty_replenishments petty_vouchers "
            "grn_lines grns po_lines pr_lines purchase_orders purchase_requests purchase_return_lines purchase_returns rfq_lines rfq_quotes rfq_vendors rfqs "
            "rsd_events stock_adjustments stock_batches stock_entries stock_moves stock_transfers store_request_lines store_requests supplier_invoices "
            "supplier_payments cd_counts sw_licence_assignments sw_licences cssd_copies cssd_events cssd_inspection_lines cssd_inspections cssd_loads "
            "cssd_loaners cssd_nonconformances cssd_packs cssd_qc_tests cssd_recall_notices cssd_recalls cssd_receipt_lines cssd_receipts cssd_repairs "
            "cssd_request_lines cssd_requests cssd_washes hk_inspections hk_tasks linen_batch_lines linen_batches linen_moves waste_bags waste_manifests "
            "lab_eqa lab_qc_materials lab_qc_runs lab_qc_values dialysis_water_qc rad_downtime acc_assessments acc_scores hh_audits hh_observations "
            "moh_returns helpdesk_comments helpdesk_tickets corporate_receipts corporate_statement_bills corporate_statements").split()
SYSTEM = ("audit_log user_sessions login_attempts nafath_requests hl7_messages scheduled_jobs job_runs job_worker dr_bundles dr_copies retention_runs "
          "nphies_messages").split()
MASTER = [t for t, why in WHY.items() if why in ("group standard", "group contract") and t not in BUSINESS]
KEPT = {**{t: "master" for t in MASTER}, **{t: "setup" for t in SETUP}}
CLEARED = {**{t: "staff" for t in STAFF}, **{t: "business" for t in BUSINESS}, **{t: "system" for t in SYSTEM}}
# Patient data is what remains; the list is written out so that a new table is a decision (the test compares it with the schema).
PATIENT = """
admission_request_orders admission_requests admissions adr_reports advance_allocations allergy_overrides allergy_reactions amb_requests
amb_transfer_events amb_transfer_medicines amb_transfer_records amb_transfer_vitals amb_trip_crew amb_trips amr_reviews appointment_referrals
appointment_waitlist appointments assessment_answers assessments bb_bedside_logs bb_collections bb_crossmatches bb_donation_tests bb_donations
bb_donor_blocks bb_donors bb_issues bb_manual_releases bb_patient_samples bb_physical_exams bb_questionnaire_answers bb_questionnaire_links
bb_questionnaires bb_reactions bb_request_items bb_requests bb_transfusion_vitals bb_units bed_cleaning bed_stays bill_items bill_line_cancellations
bills cd_wastage clinical_notes clinical_reports cmp_orders critical_alerts dental_entries dental_images dental_lab_assignments dental_lab_events
dental_lab_orders dental_lab_tryins diag_result_auth diag_result_files diag_result_values diag_results dialysis_access dialysis_approvals dialysis_obs
dialysis_order_meds dialysis_orders dialysis_patients dialysis_pd_logs dialysis_pd_prescriptions dialysis_session_items dialysis_session_meds
dialysis_sessions diet_order_requests diet_orders diet_trays discharge_summaries dispense_batches einvoice_submissions einvoices encounter_complaints
encounter_diagnoses encounters er_code_blue er_ems_handovers ews_alerts hai_cases hc_care_plans hc_deliveries hc_enrolments hc_med_reconciliation
hc_visit_bag hc_visits icu_apache icu_bundle_checks icu_device_readings icu_devices icu_episodes icu_infusions icu_obs icu_sedation_holds icu_sofa
icu_stemi incident_actions incidents insurance_claim_bills insurance_claims insurance_eligibilities insurance_preauth_items insurance_preauths
insurance_remittance_lines insurance_remittances io_entries ivf_charges ivf_consents ivf_couples ivf_cycles ivf_donor_samples ivf_donor_tests
ivf_donors ivf_embryos ivf_inseminations ivf_room_bookings ivf_scans ivf_sperm_samples lab_sample_tests lab_samples mar_scan_logs meal_requests
med_administrations medications micro_ast micro_bottles micro_calls micro_cases micro_isolates micro_readings micro_reports mort_bodies
mort_corrections mort_deaths mr_coding mr_queries mr_roi_requests nb_referrals nicu_episodes nicu_growth nicu_obs nicu_screens no_show_overrides
nurse_assignments nursing_handovers nursing_intake nursing_shift_notes nutrition_consults nutrition_screens ob_anc_visits ob_babies ob_deliveries
ob_investigations ob_labours ob_mtp_requests ob_newborn_checks ob_partograph_entries ob_postnatal_visits ob_pregnancies ob_risk_assessments
ob_rooming_in onc_adherence onc_admins onc_board_cases onc_boards onc_cycle_drugs onc_cycles onc_education onc_episodes onc_followups onc_plans
onc_responses onc_rt_courses onc_rt_fractions onc_toxicities ot_case_procedures ot_case_vitals ot_cases ot_charge_items ot_charges ot_consents
ot_implant_uses ot_pac ot_preop ot_request_procedures ot_requests path_addenda path_blocks path_calls path_cancer_cases path_cases path_frozen
path_images path_loans path_reviews path_slides path_specimens patient_access_breaks patient_advances patient_allergies patient_documents
patient_family_links patient_identifiers patient_indent_lines patient_indents patient_insurance patient_isolations patient_merges patient_photos
patient_privacy_consents patient_surveys patients payment_links payment_mode_changes payments pca_obs pca_orders perio_exams perio_teeth
pharm_interventions pom_items portal_accounts portal_activation_codes prescribing_overrides privacy_breaches pro_requests rad_bookings rad_doses
rad_findings rad_screenings rehab_appointments rehab_assessments rehab_goals rehab_lines rehab_referrals rehab_session_lines rehab_sessions
service_orders tm_link_messages tm_monitor_readings tm_rpm_alerts tm_rpm_enrolments tm_rpm_thresholds tm_sessions transfer_requests verbal_orders
vital_values vitals
""".split()


def kind_of(table):
    """master | setup | staff | business | system | patient"""
    return KEPT.get(table) or CLEARED.get(table) or "patient"


def to_clear(tables, keep_staff=False):
    kinds = {"patient", "business", "system"} | (set() if keep_staff else {"staff"})
    return [t for t in tables if kind_of(t) in kinds]


def counts(db):
    """{kind: (tables, rows)} of the database as it is."""
    out = {}
    for t in dbapi.table_names(db):
        if t.startswith("sqlite_"):
            continue
        k = kind_of(t)
        n = db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        out[k] = (out.get(k, (0, 0))[0] + 1, out.get(k, (0, 0))[1] + n)
    return out


# Kept rows that were made for one cleared record: a loaner set carries the loaner's number, a vehicle has a stock of its own.
MADE_BY = (("cssd_sets", "SELECT set_id FROM cssd_loaners WHERE set_id IS NOT NULL"), ("inv_stores", "SELECT store_id FROM amb_vehicles WHERE store_id IS NOT NULL"))


def _files_of(con, tables, folder):
    """The uploaded files that one of these tables names, in whatever column; every other file belongs to cleared data."""
    names, used = {f for _d, _s, files in os.walk(folder) for f in files}, set()
    for t in tables:
        for c in sorted(dbapi.columns(con, t)):
            used |= {r[0] for r in con.execute(f"SELECT DISTINCT {c} FROM {t}")} & names
    return used


def in_use(db):
    """Who used the HIS in the last minutes, or None. A HIS that runs on would go on with the old key and what it remembers."""
    if db.execute("SELECT 1 FROM user_sessions WHERE ended_at IS NULL AND last_seen >= datetime('now', 'localtime', '-5 minutes') LIMIT 1").fetchone():
        return "Someone used the HIS in the last 5 minutes"
    if db.execute("SELECT 1 FROM job_worker WHERE last_seen >= datetime('now', 'localtime', '-5 minutes') LIMIT 1").fetchone():
        return "The worker ran in the last 5 minutes"


def old_copies():
    """Folders outside the database that still hold the old client's data."""
    from . import dr, retention
    here = current_app.instance_path
    return [p for p in dict.fromkeys(os.path.abspath(str(x)) for x in (os.path.join(here, "backups"), os.path.join(here, "logs"), os.path.join(here, "pg_copy"), retention.downtime_folder(),
                                                                       dr.bundle_folder(), dr.store_folder())) if os.path.isdir(p) and os.listdir(p)]


def clear_file(path, keep_staff=False, password_hash=None, keep_admin=False):
    """Clears the client data of a database file that nobody uses. Returns {"cleared": {table: rows}, "kept": {table: rows}}. Raises RuntimeError
    when a kept table changed its number of rows or something still points at a cleared row; the file is then to be thrown away."""
    from .numbering import NEW_MRN, SERIES
    con = dbapi.open_file(path)
    try:
        tables = [t for t in dbapi.table_names(con) if not t.startswith("sqlite_")]
        clear = to_clear(tables, keep_staff)
        kept = [t for t in tables if t not in set(clear)]
        rows = lambda names: {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in names}
        before = rows(tables)
        admin = None
        if keep_admin:  # the login itself: password, two-step sign-in, language; not the employee's other records
            cur = con.execute("SELECT * FROM users WHERE username = 'admin' AND role = 'admin' AND active = 1")
            names, row = [c[0] for c in cur.description], cur.fetchone()
            if not row:
                raise RuntimeError("there is no active login 'admin' to keep")
            admin = {**dict(zip(names, row)), "id": 1, "doctor_id": None}

        def after():
            for t in ("master_sites", "master_values", "master_texts"):  # a doctor's fee per location, …
                for name in {r[0] for r in con.execute(f"SELECT DISTINCT table_name FROM {t}")} & set(clear):
                    con.execute(f"DELETE FROM {t} WHERE table_name = ?", (name,))
            for key, *look, letter in con.execute("SELECT key, prefix, date_part, separator, digits, reset_every, overflow FROM number_series").fetchall():
                s = SERIES.get(key.split("@")[0])
                if s and s["table"] in clear:  # the look stays, counting starts again
                    first = NEW_MRN[-1] if tuple(look) == NEW_MRN[:-1] and letter == "Longer" else 1
                    con.execute("UPDATE number_series SET next_value = ?, period = NULL WHERE key = ?", (first, key))
            con.execute("UPDATE compliance_settings SET audit_key_fp = NULL")  # the audit trail starts again
            if admin:
                con.execute(f"INSERT INTO users ({', '.join(admin)}) VALUES ({', '.join('?' * len(admin))})", list(admin.values()))
            elif not keep_staff:
                con.execute("""INSERT INTO users (id, username, full_name, password_hash, role, user_type, modules)
                               VALUES (1, 'admin', 'System Administrator', ?, 'admin', 'Normal User', 'front_office,master,personnel')""", (password_hash,))

        gone = dbapi.empty_tables(con, clear, after, [m for m in MADE_BY if m[0] in kept])
        now = rows(tables)
        may_shrink = {"master_sites", "master_values", "master_texts"}
        wrong = [t for t in kept if now[t] != before[t] - gone.get(t, 0) and t not in may_shrink] + [t for t in clear if now[t] and (t != "users" or now[t] != 1)]
        if wrong:
            raise RuntimeError("These tables don't hold what they should: " + ", ".join(wrong))
        return {"cleared": {t: before[t] for t in clear}, "kept": {t: now[t] for t in kept}}
    finally:
        con.close()


def _key_file():
    """The file that holds the key in use, or None: it is set in the environment or the configuration."""
    path = os.path.join(current_app.instance_path, "secret_key")
    if not os.path.isfile(path):
        return None
    with open(path) as f:
        return path if f.read().strip() == current_app.config["SECRET_KEY"] else None


CHECK = ("  - Facilities, NPHIES, E-invoicing, payer contracts, vendors and prices are still those of the hospital this came from: check each of them")


def register_cli(app):
    @app.cli.command("clear-client-data")
    @click.option("--dry-run", is_flag=True, help="Only show what is kept and what would be cleared.")
    @click.option("--keep-staff", is_flag=True, help="Keep logins, employees, doctors and HR (clears the test patients before go-live).")
    @click.option("--keep-admin", is_flag=True, help="The login 'admin' keeps its password (same hospital, starting again).")
    @click.option("--backup-to", default=None, help="Folder for the backup made first (default: instance/backups).")
    @click.option("--to-file", default=None, help="Write the cleared database to this new file and change nothing here (a template for new clients).")
    def clear_command(dry_run, keep_staff, keep_admin, backup_to, to_file):
        """Clear patient and user data, keep the masters (new client, or go-live after training)."""
        from . import db as database
        from .auth import password_problem
        from .sites import whole_group
        db = database.get_db()
        whole_group(db)
        have = counts(db)
        keep = ("master", "setup") + (("staff",) if keep_staff else ())
        for k, label in (("master", "Master data (lists, prices, templates)"), ("setup", "Structure and settings"), ("staff", "Logins, employees, doctors, HR"),
                         ("patient", "Patient data (records, visits, bills)"), ("business", "Stock, purchasing, finance, equipment"), ("system", "Audit trail, sessions, messages")):
            click.echo(f"{'KEEP ' if k in keep else 'CLEAR'}  {label}: {have.get(k, (0, 0))[1]:,} rows in {have.get(k, (0, 0))[0]} tables")
        if dry_run:
            click.echo("Nothing was changed.")
            return
        on_postgres = db.engine == "postgresql"
        if on_postgres and not to_file:
            raise click.ClickException("On PostgreSQL write a cleared file first (--to-file master.sqlite) and put it into a new, empty database with pg-copy. "
                                       "The database in use is never cleared.")
        if to_file and os.path.exists(to_file):
            raise click.ClickException(f"{to_file} exists already: choose another name.")
        busy = None if to_file else in_use(db)
        if busy:
            raise click.ClickException(f"{busy}. Stop the HIS and the worker; wait 5 minutes, or sign out before you stop it. Nothing was changed.")
        if keep_admin and (keep_staff or to_file):
            raise click.ClickException("--keep-admin goes neither with --keep-staff (it keeps every login) nor with --to-file (other clients would get this hospital's password).")
        password = None
        if not keep_staff and not keep_admin:
            password = os.environ.get("HMS_ADMIN_PASSWORD") or click.prompt("Password for the new admin account", hide_input=True, confirmation_prompt=True,
                                                                            default="", show_default=False)
            problem = password_problem(password, "admin")
            if problem:
                raise click.ClickException(f"Admin password not accepted: {problem}")
        name = db.execute("SELECT name FROM facilities ORDER BY id LIMIT 1").fetchone()[0]
        if not to_file:
            click.echo("\nStop the HIS first. The patients of this database are gone afterwards; only the backup has them.")
            if click.prompt(f"To go on, type: CLEAR {name}", default="", show_default=False).strip() != f"CLEAR {name}":
                raise click.ClickException("Not confirmed. Nothing was changed.")
        database.close_db()
        folder, work = None, os.path.abspath(to_file) if to_file else None
        uploads = current_app.config.get("UPLOAD_DIR")
        try:
            if to_file:
                database.copy_database(work)
            else:
                folder, _n = database.backup(backup_to or os.path.join(current_app.instance_path, "backups"), keep=0)
                work = folder + "-clearing.sqlite"
                shutil.copyfile(os.path.join(folder, "hms.sqlite"), work)
            result = clear_file(work, keep_staff, generate_password_hash(password) if password else None, keep_admin)
            if to_file:
                click.echo(f"\nCleared database written to {work}. Nothing was changed here.\n\nBefore this goes to a client:")
                if not keep_staff:
                    click.echo("  - every HIS installed from this file starts with the same admin password: change it at each client on the first day")
                click.echo(CHECK)
                return
            con = dbapi.open_file(work, readonly=True)
            try:
                files = _files_of(con, result["kept"], uploads)
            finally:
                con.close()
            key_file = _key_file()
            if key_file:  # the audit trail of the backup is checked with it
                shutil.copyfile(key_file, os.path.join(folder, "secret_key"))
            alone = dbapi.put_in_place(work, current_app.config["DATABASE"])
        except (RuntimeError, dbapi.Error, OSError) as e:
            if to_file and os.path.exists(work):
                os.remove(work)  # half cleared: never a template
            raise click.ClickException(f"Nothing was changed: {e}. If the HIS is running, stop it and try again.")
        finally:
            if not to_file and work and os.path.exists(work):
                os.remove(work)
        if key_file and not keep_staff:  # the next client gets a key of its own
            current_app.config["SECRET_KEY"] = secrets.token_hex(32)
            with open(key_file, "w") as f:
                f.write(current_app.config["SECRET_KEY"])
        gone = 0
        if uploads and os.path.isdir(uploads):
            for d, _s, names in os.walk(uploads):
                for f in names:
                    if f not in files:
                        os.remove(os.path.join(d, f))
                        gone += 1
        g.user = None
        database.migrate()  # what a start does: periods, jobs, triggers and the first entry of the new audit trail
        database.audit("clear_client_data", "database", None, f"{sum(result['cleared'].values())} rows cleared, staff {'kept' if keep_staff else 'cleared'}")
        database.get_db().commit()
        click.echo(f"\nDone. {sum(result['cleared'].values()):,} rows and {gone} files cleared, {sum(result['kept'].values()):,} rows kept."
                   + ("" if keep_staff else f" Sign in as 'admin' with {'the same' if keep_admin else 'the new'} password."))
        if not alone:
            click.echo("Another program still has the old database open: close it, then start the HIS once and stop it again.")
        click.echo("If the HIS or its worker still runs, restart both now.")
        click.echo(f"Backup of the old data: {folder}")
        click.echo("\nThe old data is still in these folders. Move them away before this computer goes to another client:")
        for p in dict.fromkeys([os.path.dirname(folder), *old_copies()]):
            click.echo(f"  - {p}")
        click.echo("  - and in copies on other disks or servers (off-site backups, the standby)")
        click.echo(CHECK)
