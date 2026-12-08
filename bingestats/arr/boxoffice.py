"""Box Office's outside API (API-STANDARD). GET for its requests and batches, plus the one write Binge Stats
makes anywhere in the *arr world: the `clear_space` action, which asks Box Office to delete shows or seasons
through Sonarr (docs/specs/clear-space.md). Nothing else is ever posted."""
from __future__ import annotations

from typing import Any

import requests

from .. import __version__
from .client import ArrError, _base


class BoxOfficeClient:
    def __init__(self, url: str, token: str, *, timeout: float = 30, http: requests.Session | None = None):
        self.url = _base(url)
        self.token = token
        self.timeout = timeout
        self.http = http or requests.Session()

    def _headers(self, extra: dict | None = None) -> dict:
        return {"Authorization": f"Bearer {self.token}", "Accept": "application/json",
                "User-Agent": f"BingeStats/{__version__}", **(extra or {})}

    def _answer(self, r, what: str) -> Any:
        if r.status_code == 401:
            raise ArrError("Box Office turned the token down")
        if r.status_code == 403:
            raise ArrError("Box Office says the token can't do that (it needs write scope)")
        try:
            body = r.json()
        except ValueError as e:
            raise ArrError(f"{what}: not JSON (is the URL right?)") from e
        if r.status_code >= 400:
            msg = body.get("error") if isinstance(body, dict) else None
            raise ArrError(f"{what}: HTTP {r.status_code}{': ' + msg if msg else ''}")
        return body

    def get(self, path: str, **params) -> Any:
        try:
            r = self.http.get(f"{self.url}/api/v1/{path.lstrip('/')}", params=params, headers=self._headers(),
                              timeout=self.timeout)
        except requests.RequestException as e:
            raise ArrError(f"Can't reach {self.url}: {e.__class__.__name__}") from e
        return self._answer(r, path)

    def meta(self) -> dict:
        return self.get("meta")

    def requests_index(self, kind: str = "all") -> list[dict]:
        return self.get("requests/index", kind=kind).get("items") or []

    def batch(self, batch_id: int) -> dict:
        return self.get(f"batches/{int(batch_id)}")

    def can_write(self) -> bool:
        """Whether the token is write scope: an empty clear_space is refused as a bad body (400) by a write token
        and as forbidden (403) by a read one. Nothing runs either way."""
        try:
            r = self.http.post(f"{self.url}/api/v1/actions/clear_space", json={"reason": "Binge Stats: token check",
                                                                              "items": []},
                               headers=self._headers(), timeout=self.timeout)
        except requests.RequestException as e:
            raise ArrError(f"Can't reach {self.url}: {e.__class__.__name__}") from e
        if r.status_code == 401:
            raise ArrError("Box Office turned the token down")
        return r.status_code == 400

    def clear_space(self, body: dict, idempotency_key: str) -> dict:
        try:
            r = self.http.post(f"{self.url}/api/v1/actions/clear_space", json=body,
                               headers=self._headers({"Idempotency-Key": idempotency_key}), timeout=120)
        except requests.RequestException as e:
            raise ArrError(f"Can't reach {self.url}: {e.__class__.__name__}") from e
        return self._answer(r, "clear_space")
