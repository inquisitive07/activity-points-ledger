import { choose, DEAN, dialog, expect, HOD, LEAD, noSampleLogins, PASSWORD, signIn, signOut, STUDENT, test } from './helpers.js';

const KARTHIK = '1RV23EI419';
const PAGES = {
  [STUDENT]: ['/student', '/student/events', '/student/claims', '/student/vault', '/password'],
  [LEAD]: ['/club', '/club/events', '/club/queue'],
  [HOD]: ['/hod'],
  [DEAN]: ['/dean', '/dean/ocr', '/dean/claims', '/dean/students', '/dean/events', '/dean/clubs', '/dean/accounts', '/dean/audit'],
};

test('sample logins stay behind a button, and fill in the form', async ({ page }) => {
  await page.goto('/login');
  const button = page.getByRole('button', { name: 'Sample logins' });
  await expect(button).toBeVisible();
  await expect(page.getByText('Made-up Student')).toHaveCount(0);
  await button.click();
  await page.getByRole('dialog').getByRole('button', { name: /Made-up Student/ }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.getByLabel('Email, USN or admission number')).toHaveValue(STUDENT);
  await expect(page.getByLabel('Password', { exact: true })).toHaveValue(PASSWORD);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await page.waitForURL('**/student');
});

test('there is no sample logins button without the list, or with the real data', async ({ page }) => {
  await noSampleLogins(page);
  await page.goto('/login');
  await page.waitForLoadState('networkidle');
  await expect(page.getByRole('button', { name: 'Sample logins' })).toHaveCount(0);
  await page.unroute('**/src/dev/sample-logins.local.json');
  await page.route('**/health', (route) => route.fulfill({ json: { status: 'ok', environment: 'real' } }));
  await page.reload();
  await page.waitForLoadState('networkidle');
  await expect(page.getByRole('button', { name: 'Sample logins' })).toHaveCount(0);
});

test('wrong passwords are refused', async ({ page }) => {
  await page.goto('/login');
  await page.getByLabel('Email, USN or admission number').fill(DEAN);
  await page.getByLabel('Password', { exact: true }).fill('wrong password');
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByRole('alert')).toBeVisible();
  await expect(page).toHaveURL(/login/);
});

for (const [who, paths] of Object.entries(PAGES)) {
  test(`${who}: every page opens`, async ({ page }) => {
    await signIn(page, who);
    for (const path of paths) {
      await page.goto(path);
      await expect(page.locator('h1')).toBeVisible();
      await page.waitForLoadState('networkidle');
      await expect(page.getByText('Could not load this page')).toHaveCount(0);
      await expect(page.getByText(/demo/i)).toHaveCount(0);
      expect(new URL(page.url()).pathname).toBe(path);
    }
    if (who !== DEAN) {
      await page.goto('/dean/accounts');                       // another role's page leads home
      await expect(page).toHaveURL(new RegExp(`${paths[0]}$`));
    }
    await signOut(page);
  });
}

test('a claim goes from the student to the club, the Dean and the ledger', async ({ page }) => {
  const reason = 'I took part in the workshop';
  await signIn(page, KARTHIK);
  await page.goto('/student/claims');
  await page.getByRole('combobox', { name: /^Event/ }).selectOption({ label: await page.locator('option', { hasText: 'RoboWars 2026' }).first().innerText() });
  await page.getByLabel(/^Claimed points/).fill('10');
  await page.getByLabel(/^Reason/).fill(reason);
  await page.getByRole('button', { name: 'Submit request' }).click();
  await expect(page.getByText('It was sent to the club for verification')).toBeVisible();
  await signOut(page);

  await signIn(page, LEAD);
  await page.goto('/club/queue');
  await page.getByRole('row', { name: /Karthik Bhat/ }).getByRole('button', { name: /^Review/ }).click();
  await expect(page.getByRole('dialog').getByText(reason)).toBeVisible();
  await page.getByRole('button', { name: 'Verify and forward' }).click();
  await dialog(page).getByRole('button', { name: /^Verify/ }).click();
  await expect(page.getByText(/verified and forwarded to the Dean/).first()).toBeVisible();
  await signOut(page);

  await signIn(page, DEAN);
  await page.goto('/dean/claims');
  await page.getByRole('row', { name: /Karthik Bhat.*RoboWars/ }).getByRole('button').first().click();
  await page.getByRole('dialog').getByRole('button', { name: 'Approve and create award' }).click();
  await dialog(page).getByRole('button', { name: 'Approve and create award' }).click();
  await expect(dialog(page)).toHaveCount(0);
  await signOut(page);

  await signIn(page, KARTHIK);
  await expect(page.getByText('RoboWars 2026').first()).toBeVisible();
  await page.goto('/student/claims?tab=requests');
  await expect(page.getByText('Approved').filter({ visible: true }).first()).toBeVisible();
});

test('the Dean creates an event for a club, and its lead can edit it', async ({ page }) => {
  await signIn(page, DEAN);
  await page.goto('/dean/events?new=1');
  const form = page.getByRole('dialog');
  await form.getByLabel('Event name *').fill('Line Follower Day');
  await choose(page, 'Organiser of the new event', 'Robotics Club');
  await form.getByLabel('Date *').fill('2026-12-20');
  await form.getByLabel('Academic year *').fill('2026-27');
  await form.getByRole('button', { name: 'Create event' }).click();
  await expect(page.getByRole('row', { name: /Line Follower Day/ }).getByRole('button', { name: 'Publish' })).toBeVisible();
  await expect(page.getByRole('row', { name: /Robo Soccer Trials/ }).getByText('Managed by the club')).toBeVisible();
  await signOut(page);

  await signIn(page, LEAD);
  await page.goto('/club/events');
  await page.getByRole('button', { name: 'Edit Line Follower Day' }).click();
  await page.getByRole('dialog').getByLabel('Venue').fill('Robotics Lab');
  await page.getByRole('dialog').getByRole('button', { name: 'Save changes' }).click();
  await expect(page.getByRole('row', { name: /Line Follower Day.*Robotics Lab/ })).toBeVisible();
});
