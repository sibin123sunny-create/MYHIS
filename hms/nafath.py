"""Nafath (Absher national SSO) identity verification: the request record and the adapter seam.

The HIS opens a verification request (transaction id) and waits for the patient to confirm it in the Nafath app.
The live SSO call needs the hospital's Nafath agreement and credentials (an outside integration); until then the
identity desk records the outcome by hand, and a passport / ID scan stays the fallback for foreign visitors.
"""
import secrets

from .db import audit
from .diagnostics import next_no

PURPOSES = ("Patient registration", "Home care consent", "Telehealth consent", "Guardian consent")
OUTCOMES = ("Verified", "Rejected", "Expired")


def request_verification(db, patient_id, purpose, user_id):
    """Open a Nafath verification request; returns (id, request_no, transaction_id). The caller commits."""
    if purpose not in PURPOSES:
        purpose = PURPOSES[0]
    transaction_id = secrets.token_hex(8)
    no = next_no(db, "nafath_requests", "request_no", "NAF")
    rid = db.execute("""INSERT INTO nafath_requests (request_no, patient_id, purpose, transaction_id, requested_by)
                        VALUES (?, ?, ?, ?, ?)""", (no, patient_id, purpose, transaction_id, user_id)).lastrowid
    audit("request", "nafath", rid, purpose)
    return rid, no, transaction_id


def record_outcome(db, rid, status, note, user_id):
    """The identity desk records the outcome; returns a note when it can't. The caller commits."""
    if status not in OUTCOMES:
        return "Choose Verified, Rejected or Expired."
    r = db.execute("SELECT * FROM nafath_requests WHERE id = ?", (rid,)).fetchone()
    if r is None:
        return "No such Nafath request."
    if r["status"] != "Pending":
        return f"{r['request_no']} is already {r['status']}."
    if status == "Verified" and not (note or "").strip():
        return "Record how the identity was confirmed (Nafath app confirmation or the ID document seen)."
    db.execute("""UPDATE nafath_requests SET status = ?, completed_at = datetime('now', 'localtime'), completed_by = ?,
                  note = ? WHERE id = ?""", (status, user_id, note or None, rid))
    audit("verify" if status == "Verified" else "reject", "nafath", rid, status)
    return None


def verified(db, patient_id, purpose=None):
    """Whether the patient has a verified Nafath request (optionally for one purpose)."""
    return db.execute("""SELECT 1 FROM nafath_requests WHERE patient_id = ? AND status = 'Verified'
                         AND (? IS NULL OR purpose = ?) LIMIT 1""",
                      (patient_id, purpose, purpose)).fetchone() is not None
