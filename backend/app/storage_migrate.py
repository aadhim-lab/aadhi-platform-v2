"""Copy every workspace and artifact from the local volume to the configured S3-compatible store.

Run once before switching ASF_STORAGE_BACKEND to s3 (safe to run again; existing objects are overwritten with the
same bytes):

    ASF_STORAGE_BACKEND=s3 ASF_S3_BUCKET=... python -m app.storage_migrate [--verify]

Artifact rows that still hold absolute local paths are rewritten to storage keys, which both backends understand,
so switching back to local storage keeps working. Local files are never deleted.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

from sqlalchemy import select

from .config import get_settings
from .db import SessionLocal
from .models import Artifact
from .services import storage


def main(argv: list[str]) -> int:
    s = get_settings()
    if s.storage_backend != "s3":
        print("Set ASF_STORAGE_BACKEND=s3 and the ASF_S3_* settings first.")
        return 2
    root = Path(s.artifact_dir)
    dest = storage.backend()
    copied = 0
    for f in sorted(root.rglob("*")):
        if f.is_file() and not f.name.endswith(".tmp"):
            key = f.relative_to(root).as_posix()
            dest.put(key, f.read_bytes())
            copied += 1
    print(f"Copied {copied} files to s3://{s.s3_bucket}/{s.s3_prefix}")
    rewritten = missing = 0
    with SessionLocal() as db:
        for art in db.scalars(select(Artifact)):
            try:
                key = storage.artifact_key(art)
            except ValueError:
                missing += 1
                continue
            if art.path != key:
                art.path, rewritten = key, rewritten + 1
            if "--verify" in argv:
                data = dest.get(key)
                if data is None or hashlib.sha256(data).hexdigest() != art.sha256:
                    print(f"MISMATCH {art.id} {key}")
                    missing += 1
        db.commit()
    print(f"Artifact rows rewritten to keys: {rewritten}; missing or mismatched: {missing}")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
