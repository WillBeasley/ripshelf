<script lang="ts">
	// Settings: The version, the commit it was built from and whether it's the newest release,
	// and credit to the data sources in use.
	import { live } from '#lib/live.svelte.ts';
	import type { SettingsForm } from '../form.svelte.ts';

	let { form }: { form: SettingsForm } = $props();
	const f = $derived(form.f);
	const view = $derived(form.view!);
	const REPO = 'https://github.com/WillBeasley/ripshelf';
	const commit = $derived(live.status?.commit ?? null);
	const release = $derived(live.status?.release);

	// Data sources in use, as saved: ticked in a list with their keys set. TMDB's key is used for
	// every TV disc and every poster, whatever the lists say. Their terms ask for credit.
	const inUse = $derived.by(() => {
		const used = new Set<string>();
		for (const rows of Object.values(view.metadata_providers ?? {}))
			for (const r of rows ?? []) if (r.enabled && form.providerInfo[r.name]?.configured) used.add(r.name);
		if (view.tmdb_api_key_set) used.add('tmdb');
		return used;
	});
</script>

<section class="card stack setting" id="setting-about">
<h2>About</h2>
<p class="small muted version">
	ripshelf {live.status?.version ?? ''}{#if commit}
		{' · '}<a class="mono" href="{REPO}/commit/{commit}" target="_blank" rel="noopener" title="Built from commit {commit}"
			>{commit.slice(0, 7)}</a
		>{/if}
	{#if release?.state === 'latest'}
		<a class="chip ok" href={release.url} target="_blank" rel="noopener" title="The newest release">latest</a>
	{:else if release?.state === 'update'}
		<a class="chip warn" href={release.url} target="_blank" rel="noopener" title="Release notes for {release.latest}"
			>update available: v{release.latest}</a
		>
	{:else if release?.state === 'ahead'}
		<span class="chip" title="Newer than the newest release, v{release.latest}">dev build</span>
	{/if}{#if live.status?.makemkv_version}
		{` · MakeMKV ${live.status.makemkv_version}`}{/if}
</p>
{#if inUse.has('tmdb')}
	<p class="small">
		<a href="https://www.themoviedb.org" target="_blank" rel="noopener"><img class="tmdb" src="/credits/tmdb.svg" alt="TMDB" /></a>
		This product uses the TMDB API but is not endorsed or certified by TMDB.
	</p>
{/if}
{#if inUse.has('tvdb')}
	<p class="small">
		Metadata provided by <a href="https://thetvdb.com" target="_blank" rel="noopener">TheTVDB</a>. Please consider
		adding missing information or <a href="https://thetvdb.com/subscribe" target="_blank" rel="noopener">subscribing</a>.
	</p>
{/if}
{#if inUse.has('tvmaze')}
	<p class="small">TV data from <a href="https://www.tvmaze.com" target="_blank" rel="noopener">TVmaze</a>, licensed CC BY-SA 4.0.</p>
{/if}
{#if inUse.has('omdb')}
	<p class="small">Film data from <a href="https://www.omdbapi.com" target="_blank" rel="noopener">OMDb</a>, licensed CC BY-NC 4.0.</p>
{/if}
{#if inUse.has('thediscdb')}
	<p class="small">Disc contents from <a href="https://thediscdb.com" target="_blank" rel="noopener">TheDiscDB</a>.</p>
{/if}
<p class="small muted">
	Not affiliated with MakeMKV or any of these services. The software ripshelf includes and its licences are
	listed in THIRD-PARTY-NOTICES.md.
</p>
</section>

<style>
	p {
		margin: 0;
	}
	.version a.mono {
		color: inherit;
	}
	.version .chip {
		text-transform: none;
		letter-spacing: 0;
		margin-left: 4px;
		text-decoration: none;
	}
	.chip.ok {
		background: var(--ok-bg);
		color: var(--ok);
		border-color: transparent;
	}
	.chip.warn {
		background: var(--warn-bg);
		color: var(--warn);
		border-color: transparent;
	}
	.tmdb {
		height: 10px;
		width: auto;
		margin-right: 6px;
		vertical-align: baseline;
	}
</style>
