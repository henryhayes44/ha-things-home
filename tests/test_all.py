from datetime import date, datetime, timedelta, UTC
import uuid
import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from custom_components.things_home.model import (ThingsState, b58encode, create_change, current_id, new_id, valid_id, _day_ts)

HOME, OTHER = new_id(), new_id()
E = "todo.things_home"
FULL = {"tp": 0, "ss": 0, "tr": False, "sr": None, "dd": None, "rr": None, "rp": None, "rt": [], "icsd": None,
        "acrd": None, "pr": [], "agr": [], "sp": None}


def task(title, kind="Task6", tags=(HOME,), **p):
    return {"t": 0, "e": kind, "p": {**FULL, "tt": title, "tg": list(tags), "cd": 1.0, **p}}


def tag(title):
    return {"t": 0, "e": "Tag4", "p": {"tt": title}}


async def setup(hass, writes=True, **data):
    e = MockConfigEntry(domain="things_home", data={"email": "me@example.com", "password": "p@ss wörd", "tag": "Home", **data},
                        options={"allow_writes": writes})
    e.add_to_hass(hass)
    await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    return e


async def tick(hass, s=61):
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=s), fire_all=True)
    await hass.async_block_till_done(wait_background_tasks=True)


async def items(hass):
    r = await hass.services.async_call("todo", "get_items", {"entity_id": E, "status": ["needs_action", "completed"]},
                                       blocking=True, return_response=True)
    return {i["summary"]: i for i in r[E]["items"]}


async def call(hass, service, **d):
    await hass.services.async_call("todo", service, {"entity_id": E, **d}, blocking=True)


def test_ids():
    assert b58encode(uuid.UUID(int=0).bytes) == "1" * 16 and valid_id("1" * 16)
    for _ in range(2000):
        assert valid_id(new_id())
    assert not any(valid_id(x) for x in ("", "abc", "0" * 22, "z" * 22, str(uuid.uuid4()), "1" + new_id()))
    old = "7E1B2C3D-0000-1111-2222-333344445555"
    assert valid_id(current_id(old)) and valid_id(current_id(old + "-20260101")) and current_id(old) != current_id(old + "-20260101")


def test_create_payload():
    p = create_change("x", None, HOME, date(2026, 12, 27))["p"]
    assert set(p) == set("tp sr dds rt rmd ss tr dl icp st ar tt do lai tir tg agr ix cd lt icc md ti dd ato nt icsd pr rp acrd sp sb rr xx".split())
    assert p["md"] is None and p["st"] == 0
    f = create_change("x", date(2026, 12, 28), HOME, date(2026, 12, 27))["p"]
    assert f["st"] == 2 and f["sr"] == f["tir"] == 1798416000


async def test_read(hass, cloud):
    a, b, proj, legacy = new_id(), new_id(), new_id(), "7E1B2C3D-0000-1111-2222-333344445555"
    cloud.log = [
        {HOME: tag("home")}, {OTHER: tag("Work")}, {a: task("A", dd=_day_ts(date(2031, 1, 5)))},
        {b: task("B", "Task7")}, {new_id(): task("no", tags=[OTHER])}, {new_id(): task("trash", tr=True)},
        {new_id(): task("proj", tp=1)}, {new_id(): task("template", rr={"x": 1})}, {new_id(): task("old done", ss=3, sp=1.0)},
        {legacy: task("legacy", "Task3")}, {current_id(legacy): {"t": 1, "e": "Task6", "p": {"tt": "legacy 2"}}},
        {proj: task("P", tp=1, tags=[], tr=True)}, {new_id(): task("in trashed project", pr=[proj])},
        {"x": {"t": 0, "e": "Settings5", "p": {}}},
    ]
    await setup(hass, writes=False)
    assert set(await items(hass)) == {"A", "B", "legacy 2"}
    assert (await items(hass))["A"]["due"] == "2031-01-05"
    s = hass.states.get(E)
    assert s.state == "3" and s.attributes["read_only"] and s.attributes["in_sync"] and s.attributes["supported_features"] == 0
    cloud.log += [{a: {"t": 1, "e": "Task6", "p": {"tg": []}}}, {b: {"t": 2, "e": "Task6", "p": {}}}]
    await tick(hass)
    assert set(await items(hass)) == {"legacy 2"}
    cloud.log.append({new_id(): {"t": 0, "e": "Tombstone2", "p": {"dloid": current_id(legacy), "dld": 1}}})
    await tick(hass)
    assert not await items(hass) and not cloud.commits
    with pytest.raises(Exception):
        await call(hass, "add_item", item="nope")
    assert not cloud.commits


