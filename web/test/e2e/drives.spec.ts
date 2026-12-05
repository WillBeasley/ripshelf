import { expect, test } from "@playwright/test";

test("a scan that hangs is shown as a problem, and the disc can be ejected and put back", async ({
  page,
}) => {
  await page.goto("/");
  const drive = page
    .locator("article.drive")
    .filter({ hasText: "/dev/fake-sr3" });
  await expect(
    drive.getByText("MakeMKV stopped responding while scanning"),
  ).toBeVisible();
  await expect(drive.getByRole("button", { name: "Retry scan" })).toBeVisible();

  await drive.getByRole("button", { name: "Eject", exact: true }).click();
  const disc = drive.getByRole("button", { name: /PAPER_KITES/ });
  await expect(disc).toBeHidden();
  await expect(drive.getByText("The tray is open")).toBeVisible();
  // Closing it shows on the card until the drive says what's in it.
  await drive.getByRole("button", { name: "Close tray" }).click();
  await expect(drive.getByRole("status")).toHaveText(
    /Closing the tray…|Reading the disc…/,
  );
  await expect(drive.getByRole("button", { name: "Closing…" })).toBeDisabled();
  await expect(drive.getByText("No disc")).toBeVisible();
  await expect(drive.getByRole("status")).toBeHidden();
  await drive.getByRole("button", { name: "Eject", exact: true }).click();
  await expect(drive.getByText("The tray is open")).toBeVisible();
  await drive.getByRole("button", { name: "Insert disc (fake)" }).click();
  await expect(disc).toBeVisible();
  await expect(
    drive.getByText("MakeMKV stopped responding while scanning"),
  ).toBeVisible();
});

test("a scan can be given longer while it runs", async ({ page }) => {
  await page.goto("/");
  const drive = page
    .locator("article.drive")
    .filter({ hasText: "/dev/fake-sr3" });
  await drive.getByRole("button", { name: "Retry scan" }).click();
  // The backend stops a scan after 5 s of silence, so give it longer straight away.
  await drive.getByRole("button", { name: "+5 min" }).click();
  await expect(drive.getByText("given 5 min more")).toBeVisible();
  await expect(drive.getByText(/Stops in .* if it stays quiet/)).toBeVisible();
  await page.waitForTimeout(6_000);
  await expect(
    drive.getByText("MakeMKV stopped responding while scanning"),
  ).toBeHidden();
  await drive.getByRole("button", { name: "Cancel" }).click();
  await expect(drive.getByRole("button", { name: "+5 min" })).toBeHidden();
});

test("a film found with full confidence is ripped and filed without review", async ({
  page,
}) => {
  await page.goto("/finished");
  await expect(
    page.getByRole("button", { name: /^The Brass Heron \(2024\) Done/ }),
  ).toBeVisible({ timeout: 30_000 });
});

test("a disc already ripped and put back in gets no new job, but can be ripped again", async ({
  page,
}) => {
  await page.goto("/");
  const drive = page
    .locator("article.drive")
    .filter({ hasText: "/dev/fake-sr0" });
  // The TV disc waits for review once ripped; take it out and put it back.
  await expect(drive.getByRole("link", { name: "Needs review →" })).toBeVisible(
    { timeout: 30_000 },
  );
  await expect
    .poll(
      async () => {
        const jobs = await (await page.request.get("/api/jobs")).json();
        return jobs.some(
          (j: { drive_id: string; rip: { state: string } }) =>
            j.drive_id === "fake-ghc0n" && j.rip.state === "done",
        );
      },
      { timeout: 30_000 },
    )
    .toBe(true);
  // Ejected once ripped (auto eject), so the tray is open.
  await expect(drive.getByRole("button", { name: "Close tray" })).toBeVisible();
  await drive.getByRole("button", { name: "Insert disc (fake)" }).click();
  await expect(
    drive.getByText(
      /This disc is already ripped \(job \d+\), so it\s+wasn't ripped again/,
    ),
  ).toBeVisible();
  await expect(
    drive.getByRole("button", { name: "Rip this disc again" }),
  ).toBeVisible();
  // Still the one job, waiting for review (Rip this disc again is covered by tests/test_same_disc.py,
  // and would leave a second review card for the review tests).
  await expect(
    drive.getByRole("link", { name: "Needs review →" }),
  ).toBeVisible();
});
