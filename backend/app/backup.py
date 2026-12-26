"""Backups of the database and the stored files, and a restore that proves itself.

    python -m app.backup create DIR            a new folder inside DIR with the database, the files and a manifest
    python -m app.backup check BACKUP          every file present and unchanged
    python -m app.backup restore BACKUP        into an EMPTY database and an EMPTY store, then verified row by row

Run it with a VIDHI_DATABASE_URL whose role may read every row: a superuser, or a role with BYPASSRLS. Row-level security
binds the application role, and the tables' owner as well. PostgreSQL needs pg_dump and pg_restore of the server's major version (VIDHI_PG_BIN names their folder). The
database is copied first. Files never change once stored, so a file that a row points to is there unless it was deleted in
the meantime; `create` reports those.

A backup holds every client file unencrypted. Keep it on encrypted storage that few people can reach.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import func, inspect, make_url, select, text

from . import audit_seal
from .config import get_settings
from .db import get_engine, system_session
from .models import Base, Document, LegalAuthority
from .storage import get_store

FORMAT = 1


class BackupError(Exception):
    pass


def _exe(tool: str) -> str:
    folder = os.environ.get("VIDHI_PG_BIN")
    return str(Path(folder) / tool) if folder else tool


def _require_same_version(tool: str) -> None:
    """Newer tools write settings that an older server refuses, and older tools cannot read what newer ones wrote.
    Better to hear that when the backup is made than on the day it is needed."""
    try:
        said = subprocess.run([_exe(tool), "--version"], capture_output=True, text=True, check=True).stdout  # noqa: S603 - fixed program, no shell
    except (OSError, subprocess.CalledProcessError) as exc:
        raise BackupError(f"{tool} was not found. Install the PostgreSQL client tools, or set VIDHI_PG_BIN to their folder") from exc
    found = re.search(r"(\d+)", said)
    with get_engine().connect() as c:
        server = int(c.execute(text("SHOW server_version_num")).scalar()) // 10000
    if not found or int(found[1]) != server:
        raise BackupError(f"The server is PostgreSQL {server}, but this is {said.strip()}. Set VIDHI_PG_BIN to the folder of the version {server} tools")


def _pg(tool: str, *args: str) -> None:
    _require_same_version(tool)
    url = make_url(get_settings().database_url)
    exe = _exe(tool)
    env = {**os.environ, "PGPASSWORD": url.password or ""}  # not on the command line, where others could read it
    where = ["-h", url.host or "localhost", "-p", str(url.port or 5432), "-U", url.username or "postgres"]
    r = subprocess.run([exe, *where, *args], env=env, capture_output=True, text=True, check=False)  # noqa: S603 - fixed program, no shell
    if r.returncode:
        raise BackupError(f"{tool} failed: {r.stderr.strip()[:2000]}")


def _is_sqlite() -> bool:
    return get_engine().dialect.name == "sqlite"


def _require_all_rows() -> None:
    from .row_security import enforced

    if enforced():
        raise BackupError("This database role is subject to row-level security and would not copy every row. Use a superuser or a role with BYPASSRLS")


def _rows(db) -> dict[str, int]:
    return {t.name: db.scalar(select(func.count()).select_from(t)) for t in Base.metadata.sorted_tables}


def _hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while part := f.read(1 << 20):
            h.update(part)
    return h.hexdigest()


def _stored(db) -> dict[str, str]:
    """Every stored file that a row points to, with the checksum taken when it was uploaded."""
    return {**dict(db.execute(select(Document.storage_key, Document.sha256)).all()),
            **dict(db.execute(select(LegalAuthority.storage_key, LegalAuthority.sha256)).all())}


def create(parent: Path, now: datetime | None = None) -> tuple[Path, list[str]]:
    _require_all_rows()
    started = now or datetime.now(timezone.utc)
    target = parent / f"vidhi-{started:%Y%m%dT%H%M%SZ}"
    (target / "files").mkdir(parents=True)
    os.chmod(target, 0o700)
    if _is_sqlite():
        dump = target / "database.sqlite"
        source = sqlite3.connect(make_url(get_settings().database_url).database)
        copy = sqlite3.connect(dump)
        with copy:
            source.backup(copy)
        source.close()
        copy.close()
    else:
        dump = target / "database.dump"
        _pg("pg_dump", "--format=custom", "--no-owner", "--no-privileges", f"--file={dump}", make_url(get_settings().database_url).database)
    problems: list[str] = []
    db = system_session()
    try:
        files = {}
        store = get_store()
        for key, sha in sorted(_stored(db).items()):
            try:
                data = store.get(key)
            except Exception as exc:  # noqa: BLE001 - any store, any reason
                problems.append(f"{key}: {type(exc).__name__}")
                continue
            if hashlib.sha256(data).hexdigest() != sha:
                problems.append(f"{key}: does not match the checksum taken at upload")
            path = target / "files" / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            files[key] = hashlib.sha256(data).hexdigest()
        with get_engine().connect() as c:
            revision = c.execute(text("SELECT version_num FROM alembic_version")).scalar()
        manifest: dict[str, Any] = {"format": FORMAT, "created_at": started.isoformat(), "kind": "sqlite" if _is_sqlite() else "postgresql",
                                    "revision": revision, "database": {dump.name: _hash(dump)}, "files": files, "missing": problems}
    finally:
        db.close()
    (target / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return target, problems


def check(backup: Path) -> dict[str, Any]:
    try:
        manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BackupError("There is no readable manifest. The backup was not finished") from exc
    if manifest.get("format") != FORMAT:
        raise BackupError("This backup was made by another version of this command")
    wrong = [n for n, sha in manifest["database"].items() if not (backup / n).is_file() or _hash(backup / n) != sha]
    wrong += [k for k, sha in manifest["files"].items() if not (backup / "files" / k).is_file() or _hash(backup / "files" / k) != sha]
    if wrong:
        raise BackupError(f"{len(wrong)} files are missing or changed, for example {wrong[0]}")
    return manifest


def restore(backup: Path) -> dict[str, Any]:
    """Refuses to touch a database that has tables or a store that has files."""
    manifest = check(backup)
    if manifest["kind"] != ("sqlite" if _is_sqlite() else "postgresql"):
        raise BackupError(f"This is a {manifest['kind']} backup")
    if inspect(get_engine()).get_table_names():
        raise BackupError("The database is not empty. Restore into a new one, check it, then switch over")
    store = get_store()
    if next(iter(store.list()), None) is not None:
        raise BackupError("The file store is not empty. Restore into a new one")
    name = next(iter(manifest["database"]))
    if _is_sqlite():
        path = make_url(get_settings().database_url).database
        get_engine().dispose()
        shutil.copyfile(backup / name, path)
    else:
        _pg("pg_restore", "--no-owner", "--no-privileges", "--exit-on-error", "--single-transaction",
            f"--dbname={make_url(get_settings().database_url).database}", str(backup / name))
    for key in manifest["files"]:
        store.put(key, (backup / "files" / key).read_bytes())
    return verify(manifest)


def verify(manifest: dict[str, Any]) -> dict[str, Any]:
    """Read everything back: each file against the checksum of its upload, and the audit log against its seals."""
    db = system_session()
    try:
        stored, store = _stored(db), get_store()
        bad = [k for k, sha in stored.items() if not store.exists(k) or hashlib.sha256(store.get(k)).hexdigest() != sha]
        rows = _rows(db)
        seals = audit_seal.verify(db)
    finally:
        db.close()
    return {"revision": manifest["revision"], "rows": sum(rows.values()), "matters": rows["matters"], "documents": rows["documents"], "files": len(stored),
            "files_bad": bad, "audit_problems": seals}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.backup", description="Back up or restore Vidhi.")
    ap.add_argument("action", choices=["create", "check", "restore"])
    ap.add_argument("path", type=Path)
    args = ap.parse_args(argv)
    try:
        if args.action == "create":
            target, problems = create(args.path)
            print(f"Backup written to {target}")
            for p in problems:
                print(f"PROBLEM {p}", file=sys.stderr)
            return 1 if problems else 0
        if args.action == "check":
            m = check(args.path)
            print(f"Complete: {len(m['files'])} files, database at revision {m['revision']}, made {m['created_at']}")
            return 0
        r = restore(args.path)
        print(json.dumps(r, indent=1))
        print("Next: python -m app.row_security create-role vidhi_app, then start the application and sign in.")
        return 1 if r["files_bad"] or r["audit_problems"] else 0
    except BackupError as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