async def test_write(hass, cloud):
    cloud.log = [{HOME: tag("Home")}, {OTHER: tag("Work")}]
    await setup(hass)
    today = dt_util.now().date()
    await call(hass, "add_item", item="Buy milk", due_date=str(today + timedelta(days=1)))
    await call(hass, "add_item", item="Dentist", due_datetime=f"{today + timedelta(days=2)} 15:30:00")
    got = await items(hass)
    assert set(got) == {"Buy milk", "Dentist (3:30 PM)"} and got["Buy milk"]["due"] == str(today + timedelta(days=1))
    uid = got["Buy milk"]["uid"]
    await call(hass, "update_item", item=uid, status="completed")
    p = cloud.commits[-1][uid]["p"]
    assert set(p) == {"md", "ss", "sp"} and p["ss"] == 3 and (await items(hass))["Buy milk"]["status"] == "completed"
    await call(hass, "update_item", item=uid, status="needs_action")
    assert cloud.commits[-1][uid]["p"]["sp"] is None
    await call(hass, "update_item", item=uid, rename="Buy oat milk", due_date=None)
    p = cloud.commits[-1][uid]["p"]
    assert set(p) == {"md", "tt", "st", "sr", "tir"} and p["st"] == 1 and p["sr"] is None
    n = len(cloud.commits)
    await call(hass, "update_item", item=uid, rename="Buy oat milk")
    assert len(cloud.commits) == n
    # undo of an add goes to the Trash
    await call(hass, "remove_item", item=uid)
    assert set(cloud.commits[-1][uid]["p"]) == {"md", "tr"}
    # deleting an older one only removes this tag, and undo puts it back
    x = new_id()
    cloud.log.append({x: task("From phone", tags=[OTHER, HOME], sr=_day_ts(today - timedelta(days=3)))})
    await tick(hass)
    assert (await items(hass))["From phone"]["due"] == str(dt_util.now().date())
    await call(hass, "remove_item", item=x)
    assert cloud.commits[-1][x]["p"]["tg"] == [OTHER] and "From phone" not in await items(hass)
    await call(hass, "add_item", item="From phone")
    assert cloud.commits[-1][x]["p"]["tg"] == [OTHER, HOME] and "From phone" in await items(hass)


async def test_new_todos_default_to_today(hass, cloud, freezer):
    await hass.config.async_set_time_zone("America/New_York")
    freezer.move_to("2026-12-29T02:00:00+00:00")  # still the evening of the 28th in New York
    x = new_id()
    cloud.log = [{HOME: tag("Home")}, {x: task("Undated")}]
    await setup(hass)
    await call(hass, "add_item", item="No date")
    await call(hass, "add_item", item="Dated", due_date="2027-01-08")
    got = await items(hass)
    assert got["No date"]["due"] == "2026-12-28" and got["Dated"]["due"] == "2027-01-08"
    p = cloud.commits[0][got["No date"]["uid"]]["p"]
    assert p["st"] == 1 and p["sr"] == p["tir"] == _day_ts(date(2026, 12, 28)) and p["dd"] is None
    # putting back an undated to-do after a delete does not give it a date
    await call(hass, "remove_item", item=x)
    await call(hass, "add_item", item="Undated")
    assert "due" not in (await items(hass))["Undated"]


