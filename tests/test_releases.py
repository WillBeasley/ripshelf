"""The build's commit, and whether it's the newest release (GitHub is mocked with respx)."""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import time
from pathlib import Path

import httpx
import pytest
import respx

from ripshelf import buildinfo, releases
from ripshelf.dev.fake import FakeDrives
from ripshelf.releases import Latest, ReleaseChecker, compare, state

TAGS = f"{releases.API}/tags"
LATEST = f"{releases.API}/releases/latest"
SHA_090 = "a" * 40
SHA_080 = "b" * 40


# --- versions -------------------------------------------------------------------------


@pytest.mark.parametrize("older, newer", [
    ("0.9.0", "0.10.0"),  # numbers, not text
    ("0.9.9", "1.0.0"),
    ("v0.9.0", "0.9.1"),
    ("1.0.0-rc.1", "1.0.0"),  # a release ranks above its pre-releases
    ("1.0.0-alpha", "1.0.0-alpha.1"),
    ("1.0.0-alpha.1", "1.0.0-alpha.beta"),  # numeric identifiers below text ones
    ("1.0.0-rc.2", "1.0.0-rc.10"),
    ("1.0.0-beta", "1.0.0-rc.1"),
])
def test_compare(older, newer):
    assert compare(older, newer) == -1
    assert compare(newer, older) == 1


def test_compare_same_and_build_metadata():
    assert compare("v1.2.3", "1.2.3") == 0
    assert compare("1.2.3+build.5", "1.2.3") == 0


@pytest.mark.parametrize("bad", ["", "1.2", "latest", "v1.2.3.4", "1.2.x"])
def test_not_a_version(bad):
    assert releases.parse(bad) is None
    with pytest.raises(ValueError):
        compare(bad, "1.0.0")


# --- the state shown ------------------------------------------------------------------


def latest(tag="v0.9.0", sha=SHA_090, at=None):
    return Latest(tag=tag, url=f"https://github.com/WillBeasley/ripshelf/releases/tag/{tag}", sha=sha,
                  checked_at=time.time() if at is None else at)


def test_update_available():
    st = state("0.8.0", SHA_080, latest())
    assert (st.state, st.latest) == ("update", "0.9.0")
    assert st.url.endswith("/releases/tag/v0.9.0")


def test_latest_from_the_tagged_commit_short_or_long():
    assert state("0.9.0", SHA_090, latest()).state == "latest"
    assert state("0.9.0", SHA_090[:7], latest()).state == "latest"
    assert state("0.9.0", None, latest()).state == "latest"  # commit unknown: the version decides
    assert state("0.9.0", SHA_080, latest(sha=None)).state == "latest"  # the tag's commit unknown


def test_ahead_newer_version_or_later_commit():
    assert state("0.10.0", SHA_080, latest()).state == "ahead"
    assert state("0.10.0-rc.1", None, latest()).state == "ahead"
    # main since the release, not yet bumped
    st = state("0.9.0", SHA_080, latest())
    assert (st.state, st.latest) == ("ahead", "0.9.0")


def test_unknown():
    assert state("0.9.0", SHA_090, None).state == "unknown"
    assert state("dev", SHA_090, latest()).state == "unknown"
    stale = latest(at=time.time() - releases.STALE_S - 60)
    assert state("0.8.0", SHA_080, stale).state == "unknown"


# --- asking GitHub --------------------------------------------------------------------


def tags(*names_shas):
    return httpx.Response(200, json=[{"name": n, "commit": {"sha": s}} for n, s in names_shas])


