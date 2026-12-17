"""Upload the files in sample_docs/ (or any folder) through the API.

Usage (server must be running):
    python scripts/seed.py --email admin@example.com --password "YourAdminPassword"
    python scripts/seed.py --url http://localhost:8000 --folder ./my_docs --email ... --password ...
"""
import argparse
import sys
import time
from pathlib import Path

import httpx

SUPPORTED = {".pdf", ".txt", ".md", ".docx"}


def main() -> int:
    ap = argparse.ArgumentParser(description="Seed the Enterprise RAG app with documents")
    ap.add_argument("--url", default="http://localhost:8000")
    ap.add_argument("--folder", default=str(Path(__file__).resolve().parents[1] / "sample_docs"))
    ap.add_argument("--email", required=True, help="admin account email")
    ap.add_argument("--password", required=True, help="admin account password")
    ap.add_argument("--no-wait", action="store_true", help="don't wait for indexing to finish")
    args = ap.parse_args()

    base = args.url.rstrip("/")
    client = httpx.Client(base_url=base, timeout=120)
    r = client.post("/api/auth/login/json", json={"email": args.email, "password": args.password})
    if r.status_code != 200:
        print(f"Login failed ({r.status_code}): {r.text}")
        return 1
    client.headers["Authorization"] = f"Bearer {r.json()['access_token']}"

    files = sorted(p for p in Path(args.folder).iterdir() if p.suffix.lower() in SUPPORTED)
    if not files:
        print(f"No supported files in {args.folder}")
        return 1
    ids = []
    for p in files:
        with p.open("rb") as fh:
            r = client.post("/api/documents", files={"files": (p.name, fh)})
        if r.status_code == 202:
            ids.append(r.json()[0]["id"])
            print(f"  uploaded  {p.name}")
        elif r.status_code == 409:
            print(f"  skipped   {p.name} (already uploaded)")
        else:
            print(f"  FAILED    {p.name}: {r.status_code} {r.text}")

    if args.no_wait or not ids:
        return 0
    print("Waiting for indexing (the first run also downloads the embedding model)...")
    deadline = time.time() + 1800
    pending = set(ids)
    while pending and time.time() < deadline:
        time.sleep(5)
        r = client.get("/api/documents")
        if r.status_code != 200:  # e.g. 429 rate limit: just wait and try again
            continue
        for d in r.json():
            if d["id"] in pending and d["status"] in ("indexed", "failed"):
                pending.discard(d["id"])
                extra = f"{d['chunk_count']} chunks" if d["status"] == "indexed" else d["error_message"]
                print(f"  {d['status']:<8}  {d['filename']} ({extra})")
    if pending:
        print(f"Still indexing {len(pending)} document(s); check the Documents page.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
