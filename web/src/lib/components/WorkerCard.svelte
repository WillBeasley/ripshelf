<script lang="ts">
	// One machine on Settings → Workers: this one, or a worker, as it is now. Its drives and
	// their jobs come from the live state (the /api/events stream); the rest from the
	// worker's own heartbeats, which the page fetches every few seconds.
	import type { Snippet } from 'svelte';
	import type { Drive, Job, WorkerLive } from '../api-types';
	import { ago, guessTitle, size, uptime } from '../format';
	import { isAfterDrive, live } from '../live.svelte';
	import { openJob } from '../nav';
	import Progress from './Progress.svelte';
	import StatePill from './StatePill.svelte';

	let {
		w,
		name,
		workerId,
		seen,
		nowS,
		meta,
		actions
	}: {
		w: WorkerLive | null;
		name: string;
		workerId?: string;
		seen: number | null; // seconds since it was last heard from, now
		nowS: number; // the time now (Unix seconds), for uptime
		meta?: Snippet;
		actions?: Snippet;
	} = $props();

	const ENCODER: Record<string, string> = {
		qsv: 'Quick Sync',
		vaapi: 'VAAPI',
		nvenc: 'NVENC',
		amf: 'AMD AMF',
		x265: 'x265 (CPU)'
	};
	const STATE = {
		online: { text: 'Online', tone: 'ok', hint: '' },
		late: { text: 'Late', tone: 'warn', hint: 'No heartbeat for a while. If it stays quiet for 45 s, its runs fail' },
		offline: { text: 'Offline', tone: 'bad', hint: 'Stopped sending heartbeats, so its drives get no jobs' }
	} as const;

	const state = $derived(w ? STATE[w.state] : { text: 'Not connected', tone: 'idle', hint: '' });
	const h = $derived(w?.host);
	const unknown = 'unknown';
	const controllerVersion = $derived(live.status?.version ?? null);
	const versionDiffers = $derived(!!h?.version && !!controllerVersion && h.version !== controllerVersion);
	const memUsed = $derived(
		h?.memory_total && h.memory_available != null ? 1 - h.memory_available / h.memory_total : null
	);
	const scratchUsed = $derived(h?.scratch_total && h.scratch_free != null ? 1 - h.scratch_free / h.scratch_total : null);
	// CPU busy, else the load average for each core (a rough stand-in on a first look).
	const cpu = $derived(
		h?.cpu_percent != null
			? h.cpu_percent / 100
			: h?.load_1m != null && h.cpu_count
				? Math.min(1, h.load_1m / h.cpu_count)
				: null
	);

	type DriveRow = { id: string; drive: Drive | null; job: Job | null };
	const drives = $derived<DriveRow[]>(
		(w?.drives ?? []).map((id) => {
			const drive = live.drives.find((d) => d.id === id) ?? null;
			const job = drive ? live.jobFor(drive) : null;
			// As on the drive's card: a finished job only while its disc is still in, and one
			// that has left the drive (transcoding, copying) not at all.
			const current =
				job && !isAfterDrive(job) && (drive?.status === 'disc' || !['done', 'failed', 'cancelled'].includes(job.state))
					? job
					: null;
			return { id, drive, job: current };
		})
	);
	// Only the controller transcodes, so its card lists what is transcoding or copying.
	const after = $derived(w?.this_machine ? live.afterDriveJobs : []);

	function pct(f: number | null): string {
		return f == null ? unknown : `${Math.round(f * 100)}%`;
	}
</script>

