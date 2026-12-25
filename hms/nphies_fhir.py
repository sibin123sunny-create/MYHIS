"""NPHIES (KSA CHI) FHIR R4 resource builders, CHI profile validator and response parser.

Builds pure-Python JSON FHIR R4 `Bundle` (`type = "message"`) payloads conforming to the NPHIES message
structure (`MessageHeader` + provider/insurer `Organization` + `Patient` + `Practitioner` + `Coverage` +
`Encounter` + `CoverageEligibilityRequest` / `Claim` / `Communication`) with no external dependencies.
"""
import uuid
from datetime import datetime

SYS_NATIONAL_ID = "http://nphies.sa/identifier/nationalid"
SYS_IQAMA = "http://nphies.sa/identifier/iqama"
SYS_PASSPORT = "http://nphies.sa/identifier/passportnumber"
SYS_BORDER = "http://nphies.sa/identifier/bordernumber"
SYS_GCC_ID = "http://nphies.sa/identifier/gccid"
SYS_MRN = "http://nphies.sa/identifier/mrn"
SYS_PROVIDER_LIC = "http://nphies.sa/license/provider-license"
SYS_PAYER_LIC = "http://nphies.sa/license/payer-license"
SYS_PRACTITIONER_LIC = "http://nphies.sa/license/practitioner-license"
SYS_SBS = "http://nphies.sa/terminology/CodeSystem/services"
SYS_SFDA = "http://nphies.sa/terminology/CodeSystem/medication-codes"
SYS_LOINC = "http://loinc.org"
SYS_ICD10AM = "http://hl7.org/fhir/sid/icd-10-am"
SYS_ICD10 = "http://hl7.org/fhir/sid/icd-10"
SYS_MSG_EVENTS = "http://nphies.sa/terminology/CodeSystem/ksa-message-events"
SYS_CLAIM_TYPE = "http://terminology.hl7.org/CodeSystem/claim-type"
SYS_PROCESS_PRIORITY = "http://terminology.hl7.org/CodeSystem/processpriority"
SYS_CLAIM_SUBTYPE = "http://nphies.sa/terminology/CodeSystem/claim-subtype"
SYS_DX_TYPE = "http://terminology.hl7.org/CodeSystem/ex-diagnosistype"
SYS_ENC_CLASS = "http://terminology.hl7.org/CodeSystem/v3-ActCode"

DOC_IDENTIFIERS = {
    "Saudi National ID": (SYS_NATIONAL_ID, "NI"),
    "Iqama": (SYS_IQAMA, "PRC"),
    "Border Number": (SYS_BORDER, "BN"),
    "GCC ID": (SYS_GCC_ID, "NI"),
    "Passport": (SYS_PASSPORT, "PPN"),
}
GENDER_MAP = {"Male": "male", "Female": "female", "Other": "other"}
CLASS_MAP = {"OP": ("AMB", "ambulatory"), "ER": ("EMER", "emergency"), "IP": ("IMP", "inpatient encounter")}


def _uuid():
    return str(uuid.uuid4())


def _iso_now():
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S+03:00")


def _entry(resource):
    rid = resource["id"]
    return {"fullUrl": f"http://hayah.local/{resource['resourceType']}/{rid}", "resource": resource}


def build_provider_org(settings):
    """FHIR Organization representing the healthcare provider facility."""
    lic = (settings.get("provider_id") or "").strip()
    name = (settings.get("provider_name") or "").strip() or "Hospital Provider"
    identifiers = []
    if lic:
        identifiers.append({"system": SYS_PROVIDER_LIC, "value": lic})
    chi = (settings.get("chi_id") or "").strip()
    if chi and chi != lic:
        identifiers.append({"system": "http://nphies.sa/identifier/organization", "value": chi})
    return {
        "resourceType": "Organization",
        "id": _uuid(),
        "meta": {"profile": ["http://nphies.sa/fhir/ksa/nphies-fs/StructureDefinition/provider-organization|1.0.0"]},
        "identifier": identifiers,
        "active": True,
        "type": [{"coding": [{"system": "http://nphies.sa/terminology/CodeSystem/organization-type", "code": "prov"}]}],
        "name": name,
    }


