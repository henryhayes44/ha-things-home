import json
from aiohttp import web
import pytest
from custom_components.things_home import api

KEY = "hist-1"


class Cloud:
    def __init__(self):
        self.log, self.password, self.schema = [], "p@ss wörd", 301
        self.page, self.commits, self.fail, self.on_commit = 3, [], None, None

    async def account(self, r):
        from urllib.parse import quote
        if self.fail == "down":
            return web.Response(status=500)
        if r.match_info["email"] != "me@example.com":
            return web.Response(status=404)
        if r.headers["Authorization"] != "Password " + quote(self.password, safe=""):
            return web.Response(status=401)
        return web.json_response({"history-key": KEY})

    async def items(self, r):
        if self.fail == "down":
            return web.Response(status=500)
        i = int(r.query["start-index"])
        return web.json_response({"items": self.log[i:i + self.page], "current-item-index": len(self.log), "schema": self.schema})

    async def commit(self, r):
        body = json.loads(await r.read())
        if self.on_commit:
            f, self.on_commit = self.on_commit, None
            f()
        if int(r.query["ancestor-index"]) != len(self.log):
            return web.Response(status=409)
        assert r.headers["Schema"] == "301"
        self.commits.append(body)
        if self.fail != "drop":
            self.log.append(body)
        if self.fail in ("drop", "lost"):
            self.fail = None
            return web.Response(status=502)
        return web.json_response({"server-head-index": len(self.log)})


@pytest.fixture(autouse=True)
def _custom(enable_custom_integrations):
    yield


@pytest.fixture
async def cloud(socket_enabled, aiohttp_server, monkeypatch):
    c = Cloud()
    app = web.Application()
    app.router.add_get("/version/1/account/{email}", c.account)
    app.router.add_get(f"/version/1/history/{KEY}/items", c.items)
    app.router.add_post(f"/version/1/history/{KEY}/commit", c.commit)
    s = await aiohttp_server(app)
    monkeypatch.setattr(api, "ENDPOINT", str(s.make_url("")).rstrip("/"))
    return c


@pytest.fixture
def mock_bluetooth_adapters():
    """Not needed here, and the plugin's own version breaks with newer Bluetooth libraries."""
    yield
