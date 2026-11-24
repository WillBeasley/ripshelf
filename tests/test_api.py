"""HTTP API, with the happy path through a fake disc, and everything a client can get wrong."""

from __future__ import annotations

import asyncio
import io
import json
import tarfile
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ripshelf.bus import DROPPED, EventBus
from ripshelf.dev.fake import FakeDrives
from ripshelf.main import create_app
from ripshelf.models import JobUpdated

from .conftest import private


@pytest.fixture
def client(settings):
    app = create_app(settings, backend=FakeDrives(present=set()))
    with TestClient(app) as c:
        yield c


def wait(c: TestClient, pred, timeout=30):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        jobs = c.get("/api/jobs").json()
        if jobs and pred(jobs[0]):
            return jobs[0]
        time.sleep(0.1)
    raise AssertionError("timed out")


def test_status_drives_settings(client):
    st = client.get("/api/status").json()
    assert st["fake_hardware"] and st["review_count"] == 0
    drives = client.get("/api/drives").json()
    assert {d["id"] for d in drives} >= {"fake-pioneer", "fake-ihas122"}
    s = client.get("/api/settings").json()
    assert s["tmdb_api_key_set"] is False and "tmdb_api_key" not in s


def test_health(client):
    # As the compose healthcheck asks, from inside the container.
    for host in ("127.0.0.1:8380", "localhost:8380"):
        r = client.get("/api/health", headers={"host": host})
        assert r.status_code == 200 and r.json() == {"status": "ok"}
    client.app.state.closing.set()
    try:
        assert client.get("/api/health").status_code == 503
    finally:
        client.app.state.closing.clear()


def test_health_fails_without_the_database(client):
    client.app.state.manager.db.conn.close()
    r = client.get("/api/health")
    assert r.status_code == 503 and "database" in r.json()["detail"]


def test_disc_to_library_through_the_api(client, settings):
    assert client.post("/api/dev/insert/fake-ihas122").status_code == 204
    job = wait(client, lambda j: j["state"] == "review")
    assert client.get("/api/status").json()["review_count"] == 1
    detail = client.get(f"/api/jobs/{job['id']}").json()
    assert detail["events"] and detail["titles"]
    assert client.get(f"/api/jobs/{job['id']}/log?kind=scan").json()
    assert client.get(f"/api/jobs/{job['id']}/log?kind=transcode").json() == []
    r = client.post(f"/api/jobs/{job['id']}/confirm",
                    json={"candidate": {"title": "Moonlit Orchard", "year": 1998, "source": "manual"}})
    assert r.status_code == 200, r.text
    done = wait(client, lambda j: j["state"] == "done")
    assert Path(done["destination"]).parts[-2:] == ("Moonlit Orchard (1998)", "Moonlit Orchard (1998).mkv")
    # Confirming again, when it's not waiting for an identity any more.
    r = client.post(f"/api/jobs/{job['id']}/confirm", json={"candidate": {"title": "X"}})
    assert r.status_code == 409


@pytest.mark.parametrize("method, path", [
    ("get", "/api/jobs/999"), ("post", "/api/jobs/999/retry"), ("post", "/api/jobs/999/cancel"),
    ("post", "/api/jobs/999/identify-again"), ("post", "/api/drives/nope/eject"),
    ("post", "/api/drives/nope/scan"), ("post", "/api/dev/insert/nope"), ("get", "/api/nope"),
])
def test_unknown_ids(client, method, path):
    r = getattr(client, method)(path)
    assert r.status_code in (404, 409), (path, r.status_code)


def test_job_actions_on_missing_job_are_errors_not_crashes(client):
    for action in ("retry", "cancel", "identify-again"):
        assert client.post(f"/api/jobs/999/{action}").status_code == 409
    assert client.post("/api/jobs/999/scan/extend", json={"minutes": 5}).status_code == 409
    assert client.post("/api/jobs/999/scan/extend", json={"minutes": 0}).status_code == 422
    assert client.post("/api/jobs/999/search", json={"query": "x"}).status_code == 404
    assert client.post("/api/jobs/999/confirm", json={"candidate": {"title": "x"}}).status_code == 409