def build_payer_org(company, payer_row=None):
    """FHIR Organization representing the insurer / payer."""
    payer_id = (payer_row["payer_id"] if payer_row else "") or ""
    name = (payer_row["payer_name"] if payer_row and payer_row["payer_name"] else company) or "Insurer"
    identifiers = []
    if payer_id:
        identifiers.append({"system": SYS_PAYER_LIC, "value": payer_id})
    return {
        "resourceType": "Organization",
        "id": _uuid(),
        "meta": {"profile": ["http://nphies.sa/fhir/ksa/nphies-fs/StructureDefinition/insurer-organization|1.0.0"]},
        "identifier": identifiers,
        "active": True,
        "type": [{"coding": [{"system": "http://nphies.sa/terminology/CodeSystem/organization-type", "code": "ins"}]}],
        "name": name,
    }


def build_patient(db, patient):
    """FHIR Patient carrying MRN plus Saudi national / Iqama / Passport identifiers."""
    docs = db.execute(
        """SELECT doc_type, doc_value FROM patient_documents
           WHERE patient_id = ? AND deleted = 0 ORDER BY id""", (patient["id"],)
    ).fetchall()
    identifiers = [{"system": SYS_MRN, "value": patient["mrn"],
                    "type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v2-0203", "code": "MR"}]}}]
    for d in docs:
        spec = DOC_IDENTIFIERS.get(d["doc_type"])
        if spec and (d["doc_value"] or "").strip():
            sys_uri, tcode = spec
            identifiers.append({
                "system": sys_uri,
                "value": d["doc_value"].strip(),
                "type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v2-0203", "code": tcode}]},
            })
    name_obj = {"use": "official", "text": patient["full_name"] or ""}
    given = [x for x in (patient["first_name"], patient["middle_name"]) if x]
    if given:
        name_obj["given"] = given
    if patient["family_name"] or patient["last_name"]:
        name_obj["family"] = patient["family_name"] or patient["last_name"]
    res = {
        "resourceType": "Patient",
        "id": _uuid(),
        "meta": {"profile": ["http://nphies.sa/fhir/ksa/nphies-fs/StructureDefinition/patient|1.0.0"]},
        "identifier": identifiers,
        "active": True,
        "name": [name_obj],
        "gender": GENDER_MAP.get(patient["gender"], "unknown"),
    }
    if patient["date_of_birth"]:
        res["birthDate"] = patient["date_of_birth"][:10]
    if patient["phone"]:
        res["telecom"] = [{"system": "phone", "value": patient["phone"]}]
    return res


def build_practitioner(db, doctor_id):
    """FHIR Practitioner with SCFHS / MOH licence number when available."""
    if not doctor_id:
        return None
    d = db.execute("SELECT id, full_name, specialization FROM doctors WHERE id = ?", (doctor_id,)).fetchone()
    if d is None:
        return None
    u = db.execute("SELECT id FROM users WHERE doctor_id = ? ORDER BY active DESC, id LIMIT 1", (doctor_id,)).fetchone()
    lic = None
    if u:
        lic = db.execute(
            """SELECT authority, licence_no FROM practitioner_licences
               WHERE user_id = ? AND active = 1 ORDER BY valid_to DESC, id DESC LIMIT 1""",
            (u["id"],),
        ).fetchone()
    identifiers = []
    if lic and lic["licence_no"]:
        identifiers.append({"system": SYS_PRACTITIONER_LIC, "value": lic["licence_no"]})
    return {
        "resourceType": "Practitioner",
        "id": _uuid(),
        "meta": {"profile": ["http://nphies.sa/fhir/ksa/nphies-fs/StructureDefinition/practitioner|1.0.0"]},
        "identifier": identifiers,
        "active": True,
        "name": [{"use": "official", "text": d["full_name"]}],
    }


