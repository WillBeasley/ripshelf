"""Settings → Workers: what each machine says about itself, and how current that is."""

from __future__ import annotations

import asyncio
import time

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from ripshelf import __version__
from ripshelf.dev.fake import FakeDrives
from ripshelf.main import create_app
from ripshelf.workers import hub as hubmod
from ripshelf.workers import sysinfo
from ripshelf.workers.agent import Agent

from .test_workers import PM, TOKEN, api, controller, wait_http, worker_settings  # noqa: F401

HOST = {"version": "9.9.9", "hostname": "attic-box", "os": "Debian GNU/Linux 13 (trixie)", "cpu_count": 4,
        "load_1m": 0.5, "cpu_percent": 12.5, "memory_total": 8 * 1024**3, "memory_available": 3 * 1024**3,
        "scratch_free": 200 * 1000**3, "scratch_total": 500 * 1000**3, "started_at": 1_700_000_000.0}


# --- reading this machine -----------------------------------------------------------------

def test_cpu_meter_compares_two_readings(tmp_path):
    stat = tmp_path / "stat"
    stat.write_text("cpu  100 0 100 700 100 0 0 0 0 0\ncpu0 1 2 3 4\n")
    m = sysinfo.CpuMeter(stat)
    assert m.percent() is None, "nothing to compare the first reading with"
    # 100 more ticks, 25 of them idle or waiting: 75 % busy.
    stat.write_text("cpu  150 0 125 720 105 0 0 0 0 0\n")
    assert m.percent() == 75.0
    assert m.percent() is None, "no time passed"
    stat.unlink()
    assert m.percent() is None


def test_host_info_leaves_out_what_it_cannot_read(tmp_path):
    info = sysinfo.host_info(tmp_path)
    assert info["version"] == __version__ and info["hostname"] and info["os"]
    assert info["scratch_free"] > 0 and info["scratch_total"] >= info["scratch_free"]
    assert "cpu_percent" not in info, "no meter, so no CPU figure"
    assert "scratch_free" not in sysinfo.host_info(tmp_path / "missing")


# --- the hub ----------------------------------------------------------------------------------

async def test_heartbeats_keep_the_host_current_and_older_workers_send_none():
    h = hubmod.WorkerHub()
    w = h.register("w", "Attic", [{"id": "d", "device": "/dev/sr0"}], [], False, host=HOST)
    assert w.host.hostname == "attic-box" and w.host.cpu_percent == 12.5
    h.heartbeat("w", [], HOST | {"cpu_percent": 80.0})
    assert w.host.cpu_percent == 80.0
    h.heartbeat("w", [])  # a long-poll, or an older worker: what's known stays
    assert w.host.cpu_percent == 80.0
    h.heartbeat("w", [], {"cpu_count": "lots"})  # nonsense is ignored
    assert w.host.hostname == "attic-box"
    old = h.register("old", "Old", [], [], False)
    assert old.host.version is None and old.host.hostname is None


async def test_a_quiet_worker_is_late_then_offline(monkeypatch):
    h = hubmod.WorkerHub()
    w = h.register("w", "Attic", [], [], False)
    assert w.state() == "online"
    w.last_seen = time.monotonic() - hubmod.LATE_S - 1
    assert w.state() == "late" and w.online, "late, but its runs carry on"
    monkeypatch.setattr(hubmod, "HEARTBEAT_TIMEOUT_S", 0)
    h.check_timeouts()
    assert w.state() == "offline"
    h.heartbeat("w", [])
    assert w.state() == "online"


async def test_registering_again_keeps_the_makemkv_version():
    h = hubmod.WorkerHub()
    h.register("w", "Attic", [], [], False).makemkv_version = "1.18.3"
    assert h.register("w", "Attic", [], [], False).makemkv_version == "1.18.3"


# --- the page's API ---------------------------------------------------------------------------

@pytest.fixture
def client(settings):
    settings.worker_token = SecretStr(TOKEN)
    with TestClient(create_app(settings, backend=FakeDrives(present=set()))) as c:
        yield c