@pytest.mark.parametrize("path, body", [
    ("/api/jobs/1/confirm", {}),
    ("/api/jobs/1/confirm", {"candidate": {}}),
    ("/api/jobs/1/confirm", {"candidate": {"title": "x", "source": "evil"}}),
    ("/api/jobs/1/search", {"year": 1999}),
    ("/api/jobs/abc/confirm", {"candidate": {"title": "x"}}),
])
def test_invalid_payloads(client, path, body):
    assert client.post(path, json=body).status_code == 422


def test_bad_query_values(client):
    assert client.get("/api/jobs?state=bogus").status_code == 422
    assert client.get("/api/jobs/1/log?kind=../../etc/passwd").status_code == 400


def test_search_without_key(client):
    client.post("/api/dev/insert/fake-ihas122")
    job = wait(client, lambda j: j["state"] == "review")
    r = client.post(f"/api/jobs/{job['id']}/search", json={"query": "Moonlit Orchard"})
    assert r.status_code == 409 and "TMDB" in r.json()["detail"]


def test_settings_update_validation_and_secrets(client, settings):
    assert client.put("/api/settings", json={"auto_confirm_threshold": 2}).status_code == 422
    assert client.put("/api/settings", json={"scan_timeout_s": 1}).status_code == 422
    r = client.put("/api/settings", json={"tmdb_api_key": "s3cret", "auto_confirm_threshold": 0.95})
    body = r.json()
    assert body["tmdb_api_key_set"] is True and body["auto_confirm_threshold"] == 0.95
    assert "s3cret" not in r.text
    assert private(settings.data_dir / "settings.json")
    r = client.put("/api/settings", json={"tmdb_api_key": ""})
    assert r.json()["tmdb_api_key_set"] is False
    # Unknown fields are ignored; the data folder (where settings.json lives) is deployment config.
    r = client.put("/api/settings", json={"data_dir": "/etc"})
    assert r.status_code == 200 and settings.data_dir != Path("/etc")


def test_blank_text_is_unset_or_the_default(client, settings):
    r = client.put("/api/settings", json={"emby_url": "  http://emby.lan:8096 ", "tmdb_language": "de-DE",
                                          "uhd_models": ["A B", "  ", "C D "], "transcode_codecs": ["VC1", "MPEG2Video"]})
    assert r.status_code == 200, r.text
    assert settings.emby_url == "http://emby.lan:8096" and settings.uhd_models == ["A B", "C D"]
    assert settings.transcode_codecs == ["vc1", "mpeg2video"]
    # Empty text unsets what can be unset, and else goes back to the default.
    r = client.put("/api/settings", json={"emby_url": "", "tmdb_language": " ", "ocr_languages": ""})
    assert r.status_code == 200, r.text
    assert settings.emby_url is None and settings.tmdb_language == "en-GB" and settings.ocr_languages == "eng"
    # null for anything else that can't be null is ignored, not a reset.
    client.put("/api/settings", json={"metadata_providers": None, "auto_eject": None})
    assert settings.auto_eject is True