def build_coverage(patient_id, payer_id, policy):
    """FHIR Coverage from a `patient_insurance` row."""
    sub_id = (policy["ins_membership_no"] or policy["ins_policy_number"] or "").strip()
    cov = {
        "resourceType": "Coverage",
        "id": _uuid(),
        "meta": {"profile": ["http://nphies.sa/fhir/ksa/nphies-fs/StructureDefinition/coverage|1.0.0"]},
        "status": "active",
        "type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v3-ActCode", "code": "EHCPOL"}]},
        "subscriber": {"reference": f"Patient/{patient_id}"},
        "subscriberId": sub_id or "UNKNOWN",
        "beneficiary": {"reference": f"Patient/{patient_id}"},
        "relationship": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/subscriber-relationship", "code": "self"}]},
        "payor": [{"reference": f"Organization/{payer_id}"}],
    }
    classes = []
    if policy["ins_policy_number"]:
        classes.append({"type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/coverage-class", "code": "policy"}]},
                        "value": policy["ins_policy_number"]})
    if policy["ins_plan"]:
        classes.append({"type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/coverage-class", "code": "plan"}]},
                        "value": policy["ins_plan"]})
    if classes:
        cov["class"] = classes
    if policy["ins_valid_to"]:
        cov["period"] = {"end": policy["ins_valid_to"][:10]}
    return cov


def build_encounter(encounter, patient_id, provider_id):
    """FHIR Encounter mapped from an `encounters` row."""
    if encounter is None:
        return None
    cls_code, cls_disp = CLASS_MAP.get(encounter["encounter_type"], ("AMB", "ambulatory"))
    enc = {
        "resourceType": "Encounter",
        "id": _uuid(),
        "meta": {"profile": ["http://nphies.sa/fhir/ksa/nphies-fs/StructureDefinition/encounter|1.0.0"]},
        "identifier": [{"system": "http://hayah.local/encounter", "value": encounter["encounter_no"]}],
        "status": "finished" if encounter["status"] == "Closed" else "in-progress",
        "class": {"system": SYS_ENC_CLASS, "code": cls_code, "display": cls_disp},
        "subject": {"reference": f"Patient/{patient_id}"},
        "serviceProvider": {"reference": f"Organization/{provider_id}"},
        "period": {"start": (encounter["encounter_at"] or "")[:10]},
    }
    return enc


def _message_header(event_code, event_display, provider_org, payer_org, focus_ref):
    prov_lic = next((i["value"] for i in provider_org.get("identifier", []) if i.get("system") == SYS_PROVIDER_LIC), "")
    payer_lic = next((i["value"] for i in payer_org.get("identifier", []) if i.get("system") == SYS_PAYER_LIC), "")
    return {
        "resourceType": "MessageHeader",
        "id": _uuid(),
        "meta": {"profile": ["http://nphies.sa/fhir/ksa/nphies-fs/StructureDefinition/message-header|1.0.0"]},
        "eventCoding": {"system": SYS_MSG_EVENTS, "code": event_code, "display": event_display},
        "destination": [{"endpoint": f"http://nphies.sa/Organization/{payer_lic or 'unknown'}",
                         "receiver": {"reference": f"Organization/{payer_org['id']}"}}],
        "sender": {"reference": f"Organization/{provider_org['id']}"},
        "source": {"endpoint": f"http://hayah.local/provider/{prov_lic or 'unknown'}"},
        "focus": [{"reference": focus_ref}],
    }


def _bundle(resources):
    bid = _uuid()
    return bid, {
        "resourceType": "Bundle",
        "id": bid,
        "meta": {"profile": ["http://nphies.sa/fhir/ksa/nphies-fs/StructureDefinition/bundle|1.0.0"]},
        "type": "message",
        "timestamp": _iso_now(),
        "entry": [_entry(r) for r in resources if r is not None],
    }


