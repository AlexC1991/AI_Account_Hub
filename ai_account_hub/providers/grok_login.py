"""Read the linked Grok profile's local sign-in metadata."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
import sqlite3
from contextlib import closing


def cli_login(home: Path) -> dict:
    path = home / "auth.json"
    try:
        if path.stat().st_size > 1024 * 1024:
            return {}
        document = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    if not isinstance(document, dict):
        return {}
    identities = []
    for record in document.values():
        if not isinstance(record, dict) or not record.get("auth_mode"):
            continue
        expiry = record.get("expires_at")
        try:
            expired = bool(expiry and dt.datetime.fromisoformat(expiry.replace("Z", "+00:00")) <=
                           dt.datetime.now(dt.timezone.utc))
        except (TypeError, ValueError, AttributeError):
            expired = True
        if record.get("refresh_token") or (record.get("key") and not expired):
            identities.append(record)
    if not identities:
        return {}
    email = identities[0].get("email") if len(identities) == 1 else ""
    return {"saved": True, "email": email if isinstance(email, str) else ""}


def desktop_login(home: Path) -> dict:
    database = home / "User/globalStorage/state.vscdb"
    if not database.is_file():
        return {}
    try:
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.5)) as db:
            signed_in, = db.execute(
                "select exists(select 1 from ItemTable where key in (?,?) and length(value)>0)",
                ("cursorAuth/accessToken", "cursorAuth/refreshToken")
            ).fetchone()
            if not signed_in:
                return {}
            metadata = dict(db.execute("select key,value from ItemTable where key in (?,?)",
                                       ("cursorAuth/cachedEmail", "cursorAuth/stripeMembershipType")))
    except (OSError, ValueError, sqlite3.Error):
        return {}
    return {"saved": True, "email": str(metadata.get("cursorAuth/cachedEmail") or ""),
            "plan": str(metadata.get("cursorAuth/stripeMembershipType") or "")}


def linked_login(home: Path) -> tuple[Path, Path, dict, dict]:
    cli_home = home / "cli"
    cli = cli_login(cli_home)
    if not cli and not cli_home.exists():
        legacy = cli_login(home)
        if legacy:
            cli_home, cli = home, legacy
    desktop_home = home / "desktop"
    desktop = desktop_login(desktop_home)
    legacy_db = home / "User/globalStorage/state.vscdb"
    if not desktop and legacy_db.is_file():
        legacy = desktop_login(home)
        if legacy or not (desktop_home / "User/globalStorage/state.vscdb").is_file():
            desktop_home, desktop = home, legacy
    return cli_home, desktop_home, cli, desktop