def test_setting_fields_describe_every_editable_setting(client, monkeypatch):
    from ripshelf import proc
    from ripshelf.config import EDITABLE, SECRETS
    monkeypatch.setattr(proc, "WINDOWS", False)  # Windows leaves out the Linux-only ones
    fields = {f["name"]: f for f in client.get("/api/settings/fields").json()}
    assert set(fields) == EDITABLE
    assert {n for n, f in fields.items() if f["secret"]} == SECRETS and "tv_episode_order" not in fields
    dpi = fields["scanner_dpi"]
    assert dpi["kind"] == "choice" and dpi["default"] == 300 and [c["value"] for c in dpi["choices"]][0] == 100
    timeout = fields["scan_timeout_s"]
    assert (timeout["minimum"], timeout["maximum"], timeout["advanced"]) == (30, 3600, True)
    assert fields["uhd_models"]["controller_only"] and fields["uhd_models"]["kind"] == "list"
    assert fields["auto_confirm_threshold"]["kind"] == "range" and fields["library_dir"]["kind"] == "path"
    # Limits on the field itself reach the page (without them the sliders went 0 to 100).
    for name in ("auto_confirm_threshold", "tv_auto_threshold"):
        assert (fields[name]["minimum"], fields[name]["maximum"], fields[name]["step"]) == (0.5, 1, 0.01)
    assert fields["poll_interval_s"]["minimum"] == 1  # the screen's own limit
    assert fields["drive_names"]["section"] is None
    # Every field the page shows has a title to show and search.
    assert all(f["title"] for f in fields.values() if f["section"] and not f["name"].endswith("_path"))


def test_windows_settings_offer_no_vaapi(client, monkeypatch):
    from ripshelf import proc

    monkeypatch.setattr(proc, "WINDOWS", True)
    fields = {f["name"]: f for f in client.get("/api/settings/fields").json()}
    assert "vaapi_device" not in fields  # a /dev/dri render node
    choices = fields["transcode_encoder"]["choices"]
    assert [c["value"] for c in choices] == ["auto", "qsv", "nvenc", "x265"] and "VAAPI" not in choices[0]["label"]
    r = client.put("/api/settings", json={"transcode_encoder": "vaapi"})
    assert r.status_code == 400 and "Linux only" in r.json()["detail"]
    assert client.put("/api/settings", json={"transcode_encoder": "qsv"}).status_code == 200


def test_settings_json_with_values_out_of_range(tmp_path, monkeypatch, caplog):
    from ripshelf.config import Settings, load_settings
    data = tmp_path / "data"
    data.mkdir()
    # Saved with looser limits (or by hand): those fall back to their defaults, the rest load.
    (data / "settings.json").write_text(json.dumps({"auto_confirm_threshold": 0.3, "scanner_dpi": 250,
                                                    "auto_eject": False}))
    monkeypatch.setenv("RIPSHELF_DATA_DIR", str(data))
    for k in ("SCRATCH_DIR", "LIBRARY_DIR"):
        monkeypatch.setenv(f"RIPSHELF_{k}", str(tmp_path / k.lower()))
    monkeypatch.setattr(Settings, "model_config", {**Settings.model_config, "env_file": None})
    s = load_settings()
    assert (s.auto_confirm_threshold, s.scanner_dpi, s.auto_eject) == (0.9, 300, False)
    assert "ignoring scanner_dpi=250" in caplog.text


def test_transcode_sources_setting(client, settings):
    s = client.get("/api/settings").json()["transcode_sources"]
    assert s["bluray"] == {"transcode": True, "crop": True} and s["uhd"] == {"transcode": False, "crop": True}
    r = client.put("/api/settings", json={"transcode_sources": {"bluray": {"transcode": True, "crop": False}}})
    assert r.json()["transcode_sources"]["bluray"] == {"transcode": True, "crop": False}
    assert settings.transcode_source("bluray") == {"transcode": True, "crop": False}
    assert client.put("/api/settings", json={"transcode_sources": {"hddvd": {}}}).status_code == 422


def test_transcode_parallel_setting(client, settings):
    assert client.get("/api/settings").json()["transcode_parallel"] == 1
    assert client.put("/api/settings", json={"transcode_parallel": 3}).json()["transcode_parallel"] == 3
    assert settings.transcode_parallel == 3
    for bad in (0, 9):
        assert client.put("/api/settings", json={"transcode_parallel": bad}).status_code == 422