def build_eligibility_bundle(db, settings, payer_row, patient, policy, encounter=None, purpose="benefits", currency="SAR"):
    """Build a NPHIES CoverageEligibilityRequest FHIR message bundle."""
    prov = build_provider_org(settings)
    payer = build_payer_org(policy["ins_company"], payer_row)
    pat = build_patient(db, patient)
    cov = build_coverage(pat["id"], payer["id"], policy)
    enc = build_encounter(encounter, pat["id"], prov["id"])
    req = {
        "resourceType": "CoverageEligibilityRequest",
        "id": _uuid(),
        "meta": {"profile": ["http://nphies.sa/fhir/ksa/nphies-fs/StructureDefinition/eligibility-request|1.0.0"]},
        "status": "active",
        "priority": {"coding": [{"system": SYS_PROCESS_PRIORITY, "code": "normal"}]},
        "purpose": [purpose] if isinstance(purpose, str) else list(purpose),
        "patient": {"reference": f"Patient/{pat['id']}"},
        "servicedDate": datetime.now().strftime("%Y-%m-%d"),
        "created": _iso_now(),
        "provider": {"reference": f"Organization/{prov['id']}"},
        "insurer": {"reference": f"Organization/{payer['id']}"},
        "insurance": [{"focal": True, "coverage": {"reference": f"Coverage/{cov['id']}"}}],
    }
    if enc:
        req["supportingInfo"] = [{"sequence": 1, "information": {"reference": f"Encounter/{enc['id']}"}}]
    hdr = _message_header("eligibility-request", "Eligibility Request", prov, payer, f"CoverageEligibilityRequest/{req['id']}")
    return _bundle([hdr, req, pat, cov, prov, payer, enc])


