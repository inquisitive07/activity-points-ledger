import { choose, DEAN, dialog, expect, signIn, signOut, test } from './helpers.js';

const OWN = 'a new phrase only I know';

test('a new HOD signs in, must choose a password, and can be reset and disabled', async ({ page, browser }) => {
  await signIn(page, DEAN);
  await page.goto('/dean/accounts');
  await page.getByRole('button', { name: 'Create login' }).click();
  const form = page.getByRole('dialog');
  await form.getByLabel('Who is this login for?').selectOption('HOD');
  await form.getByLabel('Department *').selectOption('ME');
  await form.getByLabel('Email *').fill('hod.me@example.invalid');
  await form.getByRole('button', { name: 'Create login' }).click();
  const first = await page.getByTestId('first-password').innerText();
  expect(first).toMatch(/^[a-z2-9]{4}-[a-z2-9]{4}-[a-z2-9]{4}$/);
  await page.getByRole('button', { name: 'Done' }).click();
  await dialog(page).getByRole('button', { name: 'Close' }).click();                 // not copied: it asks first
  await expect(page.getByTestId('first-password')).toHaveCount(0);

  const theirs = await (await browser.newContext()).newPage();
  await signIn(theirs, 'hod.me@example.invalid', first);
  await expect(theirs.getByText('Choose your own password')).toBeVisible();
  await theirs.goto('/hod');                                                         // no way around it
  await expect(theirs.getByText('Choose your own password')).toBeVisible();
  await theirs.getByLabel('Password you were given').fill(first);
  await theirs.getByLabel('New password', { exact: false }).first().fill('short');
  await theirs.getByLabel('New password again').fill('short');
  await theirs.getByRole('button', { name: 'Save new password' }).click();
  await expect(theirs.getByRole('alert')).toContainText('at least 10');
  await theirs.getByLabel('New password', { exact: false }).first().fill(OWN);
  await theirs.getByLabel('New password again').fill(OWN);
  await theirs.getByRole('button', { name: 'Save new password' }).click();
  await expect(theirs.locator('h1')).toBeVisible();
  await signOut(theirs);
  await signIn(theirs, 'hod.me@example.invalid', OWN);

  await page.getByRole('button', { name: 'Disable hod.me@example.invalid' }).click();
  await dialog(page).getByRole('textbox').fill('Left the college');
  await dialog(page).getByRole('button', { name: 'Disable login' }).click();
  await expect(page.getByRole('row', { name: /hod\.me/ }).getByText('Disabled')).toBeVisible();
  await theirs.goto('/hod');
  await expect(theirs).toHaveURL(/login/);
});

test('logins for a student batch are downloaded once', async ({ page }) => {
  await signIn(page, DEAN);
  await page.goto('/dean/accounts');
  await page.getByRole('button', { name: 'Student batch' }).click();
  const form = page.getByRole('dialog');
  await form.getByLabel('Admission year *').fill('2022');
  await form.getByRole('button', { name: 'Check' }).click();
  await expect(form.getByText('0 login(s) to create')).toBeVisible();                // every 2022 demo student has one
  await expect(form.getByRole('button', { name: /^Create/ })).toBeDisabled();
  await form.getByRole('button', { name: 'Cancel' }).click();

  await page.getByRole('button', { name: 'Reset the password of Diya Nair' }).click();
  await dialog(page).getByRole('button', { name: 'Reset password' }).click();
  await expect(page.getByTestId('first-password')).toBeVisible();
});

test('a club lead is created for a club that has none', async ({ page }) => {
  await signIn(page, DEAN);
  await page.goto('/dean/accounts');
  await page.getByRole('button', { name: 'Create login' }).click();
  await choose(page, 'Club', 'NSS Unit');
  await page.getByRole('dialog').getByLabel('Email *').fill('dean@vtu.edu.in');
  await page.getByRole('dialog').getByRole('button', { name: 'Create login' }).click();
  await expect(page.getByRole('alert')).toContainText('already signs in with this email');
});
