import { API, DEAN, dialog, expect, signIn, test } from './helpers.js';

let copy = 0;
/** Upload a list (the stand-in OCR engine always reads the same five rows) and open its batch. */
async function upload(page, request, event = /Cloud Computing Workshop/) {
  const file = await (await request.get(`${API}/e2e/list.pdf?copy=${++copy}`)).body();
  await page.goto('/dean/ocr');
  const select = page.getByLabel('Event record');
  await select.selectOption({ label: await select.locator('option', { hasText: event }).innerText() });
  await page.locator('input[type=file]').first().setInputFiles({ name: `list-${copy}.pdf`, mimeType: 'application/pdf', buffer: file });
  await page.getByRole('button', { name: 'Upload and start OCR' }).click();
  await page.locator('#ocr-records').waitFor({ timeout: 20_000 });
  await expect(records(page)).toHaveCount(5);
}
const records = (page) => page.locator('#ocr-records li').filter({ hasText: /#\d+ · p1/ });      // one card per record at this width
const statusFilter = (page) => page.locator('#ocr-records select').first();

test('bulk buttons never use rows of the previous filter while a new one loads', async ({ page, request }) => {
  await signIn(page, DEAN);
  await upload(page, request);
  let release;
  const held = new Promise((r) => { release = r; });
  await page.route(/\/records\?validation_status=EXCEPTION/, async (route) => { await held; await route.continue(); });
  await statusFilter(page).selectOption('EXCEPTION');
  const bulk = page.getByRole('button', { name: /^Reject all/ });
  await expect(records(page).filter({ hasText: 'Neha Patil' })).toHaveCount(0);      // hidden at once
  if (await bulk.count()) await expect(bulk).toBeDisabled();
  release();
  await expect(bulk).toBeEnabled();
  await expect(records(page)).toHaveCount(3);
  await bulk.click();
  await expect(dialog(page).getByRole('heading')).toHaveText('Reject 3 record(s)?');
  await dialog(page).getByRole('button', { name: 'Cancel' }).click();
});

test('review a list one by one, commit it, and find the award in the ledger', async ({ page, request }) => {
  await signIn(page, DEAN);
  await upload(page, request);
  await page.getByRole('button', { name: /^Confirm all ready/ }).click();
  await dialog(page).getByRole('button', { name: /^Confirm/ }).click();
  await expect(page.getByText(/2 record\(s\) confirmed/).first()).toBeVisible();

  await statusFilter(page).selectOption('EXCEPTION');
  await expect(records(page)).toHaveCount(3);
  await page.getByRole('button', { name: /Review one by one/ }).click();
  const panel = page.getByRole('dialog');
  await expect(panel.locator('figure img').first()).toBeVisible();                   // the scanned row
  await panel.getByRole('button', { name: 'Yes, it is 1RV22EC008' }).click();         // read as IRV22EC008
  await expect(panel.getByText('Karthik Bhat').first()).toBeVisible();
  await panel.getByRole('button', { name: /^Yes/ }).click();                          // right, only low confidence
  await expect(panel.getByText('Sanjay K').first()).toBeVisible();
  await panel.getByRole('button', { name: 'Reject' }).click();
  await dialog(page).getByRole('combobox').selectOption({ label: 'Not a registered student' }).catch(() => {});
  await dialog(page).getByRole('button', { name: /^Reject/ }).click();
  await expect(dialog(page)).toHaveCount(0);
  await page.keyboard.press('Escape');

  await page.getByRole('button', { name: /^Commit/ }).first().click();
  await dialog(page).getByRole('button', { name: 'Commit awards' }).click();
  await expect(page.getByText('Committed', { exact: true }).filter({ visible: true }).first()).toBeVisible();
  await page.goto('/dean/students?usn=1RV22EC008');
  await expect(page.getByRole('dialog').getByText('Cloud Computing Workshop').first()).toBeVisible();
});
