import { describe, expect, it } from 'vitest';
import type { Candidate, Job, ScanClock } from '#lib/api-types.ts';
import { ago, duration, eta, gb, gbPerMin, guessTitle, jobTitle, kindLabel, percent, scanTimeLeft, size, speed, times, uptime, via } from '#lib/format.ts';

// Just the parts of a job these read.
function job(over: Partial<Job> = {}): Job {
	return { id: 7, identity: null, candidates: [], tv: null, disc: { name: null, label: null }, ...over } as unknown as Job;
}

const film = (title: string, year: number | null, excluded = false) => ({ title, year, excluded }) as Candidate;

describe('sizes', () => {
	it('labels binary units GB, as MakeMKV does', () => {
		expect(gb(58.2 * 1024 ** 3)).toBe('58.2 GB');
		expect(gb(3.6 * 1024 ** 3, 2)).toBe('3.60 GB');
		expect(gb(null)).toBe('–');
	});

	it('picks MB, GB or TB', () => {
		expect(size(700 * 1024 ** 2)).toBe('700 MB');
		expect(size(4 * 1024 ** 3)).toBe('4.0 GB');
		expect(size(1.5 * 1024 ** 4)).toBe('1.50 TB');
		expect(size(undefined)).toBe('–');
	});

	it('gives a read speed per minute', () => {
		expect(gbPerMin(1024 ** 3 / 60)).toBe('1.00 GB/min');
		expect(gbPerMin(0)).toBe('–');
	});
});

describe('rip speed', () => {
	const none = { bytes_per_s: null, read_x: null, realtime_x: null, fps: null };

	it('gives a drive speed as a multiple, one decimal below 10×', () => {
		expect(times(6.14)).toBe('6.1×');
		expect(times(12.4)).toBe('12×');
		expect(times(null)).toBe('–');
	});

	it("shows the drive's × and frames a second, with GB/min in the tooltip", () => {
		const s = speed({ bytes_per_s: 1024 ** 3 / 60, read_x: 6.14, realtime_x: 5.9, fps: 141.6 });
		expect(s.text).toBe('6.1× · 142 fps');
		expect(s.title).toContain("Drive reading at 6.1×");
		expect(s.title).toContain('142 frames a second, 5.9× real time');
		expect(s.title).toContain('1.00 GB/min');
	});

	it('gives times real time when the frame rate is unknown', () => {
		expect(speed({ ...none, bytes_per_s: 1e6, read_x: 4.2, realtime_x: 3.95 }).text).toBe('4.2× · 4.0× real time');
		// A transcode has no drive.
		expect(speed({ ...none, realtime_x: 2.5, fps: 60 }).text).toBe('60 fps');
	});

	it('falls back to GB/min, then a dash', () => {
		expect(speed({ ...none, bytes_per_s: 1024 ** 3 / 60 }).text).toBe('1.00 GB/min');
		expect(speed(none)).toEqual({ text: '–', title: '' });
	});
});

describe('times', () => {
	it('shows hours only when there are some', () => {
		expect(duration(6101)).toBe('1:41:41');
		expect(duration(425)).toBe('7:05');
		expect(duration(0)).toBe('0:00');
		expect(duration(null)).toBe('–');
	});

	it('rounds a time left to minutes', () => {
		expect(eta(30)).toBe('< 1 min');
		expect(eta(14 * 60 + 20)).toBe('14 min');
		expect(eta(95 * 60)).toBe('1 h 35 min');
		expect(eta(Infinity)).toBe('–');
	});

	it('says how long ago a worker was heard from', () => {
		expect(ago(1.2)).toBe('just now');
		expect(ago(42.9)).toBe('42 s ago');
		expect(ago(185)).toBe('3 min ago');
		expect(ago(7300)).toBe('2 h ago');
		expect(ago(86400)).toBe('1 day ago');
		expect(ago(null)).toBe('never');
	});

	it('says how long a machine has been up', () => {
		expect(uptime(20)).toBe('1 min');
		expect(uptime(3 * 3600 + 20 * 60)).toBe('3 h 20 min');
		expect(uptime(6 * 86400 + 5)).toBe('6 days');
		expect(uptime(null)).toBe('unknown');
	});

	it('never rounds a percentage up to 100', () => {
		expect(percent(0.999)).toBe('99%');
		expect(percent(null)).toBe('0%');
	});
});

describe('titles', () => {
	it('names a job by its identity, then the disc', () => {
		expect(jobTitle(job({ identity: film('Moonlit Orchard', 2004) }))).toBe('Moonlit Orchard (2004)');
		expect(jobTitle(job({ identity: film('Moonlit Orchard', null) }))).toBe('Moonlit Orchard');
		expect(jobTitle(job({ disc: { name: 'The Brass Heron', label: 'THE_BRASS_HERON' } as Job['disc'] }))).toBe(
			'The Brass Heron'
		);
		expect(jobTitle(job({ disc: { name: null, label: 'THE_BRASS_HERON' } as Job['disc'] }))).toBe('THE_BRASS_HERON');
		expect(jobTitle(job())).toBe('Job 7');
	});

	it('guesses the show, then the best film not ruled out', () => {
		const tv = { show: { name: 'Pippa & Goose', year: 2011 } } as Job['tv'];
		expect(guessTitle(job({ tv }))).toBe('Pippa & Goose (2011)');
		const candidates = [film('Captain Comet', 1999, true), film('Seagull Manor', 2015)];
		expect(guessTitle(job({ candidates }))).toBe('Seagull Manor (2015)');
		expect(guessTitle(job({ identity: film('Moonlit Orchard', 2004), candidates }))).toBe('Moonlit Orchard (2004)');
		expect(guessTitle(job({ candidates: [film('Captain Comet', 1999, true)] }))).toBe('Job 7');
	});

	it('names disc kinds and providers', () => {
		expect(kindLabel('uhd')).toBe('UHD Blu-ray');
		expect(kindLabel(null)).toBe('Disc');
		expect(via(['tmdb', 'omdb', 'someday'])).toBe('via TMDB · OMDb · someday');
		expect(via([])).toBe('');
	});
});

describe('scan time left', () => {
	const start = Date.parse('2026-11-17T20:00:00Z');
	const clock = (over: Partial<ScanClock> = {}): ScanClock => ({
		started_at: '2026-11-17T20:00:00Z',
		quiet_s: 300,
		max_s: 7200,
		extended_s: 0,
		last_output_at: null,
		...over
	});

	it('counts down the quiet limit from MakeMKV\'s last word', () => {
		expect(scanTimeLeft(clock(), start + 60_000)).toEqual({ left: 240, by: 'quiet' });
		const spoke = clock({ last_output_at: '2026-11-17T20:10:00Z' });
		expect(scanTimeLeft(spoke, start + 11 * 60_000)).toEqual({ left: 240, by: 'quiet' });
	});

	it('adds the time given by hand', () => {
		expect(scanTimeLeft(clock({ extended_s: 900 }), start + 60_000)).toEqual({ left: 1140, by: 'quiet' });
	});

	it('is cut short by the overall limit', () => {
		const late = clock({ last_output_at: '2026-11-17T21:58:00Z' });
		expect(scanTimeLeft(late, start + 118 * 60_000)).toEqual({ left: 120, by: 'total' });
		expect(scanTimeLeft(late, start + 125 * 60_000).left).toBe(0);
	});
});