def build_claim_bundle(db, settings, payer_row, patient, policy, items, diagnoses, use="claim",
                       ref_no=None, doctor_id=None, encounter=None, preauth_ref=None,
                       priority="normal", notes=None, currency="SAR"):
    """Build a NPHIES Claim FHIR message bundle (`use` = 'preauthorization' or 'claim')."""
    prov = build_provider_org(settings)
    payer = build_payer_org(policy["ins_company"], payer_row)
    pat = build_patient(db, patient)
    cov = build_coverage(pat["id"], payer["id"], policy)
    prac = build_practitioner(db, doctor_id or (encounter["doctor_id"] if encounter else None))
    enc = build_encounter(encounter, pat["id"], prov["id"])

    is_ip = encounter and encounter["encounter_type"] == "IP"
    claim_type = "institutional" if is_ip else "professional"
    sub_type = "ip" if is_ip else "op"

    dx_entries = []
    for idx, dx in enumerate(diagnoses, 1):
        sys_uri = SYS_ICD10AM if (dx.get("code_system") == "ICD-10-AM") else SYS_ICD10
        dx_entries.append({
            "sequence": idx,
            "diagnosisCodeableConcept": {
                "coding": [{"system": sys_uri, "code": dx["code"], "display": dx.get("description") or dx["code"]}]
            },
            "type": [{"coding": [{"system": SYS_DX_TYPE, "code": "principal" if idx == 1 else "secondary"}]}],
        })

    item_entries = []
    total = 0.0
    for idx, it in enumerate(items, 1):
        qty = float(it.get("qty") or 1)
        rate = round(float(it.get("rate") if it.get("rate") is not None else it.get("amount", 0)), 2)
        net = round(float(it.get("amount") if it.get("amount") is not None else qty * rate), 2)
        total = round(total + net, 2)
        cs = it.get("code_system")
        code = (it.get("item_code") or "").strip()
        coding = []
        if code:
            sys_uri = SYS_SFDA if cs == "SFDA" else SYS_SBS
            coding.append({"system": sys_uri, "code": code, "display": it.get("description") or code})
        if (it.get("loinc_code") or "").strip():
            coding.append({"system": SYS_LOINC, "code": it["loinc_code"].strip(),
                           "display": it.get("description") or it["loinc_code"]})
        entry = {
            "sequence": idx,
            "productOrService": {"coding": coding, "text": it.get("description") or "Healthcare item"},
            "servicedDate": (it.get("service_date") or datetime.now().strftime("%Y-%m-%d"))[:10],
            "quantity": {"value": qty},
            "unitPrice": {"value": rate, "currency": currency},
            "net": {"value": net, "currency": currency},
        }
        if dx_entries:
            entry["diagnosisSequence"] = [1]
        if enc:
            entry["encounter"] = [{"reference": f"Encounter/{enc['id']}"}]
        if it.get("patient_share"):  # PS: the patient's co-payment on this line (NPHIES extension-patientShare)
            entry["extension"] = [{"url": "http://nphies.sa/fhir/ksa/nphies-fs/StructureDefinition/extension-patientShare",
                                   "valueMoney": {"value": it["patient_share"], "currency": currency}}]
        item_entries.append(entry)

    ins_obj = {"sequence": 1, "focal": True, "coverage": {"reference": f"Coverage/{cov['id']}"}}
    if preauth_ref:
        ins_obj["preAuthRef"] = [preauth_ref]

    claim_res = {
        "resourceType": "Claim",
        "id": _uuid(),
        "meta": {"profile": [
            "http://nphies.sa/fhir/ksa/nphies-fs/StructureDefinition/prior-auth|1.0.0"
            if use == "preauthorization"
            else "http://nphies.sa/fhir/ksa/nphies-fs/StructureDefinition/institutional-claim|1.0.0"
            if is_ip else "http://nphies.sa/fhir/ksa/nphies-fs/StructureDefinition/professional-claim|1.0.0"
        ]},
        "status": "active",
        "type": {"coding": [{"system": SYS_CLAIM_TYPE, "code": claim_type}]},
        "subType": {"coding": [{"system": SYS_CLAIM_SUBTYPE, "code": sub_type}]},
        "use": use,
        "patient": {"reference": f"Patient/{pat['id']}"},
        "created": _iso_now(),
        "insurer": {"reference": f"Organization/{payer['id']}"},
        "provider": {"reference": f"Organization/{prov['id']}"},
        "priority": {"coding": [{"system": SYS_PROCESS_PRIORITY, "code": priority}]},
        "insurance": [ins_obj],
        "diagnosis": dx_entries,
        "item": item_entries,
        "total": {"value": total, "currency": currency},
    }
    if ref_no:
        claim_res["identifier"] = [{"system": "http://hayah.local/claim", "value": ref_no}]
    if prac:
        claim_res["careTeam"] = [{"sequence": 1, "provider": {"reference": f"Practitioner/{prac['id']}"}}]
        for item in claim_res["item"]:
            item["careTeamSequence"] = [1]
    if notes:
        claim_res["supportingInfo"] = [{"sequence": 1,
                                        "category": {"coding": [{"system": "http://nphies.sa/terminology/CodeSystem/claim-information-category", "code": "info"}]},
                                        "valueString": notes[:500]}]
    hdr = _message_header("priorauth-request" if use == "preauthorization" else "claim-request",
                          "Prior Authorization Request" if use == "preauthorization" else "Claim Request",
                          prov, payer, f"Claim/{claim_res['id']}")
    return _bundle([hdr, claim_res, pat, cov, prov, payer, prac, enc])


