import { expect, test } from '@playwright/test';

test('a changed setting is saved and kept', async ({ page }) => {
	await page.goto('/settings/identify');
	const searxng = page.locator('#setting-searxng_url').getByRole('textbox');
	await expect(searxng).toHaveValue('');

	await searxng.fill('http://searxng.local:8080');
	const bar = page.getByRole('region', { name: 'Save changes' });
	await bar.getByRole('button', { name: 'Save' }).click();
	await expect(bar.getByText('Saved')).toBeVisible();

	await page.reload();
	await expect(searxng).toHaveValue('http://searxng.local:8080');
});

test('discarding puts a setting back as saved', async ({ page }) => {
	await page.goto('/settings/identify');
	const searxng = page.locator('#setting-searxng_url').getByRole('textbox');
	const saved = await searxng.inputValue();
	await searxng.fill('http://elsewhere.local');
	await page.getByRole('region', { name: 'Save changes' }).getByRole('button', { name: 'Discard' }).click();
	await expect(searxng).toHaveValue(saved);
});

test('settings search opens the section a setting is on', async ({ page }) => {
	await page.goto('/settings/system');
	await page.getByPlaceholder('Search settings').fill('searxng');
	await page.getByRole('option', { name: /SearXNG/ }).first().click();
	await expect(page).toHaveURL(/\/settings\/identify/);
	await expect(page.locator('#setting-searxng_url')).toBeInViewport();
});

test('about links the commit and a newer release', async ({ page }) => {
	await page.goto('/settings/system');
	const about = page.locator('#setting-about');
	await expect(about.getByRole('link', { name: '0123456', exact: true })).toHaveAttribute(
		'href',
		'https://github.com/WillBeasley/ripshelf/commit/0123456789abcdef0123456789abcdef01234567'
	);
	await expect(about.getByRole('link', { name: 'update available: v99.0.0' })).toHaveAttribute(
		'href',
		'https://github.com/WillBeasley/ripshelf/releases/tag/v99.0.0'
	);
	await expect(page.locator('#setting-update_check').getByRole('checkbox')).toBeChecked();
});

test('workers shows this machine and a remote worker as they are now', async ({ page, request }) => {
	const added = await request.post('/api/remote-workers', { data: { name: 'Lighthouse PC' } });
	expect(added.ok()).toBeTruthy();
	await page.goto('/settings/workers');
	const me = page.locator('article[data-worker="controller"]');
	await expect(me.getByText('Online')).toBeVisible();
	await expect(me.getByText(/^Host /)).not.toContainText('unknown');
	// Its drives come from the live state, by name.
	await expect(me.locator('.drives li').first()).toBeVisible();
	const remote = page.locator('article[data-worker="lighthouse-pc"]');
	await expect(remote.getByText('Not connected')).toBeVisible();
	await expect(remote.getByRole('button', { name: 'Revoke' })).toBeVisible();
});
