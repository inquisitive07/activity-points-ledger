import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../context/AuthContext.jsx';
import { DEMO_ACCOUNTS, DEMO_PASSWORD, DEMO_ROLE_EXAMPLES } from '../dev/demoAccounts.js';
import { HOME } from '../nav.js';
import { GraduationCap } from 'lucide-react';
import { APP_NAME } from '../brand.js';
import { BTN, INPUT, Field, Notice } from '../components/ui.jsx';

// Quick-select is a development convenience only; `import.meta.env.DEV` is false in `npm run build`.
const SHOW_DEMO = import.meta.env.DEV;
// The backend decides what a USN may sign in to (student accounts only); this only checks the shape before sending.
const USN_SHAPE = /^[A-Za-z0-9]{8,20}$/;

export default function Login() {
  const { login, notice, clearNotice } = useAuth();
  const navigate = useNavigate();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    clearNotice();
    const id = email.trim();
    if (!/^\S+@\S+\.\S+$/.test(id) && !USN_SHAPE.test(id.replace(/\s+/g, ''))) return setError('Enter your college email, or your USN if you are a student.');
    if (!password) return setError('Enter your password.');
    setBusy(true); setError('');
    try {
      const user = await login(id, password);
      if (!HOME[user.role]) { setError('This account role is not supported by this application.'); return; }
      navigate(HOME[user.role], { replace: true });
    } catch (err) {
      setError(err.message);           // 401 invalid credentials, 403 disabled account, 429 rate limit, network
    } finally {
      setBusy(false);
    }
  };

  const pick = (id) => { setEmail(id); setPassword(DEMO_PASSWORD); setError(''); };

  return (
    <div className="flex min-h-screen items-center justify-center bg-warm px-4 py-10">
      <div className={`grid w-full gap-6 ${SHOW_DEMO ? 'max-w-4xl md:grid-cols-2' : 'max-w-sm'}`}>
        <div>
          <div className="mb-6 flex items-center gap-3">
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-primary text-white" aria-hidden="true"><GraduationCap size={22} /></span>
            <div className="text-sm font-semibold leading-tight text-ink">{APP_NAME}</div>
          </div>
          <form onSubmit={submit} className="rounded-xl border border-line bg-white p-6 shadow-sm" noValidate>
            <h1 className="text-xl font-semibold tracking-tight text-ink">Sign in</h1>
            <p className="mb-5 mt-1 text-sm text-mute">Staff use their college email. Students can use their USN.</p>
            {notice && <Notice tone="warn" className="mb-4" role="status">{notice}</Notice>}
            <Field label="Email or USN" className="mb-4"><input className={INPUT} type="text" autoComplete="username" autoCapitalize="none" spellCheck={false} value={email} onChange={(e) => { setEmail(e.target.value); setError(''); }} placeholder="you@vtu.edu.in or your USN" aria-invalid={!!error} /></Field>
            <Field label="Password" className="mb-4"><input className={INPUT} type="password" autoComplete="current-password" value={password} onChange={(e) => { setPassword(e.target.value); setError(''); }} aria-invalid={!!error} /></Field>
            {error && <p className="mb-4 text-sm text-err" role="alert">{error}</p>}
            <button className={`${BTN} w-full`} type="submit" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
          </form>
        </div>
        {SHOW_DEMO && (
          <aside className="self-end rounded-xl border border-dashed border-primary/30 bg-white p-5" aria-label="Development accounts">
            <div className="flex items-center justify-between gap-2">
              <div className="text-sm font-semibold text-ink">Development accounts</div>
              <span className="rounded-full bg-primary-tint px-2 py-0.5 text-[11px] font-medium text-primary-dark">Dev build only</span>
            </div>
            <p className="mb-3 mt-1 text-xs text-mute">Fills the form; sign-in still checks the API. Shared password: <span className="font-mono">{DEMO_PASSWORD}</span>.</p>
            <div className="space-y-1">
              {DEMO_ROLE_EXAMPLES.map(([role, who, id]) => (
                <button key={id} type="button" onClick={() => pick(id)} className="w-full rounded-lg px-3 py-2 text-left hover:bg-primary-tint focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40">
                  <div className="text-sm font-medium text-ink">{role} · {who}</div><div className="font-mono text-xs text-mute">{id}</div>
                </button>
              ))}
            </div>
            <details className="mt-3">
              <summary className="cursor-pointer text-xs text-mute">Other seeded scenarios</summary>
              <div className="mt-1 space-y-0.5">
                {DEMO_ACCOUNTS.map(([name, id]) => (
                  <button key={id} type="button" onClick={() => pick(id)} className="w-full rounded-lg px-3 py-1.5 text-left hover:bg-primary-tint focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40">
                    <div className="text-xs text-ink">{name}</div><div className="font-mono text-xs text-mute">{id}</div>
                  </button>
                ))}
              </div>
            </details>
          </aside>
        )}
      </div>
    </div>
  );
}