def build_communication_bundle(db, settings, payer_row, patient, ref_no, message_text,
                               about_type="Claim", attachments=None):
    """Build a NPHIES Communication FHIR message bundle for payer follow-ups and attachments."""
    import base64
    prov = build_provider_org(settings)
    payer = build_payer_org((payer_row["company"] if payer_row else None) or "Insurer", payer_row)
    pat = build_patient(db, patient)
    payloads = [{"contentString": (message_text or "Additional clinical information")[:1000]}]
    for att in (attachments or []):
        txt = (att.get("text") or "").encode("utf-8")
        payloads.append({
            "contentAttachment": {
                "contentType": att.get("content_type") or "text/plain",
                "data": base64.b64encode(txt).decode("ascii"),
                "title": (att.get("title") or "Clinical attachment")[:120],
            }
        })
    comm = {
        "resourceType": "Communication",
        "id": _uuid(),
        "meta": {"profile": ["http://nphies.sa/fhir/ksa/nphies-fs/StructureDefinition/communication|1.0.0"]},
        "identifier": [{"system": "http://hayah.local/communication", "value": ref_no}],
        "status": "completed",
        "subject": {"reference": f"Patient/{pat['id']}"},
        "sender": {"reference": f"Organization/{prov['id']}"},
        "recipient": [{"reference": f"Organization/{payer['id']}"}],
        "about": [{"identifier": {"system": f"http://hayah.local/{about_type.lower()}", "value": ref_no}}],
        "payload": payloads,
        "sent": _iso_now(),
    }
    hdr = _message_header("communication-request", "Communication Request", prov, payer, f"Communication/{comm['id']}")
    return _bundle([hdr, comm, pat, prov, payer])


def build_poll_bundle(db, settings, payer_row, ref_no, focus_kind="Claim"):
    """Build a NPHIES Poll FHIR message bundle (`Task`) to retrieve deferred payer responses or remittances."""
    prov = build_provider_org(settings)
    payer = build_payer_org((payer_row["company"] if payer_row else None) or "Insurer", payer_row)
    task = {
        "resourceType": "Task",
        "id": _uuid(),
        "meta": {"profile": ["http://nphies.sa/fhir/ksa/nphies-fs/StructureDefinition/poll-request|1.0.0"]},
        "status": "requested",
        "intent": "order",
        "code": {"coding": [{"system": "http://nphies.sa/terminology/CodeSystem/task-code", "code": "poll"}]},
        "requester": {"reference": f"Organization/{prov['id']}"},
        "owner": {"reference": f"Organization/{payer['id']}"},
        "authoredOn": _iso_now(),
        "input": [{
            "type": {"coding": [{"system": "http://nphies.sa/terminology/CodeSystem/task-input-type", "code": "include-message-type"}]},
            "valueCode": "claim-response" if focus_kind != "PaymentReconciliation" else "payment-reconciliation",
        }, {
            "type": {"coding": [{"system": "http://nphies.sa/terminology/CodeSystem/task-input-type", "code": "reference"}]},
            "valueString": ref_no,
        }],
    }
    hdr = _message_header("poll-request", "Poll Request", prov, payer, f"Task/{task['id']}")
    return _bundle([hdr, task, prov, payer])


def _find_by_ref(by_ref, ref):
    if not ref:
        return None
    if ref in by_ref:
        return by_ref[ref]
    tail = ref.split("/")[-1]
    for k, v in by_ref.items():
        if k.endswith("/" + tail) or v.get("id") == tail:
            return v
    return None


