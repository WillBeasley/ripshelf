import type { Job, JobState, RipProgress, ScanClock } from './api-types';

// Binary units labelled GB, as MakeMKV prints them.
export function gb(bytes: number | null | undefined, digits = 1): string {
	if (bytes == null) return '–';
	return `${(bytes / 1024 ** 3).toFixed(digits)} GB`;
}

export function size(bytes: number | null | undefined): string {
	if (bytes == null) return '–';
	if (bytes >= 1024 ** 4) return `${(bytes / 1024 ** 4).toFixed(2)} TB`;
	if (bytes >= 1024 ** 3) return gb(bytes);
	return `${Math.round(bytes / 1024 ** 2)} MB`;
}

export function gbPerMin(bytesPerS: number | null | undefined): string {
	if (!bytesPerS) return '–';
	return `${((bytesPerS * 60) / 1024 ** 3).toFixed(2)} GB/min`;
}

// A multiple, as a drive's speed is given ("6.1×", "12×").
export function times(x: number | null | undefined): string {
	if (!x) return '–';
	return `${x < 10 ? x.toFixed(1) : x.toFixed(0)}×`;
}

/** How fast a rip or transcode goes: the drive's × (a multiple of the disc's 1× rate) and
 * frames a second, or times real time when the frame rate isn't known. GB/min when neither
 * is known, and in the tooltip. */
export function speed(p: Pick<RipProgress, 'bytes_per_s' | 'read_x' | 'realtime_x' | 'fps'>): { text: string; title: string } {
	const frames = p.fps ? `${Math.round(p.fps)} fps` : p.realtime_x ? `${times(p.realtime_x)} real time` : '';
	const text = [p.read_x ? times(p.read_x) : '', frames].filter(Boolean).join(' · ');
	const title = [
		p.read_x && `Drive reading at ${times(p.read_x)} (multiples of the disc's 1× speed)`,
		(p.fps || p.realtime_x) &&
			[p.fps && `${Math.round(p.fps)} frames a second`, p.realtime_x && `${times(p.realtime_x)} real time`].filter(Boolean).join(', '),
		p.bytes_per_s && gbPerMin(p.bytes_per_s)
	].filter(Boolean).join('\n');
	return { text: text || gbPerMin(p.bytes_per_s), title };
}

export function duration(s: number | null | undefined): string {
	if (s == null) return '–';
	const h = Math.floor(s / 3600);
	const m = Math.floor((s % 3600) / 60);
	const sec = Math.floor(s % 60);
	return h ? `${h}:${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}` : `${m}:${String(sec).padStart(2, '0')}`;
}

export function eta(s: number | null | undefined): string {
	if (s == null || !isFinite(s)) return '–';
	if (s < 60) return '< 1 min';
	const m = Math.round(s / 60);
	return m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min`;
}

export function percent(f: number | null | undefined): string {
	return `${Math.floor((f ?? 0) * 100)}%`;
}

export function when(iso: string | null | undefined): string {
	if (!iso) return '–';
	const d = new Date(iso);
	const today = new Date();
	const time = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
	if (d.toDateString() === today.toDateString()) return time;
	return `${d.toLocaleDateString([], { day: 'numeric', month: 'short' })} ${time}`;
}

// How long ago, roughly: "just now", "40 s ago", "3 min ago", "2 h ago", "5 days ago".
export function ago(s: number | null | undefined): string {
	if (s == null || !isFinite(s)) return 'never';
	if (s < 3) return 'just now';
	if (s < 60) return `${Math.floor(s)} s ago`;
	if (s < 3600) return `${Math.floor(s / 60)} min ago`;
	if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
	const d = Math.floor(s / 86400);
	return `${d} day${d === 1 ? '' : 's'} ago`;
}

// How long something has been up: "45 min", "3 h 20 min", "6 days".
export function uptime(s: number | null | undefined): string {
	if (s == null || !isFinite(s) || s < 0) return 'unknown';
	if (s < 3600) return `${Math.max(1, Math.floor(s / 60))} min`;
	if (s < 86400) return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
	const d = Math.floor(s / 86400);
	return `${d} day${d === 1 ? '' : 's'}`;
}

export const STATE_LABEL: Record<JobState, string> = {
	detected: 'Detected',
	scanning: 'Scanning',
	identifying: 'Identifying',
	review: 'Needs review',
	clash: 'Already in library',
	checking: 'Ejected to check',
	ripping: 'Ripping',
	transcoding: 'Transcoding',
	finalising: 'Finalising',
	done: 'Done',
	failed: 'Problem',
	cancelled: 'Cancelled'
};

export function jobTitle(job: Job): string {
	if (job.identity) return job.identity.year ? `${job.identity.title} (${job.identity.year})` : job.identity.title;
	return job.disc.name ?? job.disc.label ?? `Job ${job.id}`;
}

export function kindLabel(kind: string | null | undefined): string {
	return { dvd: 'DVD', bluray: 'Blu-ray', uhd: 'UHD Blu-ray', other: 'Disc' }[kind ?? ''] ?? 'Disc';
}

// The confirmed identity, else the best guess (TV show, or top film candidate), else the label.
export function guessTitle(job: Job): string {
	if (job.identity) return jobTitle(job);
	const show = job.tv?.show;
	if (show) return show.year ? `${show.name} (${show.year})` : show.name;
	const best = job.candidates.find((c) => !c.excluded);
	if (best) return best.year ? `${best.title} (${best.year})` : best.title;
	return jobTitle(job);
}

const PROVIDERS: Record<string, string> = {
	thediscdb: 'TheDiscDB',
	tmdb: 'TMDB',
	tvdb: 'TheTVDB',
	tvmaze: 'TVmaze',
	omdb: 'OMDb'
};

// "via TMDB · OMDb", the metadata providers that found a candidate.
export function via(providers: string[] | null | undefined): string {
	return providers?.length ? `via ${providers.map((p) => PROVIDERS[p] ?? p).join(' · ')}` : '';
}

/** What a transcode ran on, by ripshelf's encoder name. */
export const ENCODER_NAMES: Record<string, string> = {
	qsv: 'GPU, Quick Sync',
	vaapi: 'GPU, VAAPI',
	nvenc: 'GPU, NVENC',
	x265: 'x265'
};

/** How long a MakeMKV scan has before it's stopped (seconds, at ``nowMs``), and which limit
 * stops it: ``quiet`` (it said nothing for too long; the clock restarts when it reports) or
 * ``total`` (its overall limit). */
export function scanTimeLeft(clock: ScanClock, nowMs: number): { left: number; by: 'quiet' | 'total' } {
	const since = Date.parse(clock.last_output_at ?? clock.started_at);
	const quiet = clock.quiet_s + clock.extended_s - (nowMs - since) / 1000;
	const total = clock.max_s + clock.extended_s - (nowMs - Date.parse(clock.started_at)) / 1000;
	return quiet <= total ? { left: Math.max(0, quiet), by: 'quiet' } : { left: Math.max(0, total), by: 'total' };
}