def test_this_machine_is_listed_with_its_own_drives(client):
    me = client.get("/api/remote-workers").json()["this_machine"]
    local = [d["id"] for d in client.get("/api/drives").json() if d["worker"] is None]
    assert me["this_machine"] and me["state"] == "online" and me["worker_id"] == "controller"
    assert me["drives"] == local and local and me["rips"]
    assert me["host"]["version"] == __version__ and me["host"]["scratch_free"] > 0
    assert me["transcodes"] == client.app.state.settings.transcode_enabled
    # The CPU needs two readings, so the second look has it (on Linux).
    again = client.get("/api/remote-workers").json()["this_machine"]["host"]
    assert again["memory_total"] is None or again["memory_total"] > 0


def test_workers_show_what_they_send_and_older_ones_still_show(client):
    own = client.post("/api/remote-workers", json={"name": "Attic"}).json()
    h_own, h_shared = {"Authorization": f"Bearer {own['token']}"}, {"Authorization": f"Bearer {TOKEN}"}
    drives = [{"id": "attic-lg", "device": "/dev/sr0"}]
    assert client.post("/api/workers/register", headers=h_own, json={
        "id": "attic", "name": "Attic", "drives": drives, "encoders": ["vaapi"], "host": HOST}).status_code == 200
    assert client.post("/api/workers/attic/heartbeat", headers=h_own, json={
        "drives": [{"id": "attic-lg", "status": "empty"}], "host": HOST | {"load_1m": 2.25}}).status_code == 200
    # An older worker, on the shared token, sends nothing about itself.
    assert client.post("/api/workers/register", headers=h_shared, json={
        "id": "sr1", "name": "Drive 2", "drives": [{"id": "sr1-drive", "device": "/dev/sr1"}]}).status_code == 200

    page = client.get("/api/remote-workers").json()
    [row] = page["workers"]
    live = row["live"]
    assert row["online"] and live["state"] == "online" and live["seen_ago_s"] < 5 and live["connected_at"]
    assert live["host"] == HOST | {"load_1m": 2.25}
    assert live["drives"] == ["attic-lg"] and live["rips"] and not live["transcodes"]
    assert live["encoders"] == ["vaapi"] and not live["this_machine"]
    [old] = page["shared"]
    assert old["worker_id"] == "sr1" and old["drives"] == ["sr1-drive"]
    assert set(old["host"].values()) == {None}, "unknown, not missing"

    # Revoked, it's gone from the page (it had its own token), though the hub still knows it.
    client.delete(f"/api/remote-workers/{row['id']}")
    page = client.get("/api/remote-workers").json()
    assert page["workers"] == [] and [w["worker_id"] for w in page["shared"]] == ["sr1"]


def test_a_worker_that_has_not_connected_has_no_live_view(client):
    client.post("/api/remote-workers", json={"name": "Den"})
    [row] = client.get("/api/remote-workers").json()["workers"]
    assert row["live"] is None and not row["online"]


# --- end to end -------------------------------------------------------------------------------

async def test_a_real_worker_reports_itself_and_its_makemkv(controller, tmp_path):  # noqa: F811
    url, _ = controller
    agent = Agent(worker_settings(tmp_path, url), FakeDrives(present={PM}))
    task = asyncio.create_task(agent.run_forever())
    try:
        # The disc in its drive is scanned, which says which MakeMKV the worker has.
        den = await asyncio.to_thread(wait_http, lambda: next(
            (w for w in api(url, "/api/remote-workers")["shared"] if w["makemkv_version"]), None))
        assert den["worker_id"] == "den" and den["state"] == "online"
        assert den["host"]["version"] == __version__ and den["host"]["scratch_free"] > 0
        assert "fake-ihas122" in den["drives"]
    finally:
        # The run it may be in the middle of (a rip of the disc), so its makemkvcon ends with the test.
        for t in [task, *agent.tasks]:
            t.cancel()
        await asyncio.gather(task, *agent.tasks, return_exceptions=True)