def test_folders_from_settings(client, settings, tmp_path):
    films = tmp_path / "films"
    r = client.put("/api/settings", json={"library_dir": str(tmp_path / "lib2"), "movies_dir": str(films),
                                          "scratch_dir": str(tmp_path / "scratch2")})
    body = r.json()
    assert body["library_dir"] == str(tmp_path / "lib2") and body["custom_movies_dir"] == str(films)
    assert body["movies_dir"] == str(films) and body["tv_dir"] == str(tmp_path / "lib2" / "TV")
    assert (tmp_path / "scratch2").is_dir() and settings.scratch_dir == tmp_path / "scratch2"
    saved = json.loads((settings.data_dir / "settings.json").read_text())
    assert saved["movies_dir"] == str(films)
    # "" puts films back inside the library; the library and scratch can't be unset.
    body = client.put("/api/settings", json={"movies_dir": ""}).json()
    assert body["custom_movies_dir"] == "" and body["movies_dir"] == str(tmp_path / "lib2" / "Movies")
    assert client.put("/api/settings", json={"library_dir": " "}).status_code == 400
    assert client.put("/api/settings", json={"scratch_dir": "relative/path"}).status_code == 400


def test_scratch_folder_stays_while_jobs_run(client, settings, tmp_path):
    client.post("/api/dev/insert/fake-ihas122")
    wait(client, lambda j: j["state"] == "review")
    r = client.put("/api/settings", json={"scratch_dir": str(tmp_path / "elsewhere")})
    assert r.status_code == 409 and settings.scratch_dir == tmp_path / "scratch"
    assert client.put("/api/settings", json={"scratch_dir": str(settings.scratch_dir)}).status_code == 200


def test_check_paths_uses_the_typed_folders(client, tmp_path):
    r = client.post("/api/settings/test", json={"check": "paths", "values": {"movies_dir": str(tmp_path / "nope")}})
    assert r.json()["ok"] is False and "nope" in r.json()["message"]



def test_settings_rip_mode(client, settings):
    assert client.put("/api/settings", json={"rip_mode": "iso"}).status_code == 422
    r = client.put("/api/settings", json={"rip_mode": "backup", "drive_modes": {"fake-ihas122": "titles"}})
    body = r.json()
    assert body["rip_mode"] == "backup" and body["drive_modes"] == {"fake-ihas122": "titles"}
    assert body["disc_backups_dir"] == str(settings.library_dir / "Disc backups")
    assert settings.rip_mode_for("fake-ihas122") == "titles" and settings.rip_mode_for("fake-pioneer") == "backup"

def tar_bytes() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        info = tarfile.TarInfo("hkd_0001.bin")
        info.size = 1
        t.addfile(info, io.BytesIO(b"x"))
    return buf.getvalue()


def test_private_data_import(client, settings, tmp_path):
    url = "/api/setup/makemkv/private-data"
    r = client.post(url, data={"drive_ids": "fake-pioneer"}, files={"file": ("_private_data.tar", tar_bytes())})
    assert r.status_code == 200 and r.json()["drive_ids"] == ["fake-pioneer"]
    assert client.get("/api/settings").json()["makemkv_drive_data"]["fake-pioneer"] is True
    codes = [p["code"] for p in client.get("/api/status").json()["problems"]]
    assert "private_data_missing" not in codes
    assert client.post(url, files={"file": ("x.tar", b"not a tar")}).status_code == 400
    assert client.post(url, data={"drive_ids": "ghost"}, files={"file": ("x.tar", tar_bytes())}).status_code == 400
    assert client.post(url, data={"path": str(tmp_path / "missing.tar")}).status_code == 400
    assert client.post(url).status_code == 400
    src = tmp_path / "_private_data.tar"
    src.write_bytes(tar_bytes())
    r = client.post(url, data={"path": str(src), "drive_ids": "all"})
    assert r.status_code == 200 and src.exists()


