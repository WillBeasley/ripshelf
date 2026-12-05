"""A disc already ripped by a job still waiting on it gets no second job, unless asked for."""

from __future__ import annotations

import asyncio

import pytest

from ripshelf.models import JobState, RipState

from .conftest import until

PM = "/dev/fake-sr1"


@pytest.mark.slow
async def test_an_already_ripped_disc_back_in_gets_no_new_job_until_asked(harness):
    async with harness(PM) as h:  # no TMDB key, so the film waits for review
        job = await h.wait_job(lambda j: j.state == JobState.review and j.rip.state == RipState.done,
                               timeout=60)
        d = next(d for d in h.m.drives.values() if d.hw.device == PM)
        # Out and back in: as a person might, or a drive that read as empty for a moment.
        if PM in h.backend.present:
            await h.m.eject(d.hw.id)
        await h.insert(PM)
        await until(lambda: h.m.drive_view(d).same_disc_as == job.id, what="the drive to say whose disc it is")
        await asyncio.sleep(1)  # a few polls
        assert [j.id for j in h.db.list_jobs()] == [job.id], "no second scan and rip"
        assert any("Same disc back" in e.message and "already ripped" in e.message for e in h.db.events(job.id))
        assert h.job(job.id).state == JobState.review

        # "Rip this disc again" on the drive card: a fresh job, on purpose.
        again = await h.m.rescan_drive(d.hw.id)
        assert again.id != job.id and h.m.drive_view(d).same_disc_as is None
        await h.wait_job(lambda j: j.id == again.id and j.rip.state != RipState.pending, timeout=60)
        assert h.job(job.id).state == JobState.review, "the first job is left as it was"

        # Taking the disc out forgets it.
        await h.m.cancel(again.id)
        await h.m.eject(d.hw.id)
        await until(lambda: d.status != "disc", what="the drive to be empty")
        assert h.m.drive_view(d).same_disc_as is None


async def test_a_different_disc_still_gets_its_own_job(harness):
    async with harness(PM) as h:
        job = await h.wait_job(lambda j: j.state == JobState.review and j.rip.state == RipState.done,
                               timeout=60)
        d = next(d for d in h.m.drives.values() if d.hw.device == PM)
        if PM in h.backend.present:
            await h.m.eject(d.hw.id)
        await h.insert(PM, label="SEAGULL_MANOR")
        await until(lambda: len(h.db.list_jobs()) == 2, what="a job for the other disc")
        assert h.m.drive_view(d).same_disc_as is None and h.job(job.id).state == JobState.review
