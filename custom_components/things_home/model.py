"""Replays the Things change history into to-dos, and builds the few changes this integration writes."""

from __future__ import annotations

from datetime import UTC, date, datetime
import hashlib
import re
import time
from typing import Any
import uuid

from .api import SCHEMA

_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_TASK = re.compile(r"^Task(\d*)$")
_LEGACY_REPEAT = re.compile(r"^([0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12})(-\d{8})$")
NEWEST_TASK = 7
OPEN, CANCELED, DONE = 0, 2, 3

# what is kept of each task: title, status, stop date, start date, deadline, trashed, type, tags, created,
# inbox/anytime/someday, the area, project and heading it is in, and the markers that say it repeats. Notes and checklists are never stored.
_KEEP = ("tt", "ss", "sp", "sr", "dd", "tr", "tp", "tg", "cd", "st", "ar", "pr", "agr")
_REFS = ("tg", "ar", "pr", "agr")
_KEEP_VERSION = 2  # raise this when more is kept, so that the history is read again from the start
_REPEAT = ("rr", "rp", "rt", "icsd", "acrd")


def b58encode(raw: bytes) -> str:
    """Encode 16 bytes the way Things writes identifiers."""
    n, out = int.from_bytes(raw, "big"), ""
    while n:
        n, r = divmod(n, 58)
        out = _ALPHABET[r] + out
    return "1" * (len(raw) - len(raw.lstrip(b"\0"))) + out


def valid_id(value: str) -> bool:
    """True for a canonical identifier. Writing any other kind can crash the Things apps for good."""
    if not value or any(c not in _ALPHABET for c in value):
        return False
    zeros, n = len(value) - len(value.lstrip("1")), 0
    for c in value:
        n = n * 58 + _ALPHABET.index(c)
    return zeros + (n.bit_length() + 7) // 8 == 16


def new_id() -> str:
    """Return a new random identifier."""
    return b58encode(uuid.uuid4().bytes)


def current_id(value: str) -> str:
    """Return today's identifier for an object that may be named by an old-style one."""
    if valid_id(value):
        return value
    raw = value.encode()
    if m := _LEGACY_REPEAT.match(value):
        raw = hashlib.sha1(m[1].encode()).digest()[:16] + m[2].encode()
    return b58encode(hashlib.sha1(raw).digest()[:16])


def _day_ts(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp())


def _ts_day(value: Any) -> date | None:
    return datetime.fromtimestamp(value, UTC).date() if isinstance(value, (int, float)) else None