<article class="worker stack" class:off={!w || w.state === 'offline'} data-worker={workerId ?? w?.worker_id}>
	<div class="spread head">
		<div class="who">
			<strong>{name}</strong>
			{#if workerId && workerId !== name}<span class="small muted mono">{workerId}</span>{/if}
			<span class="pill {state.tone}" title={state.hint || undefined}>{state.text}</span>
			{#if w && !w.this_machine}
				<span class="small muted" title="By the controller's clock">seen {ago(seen)}</span>
			{/if}
		</div>
		{#if actions}{@render actions()}{/if}
	</div>
	{#if meta}<div class="small muted">{@render meta()}</div>{/if}

	{#if w}
		<div class="facts small">
			<span><span class="muted">Host</span> {h?.hostname ?? unknown}</span>
			<span><span class="muted">OS</span> {h?.os ?? unknown}</span>
			<span>
				<span class="muted">ripshelf</span>
				{h?.version ?? unknown}{#if versionDiffers}<span class="warn-text" title="This machine runs {controllerVersion}">
						· not {controllerVersion}</span
					>{/if}
			</span>
			<span><span class="muted">MakeMKV</span> {w.makemkv_version ?? (w.drives.length ? 'not seen yet' : unknown)}</span>
			<span><span class="muted">Up</span> {h?.started_at ? uptime(nowS - h.started_at) : unknown}</span>
		</div>

		<div class="meters small">
			<div>
				<span class="muted">CPU</span>
				<span>{pct(cpu)}</span>
				{#if h?.cpu_count || h?.load_1m != null}
					<span class="muted">{[h?.cpu_count && `${h.cpu_count} cores`, h?.load_1m != null && `load ${h.load_1m.toFixed(2)}`]
							.filter(Boolean)
							.join(' · ')}</span
					>
				{/if}
				<div class="bar"><div style:width={pct(cpu ?? 0)}></div></div>
			</div>
			<div>
				<span class="muted">Memory</span>
				<span
					>{#if h?.memory_total}{size(h.memory_total - (h.memory_available ?? 0))} of {size(h.memory_total)}{:else}{unknown}{/if}</span
				>
				<div class="bar"><div style:width={pct(memUsed ?? 0)}></div></div>
			</div>
			<div>
				<span class="muted">{w.this_machine ? 'Scratch' : 'Rip scratch'}</span>
				<span>{#if h?.scratch_total}{size(h.scratch_free)} free of {size(h.scratch_total)}{:else}{unknown}{/if}</span>
				<div class="bar" class:low={scratchUsed != null && scratchUsed > 0.9}>
					<div style:width={pct(scratchUsed ?? 0)}></div>
				</div>
			</div>
		</div>

		<div class="chips">
			{#if w.rips}<span class="chip ok">Rips</span>{:else if !w.drives.length}<span class="chip">No drives</span>{/if}
			{#if w.transcodes}<span class="chip ok">Transcodes</span>{/if}
			{#each w.encoders as e (e)}<span class="chip" title="Video encoder found here">{ENCODER[e] ?? e}</span>{/each}
			{#if w.this_machine && !w.encoders.length}
				<span class="chip muted" title="Settings → Transcoding checks this machine's GPUs">Encoders not checked yet</span>
			{/if}
			{#if !w.this_machine && w.shared_scratch}<span class="chip" title="Rips are written straight to this machine's scratch">Shared scratch</span>{/if}
			{#if w.makemkv_eula_pending}<span class="chip warn">MakeMKV licence not accepted</span>{/if}
		</div>

		{#each w.device_problems as p (p)}<p class="small error-text">{p}</p>{/each}

		{#if drives.length}
			<ul class="drives">
				{#each drives as d (d.id)}
					{@const progress = d.job ? live.progressFor(d.job) : null}
					<li>
						<div class="spread">
							<div class="small">
								<strong>{d.drive?.display_name || d.id}</strong>
								<span class="muted mono">{d.drive?.device ?? ''}</span>
								{#if d.drive && !d.drive.enabled}<span class="muted"> · disabled</span>{/if}
							</div>
							{#if d.job && !['done', 'cancelled'].includes(d.job.state)}
								<StatePill state={d.job.state} />
							{:else if d.drive}
								<StatePill drive={d.drive.status} />
							{/if}
						</div>
						{#if d.job}
							<button type="button" class="link small" onclick={() => openJob(d.job!.id)}>{guessTitle(d.job)}</button>
							{#if progress && d.job.rip.state === 'running'}<Progress {progress} compact />{/if}
						{:else if d.drive?.status === 'disc'}
							<span class="small muted">Disc {d.drive.disc_label || 'with no label'}</span>
						{/if}
					</li>
				{/each}
			</ul>
		{/if}

		{#if after.length}
			<ul class="drives">
				{#each after as job (job.id)}
					{@const progress = live.progressFor(job)}
					<li>
						<div class="spread">
							<button type="button" class="link small" onclick={() => openJob(job.id)}>{guessTitle(job)}</button>
							<StatePill state={job.state} />
						</div>
						{#if progress}<Progress {progress} compact />{:else if job.step}<span class="small muted">{job.step.label}</span>{/if}
					</li>
				{/each}
			</ul>
		{/if}
	{:else}
		<p class="small muted">
			Hasn't connected since ripshelf started here. Once it does, its drives, load and versions show here.
		</p>
	{/if}
</article>

<style>
	.worker {
		border: 1px solid var(--border);
		border-radius: 8px;
		padding: 10px 12px;
		min-width: 0;
	}
	.worker.off {
		opacity: 0.8;
	}
	.head {
		align-items: flex-start;
	}
	.who {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 4px 8px;
		min-width: 0;
	}
	.facts {
		display: flex;
		flex-wrap: wrap;
		gap: 2px 16px;
	}
	.facts > span {
		overflow-wrap: anywhere;
	}
	.meters {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
		gap: 8px 16px;
	}
	.meters > div {
		display: flex;
		flex-wrap: wrap;
		gap: 0 6px;
		align-items: baseline;
	}
	.bar {
		flex-basis: 100%;
		height: 4px;
		border-radius: 2px;
		background: var(--surface-2);
		overflow: hidden;
		margin-top: 3px;
	}
	.bar > div {
		height: 100%;
		background: var(--accent, var(--info));
	}
	.bar.low > div {
		background: var(--bad);
	}
	.chips {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
	}
	.chips:empty {
		display: none;
	}
	.chip.ok {
		color: var(--ok);
	}
	.chip.warn,
	.warn-text {
		color: var(--warn);
	}
	.chip.muted {
		color: var(--muted);
	}
	.drives {
		list-style: none;
		margin: 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 8px;
	}
	.drives li {
		border-top: 1px solid var(--border);
		padding-top: 8px;
		display: flex;
		flex-direction: column;
		gap: 4px;
		min-width: 0;
	}
	.drives .link {
		align-self: flex-start;
		text-align: left;
	}
	.pill {
		font-size: 0.75rem;
		font-weight: 600;
		padding: 2px 8px;
		border-radius: 999px;
		background: var(--surface-2);
		color: var(--muted);
	}
	.pill.ok {
		background: var(--ok-bg);
		color: var(--ok);
	}
	.pill.warn {
		background: var(--warn-bg);
		color: var(--warn);
	}
	.pill.bad {
		background: var(--bad-bg);
		color: var(--bad);
	}
	p {
		margin: 0;
	}
</style>