@respx.mock
async def test_refresh_reads_the_newest_release_and_keeps_it(tmp_path):
    respx.get(TAGS).mock(return_value=tags(("v0.9.0", SHA_090), ("v0.8.0", SHA_080)))
    respx.get(LATEST).mock(return_value=httpx.Response(200, json={
        "tag_name": "v0.9.0", "html_url": "https://github.com/WillBeasley/ripshelf/releases/tag/v0.9.0"}))
    c = ReleaseChecker(tmp_path / "release-check.json", version="0.8.0")
    assert c.due()
    async with httpx.AsyncClient() as client:
        assert await c.refresh(client) is True
        assert await c.refresh(client) is False  # nothing new
    assert (c.latest.tag, c.latest.sha) == ("v0.9.0", SHA_090)
    assert not c.due()
    assert c.status(SHA_080).state == "update"
    # A restart reads the file and doesn't ask again.
    again = ReleaseChecker(tmp_path / "release-check.json", version="0.8.0")
    assert again.latest == c.latest and not again.due()
    assert again.due(now=time.time() + releases.CHECK_EVERY_S + 1)


@respx.mock
async def test_no_releases_falls_back_to_the_highest_version_tag(tmp_path):
    respx.get(TAGS).mock(return_value=tags(("v0.10.0-rc.1", "c" * 40), ("v0.9.0", SHA_090),
                                           ("v0.10.0", "d" * 40), ("backup-old", "e" * 40), ("v0.8.0", SHA_080)))
    respx.get(LATEST).mock(return_value=httpx.Response(404, json={"message": "Not Found"}))
    c = ReleaseChecker(tmp_path / "r.json", version="0.10.0")
    async with httpx.AsyncClient() as client:
        assert await c.refresh(client)
    assert (c.latest.tag, c.latest.sha) == ("v0.10.0", "d" * 40)
    assert c.latest.url == "https://github.com/WillBeasley/ripshelf/releases/tag/v0.10.0"
    assert c.status("d" * 40).state == "latest"


@respx.mock
async def test_rate_limited_is_unknown(tmp_path):
    respx.get(TAGS).mock(return_value=httpx.Response(403, json={"message": "API rate limit exceeded"}))
    c = ReleaseChecker(tmp_path / "r.json", version="0.9.0")
    async with httpx.AsyncClient() as client:
        assert await c.refresh(client) is False
    assert c.status(SHA_090).state == "unknown"
    assert not (tmp_path / "r.json").exists()


@respx.mock
async def test_a_release_tag_that_is_not_a_version_is_unknown(tmp_path):
    respx.get(TAGS).mock(return_value=tags(("nightly", SHA_090)))
    respx.get(LATEST).mock(return_value=httpx.Response(200, json={"tag_name": "nightly"}))
    c = ReleaseChecker(tmp_path / "r.json", version="0.9.0")
    async with httpx.AsyncClient() as client:
        assert await c.refresh(client) is False
    assert c.latest is None


async def test_offline_logs_once_then_waits_before_asking_again(tmp_path, caplog):
    c = ReleaseChecker(tmp_path / "r.json", version="0.9.0")
    with caplog.at_level(logging.DEBUG, logger="ripshelf.releases"):
        assert await c.refresh() is False  # conftest: no network in tests
        assert await c.refresh() is False
    infos = [r for r in caplog.records if r.levelno >= logging.INFO]
    assert len(infos) == 1 and "could not check GitHub" in infos[0].getMessage()
    assert c.status(None).state == "unknown"
    assert not c.due()
    assert c.due(now=time.time() + releases.RETRY_S + 1)


async def test_offline_keeps_the_last_answer(tmp_path):
    c = ReleaseChecker(tmp_path / "r.json", version="0.8.0")
    c.latest = latest(at=time.time() - releases.CHECK_EVERY_S - 60)
    assert c.due()
    assert await c.refresh() is False
    assert c.status(SHA_080).state == "update"


@pytest.mark.parametrize("text", ["not json", "[]", '{"tag": "v1.0.0"}', '{"tag": "x", "url": "u", "checked_at": 1}'])
def test_a_bad_cache_file_is_ignored(tmp_path, text):
    (tmp_path / "r.json").write_text(text)
    c = ReleaseChecker(tmp_path / "r.json", version="0.9.0")
    assert c.latest is None and c.due()


