"""The tagged to-dos, and if wanted all to-dos, as Home Assistant to-do lists."""

from __future__ import annotations

from datetime import date, datetime
import time
from typing import Any

from homeassistant.components.todo import TodoItem, TodoItemStatus, TodoListEntity, TodoListEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import CONF_LIST_ALL, CONF_TAG, DOMAIN
from .coordinator import ThingsConfigEntry, ThingsCoordinator
from .model import DONE, OPEN, ThingsState, create_change, day_fields, new_id, update_change

PARALLEL_UPDATES = 0
UNDO_SECONDS = 60


async def async_setup_entry(hass: HomeAssistant, entry: ThingsConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    """Add the lists."""
    async_add_entities([ThingsTodoList(entry.runtime_data)])
    if entry.options.get(CONF_LIST_ALL):
        async_add_entities([ThingsAllList(entry.runtime_data)])
        return
    registry = er.async_get(hass)
    if old := registry.async_get_entity_id("todo", DOMAIN, f"{entry.entry_id}_all"):
        registry.async_remove(old)


class ThingsTodoList(CoordinatorEntity[ThingsCoordinator], TodoListEntity):
    """To-dos in Things that carry the tag."""

    _attr_icon = "mdi:checkbox-marked-circle-outline"

    def __init__(self, coordinator: ThingsCoordinator) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = entry.entry_id
        self._attr_name = f"Things {entry.data[CONF_TAG]}"
        self._created: dict[str, float] = {}  # to-dos added from here a moment ago
        self._untagged: dict[str, tuple[str, float]] = {}  # title -> to-do taken off the list a moment ago

    @property
    def available(self) -> bool:
        """Stay available on the local copy while Things Cloud can't be reached."""
        return self.coordinator.tag is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Say when the copy may be out of date."""
        return {"in_sync": self.coordinator.in_sync, "read_only": not self.coordinator.writable}

    @property
    def supported_features(self) -> TodoListEntityFeature:
        """Offer changes only while writing is allowed."""
        if not self.coordinator.writable:
            return TodoListEntityFeature(0)
        return (TodoListEntityFeature.CREATE_TODO_ITEM | TodoListEntityFeature.UPDATE_TODO_ITEM
                | TodoListEntityFeature.DELETE_TODO_ITEM | TodoListEntityFeature.SET_DUE_DATE_ON_ITEM
                | TodoListEntityFeature.SET_DUE_DATETIME_ON_ITEM)

    @property
    def todo_items(self) -> list[TodoItem] | None:
        """Return the list."""
        if (tag := self.coordinator.tag) is None:
            return None
        today = dt_util.now().date()
        return [
            TodoItem(uid=uid, summary=t.get("tt") or "Untitled", due=ThingsState.due(t, today),
                     status=TodoItemStatus.COMPLETED if t.get("ss") == DONE else TodoItemStatus.NEEDS_ACTION)
            for uid, t in self.coordinator.state.todos(dt_util.utcnow(), tag)
        ]

    def _tag(self) -> str:
        if (tag := self.coordinator.tag) is None:
            raise HomeAssistantError(f"Things has no tag named {self.coordinator.config_entry.data[CONF_TAG]}")
        return tag

    def _task(self, state: ThingsState, uid: str) -> dict[str, Any]:
        if (task := state.tasks.get(uid)) is None or task.get("tr"):
            raise HomeAssistantError("This to-do is no longer in Things")
        if why := ThingsState.edit_block(task):
            raise HomeAssistantError(why)
        return task

    async def async_create_todo_item(self, item: TodoItem) -> None:
        """Add a to-do with the tag, for today unless it has a date, or put back one that was just taken off the list."""
        title, day = _with_time(item.summary or "", item.due), _day(item.due)
        uid, at = self._untagged.pop(title, ("", 0.0))
        if uid and time.monotonic() - at < UNDO_SECONDS:
            await self.coordinator.async_write(
                uid, lambda s: update_change(tg=[*(self._task(s, uid).get("tg") or []), self._tag()]))
            return
        uid, today = new_id(), dt_util.now().date()
        await self.coordinator.async_write(uid, lambda s: create_change(title, day or today, self._tag(), today))
        self._created[uid] = time.monotonic()

    async def async_update_todo_item(self, item: TodoItem) -> None:
        """Send only what was changed here, so an edit made in Things at the same time survives."""
        uid, today = item.uid or "", dt_util.now().date()
        shown = dict(self._task(self.coordinator.state, uid))
        fields: dict[str, Any] = {}
        title, day = _with_time(item.summary or "", item.due), _day(item.due)
        if title and title != (shown.get("tt") or "Untitled"):
            fields["tt"] = title
        if day != ThingsState.due(shown, today):
            fields |= day_fields(day, today)
            if day is None and shown.get("dd"):
                fields["dd"] = None
        done = item.status == TodoItemStatus.COMPLETED
        if item.status is not None and done != (shown.get("ss") == DONE):
            fields |= {"ss": DONE, "sp": time.time()} if done else {"ss": OPEN, "sp": None}
        if not fields:
            return

        def build(state: ThingsState) -> dict[str, Any]:
            self._task(state, uid)
            return update_change(**fields)

        await self.coordinator.async_write(uid, build)

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        """Take to-dos off the list. Things keeps them, without the tag; one added a moment ago goes to its Trash."""
        for uid in uids:
            title = ""

            def build(state: ThingsState, uid: str = uid) -> dict[str, Any]:
                nonlocal title
                task = self._task(state, uid)
                title = task.get("tt") or ""
                if time.monotonic() - self._created.get(uid, float("-inf")) < UNDO_SECONDS:
                    return update_change(tr=True)
                return update_change(tg=[t for t in task.get("tg") or [] if t != self._tag()])

            await self.coordinator.async_write(uid, build)
            if self._created.pop(uid, None) is None:
                self._untagged[title] = (uid, time.monotonic())


class ThingsAllList(ThingsTodoList):
    """Every open to-do in Things, with its project, area and tags in the description."""

    _attr_icon = "mdi:checkbox-multiple-marked-circle-outline"
    _attr_entity_registry_visible_default = False

    def __init__(self, coordinator: ThingsCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_all"
        self._attr_name = "Things All"

    @property
    def available(self) -> bool:
        """Stay available on the local copy, whether or not the tag exists."""
        return True

    @property
    def todo_items(self) -> list[TodoItem]:
        """Return every to-do."""
        state, today = self.coordinator.state, dt_util.now().date()
        return [
            TodoItem(uid=uid, summary=t.get("tt") or "Untitled", due=ThingsState.due(t, today), description=state.details(t),
                     status=TodoItemStatus.COMPLETED if t.get("ss") == DONE else TodoItemStatus.NEEDS_ACTION)
            for uid, t in state.todos(dt_util.utcnow())
        ]

    async def async_create_todo_item(self, item: TodoItem) -> None:
        """Add a to-do without a tag, for today unless it has a date."""
        title, today = _with_time(item.summary or "", item.due), dt_util.now().date()
        await self.coordinator.async_write(new_id(), lambda s: create_change(title, _day(item.due) or today, None, today))

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        """Move to-dos to the Things Trash, where they can be put back."""
        for uid in uids:

            def build(state: ThingsState, uid: str = uid) -> dict[str, Any]:
                self._task(state, uid)
                return update_change(tr=True)

            await self.coordinator.async_write(uid, build)


def _day(due: date | datetime | None) -> date | None:
    return dt_util.as_local(due).date() if isinstance(due, datetime) else due


def _with_time(title: str, due: date | datetime | None) -> str:
    """Keep a time of day in the title. Things stores it as a reminder, whose format is not known well enough."""
    if not isinstance(due, datetime):
        return title
    at = dt_util.as_local(due)
    return f"{title} ({at.hour % 12 or 12}{f':{at.minute:02}' if at.minute else ''} {'AM' if at.hour < 12 else 'PM'})"
