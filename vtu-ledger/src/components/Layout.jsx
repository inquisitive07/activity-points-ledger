import { useEffect, useRef, useState } from 'react';
import { Link, NavLink, useLocation, useNavigate } from 'react-router-dom';
import { ChevronDown, GraduationCap, KeyRound, LogOut, Menu } from 'lucide-react';
import { useAuth } from '../context/AuthContext.jsx';
import { useToast } from '../context/ToastContext.jsx';
import { APP_NAME } from '../brand.js';
import { NAV } from '../nav.js';
import { statusLabel } from '../utils/format.js';
import { Badge, ICON_BTN } from './ui.jsx';
import { Drawer } from './Drawer.jsx';

const BrandMark = ({ small = false }) => (
  <span className={`inline-flex shrink-0 items-center justify-center rounded-lg bg-primary text-white ${small ? 'h-7 w-7' : 'h-8 w-8'}`} aria-hidden="true">
    <GraduationCap size={small ? 16 : 18} />
  </span>
);

/** Role navigation. `rail`: icon-only between 768 and 1023 px (labels stay available to screen readers). */
function NavItems({ items, rail = false, onNavigate }) {
  return (
    <ul className="space-y-1">
      {items.map(([to, label, Icon]) => (
        <li key={to}>
          <NavLink to={to} end onClick={onNavigate} title={rail ? label : undefined}
            className={({ isActive }) => `relative flex items-center gap-3 rounded-lg px-3 py-2 text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40 ${rail ? 'md:justify-center lg:justify-start' : ''} ${isActive
              ? 'bg-primary-tint font-medium text-primary-dark before:absolute before:inset-y-1.5 before:left-0 before:w-0.5 before:rounded-full before:bg-primary'
              : 'text-ink/75 hover:bg-canvas hover:text-ink'}`}>
            <Icon size={18} className="shrink-0" aria-hidden="true" />
            <span className={rail ? 'md:sr-only lg:not-sr-only' : ''}>{label}</span>
          </NavLink>
        </li>
      ))}
    </ul>
  );
}

function AccountMenu({ user, onSignOut, busy }) {
  const [open, setOpen] = useState(false);
  const box = useRef(null);
  const button = useRef(null);
  const first = useRef(null);
  useEffect(() => {
    if (!open) return undefined;
    const onDown = (e) => { if (!box.current?.contains(e.target)) setOpen(false); };
    const onKey = (e) => { if (e.key === 'Escape') { setOpen(false); button.current?.focus(); } };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    first.current?.focus();
    return () => { document.removeEventListener('mousedown', onDown); document.removeEventListener('keydown', onKey); };
  }, [open]);
  const initials = (user.display_name || user.email).split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join('').toUpperCase();
  const context = user.club_name || (user.role === 'HOD' && user.department_code ? `${user.department_code} department` : user.student_usn);

  return (
    <div className="relative ml-auto" ref={box}>
      <button ref={button} type="button" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((o) => !o)}
        className="flex items-center gap-2 rounded-lg px-1.5 py-1 transition-colors hover:bg-canvas focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40">
        <span className="flex h-8 w-8 items-center justify-center rounded-full bg-primary-soft text-xs font-semibold text-primary-dark" aria-hidden="true">{initials}</span>
        <span className="hidden text-left sm:block">
          <span className="block max-w-[14rem] truncate text-sm font-medium leading-tight text-ink">{user.display_name}</span>
          <span className="block text-xs leading-tight text-mute">{statusLabel(user.role)}</span>
        </span>
        <ChevronDown size={16} className="text-mute" aria-hidden="true" />
        <span className="sr-only">Account menu</span>
      </button>
      {open && (
        <div role="menu" aria-label="Account" className="absolute right-0 z-40 mt-2 w-64 rounded-xl border border-line bg-white p-1.5 shadow-lg">
          <div className="px-3 py-2">
            <div className="truncate text-sm font-medium text-ink">{user.display_name}</div>
            <div className="truncate text-xs text-mute">{user.email}</div>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <Badge s={statusLabel(user.role)} tone="brand" dot={false} />
              {context && <span className="truncate text-xs text-mute">{context}</span>}
            </div>
          </div>
          <div className="my-1 border-t border-line" />
          <Link ref={first} role="menuitem" to="/password" onClick={() => setOpen(false)}
            className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-sm text-ink hover:bg-canvas focus:bg-canvas focus:outline-none">
            <KeyRound size={16} aria-hidden="true" /> Change password
          </Link>
          <button type="button" role="menuitem" onClick={onSignOut} disabled={busy}
            className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-sm text-ink hover:bg-canvas focus:bg-canvas focus:outline-none disabled:opacity-50">
            <LogOut size={16} aria-hidden="true" /> {busy ? 'Signing out…' : 'Sign out'}
          </button>
        </div>
      )}
    </div>
  );
}