# --- the manager and the API ----------------------------------------------------------


def write_cache(data_dir: Path, tag="v99.0.0"):
    (data_dir / "release-check.json").write_text(json.dumps({
        "tag": tag, "url": f"https://github.com/WillBeasley/ripshelf/releases/tag/{tag}", "sha": None,
        "checked_at": time.time()}))


def test_status_shows_the_commit_and_release(settings, monkeypatch):
    from fastapi.testclient import TestClient

    from ripshelf.main import create_app

    monkeypatch.setenv("RIPSHELF_GIT_COMMIT", SHA_090)
    buildinfo.commit.cache_clear()
    write_cache(settings.data_dir)
    try:
        with TestClient(create_app(settings, backend=FakeDrives(present=set()))) as client:
            st = client.get("/api/status").json()
            assert st["commit"] == SHA_090
            assert st["release"]["state"] == "update" and st["release"]["latest"] == "99.0.0"
            assert st["release"]["url"].endswith("/releases/tag/v99.0.0")
            # Turned off, nothing is claimed.
            client.put("/api/settings", json={"update_check": False}).raise_for_status()
            assert client.get("/api/status").json()["release"] == {
                "state": "unknown", "latest": None, "url": None, "checked_at": None}
    finally:
        buildinfo.commit.cache_clear()


def test_status_without_a_check(settings, monkeypatch):
    from fastapi.testclient import TestClient

    from ripshelf.main import create_app

    with TestClient(create_app(settings, backend=FakeDrives(present=set()))) as client:
        assert client.get("/api/status").json()["release"]["state"] == "unknown"


# --- the commit -----------------------------------------------------------------------


@pytest.fixture
def fresh_commit(monkeypatch):
    monkeypatch.delenv("RIPSHELF_GIT_COMMIT", raising=False)
    monkeypatch.delenv("RIPSHELF_GIT_SHA", raising=False)
    buildinfo.commit.cache_clear()
    yield
    buildinfo.commit.cache_clear()


def test_commit_from_the_image(fresh_commit, monkeypatch):
    monkeypatch.setenv("RIPSHELF_GIT_COMMIT", f" {SHA_090.upper()}\n")
    assert buildinfo.commit() == SHA_090
    assert buildinfo.short(buildinfo.commit()) == "aaaaaaa"


def test_a_bad_commit_from_the_image_is_unknown(fresh_commit, monkeypatch):
    monkeypatch.setenv("RIPSHELF_GIT_COMMIT", "not-a-sha")
    assert buildinfo.commit() is None


def test_no_git_is_unknown(fresh_commit, monkeypatch):
    def missing(*a, **kw):
        raise FileNotFoundError("git")

    monkeypatch.setattr(subprocess, "run", missing)
    assert buildinfo.commit() is None


def test_git_hanging_is_unknown(fresh_commit, monkeypatch):
    def hang(*a, **kw):
        raise subprocess.TimeoutExpired("git", buildinfo.GIT_TIMEOUT_S)

    monkeypatch.setattr(subprocess, "run", hang)
    assert buildinfo.commit() is None


needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
                           *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@needs_git
def test_commit_from_a_checkout(tmp_path):
    pkg = tmp_path / "src" / "ripshelf"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "x")
    assert buildinfo.git_commit(pkg) == git(tmp_path, "rev-parse", "HEAD")


@needs_git
def test_installed_inside_another_checkout_is_unknown(tmp_path):
    # Installed in a venv that sits in some other repository: that repository's HEAD isn't ours.
    pkg = tmp_path / "venv" / "lib" / "site-packages" / "ripshelf"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "x")
    assert buildinfo.git_commit(pkg) is None


def test_not_a_checkout_is_unknown(tmp_path):
    assert buildinfo.git_commit(tmp_path) is None
