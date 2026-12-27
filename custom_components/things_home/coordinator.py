"""Keeps a copy of the tagged to-dos and writes changes back."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from homeassistant.const import CONF_EMAIL, CONF_PASSWORD

from .api import ThingsAuthError, ThingsClient, ThingsConflictError, ThingsError, ThingsHistoryGone
from .const import CONF_ALLOW_WRITES, CONF_TAG, DOMAIN, SCAN_INTERVAL, STORAGE_VERSION
from .model import ThingsState, valid_id

_LOGGER = logging.getLogger(__name__)

type ThingsConfigEntry = ConfigEntry[ThingsCoordinator]


def store_for(hass: HomeAssistant, entry: ConfigEntry) -> Store[dict[str, Any]]:
    """Return the file that holds the local copy."""
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}", private=True)


class ThingsCoordinator(DataUpdateCoordinator[ThingsState]):
    """Pulls changes every minute; all reads and writes go through one lock."""

    config_entry: ThingsConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ThingsConfigEntry) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name="Things", update_interval=SCAN_INTERVAL)
        self.client = ThingsClient(async_get_clientsession(hass), entry.data[CONF_EMAIL], entry.data[CONF_PASSWORD])
        self.state = ThingsState()
        self._store = store_for(hass, entry)
        self._lock = asyncio.Lock()
        self._loaded = False
        self.in_sync = False
        self._warned = False

    @property
    def tag(self) -> str | None:
        """Id of the tag that marks to-dos for the kitchen."""
        return self.state.tag_id(self.config_entry.data[CONF_TAG])

    @property
    def writable(self) -> bool:
        """Whether changes may be sent to Things."""
        return bool(self.config_entry.options.get(CONF_ALLOW_WRITES)) and self.state.write_block is None

    async def _async_update_data(self) -> ThingsState:
        async with self._lock:
            if not self._loaded:
                self.state = ThingsState(await self._store.async_load())
                self._loaded = True
            try:
                await self._pull()
            except ThingsAuthError as err:
                raise ConfigEntryAuthFailed(str(err)) from err
            except ThingsError as err:
                if self.state.index == 0:
                    raise UpdateFailed(str(err)) from err
                if self.in_sync:
                    _LOGGER.warning("%s. Showing the last known to-dos", err)
                self.in_sync = False
            else:
                self.in_sync = True
        return self.state

    async def _pull(self) -> None:
        if self.state.key is None:
            self.state = ThingsState({"key": await self.client.async_history_key()})
        try:
            await self._pull_changes()
        except (ThingsHistoryGone, ThingsAuthError):
            # the account was reset, or the login changed: check the login, then start over
            self.state = ThingsState({"key": await self.client.async_history_key()})
            await self._pull_changes()

    async def _pull_changes(self) -> None:
        state, before = self.state, self.state.index
        while True:
            changes, head, schema = await self.client.async_items(state.key, state.index)
            if head < state.index:
                state = self.state = ThingsState({"key": state.key})
                before = -1
                continue
            state.schema = max(state.schema, schema)
            state.apply(changes)
            state.index += len(changes)
            if state.index >= head:
                break
            if not changes:
                raise ThingsError("Things Cloud sent an incomplete history")
        if state.write_block and not self._warned:
            self._warned = True
            _LOGGER.warning("%s", state.write_block)
        if state.index != before:
            self._store.async_delay_save(state.as_dict, 5)

    async def async_write(self, uid: str, build: Callable[[ThingsState], dict[str, Any]]) -> None:
        """Write one change. `build` sees the newest state and may refuse."""
        async with self._lock:
            try:
                await self._write(uid, build)
            except ThingsError as err:
                raise HomeAssistantError(str(err)) from err
            finally:
                # listeners read self.state; a failed write may still have pulled something new
                self.async_set_updated_data(self.state)

    async def _write(self, uid: str, build: Callable[[ThingsState], dict[str, Any]]) -> None:
        for attempt in range(2):
            await self._pull()
            self.in_sync = True
            if not self.writable:
                raise HomeAssistantError(self.state.write_block or "Changes to Things are turned off in this integration's options")
            change = build(self.state)
            ids = [uid, *(change["p"].get("tg") or [])]
            if not all(valid_id(i) for i in ids):
                raise HomeAssistantError("Refused to send a malformed identifier to Things")
            start = self.state.index
            try:
                await self.client.async_commit(self.state.key, start, {uid: change})
            except ThingsConflictError:
                if attempt:
                    raise
                continue
            except ThingsAuthError:
                raise
            except ThingsError:
                # the answer was lost: look whether the change arrived before calling it a failure
                await self._pull()
                if not self._landed(uid, change):
                    raise
                return
            await self._pull()
            return

    def _landed(self, uid: str, change: dict[str, Any]) -> bool:
        task = self.state.tasks.get(uid)
        return task is not None and all(task.get(k) == v for k, v in change["p"].items()
                                        if k in ("tt", "ss", "sr", "tr", "tg"))
