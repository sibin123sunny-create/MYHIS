# Siratech HIS review – observations (23 Dec 2026)

Reviewed read-only on the QA site `dsfh01-qa.siratech.ucinfo.com` (Siratech V_1.13.7.1, Fakeeh Care Group, Dr. Soliman
Fakeeh Hospital Jeddah), signed in by the user. Nothing was saved or changed; QA data is masked. Opening one chart required
an access reason – "HIS clinical support access" was chosen and is in Siratech's audit log under the Administrator login.

Purpose: find features, workflow details and Saudi-specific handling that Ḥayāh does not have yet. Nothing here is
planned or built until the user decides.

---

## 1. Modules

Pinned: Patient, Personnel, Services, Accounts, EMR, Surgery, Pharmacy, BI, Security, Final Billing, Blood Bank, MIS,
Admin, Master, White Board. Other: OVR (occurrence / variance reporting), Price, E-Consent, Infection Control.

Ḥayāh covers all of these areas and has more (IVF, dental, oncology, dialysis, CSSD, ambulance, HR, GL, home care,
telemedicine, portal …).

EMR suite menu: EMR, Smart Notes, Recommend Dose, OR List, Doctor's Charts, Bundle Due List, Nursing Intervention, Milk
Collection, Print Multiple Slips, Assign Bundle, CPOE Orders View, Sick Leave Integration Log, Orderset Master, Diet Order,
ADT (ER Bed Allocation, IP/Obs Bed Allocation, Discharge Cancel (Physically)), Pharmacy (Stock View, Consumption, Patient
Indent, Medicine Tracking), CSSD (Sending Process), Settings (Employee Authorization, Chief Complaint Master), External
Applications.

Header tools: FCG Document Assistant, My Task, token call page, chat bot, Siratech Smart Assistant, voice assistant,
notifications, sticky note.

---

## 2. Doctor task inbox ("My Task")

One inbox with a count per task type:

New Task · Pending Task · Another User · Medical Report Review · Referral Request · Procedure Result Entry · Medical Record
Request · Results for Review · Result Edit Review · Handover Request · MAC Second Opinion · Handoff Request · Service
Doctor Verification Due · Medicine Doctor Verification Due · Pharmacist Note Verification Due · Discharge Summary
Notification · Progress Note Counter Sign · Reconciliation Discrepancy.

**Ḥayāh today:** most of these exist as separate badges / pages (critical results, verbal orders, EWS, RPM alerts,
incomplete records, PRO alerts …). No single inbox.

---

## 3. Patient search panel (beside every screen)

- **Scope:** Emergency · IP (All IP / My Department IP / My IP / IP Referral) · Search (any registered patient) · My OP ·
  My OP & IP · Room/Ward Wise · Discharged Patients (IP) · Nursing Station · Block Level · Referral Patients.
- **Search by:** MRNO / Name · Saudi ID · Iqama ID · Citizen (GCC) ID · Passport · Phone Number.
- **Result card:** name, MRN, sex / age, nationality flag, room class – bed, doctor; icons for deceased, DNR, fall risk,
  information; total count and refresh.

**Ḥayāh today:** EMR day worklist per doctor, IP list on `?view=ip`, ER board, registration search in Front Office. No
single cross-OP/IP/ER finder with these scopes.

---

## 4. Opening a chart – access reason

Before a chart outside the user's care opens, a reason is required: EMR Completion · EMR auditor team · Follow up for IP
Consultation · HIS clinical support access · Multidisciplinary team · Resident of general specialty covering for
subspecialty · Respond to IP Consultation · Review for QI related issues.

**Ḥayāh today:** only VIP / Confidential records are gated (FO-5 break-the-glass). Asking for every out-of-care chart is
stronger for PDPL.

---

## 5. Patient banner and chart

