"""Saving at the same moment on PostgreSQL (phase 57d-4b): what a screen holds before it reads anything it is about to change.

One rule covers nearly everything: **one patient, one save at a time.** Every visit, order, medicine, result, dose and bill belongs to
one patient, so whoever holds the patient can check and change all of them. What patients share is held as well: stock (here), a
doctor's queue and slots (`encounters.next_token`, `appointments._save`), a company's credit (`encounters.hold_for_visit`), number series
(`numbering.take`). Screens that aren't marked save alone, so a marked one only has to agree with the other marked ones; the list is
in the test `test_parallel_views_are_the_listed_ones`."""
import functools

from flask import request

from .db import get_db, parallel_save

PATIENTS = {  # the record a route names → its patient
    "patient": "SELECT id FROM patients WHERE id = ?",
    "visit": "SELECT patient_id FROM encounters WHERE id = ?",
    "admission": "SELECT patient_id FROM admissions WHERE id = ?",
    "medicine": "SELECT patient_id FROM medications WHERE id = ?",
    "order": "SELECT patient_id FROM service_orders WHERE id = ?",
    "result": "SELECT o.patient_id FROM diag_results r JOIN service_orders o ON o.id = r.order_id WHERE r.id = ?",
    "bill": "SELECT patient_id FROM bills WHERE id = ?",
    "bill line": "SELECT b.patient_id FROM bill_items i JOIN bills b ON b.id = i.bill_id WHERE i.id = ?",
    "allergy": "SELECT patient_id FROM patient_allergies WHERE id = ?",
    "reaction": "SELECT a.patient_id FROM allergy_reactions r JOIN patient_allergies a ON a.id = r.allergy_id WHERE r.id = ?",
}


def saves_for(what, ids=None, stock=None):
    """Mark a POST view that may save beside others: `what` names the record in its URL (the only argument, or `ids()` from the form),
    `stock()` answers the (store, item) pairs it takes from or gives back to."""
    def decorator(view):
        @functools.wraps(view)
        def held(**kwargs):
            if request.method == "POST":
                db = get_db()
                patients = set()
                for rid in ids() if ids else kwargs.values():
                    row = db.execute(PATIENTS[what], (rid,)).fetchone()  # none: the view answers "not found"
                    if row:
                        assert row[0], f"{what} {rid} has no patient to hold"
                        patients.add(row[0])
                for pid in sorted(patients):
                    db.lock_row("patients", pid)
                hold_stock(db, stock(**kwargs) if stock else ())
            return view(**kwargs)
        return parallel_save(held)
    return decorator


def hold_stock(db, pairs):
    """Hold items in their store, always in the same order. Before the batches are looked up."""
    for key in sorted({f"{store} {item}" for store, item in pairs if store and item}):
        db.lock("stock", key)
