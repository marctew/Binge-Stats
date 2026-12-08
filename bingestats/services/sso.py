"""Pocket ID for the admin (Design Uniformity APP-STANDARD 14, single-password apps).

Binge has one admin and viewer logins; only the admin can link Pocket ID (viewers keep their
passwords). The linked subjects are a list in the `auth.sso_subs` setting: anyone listed signs in
as the admin, and the admin's password always stays. Pocket ID only ever signs anyone in once an
admin exists. du_auth.py does the OpenID Connect part; web/auth.py wires it to the admin session.
"""
from __future__ import annotations

import sqlite3

from . import auth, settings

KEY = "auth.sso_subs"


def owner(conn: sqlite3.Connection) -> dict | None:
    """The admin as du_auth's person, or None with no admin yet."""
    name = auth.admin_username(conn)
    return {"id": "admin", "name": name} if name else None


def subs(conn: sqlite3.Connection) -> list[str]:
    value = settings.get(conn, KEY)
    return [s for s in value if isinstance(s, str) and s] if isinstance(value, list) else []


def find(conn: sqlite3.Connection, sub: str) -> dict | None:
    """The admin, if `sub` is linked and an admin (with a password) exists."""
    who = owner(conn)
    return who if who and sub and sub in subs(conn) else None


def link(conn: sqlite3.Connection, sub: str) -> None:
    """Add a subject; linking twice is fine."""
    current = subs(conn)
    if sub not in current:
        settings.set(conn, KEY, current + [sub])


def unlink_all(conn: sqlite3.Connection) -> None:
    """Forget every linked Pocket ID account: how access through Pocket ID is taken away."""
    settings.set(conn, KEY, [])