def test_firmware_dump_import(client, settings):
    url = "/api/setup/makemkv/private-data"
    r = client.post(url, data={"drive_ids": "fake-ggc-h20n"}, files={"file": ("dump_FW_ABC.tgz", tar_bytes())})
    assert r.status_code == 200
    home = settings.makemkv_dir / "fake-ggc-h20n" / ".MakeMKV"
    assert (home / "dump_FW_ABC.tgz").exists()
    assert not (home / "_private_data.tar").exists(), "a dump is not private data"
    assert (settings.makemkv_dir / "_template" / "dump_FW_ABC.tgz").exists()
    view = client.get("/api/settings").json()
    assert view["makemkv_drive_dumps"]["fake-ggc-h20n"] is True
    assert client.post(url, files={"file": ("dump_FW_X.tgz", b"not a tar")}).status_code == 400


def test_eject_and_rescan_errors(client):
    assert client.post("/api/drives/fake-ihas122/eject").status_code == 204
    r = client.post("/api/drives/fake-ihas122/scan")
    assert r.status_code == 409 and "no disc" in r.json()["detail"]
    assert client.get("/api/jobs").json() == []


def test_spa_fallback_and_static(client):
    r = client.get("/review")
    if r.status_code == 404:
        pytest.skip("UI not built")
    assert "<!doctype html>" in r.text.lower()
    assert client.get("/../../etc/passwd").status_code in (200, 404)
    assert "root:" not in client.get("/..%2F..%2Fetc%2Fpasswd").text
    assert client.get("/api/does-not-exist").status_code == 404


def test_event_bus_drops_stalled_subscribers():
    bus = EventBus(queue_size=1)
    with bus.subscribe() as q:
        from ripshelf.models import Status, StatusChanged
        ev = StatusChanged(status=Status(version="x", fake_hardware=True, problems=[], review_count=0))
        bus.publish(ev)
        bus.publish(ev)  # queue full, so the subscriber is dropped, not blocking
        # What it hadn't read is thrown away for the word to stop, so its stream ends.
        assert q.qsize() == 1 and q.get_nowait() == DROPPED
        assert not bus._subs
    assert JobUpdated.model_fields["type"].default == "job"


async def test_a_dropped_event_stream_ends_so_the_browser_reconnects():
    """A page that fell behind used to keep its stream: pings, never another change, and
    one of the browser's six connections to ripshelf held for as long as it stayed open."""
    from types import SimpleNamespace

    from ripshelf.api import events
    from ripshelf.models import Status, StatusChanged

    bus = EventBus(queue_size=2)

    async def connected():
        return False

    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(bus=bus, closing=None)),
                              is_disconnected=connected)
    body = (await events(request)).body_iterator
    assert await anext(body) == "retry: 3000\n\n"
    ev = StatusChanged(status=Status(version="x", fake_hardware=True, problems=[], review_count=0))
    for _ in range(3):  # one more than it can hold, while the page isn't reading
        bus.publish(ev)
    assert not bus._subs
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(anext(body), 5)


def test_drive_names(client, settings):
    d = next(d for d in client.get("/api/drives").json() if d["id"] == "fake-ihas122")
    assert d["name"] is None and d["display_name"] == " ".join(f"{d['vendor']} {d['model']}".split())
    r = client.put("/api/drives/fake-ihas122/name", json={"name": "  Top bay  "})
    assert r.status_code == 200 and r.json()["name"] == "Top bay" == r.json()["display_name"]
    assert client.get("/api/settings").json()["drive_names"] == {"fake-ihas122": "Top bay"}
    assert settings.drive_names == {"fake-ihas122": "Top bay"}
    stats = {s["drive_id"]: s for s in client.get("/api/drives/stats").json()}
    assert stats["fake-ihas122"]["name"] == "Top bay" and stats["fake-pioneer"]["name"] is None
    # Too long, unknown drive; an empty (or blank) name clears it.
    assert client.put("/api/drives/fake-ihas122/name", json={"name": "x" * 41}).status_code == 422
    assert client.put("/api/drives/nope/name", json={"name": "Bottom bay"}).status_code == 404
    r = client.put("/api/drives/fake-ihas122/name", json={"name": "   "})
    assert r.json()["name"] is None and r.json()["display_name"] == d["display_name"]
    assert settings.drive_names == {}


