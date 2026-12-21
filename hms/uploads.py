"""Uploaded files: accept only real images / PDFs / Office documents and serve them back safely.

An attacker who can upload a file named `x.html` or `x.svg` (or a script disguised as `photo.jpg`) could have the
server hand it back as a page from the HIS's own address (stored XSS). So:
- `check(upload, kinds)` accepts a file only when its extension is in the allowed kinds AND its first bytes match
  that kind ("magic bytes"); it returns (ext, error).
- `send(name, kinds, download_name=None)` serves a stored file only when its extension is an allowed kind, with the
  exact content type, `nosniff` (set globally) and a CSP that forbids scripts; anything else is 404.
"""
import os

from flask import abort, current_app, send_from_directory

SIGNATURES = {
    "jpg": [b"\xff\xd8\xff"], "jpeg": [b"\xff\xd8\xff"],
    "png": [b"\x89PNG\r\n\x1a\n"],
    "webp": [b"RIFF"],
    "pdf": [b"%PDF-"],
    "docx": [b"PK\x03\x04"],
    "doc": [b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"],
}
MIMETYPES = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp",
             "pdf": "application/pdf", "doc": "application/msword",
             "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
IMAGES = {"jpg", "jpeg", "png", "webp"}
IMAGES_PDF = IMAGES | {"pdf"}
DOCUMENTS = IMAGES_PDF | {"doc", "docx"}


def extension(filename):
    return filename.rsplit(".", 1)[-1].lower() if filename and "." in filename else ""


def matches(ext, head):
    if ext not in SIGNATURES:
        return False
    if ext == "webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    return any(head.startswith(sig) for sig in SIGNATURES[ext])


def check(upload, kinds):
    """(ext, None) for an acceptable file, (None, message) otherwise. Reads the first bytes, then rewinds."""
    ext = extension(upload.filename if upload else "")
    if ext not in kinds:
        return None, f"This type of file can't be uploaded: use {', '.join(sorted(k.upper() for k in kinds))}."
    stream = upload.stream
    head = stream.read(16)
    stream.seek(0)
    if not matches(ext, head):
        return None, "The file's content doesn't match its type: upload a real image or PDF."
    return ext, None


def send(name, kinds, download_name=None):
    """Serve an uploaded file with its exact type; refuse anything that isn't an allowed kind."""
    name = os.path.basename(name or "")
    ext = extension(name)
    if not name or ext not in kinds:
        abort(404)
    resp = send_from_directory(current_app.config["UPLOAD_DIR"], name, mimetype=MIMETYPES[ext],
                               as_attachment=ext in ("doc", "docx"), download_name=download_name)
    resp.headers["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; object-src 'self'"
    return resp
