"""Minimal client for the sync service the Things apps use.

Cultured Code does not document or support this. The wire format follows the MIT-licensed
https://github.com/arthursoares/things-cloud-sdk, which was checked against Things 3.23.
"""

from __future__ import annotations

import asyncio
import base64
import json
from typing import Any
from urllib.parse import quote

import aiohttp

ENDPOINT = "https://cloud.culturedcode.com"
SCHEMA = 301  # newest sync schema whose write format is known
_USER_AGENT = "ThingsMac/32209501"
_APP_ID = "com.culturedcode.ThingsMac"
_CLIENT_INFO = {
    "dm": "MacBookPro18,3", "lr": "US", "nf": True, "nk": True, "nn": "ThingsMac",
    "nv": "32209501", "on": "macOS", "ov": "15.7.3", "pl": "en-US", "ul": "en-Latn-US",
}


class ThingsError(Exception):
    """Things Cloud could not be reached or gave an unexpected answer."""


class ThingsAuthError(ThingsError):
    """The email or password was refused."""


class ThingsConflictError(ThingsError):
    """Someone else changed the account since the last sync."""


class ThingsHistoryGone(ThingsError):
    """The account's sync history no longer exists under this key."""


class ThingsClient:
    """Talks to Things Cloud. Holds no to-dos itself."""

    def __init__(self, session: aiohttp.ClientSession, email: str, password: str) -> None:
        self._session = session
        self._email = email
        self._password = password

    async def _request(self, method: str, path: str, *, params: dict[str, str] | None = None,
                       headers: dict[str, str] | None = None, body: Any = None) -> Any:
        head = {
            "User-Agent": _USER_AGENT,
            "Accept": "application/json",
            "Accept-Charset": "UTF-8",
            "Things-Client-Info": base64.b64encode(json.dumps(_CLIENT_INFO).encode()).decode(),
            **(headers or {}),
        }
        data = None
        if body is not None:
            head["Content-Type"] = "application/json; charset=UTF-8"
            data = json.dumps(body, ensure_ascii=False).encode()
        try:
            async with self._session.request(method, ENDPOINT + path, params=params, headers=head, data=data,
                                             timeout=aiohttp.ClientTimeout(total=30)) as resp:
                if resp.status in (401, 403):
                    raise ThingsAuthError("Things Cloud refused the email or password")
                if resp.status == 404:
                    raise ThingsHistoryGone("Things Cloud has no such account or history")
                if resp.status == 409:
                    raise ThingsConflictError("Things changed at the same time")
                if resp.status != 200:
                    raise ThingsError(f"Things Cloud answered with HTTP {resp.status}")
                return await resp.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            raise ThingsError(f"Things Cloud can't be reached ({type(err).__name__})") from err

    async def async_history_key(self) -> str:
        """Check the login and return the key of the account's sync history."""
        path = f"/version/1/account/{quote(self._email, safe='')}"
        forms = list(dict.fromkeys([quote(self._password, safe=""), self._password]))
        for i, form in enumerate(forms):
            if not form.isascii():
                continue
            try:
                data = await self._request("GET", path, headers={"Authorization": f"Password {form}"})
            except ThingsHistoryGone as err:
                raise ThingsAuthError("Things Cloud has no account with this email") from err
            except ThingsAuthError:
                if i == len(forms) - 1 or not forms[-1].isascii():
                    raise
                continue
            key = data.get("history-key") if isinstance(data, dict) else None
            if not key:
                raise ThingsError("Things Cloud sent no history key")
            return key
        raise ThingsAuthError("Things Cloud refused the email or password")

    async def async_items(self, key: str, start: int) -> tuple[list[dict[str, Any]], int, int]:
        """Return (changes from start, index after the newest change on the server, schema)."""
        data = await self._request("GET", f"/version/1/history/{key}/items", params={"start-index": str(start)})
        try:
            return data.get("items") or [], int(data["current-item-index"]), int(data.get("schema") or 0)
        except (AttributeError, KeyError, TypeError, ValueError) as err:
            raise ThingsError("Things Cloud sent an answer in an unknown format") from err

    async def async_commit(self, key: str, ancestor: int, changes: dict[str, Any]) -> None:
        """Write changes on top of exactly the state at index `ancestor`."""
        zeros = "0" * 63
        await self._request(
            "POST", f"/version/1/history/{key}/commit",
            params={"ancestor-index": str(ancestor), "_cnt": "1"},
            headers={"Schema": str(SCHEMA), "Push-Priority": "5", "App-Id": _APP_ID,
                     "App-Instance-Id": f"{zeros}-{_APP_ID}-{zeros}"},
            body=changes,
        )
