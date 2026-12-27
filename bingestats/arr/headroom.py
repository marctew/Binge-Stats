"""HeadRoom's outside API (API-STANDARD). GET only: which files it has converted, and what each saved."""
from __future__ import annotations

from typing import Any

import requests

from .. import __version__
from .client import ArrError, _base

PAGE = 100          # the most the feed gives at once
MAX_PAGES = 1000    # a feed that never ends stops here


class HeadroomClient:
    def __init__(self, url: str, token: str, *, timeout: float = 30, http: requests.Session | None = None):
        self.url = _base(url)
        self.token = token
        self.timeout = timeout
        self.http = http or requests.Session()

    def get(self, path: str, **params) -> Any:
        try:
            r = self.http.get(f"{self.url}/api/v1/{path.lstrip('/')}", params=params, timeout=self.timeout,
                              headers={"Authorization": f"Bearer {self.token}", "Accept": "application/json",
                                       "User-Agent": f"BingeStats/{__version__}"})
        except requests.RequestException as e:
            raise ArrError(f"Can't reach {self.url}: {e.__class__.__name__}") from e
        if r.status_code == 401:
            raise ArrError("HeadRoom turned the token down")
        try:
            body = r.json()
        except ValueError as e:
            raise ArrError(f"{path}: not JSON (is the URL right?)") from e
        if r.status_code >= 400:
            msg = body.get("error") if isinstance(body, dict) else None
            raise ArrError(f"{path}: HTTP {r.status_code}{f': {msg}' if msg else ''}")
        if not isinstance(body, dict):
            raise ArrError(f"{path}: not what HeadRoom sends (is the URL right?)")
        return body

    def meta(self) -> dict:
        return self.get("meta")

    def conversions(self, since: str | None = None):
        """Every conversion, newest first, or those after `since` (an ISO time)."""
        params = {"limit": PAGE, **({"since": since} if since else {})}
        for _ in range(MAX_PAGES):
            page = self.get("feeds/conversions", **params)
            yield from page.get("items") or []
            if not page.get("next_cursor"):
                return
            params["cursor"] = page["next_cursor"]
