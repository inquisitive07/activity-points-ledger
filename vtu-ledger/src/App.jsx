import { lazy, Suspense } from 'react';
import { Routes, Route, Navigate } from 'react-router-dom';
import { useAuth } from './context/AuthContext.jsx';
import Layout from './components/Layout.jsx';
import { Loading } from './components/ui.jsx';
import Login from './pages/Login.jsx';
import ChangePassword from './pages/ChangePassword.jsx';
import { useEnvironment } from './hooks/useEnvironment.js';
import { HOME } from './nav.js';

// Each role's pages are separate files, fetched when first opened: a student never downloads the Dean's pages.
const page = (load, name = 'default') => lazy(() => load().then((m) => ({ default: m[name] })));
const student = () => import('./pages/Student.jsx');
const club = () => import('./pages/Club.jsx');
const StudentHome = page(student, 'StudentHome');
const StudentEvents = page(student, 'StudentEvents');
const Claims = page(student, 'Claims');
const Vault = page(student, 'Vault');
const ClubDashboard = page(club, 'ClubDashboard');
const ClubEvents = page(club, 'ClubEvents');
const ClubQueue = page(club, 'ClubQueue');
// Student import lives on the Dean's Students page (components/StudentImport.jsx, POST /students/import/*).
const DeanAudit = page(() => import('./pages/DeanAudit.jsx'));
const DeanOcr = page(() => import('./pages/DeanOcr.jsx'));
const DeanHome = page(() => import('./pages/DeanHome.jsx'));
const DeanClaims = page(() => import('./pages/DeanClaims.jsx'));
const DeanStudents = page(() => import('./pages/DeanStudents.jsx'));
const DeanEvents = page(() => import('./pages/DeanEvents.jsx'));
const DeanAccounts = page(() => import('./pages/DeanAccounts.jsx'));
const DeanClubs = page(() => import('./pages/DeanClubs.jsx'));
const Hod = page(() => import('./pages/Hod.jsx'));

const homeOf = (user) => (user && HOME[user.role]) || null;

/** Client-side routing only; the backend enforces every permission independently. */
function Guard({ role, children }) {
  const { user } = useAuth();          // App renders routes only once the session check is `ready`
  if (!homeOf(user)) return <Navigate to="/login" replace />;
  if (user.must_change_password) return <ChangePassword first />;       // the API refuses everything else until then
  if (role && user.role !== role) return <Navigate to={homeOf(user)} replace />;
  return <Layout><Suspense fallback={<div className="mx-auto max-w-7xl px-4 py-6 md:px-6 lg:px-8"><Loading label="Loading the page…" /></div>}>{children}</Suspense></Layout>;
}

/** Always visible in the demo, so nobody mistakes its data for the real one. */
const DemoBanner = () => (useEnvironment() === 'demo' ? (
  <div role="note" className="bg-warn px-4 py-1 text-center text-xs font-medium text-white">Demo data. Nothing you do here affects the real records.</div>
) : null);

export default function App() {
  return <><DemoBanner /><Pages /></>;
}

function Pages() {
  const { user, ready } = useAuth();
  if (!ready) return <Loading label="Restoring your session…" spinner />;
  const home = homeOf(user);
  return (
    <Routes>
      <Route path="/login" element={home ? <Navigate to={home} replace /> : <Login />} />
      <Route path="/student" element={<Guard role="STUDENT"><StudentHome /></Guard>} />
      <Route path="/student/events" element={<Guard role="STUDENT"><StudentEvents /></Guard>} />
      <Route path="/student/claims" element={<Guard role="STUDENT"><Claims /></Guard>} />
      <Route path="/student/vault" element={<Guard role="STUDENT"><Vault /></Guard>} />
      <Route path="/club" element={<Guard role="CLUB_LEAD"><ClubDashboard /></Guard>} />
      <Route path="/club/events" element={<Guard role="CLUB_LEAD"><ClubEvents /></Guard>} />
      <Route path="/club/queue" element={<Guard role="CLUB_LEAD"><ClubQueue /></Guard>} />
      <Route path="/dean" element={<Guard role="DEAN"><DeanHome /></Guard>} />
      <Route path="/dean/ocr" element={<Guard role="DEAN"><DeanOcr /></Guard>} />
      <Route path="/dean/claims" element={<Guard role="DEAN"><DeanClaims /></Guard>} />
      <Route path="/dean/students" element={<Guard role="DEAN"><DeanStudents /></Guard>} />
      <Route path="/dean/events" element={<Guard role="DEAN"><DeanEvents /></Guard>} />
      <Route path="/dean/clubs" element={<Guard role="DEAN"><DeanClubs /></Guard>} />
      <Route path="/dean/audit" element={<Guard role="DEAN"><DeanAudit /></Guard>} />
      <Route path="/dean/accounts" element={<Guard role="DEAN"><DeanAccounts /></Guard>} />
      <Route path="/password" element={<Guard><ChangePassword /></Guard>} />
      <Route path="/hod" element={<Guard role="HOD"><Hod /></Guard>} />
      <Route path="*" element={<Navigate to={home || '/login'} replace />} />
    </Routes>
  );
}
