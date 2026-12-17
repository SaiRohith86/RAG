import pytest
from fastapi import HTTPException

from backend.app.api.documents import safe_filename, validate_upload

MB = 1024 * 1024


def test_accepts_supported_types():
    assert validate_upload("notes.txt", b"plain text", MB) == ".txt"
    assert validate_upload("README.MD", b"# Title", MB) == ".md"
    assert validate_upload("report.pdf", b"%PDF-1.4 body", MB) == ".pdf"
    assert validate_upload("doc.docx", b"PK\x03\x04....", MB) == ".docx"


@pytest.mark.parametrize("name,data,code", [
    ("virus.exe", b"MZ...", 415),
    ("noext", b"text", 415),
    ("empty.txt", b"", 400),
    ("big.txt", b"x" * (MB + 1), 413),
    ("fake.pdf", b"not a pdf at all", 415),
    ("binary.txt", b"\x00\x01\x02", 415),
])
def test_rejects_bad_uploads(name, data, code):
    with pytest.raises(HTTPException) as exc:
        validate_upload(name, data, MB)
    assert exc.value.status_code == code


def test_safe_filename():
    assert safe_filename("../../etc/passwd") == "passwd"
    assert safe_filename("my report (final).pdf") == "my report _final_.pdf"
    assert safe_filename("") == "file"


def test_upload_endpoint_validation_and_dedupe(client, admin_headers):
    r = client.post("/api/documents", files={"files": ("bad.exe", b"MZ", "application/octet-stream")},
                    headers=admin_headers)
    assert r.status_code == 415
    body = b"Acme Corp quarterly report. Unique dedupe content 42."
    r1 = client.post("/api/documents", files={"files": ("acme.txt", body, "text/plain")}, headers=admin_headers)
    assert r1.status_code == 202, r1.text
    r2 = client.post("/api/documents", files={"files": ("acme-copy.txt", body, "text/plain")}, headers=admin_headers)
    assert r2.status_code == 409
    doc_id = r1.json()[0]["id"]
    assert client.delete(f"/api/documents/{doc_id}", headers=admin_headers).status_code == 204
    assert client.get(f"/api/documents/{doc_id}", headers=admin_headers).status_code == 404