async def test_conflict_and_lost_answers(hass, cloud):
    x = new_id()
    cloud.log = [{HOME: tag("Home")}, {x: task("X")}]
    await setup(hass)
    cloud.on_commit = lambda: cloud.log.append({x: {"t": 1, "e": "Task7", "p": {"tt": "X2"}}})
    await call(hass, "update_item", item=x, status="completed")
    assert (await items(hass))["X2"]["status"] == "completed" and len(cloud.commits) == 1
    cloud.fail = "lost"
    await call(hass, "add_item", item="once")
    assert "once" in await items(hass) and sum("once" == list(c.values())[0]["p"].get("tt") for c in cloud.log) == 1
    cloud.fail = "drop"
    with pytest.raises(HomeAssistantError):
        await call(hass, "add_item", item="never")
    assert "never" not in await items(hass)


async def test_refusals(hass, cloud):
    r, seen, mod = new_id(), new_id(), new_id()
    cloud.log = [{HOME: tag("Home")}, {r: task("daily", rt=[new_id()])}, {mod: {"t": 1, "e": "Task6", "p": {"tt": "orphan", "tg": [HOME]}}}]
    e = await setup(hass)
    for u in (r, mod):
        with pytest.raises(HomeAssistantError):
            await call(hass, "update_item", item=u, status="completed")
    cloud.log.append({new_id(): task("future", "Task8")})
    await tick(hass)
    assert hass.states.get(E).attributes["read_only"] and not cloud.commits
    assert e.runtime_data.state.write_block


async def test_newer_schema_is_read_only(hass, cloud):
    cloud.log, cloud.schema = [{HOME: tag("Home")}], 302
    await setup(hass)
    assert hass.states.get(E).attributes["read_only"]


async def test_offline_uses_copy(hass, cloud):
    cloud.log = [{HOME: tag("Home")}, {new_id(): task("A")}]
    e = await setup(hass)
    await tick(hass)
    cloud.fail = "down"
    await tick(hass)
    assert hass.states.get(E).state == "1" and not hass.states.get(E).attributes["in_sync"]
    with pytest.raises(HomeAssistantError):
        await call(hass, "add_item", item="x")
    assert await hass.config_entries.async_reload(e.entry_id)
    await hass.async_block_till_done()
    assert "A" in await items(hass)
    cloud.fail = None
    await tick(hass)
    assert hass.states.get(E).attributes["in_sync"]


async def test_reset_history_and_password(hass, cloud):
    cloud.log = [{HOME: tag("Home")}, {new_id(): task("A")}, {new_id(): task("B")}]
    e = await setup(hass)
    cloud.log = [{HOME: tag("Home")}, {new_id(): task("C")}]
    await tick(hass)
    assert set(await items(hass)) == {"C"}
    f = await hass.config_entries.flow.async_init("things_home", context={"source": "reauth", "entry_id": e.entry_id}, data=e.data)
    f = await hass.config_entries.flow.async_configure(f["flow_id"], {"password": "bad"})
    assert f["errors"] == {"base": "invalid_auth"}
    f = await hass.config_entries.flow.async_configure(f["flow_id"], {"password": "p@ss wörd"})
    assert f["reason"] == "reauth_successful"
    await hass.async_block_till_done()


async def test_flow(hass, cloud):
    d = {"email": " me@example.com ", "password": "bad", "tag": "Home"}
    f = await hass.config_entries.flow.async_init("things_home", context={"source": "user"})
    for bad, err in (({**d}, "invalid_auth"), ({**d, "email": "no@example.com"}, "invalid_auth")):
        f = await hass.config_entries.flow.async_configure(f["flow_id"], bad)
        assert f["errors"] == {"base": err}
    cloud.fail = "down"
    f = await hass.config_entries.flow.async_configure(f["flow_id"], d)
    assert f["errors"] == {"base": "cannot_connect"}
    cloud.fail = None
    f = await hass.config_entries.flow.async_configure(f["flow_id"], {**d, "password": "p@ss wörd"})
    assert f["type"] == "create_entry" and f["options"] == {"allow_writes": False}
    await hass.async_block_till_done()
    o = await hass.config_entries.options.async_init(f["result"].entry_id)
    o = await hass.config_entries.options.async_configure(o["flow_id"], {"allow_writes": True})
    await hass.async_block_till_done()
    assert f["result"].runtime_data.config_entry.options["allow_writes"]
    assert await hass.config_entries.async_remove(f["result"].entry_id)
