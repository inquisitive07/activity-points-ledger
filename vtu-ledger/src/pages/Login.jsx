import { useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../context/AuthContext.jsx';
import { SampleLogins } from '../components/SampleLogins.jsx';
import { HOME } from '../nav.js';
import { Eye, EyeOff, GraduationCap } from 'lucide-react';
import { APP_NAME } from '../brand.js';
import { BTN, INPUT, Field, Notice } from '../components/ui.jsx';

// The backend decides what a USN may sign in to (student accounts only); this only checks the shape before sending.
const USN_SHAPE = /^[A-Za-z0-9]{8,20}$/;

export default function Login() {
  const { login, notice, clearNotice } = useAuth();
  const navigate = useNavigate();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [show, setShow] = useState(false);
  const [caps, setCaps] = useState(false);
  const idRef = useRef(null);
  const passwordRef = useRef(null);
  const fail = (message, ref) => { setError(message); setTimeout(() => ref.current?.focus()); };

  const submit = async (e) => {
    e.preventDefault();
    clearNotice();
    const id = email.trim();
    if (!/^\S+@\S+\.\S+$/.test(id) && !USN_SHAPE.test(id.replace(/\s+/g, ''))) return fail('Enter your college email, or your USN or admission number if you are a student.', idRef);
    if (!password) return fail('Enter your password.', passwordRef);
    setBusy(true); setError('');
    try {
      const user = await login(id, password);
      if (!HOME[user.role]) { setError('This account role is not supported by this application.'); return; }
      navigate(HOME[user.role], { replace: true });
    } catch (err) {
      fail(err.message, passwordRef);           // 401 invalid credentials, 403 disabled account, 429 rate limit, network
    } finally {
      setBusy(false);
    }
  };

  const pick = (id, secret) => { setEmail(id); setPassword(secret); setError(''); };

  return (
    <div className="flex min-h-screen items-center justify-center bg-warm px-4 py-10">
      <div className="w-full max-w-sm">
        <div className="mb-6 flex items-center gap-3">
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-primary text-white" aria-hidden="true"><GraduationCap size={22} /></span>
          <div className="text-sm font-semibold leading-tight text-ink">{APP_NAME}</div>
        </div>
        <form onSubmit={submit} className="rounded-xl border border-line bg-white p-6 shadow-sm" noValidate>
          <h1 className="text-xl font-semibold tracking-tight text-ink">Sign in</h1>
          <p className="mb-5 mt-1 text-sm text-mute">Staff use their college email. Students can use their USN or admission number.</p>
          {notice && <Notice tone="warn" className="mb-4" role="status">{notice}</Notice>}
          <Field label="Email, USN or admission number" className="mb-4"><input ref={idRef} className={INPUT} type="text" autoComplete="username" autoCapitalize="none" spellCheck={false} value={email} onChange={(e) => { setEmail(e.target.value); setError(''); }} placeholder="you@vtu.edu.in, 1RV… or RVCE…" aria-invalid={!!error} /></Field>
          <Field label="Password" className="mb-4">
            <div className="relative">
              <input ref={passwordRef} className={`${INPUT} pr-10`} type={show ? 'text' : 'password'} aria-label="Password" autoComplete="current-password" value={password}
                onChange={(e) => { setPassword(e.target.value); setError(''); }} onKeyUp={(e) => setCaps(!!e.getModifierState?.('CapsLock'))} onBlur={() => setCaps(false)} aria-invalid={!!error} />
              <button type="button" className="absolute inset-y-0 right-0 flex w-10 items-center justify-center rounded-r-lg text-mute hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
                onClick={() => setShow((v) => !v)} aria-label={show ? 'Hide password' : 'Show password'} aria-pressed={show}>
                {show ? <EyeOff size={16} aria-hidden="true" /> : <Eye size={16} aria-hidden="true" />}
              </button>
            </div>
            {caps && <span className="mt-1 block text-xs text-warn" role="status">Caps Lock is on.</span>}
          </Field>
          {error && <p className="mb-4 text-sm text-err" role="alert">{error}</p>}
          <button className={`${BTN} w-full`} type="submit" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
        </form>
      </div>
      <SampleLogins onPick={pick} />
    </div>
  );
}
