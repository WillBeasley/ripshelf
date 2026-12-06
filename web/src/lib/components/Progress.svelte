<script lang="ts">
	import type { RipProgress } from '../api-types';
	import { eta, gb, percent, speed } from '../format';

	let { progress, compact = false }: { progress: RipProgress; compact?: boolean } = $props();
	const rate = $derived(speed(progress));
	const going = $derived(progress.fraction < 1 && (progress.read_x || progress.fps || progress.realtime_x));
</script>

<div class="progress">
	<div class="spread small">
		<span>{progress.phase}</span>
		<span class="end">
			{#if compact && going}<span class="muted" title={rate.title}>{rate.text}</span>{/if}
			<strong>{percent(progress.fraction)}</strong>
		</span>
	</div>
	<div
		class="track"
		role="progressbar"
		aria-valuemin="0"
		aria-valuemax="100"
		aria-valuenow={Math.floor(progress.fraction * 100)}
	>
		<div class="bar" style:width="{Math.min(100, progress.fraction * 100)}%"></div>
	</div>
	{#if !compact}
		<div class="facts small muted">
			<span>{gb(progress.bytes_done)} / {gb(progress.bytes_total)}</span>
			<span title={rate.title}>{rate.text}</span>
			<span>ETA {eta(progress.eta_s)}</span>
		</div>
	{/if}
</div>

<style>
	.progress {
		display: flex;
		flex-direction: column;
		gap: 5px;
	}
	.track {
		height: 8px;
		border-radius: 999px;
		background: var(--track);
		overflow: hidden;
	}
	.bar {
		height: 100%;
		background: var(--accent);
		border-radius: 999px;
		transition: width 0.6s ease;
	}
	.end {
		display: flex;
		gap: 8px;
		font-variant-numeric: tabular-nums;
	}
	.facts {
		display: flex;
		justify-content: space-between;
		gap: 8px;
		font-variant-numeric: tabular-nums;
	}
</style>
