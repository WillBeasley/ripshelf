"""Whether this ripshelf is the newest release, from GitHub's public API.

Asked at most every CHECK_EVERY_S (and RETRY_S after a failure), with the answer kept in
a small file in the data folder, so a restart doesn't ask again. Offline, rate limited or
anything unexpected is "unknown": logged once, never raised.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx

from . import __version__
from .buildinfo import REPO_URL
from .models import ReleaseStatus

log = logging.getLogger(__name__)

API = "https://api.github.com/repos/WillBeasley/ripshelf"
CHECK_EVERY_S = 12 * 3600
RETRY_S = 3600
# A check older than this (offline for a week) no longer says anything.
STALE_S = 7 * 86400
TIMEOUT_S = 5

_SEMVER = re.compile(r"v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?")


def parse(version: str) -> tuple[int, int, int, tuple[str, ...] | None] | None:
    """(major, minor, patch, pre-release identifiers or None), or None if not semver."""
    m = _SEMVER.fullmatch(version.strip())
    if not m:
        return None
    pre = tuple(m[4].split(".")) if m[4] else None
    return int(m[1]), int(m[2]), int(m[3]), pre


def _pre_key(pre: tuple[str, ...] | None):
    # A release ranks above its pre-releases; numeric identifiers below text ones, and
    # compared as numbers; a longer list above its own prefix (semver 11).
    if pre is None:
        return (1,)
    return (0, tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre))


def sort_key(version: str):
    p = parse(version)
    if p is None:
        raise ValueError(f"not a version: {version!r}")
    return p[:3], _pre_key(p[3])


def compare(a: str, b: str) -> int:
    """-1, 0 or 1 as version a is older than, the same as or newer than b."""
    ka, kb = sort_key(a), sort_key(b)
    return (ka > kb) - (ka < kb)


@dataclass
class Latest:
    tag: str  # "v0.9.0"
    url: str  # its release page
    sha: str | None  # the commit tagged, if the tag list had it
    checked_at: float


def state(version: str, commit: str | None, latest: Latest | None, now: float | None = None) -> ReleaseStatus:
    """How ``version`` (built from ``commit``) stands against the newest release."""
    now = time.time() if now is None else now
    if latest is None or now - latest.checked_at > STALE_S or parse(version) is None or parse(latest.tag) is None:
        return ReleaseStatus(state="unknown")
    seen = ReleaseStatus(state="latest", latest=latest.tag.removeprefix("v"), url=latest.url,
                         checked_at=latest.checked_at)
    c = compare(version, latest.tag)
    if c < 0:
        seen.state = "update"
    elif c > 0 or (commit and latest.sha and not latest.sha.lower().startswith(commit.lower())):
        # A newer version, or the same one from another commit (main since the release).
        seen.state = "ahead"
    return seen


class ReleaseChecker:
    def __init__(self, cache_file: Path, version: str = __version__):
        self.cache_file = cache_file
        self.version = version
        self.latest = self._load()
        self._failed_at: float | None = None
        self._failures = 0

    def _load(self) -> Latest | None:
        try:
            d = json.loads(self.cache_file.read_text(encoding="utf-8"))
            latest = Latest(tag=str(d["tag"]), url=str(d["url"]), sha=d.get("sha"), checked_at=float(d["checked_at"]))
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError) as e:
            log.debug("ignoring %s: %s", self.cache_file, e)
            return None
        return latest if parse(latest.tag) else None

    def _save(self) -> None:
        try:
            tmp = self.cache_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(asdict(self.latest)), encoding="utf-8")
            tmp.replace(self.cache_file)
        except OSError as e:
            log.debug("could not save %s: %s", self.cache_file, e)

    def due(self, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        if self._failed_at is not None and now - self._failed_at < RETRY_S:
            return False
        return self.latest is None or now - self.latest.checked_at >= CHECK_EVERY_S

    def status(self, commit: str | None) -> ReleaseStatus:
        return state(self.version, commit, self.latest)

    async def refresh(self, client: httpx.AsyncClient | None = None) -> bool:
        """Ask GitHub now. True if the newest release (or its commit) changed."""
        try:
            latest = await self._fetch(client)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            self._failed_at = time.time()
            self._failures += 1
            # Once per run of failures; offline machines would otherwise log it twice a day.
            (log.info if self._failures == 1 else log.debug)(
                "could not check GitHub for a newer ripshelf: %s", e or type(e).__name__)
            return False
        self._failed_at, self._failures = None, 0
        before = self.latest
        self.latest = latest
        self._save()
        changed = before is None or (before.tag, before.sha) != (latest.tag, latest.sha)
        if changed:
            log.info("newest ripshelf release is %s (this is %s)", latest.tag, self.version)
        return changed

    async def _fetch(self, client: httpx.AsyncClient | None) -> Latest:
        own = client is None
        client = client or httpx.AsyncClient(timeout=TIMEOUT_S, follow_redirects=True)
        headers = {"Accept": "application/vnd.github+json", "User-Agent": f"ripshelf/{self.version}"}
        try:
            r = await client.get(f"{API}/tags", params={"per_page": 100}, headers=headers)
            r.raise_for_status()
            shas = {t["name"]: t["commit"]["sha"] for t in r.json()}
            r = await client.get(f"{API}/releases/latest", headers=headers)
            if r.status_code == 404:  # no releases published, only tags
                tags = [n for n in shas if (p := parse(n)) and p[3] is None]
                if not tags:
                    raise ValueError("no releases or version tags")
                tag = max(tags, key=sort_key)
                url = f"{REPO_URL}/releases/tag/{tag}"
            else:
                r.raise_for_status()
                d = r.json()
                tag, url = str(d["tag_name"]), str(d.get("html_url") or f"{REPO_URL}/releases/tag/{d['tag_name']}")
                if parse(tag) is None:
                    raise ValueError(f"the newest release's tag isn't a version: {tag!r}")
        finally:
            if own:
                await client.aclose()
        return Latest(tag=tag, url=url, sha=shas.get(tag), checked_at=time.time())
