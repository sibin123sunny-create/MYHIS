# handoff.md — Session handoff

*Updated 10 Dec 2026, end of plan phase 25. Read with `CLAUDE.md` (project guide) and `IMPLEMENTATION_PLAN.md` (phases).*

---

## 01 · The goal

Build **CareDesk HMS** (Flask + SQLite, `hms/`) phase by phase towards the HMIS roadmap in `CLAUDE.md`.

Standing instruction from the user: **continue the next phases and commit + push to GitHub after each phase.**

Each phase follows the same loop:
1. Implement.
2. Write tests.
3. Check it in the browser on a throwaway demo database.
4. Update the docs: `API.md`, `DATABASE.md`, `CLAUDE.md`, `IMPLEMENTATION_PLAN.md`, `README.md`.
5. Run the full test suite.
6. Commit and push.

## 02 · Current state

- Branch `main` is clean and pushed. The last commit is `8757cd6`, plan phase 25.
- The full suite has **178 tests passing** (`.venv/Scripts/python -m pytest -q`, about 5½ minutes).
- Phases 17–25 were built in this session:

| Phase | What | Commit |
|---|---|---|
| 17 | Encounter types (Normal / Emergency / Dental / IVF …) with a fee per doctor | `a4fdf3a` |
| 18 | IVF couples: link husband and wife; one couple visit opens an encounter for both | `3a13fe0` |
| 19 | IVF treatment cycles, embryology, cryo storage | `207f9cd` |
| — | README brought up to date; daily log for 09–10 Dec | `b7a2e49` |
| 20 | IVF billing packages, charged per cycle stage (IVB bills) | `21a8c2a` |
| 21 | IVF egg / sperm donors: screening, use limit, vials | `e6073b1` |
| 22 | IVF consent forms that gate each step | `f988a0c` |
| 23 | Dental chart: FDI odontogram, diagnosis and treatment per tooth | `fe3f6c4` |
| 24 | Dental Lab orders and lab workflow (receive → acknowledge → technicians → try-in → dispatch → fitted) | `d9d90fc` |
| 25 | IVF Lab in Service Management (sperm prep, egg collection, insemination, transfer; witnessed) | `8757cd6` |

**Privileges.** These menus are granted by hand in User Management; only admin has them today:
- `ivf_cycles`, `ivf_embryology`, `ivf_packages`, `ivf_donors`, `ivf_consent_forms`
- `dlab_orders`, `dlab_work`, `ivflab`

`ivf_couples` and `dental_master` were granted automatically on upgrade.

**Background processes:**
- Dev server on port 5001: don't restart it.
- Throwaway demo server on port 5002: `scratchpad/pv_demo.py`, database `scratchpad/pv_demo.sqlite`.

## 03 · Files involved

- **New modules:**
  - `hms/encounter_types.py`
  - `hms/ivf.py`, `hms/ivf_cycles.py`, `hms/ivf_billing.py`, `hms/ivf_donors.py`, `hms/ivf_consents.py`, `hms/ivf_lab.py`
  - `hms/dental.py`, `hms/dental_lab.py`
- **New templates:** `hms/templates/ivf/*`, `hms/templates/dental/*`, `hms/templates/master/encounter_types.html`
- **Changed:**
  - `hms/schema.sql`
  - `hms/db.py`: `EXTRA_COLUMNS`, seeds and upgrade grants.
  - `hms/modules.py`: the new *IVF Management* module, the Dental Lab / IVF Lab groups in Service Management, and `SHARED_ENDPOINTS` + `dlab.print_order`.
  - `hms/__init__.py`: blueprints and the Jinja globals `couple_for_patient`, `couple_partner`, `couple_cycles`, `dental_count`.
  - `hms/fields.py`: dropdown lists `ivf_protocol`, `ivf_donor_test`, `ivf_procedure_room`, `dental_lab_work`, `dental_lab_material`, `dental_lab_task`.
  - `hms/encounters.py`, `hms/billing.py` (bill type IVF / IVB), `hms/orders.py` (`place_services(repeat=)`).
  - `hms/static/pages.js` (encounter-type picker, dental quick select), `hms/static/style.css`.
  - `hms/templates/emr/_chart_rail.html` (🦷).
