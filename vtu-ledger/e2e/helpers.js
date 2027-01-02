import { expect, test as base } from '@playwright/test';

export const API = 'http://127.0.0.1:8010';
export const PASSWORD = 'vtu@123';          // the fictional accounts of vtu-backend/scripts/seed.py
export const DEAN = 'dean@vtu.edu.in', LEAD = 'club@vtu.edu.in', HOD = 'hod@vtu.edu.in', STUDENT = '1RV22CS001';

/** Made-up sample logins, in place of this computer's private list (which names real students). */
const LOGINS = { password: PASSWORD, groups: [{ title: 'Students', logins: [{ label: 'Made-up Student', detail: 'CS · no points yet', id: STUDENT }] }, { title: 'Dean', logins: [{ label: 'Dean', detail: 'All departments', id: DEAN }] }] };
const LIST = '**/src/dev/sample-logins.local.json';
export const noSampleLogins = (page) => page.route(LIST, (route) => route.fulfill({ contentType: 'text/html', body: '<!doctype html>' }));

/** Every test fails on a page error, a console error or a 5xx answer. Expected 4xx answers are checked by the tests. */
export const test = base.extend({
  page: async ({ page }, provide) => {
    const problems = [];
    page.on('pageerror', (e) => problems.push(`page error: ${e.message}`));
    page.on('console', (m) => { if (m.type() === 'error' && !/status of 4\d\d/.test(m.text())) problems.push(`console: ${m.text()}`); });
    page.on('response', (r) => { if (r.status() >= 500) problems.push(`${r.status()} ${r.url()}`); });
    await page.route(LIST, (route) => route.fulfill({ json: LOGINS }));
    await provide(page);
    expect(problems).toEqual([]);
  },
});
export { expect };

export async function signIn(page, who, password = PASSWORD) {
  await page.goto('/login');
  await page.getByLabel('Email, USN or admission number').fill(who);
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await page.waitForURL((u) => !u.pathname.endsWith('/login'));
}

export async function signOut(page) {
  await page.getByRole('button', { name: 'Account menu' }).click();
  await page.getByRole('menuitem', { name: 'Sign out' }).click();
  await page.waitForURL('**/login');
}

/** Pick an option of a SearchSelect by typing. */
export async function choose(page, label, text) {
  await page.getByRole('combobox', { name: label }).fill(text);
  await page.getByRole('option', { name: text }).first().click();
}

export const dialog = (page) => page.getByRole('alertdialog');
