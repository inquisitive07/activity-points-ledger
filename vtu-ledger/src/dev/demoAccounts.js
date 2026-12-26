/**
 * LOCAL DEVELOPMENT / DEMO ONLY. Fictional accounts created by vtu-backend/scripts/seed.py (see its README).
 * Imported only behind `import.meta.env.DEV`, so production builds drop it. Selecting an account only fills the
 * form: sign-in still goes through POST /auth/login, which checks the bcrypt hash and the account's role and status.
 *
 * Students sign in with their USN; staff with their email. vtu-backend/tests/test_demo_login.py checks that the
 * role examples below exist and sign in.
 */
export const DEMO_PASSWORD = 'vtu@123';

// One working example per role: [role, who, identifier]
export const DEMO_ROLE_EXAMPLES = [
  ['Student', 'Aarav Sharma (USN sign-in)', '1RV22CS001'],
  ['Club Lead', 'Astra Robotics (robotics)', 'club@vtu.edu.in'],
  ['HOD', 'Computer Science and Engineering', 'hod@vtu.edu.in'],
  ['Dean', 'Dean', 'dean@vtu.edu.in'],
];

// Other seeded accounts for specific scenarios: [label, identifier]
export const DEMO_ACCOUNTS = [
  ['Diya Nair · Student (target reached)', '1RV22IS014'],
  ['Karthik Bhat · Student (lateral, 75)', '1RV23EI419'],
  ['Rohan Gowda · Student (disabled account)', '1RV23CY402'],
  ['EC · HOD', 'hod.ece@vtu.edu.in'],
];
