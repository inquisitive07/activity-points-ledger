import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../context/AuthContext.jsx';
import { useToast } from '../context/ToastContext.jsx';
import { HOME } from '../nav.js';
import { BTN, Card, Field, GHOST, INPUT, Notice, Page } from '../components/ui.jsx';

const MIN = 10;                       // the API decides (app/security.py password_problem); this only saves a round trip

/** Change your own password. `first`: signed in with a first password from the Dean, so nothing else is available yet. */
export default function ChangePassword({ first = false }) {
  const { user, changePassword, logout } = useAuth();
  const toast = useToast();
  const navigate = useNavigate();
  const [form, setForm] = useState({ current: '', next: '', again: '' });
  const [show, setShow] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const input = (name, autoComplete) => (
    <input className={INPUT} type={show ? 'text' : 'password'} autoComplete={autoComplete} maxLength={128} value={form[name]} disabled={busy}
      onChange={(e) => { setForm({ ...form, [name]: e.target.value }); setError(''); }} />
  );

  const submit = async (e) => {
    e.preventDefault();
    if (!form.current) { setError(first ? 'Enter the password you were given.' : 'Enter your current password.'); return; }
    if (form.next.length < MIN) { setError(`Use at least ${MIN} characters for the new password.`); return; }
    if (form.next !== form.again) { setError('The two new passwords are not the same.'); return; }
    setBusy(true);
    try {
      await changePassword(form.current, form.next);
      toast('Your password is changed. Other devices have been signed out.');
      navigate(HOME[user.role], { replace: true });
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };

  const body = (
    <Card className="mx-auto w-full max-w-md" title={first ? 'Choose your own password' : 'Change password'} sub={user.email}>
      {first && <Notice tone="brand" className="mb-4">You signed in with a first password. Choose one only you know to continue.</Notice>}
      <form onSubmit={submit} className="space-y-4" noValidate>
        <input type="text" className="hidden" autoComplete="username" value={user.email} readOnly tabIndex={-1} aria-hidden="true" />
        <Field label={first ? 'Password you were given' : 'Current password'}>{input('current', 'current-password')}</Field>
        <Field label="New password" hint={`At least ${MIN} characters. A short sentence works well. Do not use your email or USN.`}>{input('next', 'new-password')}</Field>
        <Field label="New password again">{input('again', 'new-password')}</Field>
        <label className="flex items-center gap-2 text-sm text-ink"><input type="checkbox" className="h-4 w-4 accent-primary" checked={show} onChange={(e) => setShow(e.target.checked)} />Show passwords</label>
        {error && <p className="text-sm text-err" role="alert">{error}</p>}
        <div className="flex flex-wrap justify-end gap-2">
          <button type="button" className={GHOST} disabled={busy} onClick={first ? logout : () => navigate(-1)}>{first ? 'Sign out' : 'Cancel'}</button>
          <button type="submit" className={BTN} disabled={busy}>{busy ? 'Saving…' : 'Save new password'}</button>
        </div>
      </form>
    </Card>
  );
  return first
    ? <main className="flex min-h-screen items-center justify-center bg-warm px-4 py-10">{body}</main>
    : <Page title="Change password">{body}</Page>;
}