def test_setup_flag_and_tools(client, settings):
    settings.setup_complete = False
    assert client.get("/api/settings").json()["setup_complete"] is False  # a fresh install
    tools = client.get("/api/setup/tools").json()
    assert tools["makemkv"]["found"]  # the simulated makemkvcon
    assert {"ffmpeg", "ffprobe", "java", "makemkv_registered"} <= tools.keys()
    assert client.put("/api/settings", json={"setup_complete": True}).json()["setup_complete"] is True


def test_setup_tools_reports_tesseract_and_zbar(client, settings, monkeypatch, tmp_path):
    from ripshelf.scanner import ocr

    settings.tesseract = str(tmp_path / "no-tesseract")
    monkeypatch.setattr(ocr, "barcodes_available", lambda: False)  # pyzbar without its DLLs
    tools = client.get("/api/setup/tools").json()
    assert tools["tesseract"] == {"found": False, "path": None} and tools["zbar"]["found"] is False
    exe = tmp_path / "tesseract"
    exe.write_text("")
    settings.tesseract = str(exe)
    monkeypatch.setattr(ocr, "barcodes_available", lambda: True)
    tools = client.get("/api/setup/tools").json()
    assert tools["tesseract"] == {"found": True, "path": str(exe)} and tools["zbar"]["found"] is True


def test_makemkv_eula_is_shown_until_accepted(client, settings, tmp_path):
    assert not client.get("/api/setup/tools").json()["makemkv_eula_pending"]
    assert client.get("/api/setup/makemkv/eula").status_code == 404  # MakeMKV didn't come with ripshelf
    settings.makemkv_eula_file = tmp_path / "eula_en_linux.txt"
    settings.makemkv_eula_file.write_text("END USER LICENSE AGREEMENT", encoding="utf-8")
    assert client.get("/api/setup/tools").json()["makemkv_eula_pending"]
    r = client.get("/api/setup/makemkv/eula")
    assert r.status_code == 200 and "LICENSE" in r.text and r.headers["content-type"].startswith("text/plain")
    settings.accept_makemkv_eula = True
    assert not client.get("/api/setup/tools").json()["makemkv_eula_pending"]


def test_installs_from_before_the_setup_page_count_as_set_up(settings, monkeypatch):
    from ripshelf import config

    monkeypatch.setenv("RIPSHELF_DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("RIPSHELF_SCRATCH_DIR", str(settings.scratch_dir))
    monkeypatch.setenv("RIPSHELF_LIBRARY_DIR", str(settings.library_dir))
    assert not config.load_settings().setup_complete  # nothing saved yet, so a fresh install
    # A virtual drive found on the first start is disabled by ripshelf itself: still a fresh install.
    (settings.data_dir / "settings.json").write_text('{"disabled_drives": ["qemu-dvd-rom-9269"]}', encoding="utf-8")
    assert not config.load_settings().setup_complete
    (settings.data_dir / "settings.json").write_text('{"auto_eject": false}', encoding="utf-8")
    assert config.load_settings().setup_complete


def test_folder_check_and_create(client, tmp_path):
    new = tmp_path / "films" / "4K"
    r = client.post("/api/setup/folder", json={"path": str(new)}).json()
    assert r["exists"] is False and r["free"] and not new.exists()  # free space of the folder it'd be made in
    r = client.post("/api/setup/folder", json={"path": str(new), "create": True}).json()
    assert r["exists"] and r["created"] and new.is_dir()
    assert client.post("/api/setup/folder", json={"path": "relative"}).status_code == 400
