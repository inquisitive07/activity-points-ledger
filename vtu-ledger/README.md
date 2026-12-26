# RVCE Activity Points Ledger: website

React 18 + Vite + Tailwind CSS 3 + React Router 6 + Lucide React.

The simplest way to run everything is `./start.sh` in the repository root. For the website alone, with the API already up:

    cp .env.example .env    # VITE_API_BASE_URL=http://localhost:8002 (see vtu-backend/README.md)
    npm install
    npm run dev             # http://localhost:5173 (fixed port: it is the origin the API allows via CORS)
    npm run build

Every screen uses the backend API; there is no mock data. The JWT is kept in `sessionStorage`. Students sign in with
their email, USN or admission number. In development the login page offers the fictional seeded accounts (password
`vtu@123`, LOCAL DEVELOPMENT / DEMO ONLY); it only fills the form and is removed from production builds.

Structure: `src/api/` (fetch wrapper, `ApiError`, downloads) · `src/hooks/` (`useApi` loading/cancel, `usePoll`) ·
`src/context/` (Auth, Toast, Confirm) · `src/components/` (Layout, shared UI in `ui.jsx`, `SearchSelect`,
`ExportButtons`, ...) · `src/pages/` (each loaded when first opened) · `src/utils/` · `src/dev/` (dev-only accounts).