class ThingsState:
    """The parts of a Things account this integration needs."""

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        data = data or {}
        if data.get("keep") != _KEEP_VERSION:
            data = {"key": data.get("key")}
        self.key: str | None = data.get("key")
        self.index: int = data.get("index", 0)
        self.schema: int = data.get("schema", 0)
        self.newer: bool = data.get("newer", False)
        self.tasks: dict[str, dict[str, Any]] = data.get("tasks", {})
        self.tags: dict[str, str] = data.get("tags", {})
        self.areas: dict[str, str] = data.get("areas", {})

    def as_dict(self) -> dict[str, Any]:
        """Return the state for storage."""
        return {"keep": _KEEP_VERSION, "key": self.key, "index": self.index, "schema": self.schema, "newer": self.newer,
                "tasks": self.tasks, "tags": self.tags, "areas": self.areas}

    @property
    def write_block(self) -> str | None:
        """Why nothing may be written, if so."""
        if self.newer or self.schema > SCHEMA:
            return "Things now syncs in a newer format than this integration knows, so it only reads"
        return None

    def apply(self, changes: list[dict[str, Any]]) -> None:
        """Apply changes in server order."""
        for change in changes:
            for raw_id, item in change.items():
                kind, action, p = str(item.get("e", "")), item.get("t"), item.get("p") or {}
                if kind.startswith("Tombstone"):
                    if target := p.get("dloid"):
                        self.tasks.pop(current_id(target), None)
                        self.tags.pop(current_id(target), None)
                        self.areas.pop(current_id(target), None)
                elif m := _TASK.match(kind):
                    if m[1] and int(m[1]) > NEWEST_TASK:
                        self.newer = True
                    self._task(current_id(raw_id), action, p)
                elif m := re.match(r"^(Tag|Area)\d*$", kind):
                    names = self.tags if m[1] == "Tag" else self.areas
                    if action == 2:
                        names.pop(current_id(raw_id), None)
                    elif "tt" in p:
                        names[current_id(raw_id)] = p["tt"] or ""

    def _task(self, uid: str, action: Any, p: dict[str, Any]) -> None:
        if action == 2:
            self.tasks.pop(uid, None)
            return
        if action == 0 or uid not in self.tasks:
            # a change to a task whose creation was never seen: keep it, but never write to it
            self.tasks[uid] = {"seen": action == 0}
        task = self.tasks[uid]
        for k in _KEEP:
            if k in p:
                task[k] = [current_id(t) for t in p[k] or []] if k in _REFS else p[k]
        for k in _REPEAT:
            if k in p:
                task[k] = bool(p[k]) if k in ("rt",) else p[k] is not None

    def tag_id(self, title: str) -> str | None:
        """Return the id of the tag with this title, ignoring case."""
        return next((i for i, t in self.tags.items() if t.casefold() == title.casefold()), None)

    def todos(self, now: datetime, tag: str | None = None) -> list[tuple[str, dict[str, Any]]]:
        """Open to-dos, all or only those with this tag, plus the ones completed in the last day, oldest first."""
        found = [
            (i, t) for i, t in self.tasks.items()
            if (tag is None or tag in (t.get("tg") or [])) and not t.get("tp") and not self._trashed(t)
            and not t.get("rr") and not t.get("rp")  # the hidden template of a repeating to-do
            and ((t.get("ss") or OPEN) == OPEN or (t["ss"] == DONE and (t.get("sp") or 0) > now.timestamp() - 86400))
        ]
        return sorted(found, key=lambda x: x[1].get("cd") or 0)

    def _trashed(self, task: dict[str, Any], depth: int = 0) -> bool:
        """True if the to-do, or the project it is in, is in the Trash."""
        if task.get("tr"):
            return True
        parents = [self.tasks.get(i) for i in (*(task.get("pr") or []), *(task.get("agr") or []))]
        return depth < 3 and any(p and self._trashed(p, depth + 1) for p in parents)

    def details(self, task: dict[str, Any]) -> str | None:
        """Say in words where the to-do is in Things, one fact per line."""
        project, area, item = None, None, task
        for _ in range(3):  # to-do, heading, project
            if item.get("tp") == 1:
                project = item.get("tt")
            area = area or next((self.areas[i] for i in item.get("ar") or [] if i in self.areas), None)
            parents = [self.tasks.get(i) for i in (*(item.get("agr") or []), *(item.get("pr") or []))]
            if (item := next((p for p in parents if p), None)) is None:
                break
        facts = {
            "Project": project,
            "Area": area,
            "Tags": ", ".join(self.tags[i] for i in task.get("tg") or [] if i in self.tags),
            "Deadline": _ts_day(task.get("dd")),
            "List": None if task.get("sr") else {0: "Inbox", 2: "Someday"}.get(task.get("st")),
            "Repeats": "yes, so it can only be changed in Things" if any(task.get(k) for k in _REPEAT) else None,
        }
        return "\n".join(f"{k}: {v}" for k, v in facts.items() if v) or None

    @staticmethod
    def due(task: dict[str, Any], today: date) -> date | None:
        """The day a to-do shows under: its When date, or else its deadline."""
        if when := _ts_day(task.get("sr")):
            return max(when, today)  # Things moves past days into Today
        return _ts_day(task.get("dd"))

    @staticmethod
    def edit_block(task: dict[str, Any]) -> str | None:
        """Why this to-do may not be changed from here, if so."""
        if any(task.get(k) for k in _REPEAT):
            return "This to-do repeats, so it can only be changed in Things"
        if not task.get("seen") or any(k not in task for k in ("rr", "rp", "rt")):
            return "This to-do is too old to change safely from here. Change it in Things"
        return None


def _when(day: date | None, today: date, empty: int) -> dict[str, Any]:
    if day is None:
        return {"st": empty, "sr": None, "tir": None}
    ts = _day_ts(day)
    return {"st": 2 if day > today else 1, "sr": ts, "tir": ts}


def create_change(title: str, day: date | None, tag: str | None, today: date) -> dict[str, Any]:
    """Build a new to-do. Every field Things itself sends must be there, and `md` must be null."""
    return {"t": 0, "e": "Task7", "p": {
        "tp": 0, "dds": None, "rt": [], "rmd": None, "ss": OPEN, "tr": False, "dl": [], "icp": False,
        "ar": [], "tt": title, "do": 0, "lai": None, "tg": [tag] if tag else [], "agr": [], "ix": 0, "cd": time.time(),
        "lt": False, "icc": 0, "md": None, "ti": 0, "dd": None, "ato": None,
        "nt": {"_t": "tx", "ch": 0, "v": "", "t": 1}, "icsd": None, "pr": [], "rp": None, "acrd": None,
        "sp": None, "sb": 0, "rr": None, "xx": {"sn": {}, "_t": "oo"}, **_when(day, today, 0),
    }}


def update_change(**fields: Any) -> dict[str, Any]:
    """Build a change that touches only the given fields."""
    return {"t": 1, "e": "Task7", "p": {"md": time.time(), **fields}}


def day_fields(day: date | None, today: date) -> dict[str, Any]:
    """Fields that move an existing to-do to a day, or to Anytime."""
    return _when(day, today, 1)
