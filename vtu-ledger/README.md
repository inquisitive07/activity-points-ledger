# RVCE Activity Points Ledger: website

React 18 + Vite + Tailwind CSS 3 + React Router 7 + Lucide React.

The simplest way to run everything is `./start.sh` in the repository root. For the website alone, with the API already up:

    cp .env.example .env    # VITE_API_BASE_URL=http://localhost:8002 (see vtu-backend/README.md)
    npm install
    npm run dev             # http://localhost:5173 (fixed port: it is the origin the API allows via CORS)
    npm run build
    npm run lint
    npm run test:e2e        # Playwright, on its own throw-away database and ports (8010, 5175)

Every screen uses the backend API; there is no mock data. The JWT is kept in `sessionStorage`. Students sign in with
their email, USN or admission number. `./start.sh` also writes a private,
git-ignored list of sample logins (`src/dev/sample-logins.local.json`); the login page offers it behind the **Sample
logins** button, on the development server and in the presentation environment only.

Structure: `src/api/` (fetch wrapper, `ApiError`, downloads) · `src/hooks/` (`useApi` loading/cancel, `usePoll`) ·
`src/context/` (Auth, Toast, Confirm) · `src/components/` (Layout, shared UI in `ui.jsx`, `SearchSelect`,
`ExportButtons`, ..., the OCR review in `ocr/`) · `src/pages/` (each loaded when first opened) · `src/utils/` · `src/dev/` (the private list).