def validate_bundle(bundle):
    """Validate an outbound FHIR message Bundle against minimum CHI/NPHIES rules. Returns (ok, issues)."""
    issues = []
    if not isinstance(bundle, dict) or bundle.get("resourceType") != "Bundle" or bundle.get("type") != "message":
        return False, ["Payload is not a FHIR Bundle of type 'message'."]
    entries = bundle.get("entry") or []
    if not entries:
        return False, ["Bundle contains no entries."]
    resources = [e.get("resource") for e in entries if isinstance(e, dict) and isinstance(e.get("resource"), dict)]
    if not resources or resources[0].get("resourceType") != "MessageHeader":
        issues.append("First Bundle entry must be a MessageHeader.")
    by_ref = {f"{r['resourceType']}/{r['id']}": r for r in resources if r.get("resourceType") and r.get("id")}

    hdr = resources[0] if resources and resources[0].get("resourceType") == "MessageHeader" else None
    if hdr:
        prov = _find_by_ref(by_ref, (hdr.get("sender") or {}).get("reference"))
        if prov is None or not any(i.get("system") == SYS_PROVIDER_LIC and (i.get("value") or "").strip()
                                   for i in prov.get("identifier", [])):
            issues.append("Provider NPHIES licence ID is missing (Master → NPHIES).")
        dest = (hdr.get("destination") or [{}])[0]
        payer = _find_by_ref(by_ref, (dest.get("receiver") or {}).get("reference"))
        if payer is None or not any(i.get("system") == SYS_PAYER_LIC and (i.get("value") or "").strip()
                                    for i in payer.get("identifier", [])):
            issues.append("Payer NPHIES ID is missing for this insurance company (Master → NPHIES).")

    pat = next((r for r in resources if r.get("resourceType") == "Patient"), None)
    task = next((r for r in resources if r.get("resourceType") == "Task"), None)
    if pat is None and task is None:
        issues.append("Patient resource is missing.")
    elif pat is not None:
        nat_systems = {SYS_NATIONAL_ID, SYS_IQAMA, SYS_BORDER, SYS_GCC_ID, SYS_PASSPORT}
        if not any(i.get("system") in nat_systems and (i.get("value") or "").strip() for i in pat.get("identifier", [])):
            issues.append("Patient has no national ID, Iqama, Border Number, GCC ID or Passport on file.")
        if not pat.get("birthDate"):
            issues.append("Patient date of birth is missing.")
        if pat.get("gender") not in ("male", "female", "other"):
            issues.append("Patient gender is missing or unknown.")

    for prac in (r for r in resources if r.get("resourceType") == "Practitioner"):
        if not any(i.get("system") == SYS_PRACTITIONER_LIC and (i.get("value") or "").strip()
                   for i in prac.get("identifier", [])):
            issues.append("Treating practitioner has no practising licence number on file (Personnel → Employees).")

    claim = next((r for r in resources if r.get("resourceType") == "Claim"), None)
    if claim is not None:
        dxs = claim.get("diagnosis") or []
        if not dxs or not any(((d.get("diagnosisCodeableConcept") or {}).get("coding") or [{}])[0].get("code") for d in dxs):
            issues.append("At least one coded diagnosis (ICD-10 / ICD-10-AM) is required.")
        items = claim.get("item") or []
        if not items:
            issues.append("At least one bill or estimate line item is required.")
        for idx, it in enumerate(items, 1):
            codings = (it.get("productOrService") or {}).get("coding") or []
            if not codings or not (codings[0].get("code") or "").strip():
                desc = (it.get("productOrService") or {}).get("text") or f"line {idx}"
                issues.append(f"Missing SBS / SFDA code on item {idx} ({desc}).")

    elig = next((r for r in resources if r.get("resourceType") == "CoverageEligibilityRequest"), None)
    if elig is not None:
        ins = elig.get("insurance") or []
        if not ins or not (ins[0].get("coverage") or {}).get("reference"):
            issues.append("Coverage reference is missing on EligibilityRequest.")

    return len(issues) == 0, issues


