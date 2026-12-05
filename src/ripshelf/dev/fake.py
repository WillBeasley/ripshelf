"""Simulated drives for UI development and tests (RIPSHELF_FAKE_HARDWARE=1).

Each fake drive replays a real MakeMKV scan log (tests/fixtures);
``fake_makemkvcon`` plays the matching rip with synthetic progress.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from .. import discfs
from ..hw.drives import DiscIdentity, DriveHw
from ..models import Capability, DriveStatus

FIXTURES = Path(os.environ.get("RIPSHELF_FAKE_FIXTURES", Path(__file__).parents[3] / "tests" / "fixtures"))


def roomy_disks() -> None:
    """Every disk has at least 1 TiB free (RIPSHELF_FAKE_ROOMY_DISK=1). The fake discs claim
    titles of up to 60 GB, so the scratch check before a rip would refuse them on a small
    disk, such as a CI runner's, though the fake rips write next to nothing."""
    real = shutil.disk_usage

    def roomy(path):
        u = real(path)
        free = max(u.free, 2**40)
        return type(u)(max(u.total, u.used + free), u.used, free)

    shutil.disk_usage = roomy


@dataclass
class FakeDisc:
    label: str
    fixture: str | None  # None means the scan never finishes (tests the scan timeout)
    size: int
    bdmt: str | None = None


DRIVES = {
    "/dev/fake-sr2": (
        DriveHw(id="fake-pioneer", device="/dev/fake-sr2", sg_device="/dev/fake-sg7", vendor="PIONEER",
                model="BD-RW  BDR-S11JX", revision="1.53", serial=None,
                capabilities=[Capability.dvd, Capability.bluray, Capability.uhd], port="fake:2"),
        FakeDisc("THE_BRASS_HERON", "scan-uhd-brass-heron.log", 84_505_309_184, bdmt="The Brass Heron"),
    ),
    "/dev/fake-sr1": (
        DriveHw(id="fake-ihas122", device="/dev/fake-sr1", sg_device="/dev/fake-sg6", vendor="ATAPI",
                model="iHAS122", revision="ZL0E", serial=None, capabilities=[Capability.dvd], port="fake:1"),
        FakeDisc("MOONLIT_ORCHARD", "scan-dvd-moonlit-orchard.log", 3_892_871_168),
    ),
    "/dev/fake-sr0": (
        DriveHw(id="fake-ghc0n", device="/dev/fake-sr0", sg_device="/dev/fake-sg5", vendor="HL-DT-ST",
                model="DVD-RAM GHC0N", revision="MA00", serial=None, capabilities=[Capability.dvd],
                port="fake:0"),
        FakeDisc("PIPPA_&_GOOSE_KITE_TRAM", "scan-dvd-pippa-goose.log", 4_000_000_000),
    ),
    "/dev/fake-sr3": (
        DriveHw(id="fake-ggc-h20n", device="/dev/fake-sr3", sg_device="/dev/fake-sg1", vendor="HL-DT-ST",
                model="BDDVDRW GGC-H20N", revision="1.01", serial=None,
                capabilities=[Capability.dvd, Capability.bluray], port="fake:3"),
        FakeDisc("PAPER_KITES", None, 45_000_000_000),
    ),
}


class FakeDrives:
    """With ``trays`` (RIPSHELF_FAKE_TRAYS=1), the trays move as real ones do: Eject leaves the
    tray open, closing it takes ``tray_s`` seconds, and the drive then reads ("not ready") for
    ``tray_s`` more. Without it, an ejected drive is just empty."""

    def __init__(self, present: set[str] | None = None, trays: bool | None = None, tray_s: float = 1.5):
        self.present = set(DRIVES) if present is None else present
        self.swapped: dict[str, str] = {}  # device -> label of a different disc put in
        self.audio_cds: set[str] = set()  # devices with a music CD put in
        self.trays = os.environ.get("RIPSHELF_FAKE_TRAYS") == "1" if trays is None else trays
        self.tray_s = tray_s
        self.open: set[str] = set()  # devices with the tray open
        self.reading_until: dict[str, float] = {}  # device -> when a just-closed drive is ready

    def discover(self, uhd_models: list[str]) -> list[DriveHw]:
        return [hw for hw, _ in DRIVES.values()]

    def status(self, device: str) -> DriveStatus:
        if device in self.open:
            return DriveStatus.tray_open
        if time.monotonic() < self.reading_until.get(device, 0.0):
            return DriveStatus.not_ready
        return DriveStatus.disc if device in self.present else DriveStatus.empty

    def eject(self, device: str) -> None:
        self.present.discard(device)
        if self.trays:
            self.open.add(device)

    def close_tray(self, device: str) -> None:
        # Without trays, a fake tray is never open, and an ejected fake drive is just empty.
        if device in self.open:
            time.sleep(self.tray_s)  # called in a thread, as the real ioctl is, which returns once shut
            self.open.discard(device)
            self.reading_until[device] = time.monotonic() + self.tray_s

    def insert(self, device: str, label: str | None = None, audio_cd: bool = False) -> None:
        """Put the drive's disc back in, or (with ``label``) a different disc, or a music CD. With
        trays, an open tray is shut behind it, and the drive reads for a moment."""
        self.present.add(device)
        if device in self.open:
            self.open.discard(device)
            self.reading_until[device] = time.monotonic() + self.tray_s
        if audio_cd:
            self.audio_cds.add(device)
        else:
            self.audio_cds.discard(device)
        if label:
            self.swapped[device] = label
        else:
            self.swapped.pop(device, None)

    async def disc_identity(self, device: str) -> DiscIdentity:
        disc = DRIVES[device][1]
        label = self.swapped.get(device, disc.label)
        if device in self.audio_cds:  # no filesystem, so blkid finds nothing
            return DiscIdentity(label=None, uuid=None, fs_type=None, fs_version=None, size_bytes=700_000_000,
                                audio_cd=True)
        uuid = hashlib.sha1(label.encode()).hexdigest()[:16]
        return DiscIdentity(label=label, uuid=uuid, fs_type="udf", fs_version="2.50", size_bytes=disc.size)

    async def extract_structure(self, device: str, out_dir: Path) -> list[str]:
        await asyncio.sleep(0.5)
        disc = DRIVES[device][1]
        files: dict[str, bytes] = {}
        if disc.bdmt:
            files["BDMV/index.bdmv"] = b"INDX0300" + disc.label.encode()
            files["AACS/Unit_Key_RO.inf"] = b"AACS" + disc.label.encode()  # gives the disc an AACS Disc ID
            files["BDMV/META/DL/bdmt_eng.xml"] = (
                '<?xml version="1.0"?><disclib><di:discinfo xmlns:di="urn:BDA:bdmv;discinfo">'
                f"<di:title><di:name>{disc.bdmt}</di:name></di:title></di:discinfo></disclib>"
            ).encode()
        else:
            files["VIDEO_TS/VIDEO_TS.IFO"] = (b"DVDVIDEO-VMG" + disc.label.encode()).ljust(256, b"\0")
        for rel, data in files.items():
            p = out_dir / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        # The video files' sizes, as a real read lists them (TheDiscDB's content hash).
        video = "BDMV/STREAM/0000{}.m2ts" if disc.bdmt else "VIDEO_TS/VTS_01_{}.VOB"
        seed = sum(disc.label.encode())
        (out_dir / discfs.SIZES).write_text("".join(f"{video.format(i)}\t{(seed + i) * 1048576}\n"
                                                    for i in range(1, 4)))
        return sorted(files)