- Banner: name, MRN, age, nationality, payer (CASH), sticky note, DNR, Complex Care, blood type, height, weight, BMI, drug
  allergies count, other allergies count, significant (long-term) problem list, visit-specific problem list, EWS,
  APACHE II, bundle, surgical procedures, history; clinical warnings (e.g. "Blood related disorders", "Delayed recovery
  from anaesthesia"), isolation ("Transmission based (Airborne)"), pregnancy, breastfeeding, elderly icons.
- Left cards: clinical reports (critical / abnormal / normal), vital signs, medication (stat / current / past).
- Quick links: Handoff, Appointment, Billing, Referral/Handover, NPHIES Clinical View, Consent Form, Price Agreement,
  Encounter, Legacy.
- Chart tools: Nursing Diagnosis View, Major procedure done for this visit, CPOE Administration View, Clinical
  Reconciliation, Discharge Summary Report, Billing Availed Services, Reconciliation Discrepancy, Note Log, EMR Order,
  Addendum, CounterSign, Note Edit, Copy Note, Suggested services.

**Ḥayāh gaps:** code status (DNR / restricted resuscitation), long-term vs visit problem list, clinical warnings, sticky
note, pregnancy / breastfeeding flags, note addendum / countersign / edit log.

---

## 6. Documentation by templates

All documentation is done through templates ("Providers Template"):

- A template is built from sections; some are the doctor's own questions, others are **shared live sections**:
  Allergy/Clinical Warning, Vital Signs/Measurements, Diagnosis and Plan, History, **UCAF 2.0** (CHI claim form).
  Section list on the left; "Highlight Mandatory"; preview; copy note; suggested services; voice assistant.
- Example "OPD Doctor Assessment Form": HPI / relevant history, duration of illness, physical exam, "Advanced care planning
  discussed", "Referral to other OPD specialties is required".
- About 130 templates, including workflow templates: Referral/Handover Form, Reply to Consultation (doctor and nurse),
  Doctor Transfer Form, Hand off, One Day Admission, Discharge Planning Checklist / Form, Referral to Home Health Care,
  Patient Left Without Seen, Expedited Process; code status: DNR Template, Restricted Resuscitation, Brain Death
  Declaration, Cardiac Arrest, Rapid Response Team Form, Emergency Blood Release Form; assessments: Adult / Pediatric /
  NICU admission assessment, OPD / ER / Pediatric OPD doctor assessment, Pre-Anesthesia, Pre-Induction, Immediate pre-op /
  post-op, VTE, pressure injury, diabetic foot, CHD / CVD risk, pain and functional, psychosocial / economic /
  functional; disciplines: Physiotherapy forms and progress notes, Nutrition (OP / IP / pediatric), Social Worker,
  Respiratory (tracheostomy bundle, ventilator flow sheet), Palliative care interdisciplinary, Multidisciplinary team
  meeting, Patient family education, Non MD template; specialty: HD / CAPD / APD / CRRT / SLED, oncology protocols
  (R-CHOP, FOLFOX, FOLFIRI, Hyper-CVAD …), radiation oncology prescription, psychiatry, ophthalmology, dental safety
  checklist, sleep study, semen assessment, PROMs (T2 DM PROM-PAID 5).
- Template Creation master: template type, verification required, gender / age, main heading, prefix / postfix, layers,
  **UCAF mapping per heading** (UCAF field, line numbers), preview.

**Ḥayāh today:** one form builder (headings, text, check / radio / combo, date / time, image, rich text; gender / age
rules, verification, copy note, confidential headings) with 5 types (doctor, nurse, discharge, procedure, consent).
Workflows (admission request, transfer, referral to rehab / dietitian / home care) are coded forms. No live sections, no
UCAF mapping, no discipline templates, no addendum / countersign.

**Idea:** live sections inside templates; workflow templates that call the existing coded workflow on save; discipline
templates (Allied Health Notes menu without ordering rights); addendum / countersign / edit log; a Saudi starter library.

---

## 7. Billing encounter screen

Bill type OP / ER / Non-consult, pay type, plan, department, provider, primary provider, specialty, type, clinic, claim
form no., reason, referral hospital / provider; eligibility check; consultation approval; advance at MRN level and visit
level; mobile wallet; provider dashboard (total visits, appointments, walk-ins, billed, waiting); totals Billed, Net,
VAT, Patient VAT, Deductible, Copay, To Be Collected; print / re-print.

**Ḥayāh gaps:** advance per visit vs per patient, mobile wallet, claim form no. / referral hospital on the visit, a
per-doctor dashboard on the billing screen.

---

## 8. Master Management Suite (49 of 55 masters opened)

Did not open on click: Card Provider, Telephone Pulse Rate, Room Status Setting, Bed Allocation Service Mapping, ICD
Grouping (and one duplicate).

| Master | Fields / options seen | Ḥayāh |
|---|---|---|
| Location | country, nationality, country code, phone code, **MOH country code, NPHIES code, ZATCA code**, NPHIES URL, Arab nation, states | nationality list without codes |
| HL7 | server / listener channels, receiving application / facility, interface, message type, parser, version, event type, multi-transact | channels from config only |
| Revenue and COA Mapping | category tree, OP / IP revenue to provider and service department, revenue category, bill group, discount / advance account heads, package group, VAT / advance applicable | GL posting rules by line kind |
| Arabic Wordbook | English → Arabic word list | none (Arabic names typed) |
| Machine Setting | per-workstation settings (setting, value, group, purpose) | none |
| Gen Lookup / EMR Lookup | lookup type, value, order, region, site | dropdown lists |
| Template Mapping | default template per provider / department | none |
| Vital Signs | per vital: data type, template, visit type, tooltip, I/O status, UOM, **age-based normal and critical ranges**, gender, show in EMR graph, HL7 mapping, remarks required, care-plan alert, machine mapping, vital templates | partial |
| Department Grouping | groups of departments | none |
| Nursing Daily Intervention | intervention, category, gender, age | none |
| Bundle Creation / Assign Bundle | care / general / infection-control bundles by department, gender, age, OP / ER / IP, service type; assign to patients with SMS | ICU bundles fixed |
| **Diagnosis Notify Mapping** | ICD → notify (visit type, providers) | **no notifiable-disease (HESN) reporting** |
| Checklist / Handoff | checklists and hand-off questions, heading, remark required | fixed checklists |
| Early Warning Score | EWS type, vital, operator, range, score, age, gender | NEWS2 fixed |
| ICD | category, name, code, template, **gender / age limits**, complex, mortality, **not primary**, morphology, diagnosis template mandatory, SMS required, drug class | code + system only |
| ICD to Orderset Mapping | diagnosis → order set | order sets matched by ICD |
| Template Creation | see section 6 (UCAF mapping) | form builder |
| Discharge Summary Mapping | template per department | one summary format |
| Clinical Report display Order | report order | none |
| **Immunization Master** | vaccine, combinations, generic mapping, display order, age in days, **CVX code**, mandatory / optional, chart | **no immunization module** |
| Service Master | name / Arabic, CPT category / code, short code, **SNOMED**, NPHIES code system / code / description, profile / panel / package, culture service, tube feeding, gender / age, type of service, pathology group, result type, ERP / external code, OP / outsider / IP / dental, multi quantity, consumption required, **consent required**, POCT, price agreement required, PACS enabled, **allow online booking** | most, not all flags |
| Package Group | group, service type, department, consultation service, items, qty, amount | packages (OT / IVF) |
| Education Resource | type, link | none |
| Laboratory Container / Specimen Master | container max quantity; specimen name / code / ID | sample types |
| Encounter Type | department, provider, episode duration, category, order, **free days, free visits, free-visit rule, next-visit rule**, CPT | no free follow-up rule |
| Machine | lab analyser: serial / TCP, COM / baud, IP / port, file / host-query / batch modes, checksum, HL7, test / antibiotic / organism code mapping, dilution, decimals | no analyser interface |
| Infection Control Master | infection type ↔ services / specimens / consumables | none |
| Scheme Settings (insurer) | printing format, account head, **max outstanding / block bill**, OP / IP credit days, Waseel, DHS, registration no., NPHIES provider code, VAT, **eRx posting**, multi quantity, consumable ordering restriction, encounter vs episode based claims, **medicine buffer time**, **service-wise ICD validation**, **top-up**, eligibility check, e-claim URL, GLN, address | payer contracts (partial) |
| Service Group (insurance) | category, **DDF copay**, import from Excel, service / CPT groups | contract rules |
| Base Rate Setting | TPA, insurer / corporate, **class / network**, category, location, CPT / item, region, site, dates, charge %, rounding | price lists per payer |
| Generic Master | display name, Arabic, Connect RX, **RxNorm**, GTIN, barcode, drug class, controlled / restricted / antibiotic / insulin / narcotic / eRx / **pharmacist verification required** / vasopressor, stability, combinations, route, form | partial |
| Item Master | medicine / consumables / others, BUOM and conversion, medicine category, per-dose qty, charge code, task interval, manufacturer, **GPI**, GTIN, **prescription validity days**, ERP code, expiry days, compounding, robotics, dispense qty mandatory, NPHIES code | partial |
| Recommend Dose | brand priority, site, gender / age / **provider specific**, default, diluent, complex, **reason for order (therapeutic / prophylactic), ID approval, justification**, route, form, rate, instructions | partial |
| **Narcotic / Controlled Medicine** | who may prescribe: OP / IP / ER, department, provider, visit type, duration | CD register / witness only |
| Medicine Interaction | interaction and allergy configuration, warning level | interactions + allergies |
| **Medi-Span Interaction Master** | profile; override minimum severity; drug–drug, **drug–food, drug–alcohol, dose checking**, duplicate therapy, **route / age / gender / lactation / pregnancy / disease contraindications**, allergy | allergy, interaction, duplicate only |
| Medi-Span Doctorwise Alert | alerts per department / doctor / generic | none |
| OR: Provider Scheduling, Attendee Setting, Parameter Setting, Attendee Splitup, Resource Set, Surgery Type, Schedule Setting | room / surgeon schedules; attendee types and grades; charge parameters; fee splits; resource sets; surgery type % / cut-off / add rate; sessions per weekday with booking / walk-in / new / follow-up slot counts and block / freeze | OT tariff, theatres; FO-1 doctor sessions |
| Bed Master | category, type, short name, **block, level, feature, allow reservation**, nursing station, tel. extension, tier category | building / floor / station / unit / room / bed |

---

## 9. Suggested priorities (if the user agrees)

1. EMR documentation upgrade: task inbox, cross-OP/IP/ER patient finder, chart access reasons, richer banner (code status,
   problem lists, clinical warnings, sticky note), template live sections + workflow templates + discipline templates,
   addendum / countersign.
2. Notifiable diseases (MOH HESN) and the immunization master + chart (MOH schedule).
3. ICD validity rules for NPHIES (gender / age / not primary).
4. Medicine safety: dose range, pregnancy / lactation / age contraindications, controlled-drug prescriber rules,
   antibiotic reason + ID approval.
5. Hospital-editable EWS, bundles, checklists, vital ranges by age.
6. Free follow-up rules; insurer settings (block bill, credit days, top-up, eRx, medicine buffer, service-wise ICD).
7. MOH / NPHIES / ZATCA country codes; Arabic name dictionary.
8. Later: lab analyser master, HL7 channel screen, per-workstation settings, OR session schedules, bed features.
