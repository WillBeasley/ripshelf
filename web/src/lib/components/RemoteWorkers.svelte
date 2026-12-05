<script lang="ts">
	import type { NewRemoteWorker, RemoteWorkers } from '#lib/api-types.ts';
	import { api } from '#lib/api.ts';
	import { Action } from '#lib/actions.svelte.ts';
	import { when } from '#lib/format.ts';
	import WorkerCard from './WorkerCard.svelte';

	// Every few seconds while the page can be seen, for each worker's load and last heartbeat.
	// Drives and jobs come from the live stream already, so this is no second stream (a browser
	// allows only six connections to a server, across its tabs). A hidden tab stops asking.
	const POLL_MS = 5000;

	const act = new Action();
	let list = $state<RemoteWorkers | null>(null);
	let name = $state('');
	let controllerUrl = $state('');
	let created = $state<NewRemoteWorker | null>(null);
	let copied = $state(false);
	let fetchedAt = $state(Date.now());
	let now = $state(Date.now());
	let pollError = $state<string | null>(null);

	async function load() {
		const r = await act.run(() => api.remoteWorkers());
		if (r) {
			list = r;
			fetchedAt = Date.now();
		}
	}

	// A background refresh: doesn't make the buttons busy, or replace an error they showed.
	async function poll() {
		try {
			list = await api.remoteWorkers();
			fetchedAt = Date.now();
			pollError = null;
		} catch (e) {
			pollError = e instanceof Error ? e.message : String(e);
		}
	}

	$effect(() => {
		load();
		let pollTimer: ReturnType<typeof setInterval> | null = null;
		let tickTimer: ReturnType<typeof setInterval> | null = null;
		const follow = () => {
			if (pollTimer) clearInterval(pollTimer);
			if (tickTimer) clearInterval(tickTimer);
			pollTimer = tickTimer = null;
			if (document.hidden) return;
			poll();
			pollTimer = setInterval(poll, POLL_MS);
			tickTimer = setInterval(() => (now = Date.now()), 1000);
		};
		follow();
		document.addEventListener('visibilitychange', follow);
		return () => {
			document.removeEventListener('visibilitychange', follow);
			if (pollTimer) clearInterval(pollTimer);
			if (tickTimer) clearInterval(tickTimer);
		};
	});

	// Seconds since a worker was last heard from, counting on between fetches.
	function seen(s: number | null | undefined): number | null {
		return s == null ? null : s + Math.max(0, now - fetchedAt) / 1000;
	}
	const nowS = $derived(now / 1000);

	async function add(e: SubmitEvent) {
		e.preventDefault();
		copied = false;
		const r = await act.run(() =>
			api.addRemoteWorker({ name: name.trim(), controller_url: controllerUrl.trim() || null })
		);
		if (r) {
			created = r;
			name = '';
			await load();
		}
	}

	async function revoke(id: number, label: string) {
		if (!confirm(`Revoke the token of ${label}? The worker is refused from then on.`)) return;
		await act.run(() => api.revokeRemoteWorker(id));
		if (created?.worker.id === id) created = null;
		await load();
	}

	async function copy() {
		if (!created) return;
		try {
			await navigator.clipboard.writeText(created.compose);
			copied = true;
		} catch {
			act.error = 'Copying needs https or localhost, so select the text and copy it instead';
		}
	}
</script>

<section class="card stack">
	<div class="spread">
		<h2>Machines</h2>
		<span class="chip" title="Added and revoked with their own buttons, not with Save">Saved straight away</span>
	</div>
	<p class="small muted">
		A worker runs MakeMKV on another machine's drives (docs/workers.md). Each gets its own token. The
		MakeMKV key, private data and firmware dumps are fetched from here when it connects. Without
		https (a reverse proxy, or a VPN such as WireGuard or Tailscale) they cross the network unencrypted.
	</p>

	{#if list}
		{#if pollError}<p class="small error-text">Couldn't refresh: {pollError}</p>{/if}
		<div class="machines">
			{#if list.this_machine}
				<WorkerCard w={list.this_machine} name="This machine" seen={0} {nowS} />
			{/if}
			{#each list.workers as w (w.id)}
				<WorkerCard w={w.live} name={w.name} workerId={w.worker_id} seen={seen(w.live?.seen_ago_s)} {nowS}>
					{#snippet meta()}
						added {when(w.created_at)} · token last used {w.last_seen_at ? when(w.last_seen_at) : 'never'}
					{/snippet}
					{#snippet actions()}
						<button type="button" onclick={() => revoke(w.id, w.name)} disabled={act.busy}>Revoke</button>
					{/snippet}
				</WorkerCard>
			{/each}
			{#each list.shared as w (w.worker_id)}
				<WorkerCard {w} name={w.name} workerId={w.worker_id} seen={seen(w.seen_ago_s)} {nowS}>
					{#snippet meta()}on the shared token{/snippet}
				</WorkerCard>
			{/each}
		</div>
		{#if !list.workers.length && !list.shared.length}
			<p class="small muted">No remote workers added yet.</p>
		{/if}
		{#if list.shared_token}
			<p class="small muted">
				A shared token (RIPSHELF_WORKER_TOKEN or the token file) is set too, and works for any worker,
				such as the per-drive workers on this host. For workers on other machines, prefer one token each.
			</p>
		{/if}
	{/if}

	<form class="stack" onsubmit={add}>
		<label class="field">Name <input bind:value={name} placeholder="Den PC" maxlength="60" required /></label>
		<label class="field">
			Controller address, as the worker reaches it (optional)
			<input bind:value={controllerUrl} placeholder="defaults to the public URL setting, else this page's address" />
		</label>
		<div class="row">
			<button type="submit" disabled={act.busy || !name.trim()}>Add remote worker</button>
			{#if act.error}<span class="small error-text">{act.error}</span>{/if}
		</div>
	</form>

	{#if created}
		<div class="stack new">
			<p class="small">
				<strong>Token for {created.worker.name}, shown only now:</strong>
				<span class="mono">{created.token}</span>
			</p>
			<p class="small muted">
				Save this as <span class="mono">compose.yaml</span> on the worker, change the lines marked
				&lt;--, then <span class="mono">docker compose up -d</span>.
			</p>
			<pre class="mono">{created.compose}</pre>
			<div class="row">
				<button type="button" onclick={copy}>Copy</button>
				<button type="button" onclick={() => (created = null)}>Done</button>
				{#if copied}<span class="small muted">Copied</span>{/if}
			</div>
		</div>
	{/if}
</section>

<style>
	p {
		margin: 0;
	}
	p .mono {
		overflow-wrap: anywhere;
	}
	.chip {
		white-space: nowrap;
	}
	pre {
		margin: 0;
		padding: 10px;
		background: var(--surface-2);
		border: 1px solid var(--border);
		border-radius: 6px;
		overflow-x: auto;
		white-space: pre;
		max-width: 100%;
	}
	.machines {
		display: flex;
		flex-direction: column;
		gap: 10px;
		min-width: 0;
	}
	.new {
		border-top: 1px solid var(--border);
		padding-top: 10px;
		min-width: 0;
	}
</style>
