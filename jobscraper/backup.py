"""Pack the app and its job history into one text file, and unpack it again.

Used to keep everything in a claude.ai artifact between runs, since the cloud
workspace the app runs in can be wiped. The file is a base64-encoded tar.gz.
"""
from __future__ import annotations

import base64
import io
import sqlite3
import tarfile
from datetime import date, timedelta
from pathlib import Path

INCLUDE = ["jobscraper", "tests", "config.yaml", "requirements.txt", "README.md", ".gitignore",
           ".github", "data/jobs.db", "data/marketing_template.xlsx",
           "data/brevo_state.json", "data/signature.html", "data/blocked_domains.json"] # paused.json / softbounce_drafted.json hold emails: kept in the private contacts artifact, not here  # Brevo ids + email signature, no contacts
SKIP = {"__pycache__", ".pytest_cache"}


def prune(db_path: Path, keep_days: int = 90) -> None:
    """Drop jobs not seen for keep_days, and stored descriptions, to keep the backup small."""
    if not db_path.exists():
        return
    db = sqlite3.connect(db_path)
    with db:
        db.execute("DELETE FROM jobs WHERE last_seen < ?", ((date.today() - timedelta(days=keep_days)).isoformat(),))
        db.execute("UPDATE jobs SET description = ''")
    db.execute("VACUUM")
    db.close()


def pack(root: Path, out: Path) -> int:
    prune(root / "data" / "jobs.db")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name in INCLUDE:
            path = root / name
            if path.exists():
                tar.add(path, arcname=name, filter=lambda t: None if Path(t.name).name in SKIP else t)
    out.parent.mkdir(parents=True, exist_ok=True)
    data = base64.encodebytes(buf.getvalue())
    out.write_bytes(data)
    return len(data)


def unpack(bundle: Path, root: Path) -> None:
    raw = base64.decodebytes(bundle.read_bytes())
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
        tar.extractall(root, filter="data")
