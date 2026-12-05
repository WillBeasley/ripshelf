"""Closing and opening trays from the drive cards, locally and on workers."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from ripshelf.dev.fake import DRIVES, FakeDrives
from ripshelf.hw.drives import SysfsDrives
from ripshelf.main import create_app
from ripshelf.workers.agent import Agent
from ripshelf.workers.hub import RemoteBackend, WorkerHub

from .conftest import posix_only


def test_close_tray_api(settings):
    backend = FakeDrives(present=set())
    calls = []
    backend.close_tray = calls.append
    with TestClient(create_app(settings, backend=backend)) as c:
        assert c.post("/api/drives/fake-ihas122/close").status_code == 204
        assert calls == ["/dev/fake-sr1"]
        assert c.post("/api/drives/nope/close").status_code == 404

        def jammed(device):
            raise OSError(5, "Input/output error")

        backend.close_tray = jammed
        r = c.post("/api/drives/fake-ihas122/close")
        assert r.status_code == 409 and "can't close themselves" in r.json()["detail"]


def test_close_tray_refused_while_makemkv_has_the_drive(settings):
    with TestClient(create_app(settings, backend=FakeDrives(present=set()))) as c:
        d = c.app.state.manager.drives["fake-ihas122"]
        d.scan = object()
        try:
            r = c.post("/api/drives/fake-ihas122/close")
            assert r.status_code == 409 and "busy" in r.json()["detail"]
        finally:
            d.scan = None


@posix_only
def test_close_tray_missing_device_raises(tmp_path):
    with pytest.raises(OSError):
        SysfsDrives().close_tray(str(tmp_path / "sr9"))


def test_remote_close_tray_needs_the_worker_online():
    with pytest.raises(OSError, match="offline"):
        RemoteBackend(WorkerHub(), "gone").close_tray("/dev/sr0")


async def test_worker_runs_close_tray(settings):
    backend = FakeDrives(present=set())
    calls = []
    backend.close_tray = calls.append
    agent = Agent(settings, backend)
    hw = DRIVES["/dev/fake-sr1"][0]
    agent.drives = {"d1": hw}
    agent.handle({"type": "close_tray", "drive": "d1"})
    await asyncio.gather(*agent.tasks)
    assert calls == ["/dev/fake-sr1"]
    await agent.client.aclose()


@pytest.mark.slow
async def test_stale_disc_status_after_eject_starts_no_job(harness, settings, monkeypatch):
    # A worker's drive status is up to a heartbeat old, so just after Eject it can still say
    # "disc". That must not start a new job on the disc that is leaving.
    from ripshelf.models import JobState

    from .conftest import until

    monkeypatch.setattr("ripshelf.jobs.EJECT_SETTLE_S", 1.0)
    settings.auto_eject = False
    async with harness("/dev/fake-sr1") as h:
        first = await h.wait_job(lambda j: j.state in (JobState.review, JobState.ripping))
        await h.wait_job(lambda j: j.rip.state == "done", timeout=30)
        h.backend.eject = lambda device: None  # the tray "opens" but the status stays "disc"
        await h.m.eject("fake-ihas122")
        await asyncio.sleep(0.6)
        assert [j.id for j in h.db.list_jobs()] == [first.id]
        assert h.m.drives["fake-ihas122"].ejecting_until > 0
        # Seeing the tray empty ends the wait at once.
        h.backend.present.discard("/dev/fake-sr1")
        await until(lambda: h.m.drives["fake-ihas122"].ejecting_until == 0.0)


# --- what the drive card shows while a tray moves ------------------------------------------

ID, DEV = "fake-ihas122", "/dev/fake-sr1"


def _seen(h):
    """Every tray_action and tray_problem the drive card is sent, in order."""
    seen = []
    publish = h.m.publish_drive

    def record(d):
        v = h.m.drive_view(d)
        seen.append((v.tray_action, v.tray_problem))
        publish(d)

    h.m.publish_drive = record
    return seen


async def test_closing_shows_until_the_drive_says_empty(harness):
    from .conftest import until

    async with harness() as h:
        h.backend.trays, h.backend.tray_s = True, 0.3
        h.backend.open.add(DEV)
        d = h.m.drives[ID]
        await until(lambda: d.status == "tray_open")
        seen = _seen(h)
        task = asyncio.create_task(h.m.close_tray(ID))
        await asyncio.sleep(0)
        # Sent before the tray has even started to move.
        assert seen[0] == ("closing", None)
        await task
        await until(lambda: d.tray_action is None, what="the close to settle")
        assert d.status == "empty" and h.m.drive_view(d).tray_problem is None
        assert seen[-1] == (None, None)


async def test_closing_onto_a_disc_lasts_while_it_reads(harness):
    from .conftest import until

    async with harness() as h:
        h.backend.trays, h.backend.tray_s = True, 0.4
        h.backend.open.add(DEV)
        d = h.m.drives[ID]
        await until(lambda: d.status == "tray_open")
        h.backend.present.add(DEV)  # put on the open tray
        await h.m.close_tray(ID)
        await until(lambda: d.status == "not_ready", what="the drive to read")
        assert d.tray_action == "closing"  # the card says "Reading the disc…"
        await until(lambda: d.status == "disc")
        assert d.tray_action is None and d.tray_problem is None


async def test_a_tray_that_doesnt_close_says_so(harness, monkeypatch):
    from .conftest import until

    monkeypatch.setattr("ripshelf.jobs.CLOSE_TRAY_WAIT_S", 0.5)
    async with harness() as h:
        h.backend.trays = True
        h.backend.open.add(DEV)
        h.backend.close_tray = lambda device: None  # jammed, but no error from the drive
        d = h.m.drives[ID]
        await until(lambda: d.status == "tray_open")
        await h.m.close_tray(ID)
        await until(lambda: d.tray_problem, what="the close to give up")
        assert d.tray_action is None and "didn't close" in d.tray_problem
        assert h.m.drive_view(d).tray_problem == d.tray_problem
        # Pushed shut by hand: the drive moved, so the problem goes.
        h.backend.open.discard(DEV)
        await until(lambda: d.tray_problem is None)


async def test_ejecting_shows_until_the_tray_is_open(harness):
    from .conftest import until

    async with harness() as h:
        h.backend.trays = True
        d = h.m.drives[ID]
        await until(lambda: d.status == "empty")
        seen = _seen(h)
        await h.m.eject(ID)
        assert seen[0] == ("ejecting", None)
        await until(lambda: d.tray_action is None)
        assert d.status == "tray_open" and d.tray_problem is None


async def test_an_eject_never_seen_says_so(harness, monkeypatch):
    from .conftest import until

    # A drive that says "empty" whether or not its tray is open.
    monkeypatch.setattr("ripshelf.jobs.EJECT_WAIT_S", 0.5)
    async with harness() as h:
        d = h.m.drives[ID]
        await until(lambda: d.status == "empty")
        await h.m.eject(ID)
        assert d.tray_action == "ejecting"
        await until(lambda: d.tray_problem, what="the eject to give up")
        assert d.tray_action is None and "didn't report the tray opening" in d.tray_problem


def test_a_failed_tray_move_shows_nothing_pending(settings):
    backend = FakeDrives(present=set())

    def jammed(device):
        raise OSError(5, "Input/output error")

    backend.close_tray = backend.eject = jammed
    with TestClient(create_app(settings, backend=backend)) as c:
        for path in ("close", "eject"):
            assert c.post(f"/api/drives/{ID}/{path}").status_code == 409
            drive = next(x for x in c.get("/api/drives").json() if x["id"] == ID)
            assert drive["tray_action"] is None and drive["tray_problem"] is None


async def test_drives_are_polled_faster_while_a_tray_moves(harness, settings, monkeypatch):
    from ripshelf import jobs

    from .conftest import until

    settings.poll_interval_s = 30  # only the tray's quicker polling can see it close
    monkeypatch.setattr(jobs, "TRAY_POLL_S", 0.1)
    async with harness() as h:
        h.backend.trays, h.backend.tray_s = True, 0.1
        h.backend.open.add(DEV)
        d = h.m.drives[ID]
        await until(lambda: d.status == "tray_open", what="the first poll")
        await asyncio.sleep(0.2)  # the poller is now in its 30 s wait
        await h.m.close_tray(ID)
        await until(lambda: d.tray_action is None, timeout=5, what="a quick poll to see it shut")