def parse_response(resp):
    """Extract normalized outcome summary from a FHIR response Bundle or OperationOutcome."""
    if not isinstance(resp, dict):
        return {"resource_type": "Unknown", "outcome": "error", "disposition": "Empty response", "errors": []}
    if resp.get("resourceType") == "OperationOutcome":
        errs = [i.get("diagnostics") or (i.get("details") or {}).get("text") or i.get("code")
                for i in resp.get("issue", [])]
        informed = resp.get("issue") and all(i.get("severity") in ("information", "success") for i in resp["issue"])
        return {"resource_type": "OperationOutcome", "outcome": "complete" if informed else "error",
                "disposition": "; ".join(e for e in errs if e) or "Rejected", "errors": errs}
    entries = [e.get("resource") for e in resp.get("entry", []) if isinstance(e, dict) and isinstance(e.get("resource"), dict)]
    oo = next((r for r in entries if r.get("resourceType") == "OperationOutcome"), None)
    if oo:
        return parse_response(oo)
    cr = next((r for r in entries if r.get("resourceType") == "ClaimResponse"), None)
    pr = next((r for r in entries if r.get("resourceType") == "PaymentReconciliation"), None)
    if pr:
        details = []
        for det in pr.get("detail", []):
            amt = ((det.get("amount") or {}).get("value")) or 0
            ext_dis = next((e.get("valueMoney", {}).get("value") for e in det.get("extension", [])
                            if "disallowed" in (e.get("url") or "")), 0) or 0
            ext_reason = next((e.get("valueString") for e in det.get("extension", [])
                               if "denial-reason" in (e.get("url") or "")), None)
            ext_code = next((e.get("valueString") for e in det.get("extension", [])
                             if "denial-code" in (e.get("url") or "")), None)
            details.append({
                "bill_no": ((det.get("identifier") or {}).get("value")) or "",
                "paid": round(float(amt), 2),
                "disallowed": round(float(ext_dis), 2),
                "denial_code": ext_code,
                "denial_reason": ext_reason,
            })
        return {
            "resource_type": "PaymentReconciliation",
            "outcome": pr.get("outcome") or "complete",
            "disposition": pr.get("disposition") or "Reconciled",
            "payment_ref": ((pr.get("paymentIdentifier") or {}).get("value")) or pr.get("id"),
            "payment_date": (pr.get("paymentDate") or datetime.now().strftime("%Y-%m-%d"))[:10],
            "payment_amount": round(float(((pr.get("paymentAmount") or {}).get("value")) or 0), 2),
            "details": details,
            "errors": [],
        }
    if cr:
        approved = None
        for tot in cr.get("total", []):
            cat = ((tot.get("category") or {}).get("coding") or [{}])[0].get("code")
            if cat in ("benefit", "eligible"):
                approved = (tot.get("amount") or {}).get("value")
        errs = []
        denial_code = None
        for err in cr.get("error", []):
            c = ((err.get("code") or {}).get("coding") or [{}])[0]
            denial_code = denial_code or c.get("code")
            errs.append(c.get("display") or c.get("code") or "Adjudication error")
        return {
            "resource_type": "ClaimResponse",
            "outcome": cr.get("outcome") or "complete",
            "disposition": cr.get("disposition") or "Processed",
            "preauth_ref": cr.get("preAuthRef"),
            "approved_total": approved,
            "denial_code": denial_code,
            "errors": errs,
        }
    er = next((r for r in entries if r.get("resourceType") == "CoverageEligibilityResponse"), None)
    if er:
        inforce = any(bool(ins.get("inforce")) for ins in er.get("insurance", []))
        benefits = []
        for ins in er.get("insurance", []):
            for item in ins.get("item", []):
                name = item.get("name") or ((item.get("category") or {}).get("coding") or [{}])[0].get("display")
                if name:
                    benefits.append(name)
        return {
            "resource_type": "CoverageEligibilityResponse",
            "outcome": er.get("outcome") or "complete",
            "disposition": er.get("disposition") or ("Eligible" if inforce else "Not eligible"),
            "inforce": inforce,
            "benefit_summary": "; ".join(benefits) or er.get("disposition"),
            "errors": [],
        }
    return {"resource_type": resp.get("resourceType") or "Bundle", "outcome": "complete",
            "disposition": "Acknowledged", "errors": []}