/** Application shell: sidebar (full ≥1024 px, icon rail 768–1023 px), header with account menu, drawer menu on phones. */
export default function Layout({ children }) {
  const { user, logout } = useAuth();
  const toast = useToast();
  const navigate = useNavigate();
  const location = useLocation();
  const [busy, setBusy] = useState(false);
  const [menu, setMenu] = useState(false);
  const items = NAV[user.role] || [];
  const current = [...items].sort((a, b) => b[0].length - a[0].length).find(([to]) => location.pathname === to || location.pathname.startsWith(`${to}/`));

  useEffect(() => { setMenu(false); }, [location.pathname]);

  const signOut = async () => {
    setBusy(true);
    const revoked = await logout();
    if (!revoked) toast('Signed out on this device, but the server could not be reached to end the session.', 'warning');
    navigate('/login');
  };

  return (
    <div className="min-h-screen">
      <a href="#main" className="sr-only z-50 rounded-lg bg-white px-3 py-2 text-sm font-medium text-primary shadow focus:not-sr-only focus:fixed focus:left-3 focus:top-3">Skip to content</a>

      <aside className="fixed inset-y-0 left-0 z-30 hidden flex-col border-r border-line bg-white md:flex md:w-16 lg:w-60">
        <div className="flex h-14 items-center gap-2.5 border-b border-line px-4 md:justify-center lg:justify-start">
          <BrandMark />
          <div className="hidden min-w-0 leading-tight lg:block">
            <div className="text-sm font-semibold text-ink">VTU Activity Points</div>
            <div className="text-xs text-mute">Management System</div>
          </div>
        </div>
        <nav aria-label="Main" className="flex-1 overflow-y-auto p-2 lg:p-3"><NavItems items={items} rail /></nav>
        <div className="hidden border-t border-line px-4 py-3 text-xs text-mute lg:block">Signed in as {statusLabel(user.role)}</div>
      </aside>

      <div className="md:pl-16 lg:pl-60">
        <header className="sticky top-0 z-20 flex h-14 items-center gap-3 border-b border-line bg-white/95 px-4 backdrop-blur md:px-6">
          <button type="button" className={`${ICON_BTN} -ml-2 md:hidden`} onClick={() => setMenu(true)} aria-label="Open navigation menu" aria-expanded={menu}>
            <Menu size={20} />
          </button>
          <div className="flex min-w-0 items-center gap-2 md:hidden">
            <BrandMark small />
            <span className="truncate text-sm font-semibold text-ink">{APP_NAME}</span>
          </div>
          <div className="hidden min-w-0 text-sm md:block">
            <span className="text-mute">{statusLabel(user.role)}</span>
            {current && <><span className="mx-2 text-line" aria-hidden="true">/</span><span className="font-medium text-ink">{current[1]}</span></>}
          </div>
          <AccountMenu user={user} onSignOut={signOut} busy={busy} />
        </header>
        <main id="main" tabIndex={-1} className="focus:outline-none">{children}</main>
      </div>

      <Drawer open={menu} onClose={() => setMenu(false)} side="left" title={<span className="flex items-center gap-2"><BrandMark small /><span className="text-sm leading-tight">{APP_NAME}</span></span>}>
        <nav aria-label="Main"><NavItems items={items} onNavigate={() => setMenu(false)} /></nav>
      </Drawer>
    </div>
  );
}