- **Tests:** `tests/test_app.py`. The IVF / dental tests are at the end of the file. Helpers: `ivf_couple`, `start_cycle`, `cyc_post`, `sign_consents`, `ivf_donor`, `screen_donor`, `dental_visit`, `lab_login`.
- **Docs:** `API.md` (a test requires every route to be listed), `DATABASE.md`, `CLAUDE.md`, `IMPLEMENTATION_PLAN.md`, `README.md`, `Daily Development/Daily Update.md` (updated only when asked).

## 04 · What changed (design decisions to keep)

**Encounters**
- The encounter type sets OP or ER. The `couple_visit` type opens one encounter per partner, and the fee is billed only on the female partner.

**IVF cycles**
- Flow: Planned → Stimulation → Culture → Transferred → Completed / Cancelled.
- A cycle can't complete while any of its embryos is still in culture.
- Embryos track `cycle_id` (the cycle that made them) and `current_cycle_id` (the FET cycle that thaws them).

**IVF billing, donors and consents**
- **Packages:** `ivf_billing.post_due()` runs after every cycle step. `ivf_charges` makes sure each charge is posted once. Cancelling the IVB bill calls `release()`.
- **Donors:** recipients see only the DNR code. A donor is eligible only when every test in `ivf_donor_test` is normal and less than 180 days old, and they are under their `use_limit`.
- **Consents:** `ivf_consents.require_signed()` gates retrieval, IUI, thaw, transfer (no more than `embryos_max` embryos), freezing and donor eligibility. The consent text is copied when the consent is prepared, and templates are versioned.

**Dental**
- **Chart:** teeth are stored in ascending FDI order with a `scope` (full mouth, arch, quadrant). Marking a treatment done places a service order (`repeat=True`, quantity = number of teeth when charged per tooth).
- **Dental Lab:** an order can't be dispatched until the last try-in is approved and every technician task is done. Events are logged to `dental_lab_events`.

**IVF Lab**
- `ivf_cycles.record_retrieval`, `record_transfer` and `make_embryos` are shared by the cycle page and the IVF Lab.
- Every lab step needs a `witness_id`, and the witness can't be the signed-in user.

## 05 · What failed + why (dead ends: ruled out)

- **A test helper name clash took out 42 tests.** I defined `make_user` and then `make_login` at the end of `tests/test_app.py`. Both names already exist earlier in the file, so Python silently used the new versions.
  → New helpers get unique names. The dental lab one is now `lab_login`; grep before naming a helper.
- **`request.args.get('consent', type=int)` inside Jinja gave a 500.** `int` isn't defined in templates. The tests missed it because they didn't follow that redirect.
  → Use `(x or 0)|int`. A test now follows the redirect.
- **Jinja has no `extract` filter** (that's Ansible) → loop over the values and look each one up.
- **A template dict key called `items`** collided with `dict.items()` → renamed to `sent_items`.
- **The browser pane hangs on print pages:** `data-autoprint` opens a print dialog in the hidden pane, and every later action times out.
  → Don't open print URLs in the pane; test print content in pytest. If it does hang, open a new tab and close the stuck one.
- **The demo server (debug off) caches templates, and the browser can show a cached 500** → restart it after template edits, and reload with a cache-buster query string.
- **The Bash heredoc collapses backslash-newline** → write patch scripts to the scratchpad and run them from there.
- **Order of checks matters:**
  - Donor eligibility checks screening before consent.
  - Dental Lab dispatch checks the try-in before tasks.
  The tests assert these messages.
- **No step-by-step dental lab / IVF lab workflows online.** The searches returned only general overviews, so the workflows follow standard practice; nothing vendor-specific was found.

## 06 · Next step

1. Tell the user to grant the new privileges in User Management. The menus are listed under 02.
2. **Candidate next phases** (not built; the user hasn't chosen one yet):
   - **Dental:** periodontal chart, dental X-rays and images, lab costs / external labs.
   - **IVF:** a witness on embryo freezing, procedure-room booking, package prices per payer or insurance, consent expiry and screening reminders, donor sperm quarantine and retest.
   - **Roadmap:** ER module (quick registration, tracking board, conversion to admission), real PACS / LIS interfaces (HL7, DICOM), reports.
3. Before any new phase:
   - Read `CLAUDE.md`.
   - Check for helper name clashes in `tests/test_app.py`.
   - Restart the demo server after schema or template changes.
