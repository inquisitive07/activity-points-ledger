import { useEffect, useState } from 'react';
import { Download, UserPlus, Users } from 'lucide-react';
import { useAuth } from '../context/AuthContext.jsx';
import { useConfirm } from '../context/ConfirmContext.jsx';
import { useToast } from '../context/ToastContext.jsx';
import { api, saveBlob } from '../api/client.js';
import { useApi } from '../hooks/useApi.js';
import { formatDateTime, statusLabel } from '../utils/format.js';
import { Badge, BTN, BTN_SM, Card, ErrorState, Field, FilterBar, GHOST, GHOST_SM, INPUT, Loading, Notice, Page, Pager, row, SearchInput, StatGroup, StudentIds, Table } from '../components/ui.jsx';
import { Drawer } from '../components/Drawer.jsx';
import { SearchSelect } from '../components/SearchSelect.jsx';

const ROLES = ['DEAN', 'HOD', 'CLUB_LEAD', 'STUDENT'];

/** One CSV cell. A leading = + - @ would run as a formula in Excel, so it gets an apostrophe. */
const cell = (v) => { const s = String(v ?? ''); return `"${(/^[=+\-@]/.test(s) ? `'${s}` : s).replace(/"/g, '""')}"`; };
function saveLogins(logins, name) {
  const lines = [['Name', 'USN', 'Admission number', 'Sign-in email', 'First password'],
    ...logins.map((l) => [l.name, l.student_usn, l.admission_number, l.email, l.password])];
  saveBlob(new Blob([`\uFEFF${lines.map((r) => r.map(cell).join(',')).join('\r\n')}\r\n`], { type: 'text/csv;charset=utf-8' }), name);
}

/** First passwords, shown once: the server keeps only a hash, so closing this loses them. */
function FirstPasswords({ logins, onClose }) {
  const confirm = useConfirm();
  const toast = useToast();
  const [saved, setSaved] = useState(false);
  const one = logins.length === 1 ? logins[0] : null;
  useEffect(() => {
    const warn = (e) => { if (!saved) e.preventDefault(); };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [saved]);
  const close = async () => {
    if (saved || await confirm({ title: 'Close without saving?', body: `The first password${one ? '' : 's'} cannot be shown again. You would have to reset ${one ? 'it' : 'them'}.`, confirmLabel: 'Close', tone: 'danger' })) onClose();
  };
  const copy = async () => {
    try { await navigator.clipboard.writeText(one.password); setSaved(true); toast('Password copied.'); } catch { toast('Could not copy. Select the password and copy it yourself.', 'error'); }
  };
  return (
    <Notice tone="ok" title={one ? `Login ready for ${one.name || one.email}` : `${logins.length} logins created`}>
      <p className="mt-1">{one ? 'Give this password to its owner in person or in a private message.' : 'Download the list now and give each student only their own line.'} It is shown only once, and must be changed at the first sign-in.</p>
      {one && (
        <dl className="mt-3 grid gap-x-6 gap-y-1 sm:grid-cols-[auto_1fr]">
          <dt className="text-mute">Signs in with</dt><dd className="break-all">{one.email}{one.student_usn && ` or ${one.student_usn}`}</dd>
          <dt className="text-mute">First password</dt><dd className="select-all font-mono text-base font-semibold text-ink" data-testid="first-password">{one.password}</dd>
        </dl>
      )}
      <div className="mt-3 flex flex-wrap gap-2">
        {one ? <button type="button" className={BTN_SM} onClick={copy}>Copy password</button>
          : <button type="button" className={BTN_SM} onClick={() => { saveLogins(logins, 'first-passwords.csv'); setSaved(true); }}><Download size={13} aria-hidden="true" />Download the list</button>}
        <button type="button" className={GHOST_SM} onClick={close}>Done</button>
      </div>
      {!one && <p className="mt-2 text-xs text-mute">Delete the file once the passwords are handed out. Never commit or email the whole list.</p>}
    </Notice>
  );
}

function CreateForm({ clubs, departments, summary, onDone, onCancel }) {
  const [role, setRole] = useState('CLUB_LEAD');
  const [f, setF] = useState({ email: '', club: '', department: '', usn: '' });
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const set = (k) => (v) => { setF({ ...f, [k]: v?.target ? v.target.value : v }); setError(''); };
  const mark = (has, label) => (has ? label : `${label} · no login yet`);

  const submit = async (e) => {
    e.preventDefault();
    const link = { CLUB_LEAD: ['club', 'a club'], HOD: ['department', 'a department'], STUDENT: ['usn', "the student's USN or admission number"] }[role];
    if (!f[link[0]].trim()) { setError(`Choose ${link[1]}.`); return; }
    if (role !== 'STUDENT' && !f.email.trim()) { setError('Enter the email they will sign in with.'); return; }
    setBusy(true);
    try {
      const made = await api.post('/accounts', {
        role, email: f.email.trim() || null,
        ...(role === 'CLUB_LEAD' && { club_id: Number(f.club) }),
        ...(role === 'HOD' && { department_code: f.department }),
        ...(role === 'STUDENT' && { student_usn: f.usn.replace(/\s+/g, '').toUpperCase() }),
      });
      onDone([made]);
    } catch (err) { setError(err.message); setBusy(false); }
  };

  return (
    <form onSubmit={submit} className="space-y-4" noValidate>
      <Field label="Who is this login for?">
        <select className={INPUT} value={role} disabled={busy} onChange={(e) => { setRole(e.target.value); setError(''); }}>
          <option value="CLUB_LEAD">Club Lead</option><option value="HOD">HOD</option><option value="STUDENT">One student</option>
        </select>
      </Field>
      {role === 'CLUB_LEAD' && (
        <div><span className="block text-xs font-medium text-ink/80">Club *</span>
          <SearchSelect className="mt-1.5" label="Club" value={f.club} onChange={set('club')} disabled={busy}
            options={clubs.map((c) => ({ value: c.club_id, label: mark(!summary?.clubs_without_lead.includes(c.club_id), c.club_name) }))} /></div>
      )}
      {role === 'HOD' && (
        <Field label="Department *">
          <select className={INPUT} value={f.department} onChange={set('department')} disabled={busy}>
            <option value="">Choose…</option>
            {departments.map((d) => <option key={d.department_code} value={d.department_code}>{mark(!summary?.departments_without_hod.includes(d.department_code), `${d.department_code} · ${d.department_name}`)}</option>)}
          </select>
        </Field>
      )}
      {role === 'STUDENT' && <Field label="USN or admission number *"><input className={INPUT} value={f.usn} onChange={set('usn')} maxLength={20} autoComplete="off" disabled={busy} /></Field>}
      <Field label={role === 'STUDENT' ? 'Email (optional)' : 'Email *'} hint={role === 'STUDENT' ? 'Leave empty to use the email in their student record.' : 'They sign in with this address.'}>
        <input className={INPUT} type="email" value={f.email} onChange={set('email')} maxLength={150} autoComplete="off" disabled={busy} />
      </Field>
      {error && <p className="text-sm text-err" role="alert">{error}</p>}
      <div className="flex justify-end gap-2 border-t border-line pt-4">
        <button type="button" className={GHOST} onClick={onCancel} disabled={busy}>Cancel</button>
        <button type="submit" className={BTN} disabled={busy}>{busy ? 'Creating…' : 'Create login'}</button>
      </div>
    </form>
  );
}

function BatchForm({ departments, onDone, onCancel }) {
  const [year, setYear] = useState('');
  const [department, setDepartment] = useState('');
  const [plan, setPlan] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const change = (fn) => (e) => { fn(e.target.value); setPlan(null); setError(''); };
  const call = async (path, then) => {
    setBusy(true); setError('');
    try { then(await api.post(path, { admission_year: Number(year), department_code: department || null })); } catch (err) { setError(err.message); }
    setBusy(false);
  };
  const submit = (e) => {
    e.preventDefault();
    if (!/^20\d{2}$/.test(year)) { setError('Enter the year they joined, like 2024.'); return; }
    if (!plan) call('/accounts/students/preview', setPlan);
    else call('/accounts/students', (r) => onDone(r.logins));
  };
  return (
    <form onSubmit={submit} className="space-y-4" noValidate>
      <p className="text-sm text-mute">Creates a login for every active student of one year who does not have one. Each gets their own first password.</p>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Admission year *"><input className={INPUT} inputMode="numeric" maxLength={4} placeholder="e.g. 2024" value={year} onChange={change(setYear)} disabled={busy} /></Field>
        <Field label="Department">
          <select className={INPUT} value={department} onChange={change(setDepartment)} disabled={busy}>
            <option value="">All departments</option>
            {departments.map((d) => <option key={d.department_code} value={d.department_code}>{d.department_code} · {d.department_name}</option>)}
          </select>
        </Field>
      </div>
      {plan && (
        <Notice tone={plan.to_create ? 'brand' : 'info'} title={`${plan.to_create} login(s) to create`}>
          {plan.selected} active students found; {plan.already_have_login} already have a login{plan.email_in_use > 0 && `; ${plan.email_in_use} skipped because their email is already someone's login`}.
        </Notice>
      )}
      {error && <p className="text-sm text-err" role="alert">{error}</p>}
      <div className="flex justify-end gap-2 border-t border-line pt-4">
        <button type="button" className={GHOST} onClick={onCancel} disabled={busy}>Cancel</button>
        <button type="submit" className={BTN} disabled={busy || plan?.to_create === 0}>{busy ? 'Working…' : plan ? `Create ${plan.to_create} login(s)` : 'Check'}</button>
      </div>
    </form>
  );
}

/** Dean only: who can sign in. Creates, disables and resets logins; the rules are in app/services/accounts.py. */
export default function DeanAccounts() {
  const { user } = useAuth();
  const toast = useToast();
  const confirm = useConfirm();
  const [q, setQ] = useState('');
  const [term, setTerm] = useState('');
  const [role, setRole] = useState('');
  const [status, setStatus] = useState('');
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(50);
  const [drawer, setDrawer] = useState(null);             // 'one' | 'batch'
  const [logins, setLogins] = useState(null);
  useEffect(() => { const t = setTimeout(() => { setTerm(q.trim()); setPage(1); }, 250); return () => clearTimeout(t); }, [q]);
  const list = useApi(({ signal }) => api.get('/accounts', { signal, query: { q: term, role, account_status: status, limit: size, offset: (page - 1) * size } }), [term, role, status, page, size]);
  const summary = useApi(({ signal }) => api.get('/accounts/summary', { signal }), []);
  const clubs = useApi(({ signal }) => api.get('/clubs', { signal }), []);
  const departments = useApi(({ signal }) => api.get('/departments', { signal }), []);
  const refresh = () => { list.reload(); summary.reload(); };
  const done = (made) => { setDrawer(null); if (made.length) setLogins(made); refresh(); window.scrollTo({ top: 0 }); };
  const act = (a, path, body, then) => api.post(`/accounts/${encodeURIComponent(a.email)}/${path}`, body).then(then).then(refresh);
  const who = (a) => a.name || a.club_name || a.email;

  const reset = (a) => confirm({
    title: `Reset the password of ${who(a)}?`, body: 'They get a new first password, which you will see once.',
    details: ['They are signed out everywhere.', 'They must choose their own password at the next sign-in.'], confirmLabel: 'Reset password', tone: 'danger',
    run: () => act(a, 'reset-password', undefined, (r) => { setLogins([r]); window.scrollTo({ top: 0 }); }),
  });
  const toggle = (a) => {
    const off = a.account_status === 'ACTIVE';
    return confirm({
      title: `${off ? 'Disable' : 'Enable'} the login of ${who(a)}?`,
      body: off ? 'They are signed out and cannot sign in until you enable the login again. Their records stay.' : 'They can sign in again with their existing password.',
      confirmLabel: off ? 'Disable login' : 'Enable login', tone: off ? 'danger' : 'primary',
      input: { label: 'Reason *', required: true, maxLength: 500, requiredMessage: 'Give a reason; it is kept in the audit log.', validate: (t) => (t.length < 3 ? 'Give a slightly longer reason.' : '') },
      run: (reason) => act(a, 'status', { account_status: off ? 'DISABLED' : 'ACTIVE', reason }, () => toast(`Login ${off ? 'disabled' : 'enabled'}.`)),
    });
  };

  const s = summary.data;
  const total = list.data?.total || 0;
  const items = list.data?.items || [];
  const filter = (fn) => (e) => { fn(e.target.value); setPage(1); };
  return (
    <Page title="Accounts" sub="Who can sign in. Every login starts with a random first password that its owner must change."
      actions={<>
        <button type="button" className={GHOST} disabled={!!logins} onClick={() => setDrawer('batch')}><Users size={16} aria-hidden="true" />Student batch</button>
        <button type="button" className={BTN} disabled={!!logins} onClick={() => setDrawer('one')}><UserPlus size={16} aria-hidden="true" />Create login</button>
      </>}>
      {logins && <FirstPasswords logins={logins} onClose={() => setLogins(null)} />}
      {s && <StatGroup cols="grid-cols-1 sm:grid-cols-3" items={[
        { label: 'Students with a login', value: `${s.students_with_login} of ${s.students}` },
        { label: 'Departments without an HOD', value: s.departments_without_hod.length, hint: s.departments_without_hod.slice(0, 8).join(', ') + (s.departments_without_hod.length > 8 ? '…' : ''), tone: s.departments_without_hod.length ? 'warn' : 'ok' },
        { label: 'Clubs without a lead', value: s.clubs_without_lead.length, hint: 'Their claims come straight to you', tone: s.clubs_without_lead.length ? 'warn' : 'ok' },
      ]} />}
      <Card title="Logins">
        <FilterBar className="mb-4">
          <SearchInput value={q} onChange={setQ} placeholder="Name, email, USN or club…" label="Search logins" />
          <select className={`${INPUT} w-full sm:w-40`} value={role} onChange={filter(setRole)} aria-label="Role"><option value="">All roles</option>{ROLES.map((r) => <option key={r} value={r}>{statusLabel(r)}</option>)}</select>
          <select className={`${INPUT} w-full sm:w-40`} value={status} onChange={filter(setStatus)} aria-label="Status"><option value="">Any status</option><option value="ACTIVE">Active</option><option value="DISABLED">Disabled</option></select>
        </FilterBar>
        {list.error && <ErrorState error={list.error} onRetry={list.reload} />}
        {!list.data && list.loading ? <Loading label="Loading logins…" /> : (
          <>
            <Table caption="Login accounts" empty="No logins match." cols={['Login', 'Role', { label: 'For', className: 'hidden sm:table-cell' }, 'Status', { label: 'Last sign-in', className: 'hidden lg:table-cell' }, { label: 'Actions', key: 'actions' }]}
              rows={items.map((a) => row(a.email, [
                <div className="min-w-[10rem]"><div className="font-medium text-ink">{a.name || a.email}</div>{a.name && <div className="break-all text-xs text-mute">{a.email}</div>}</div>,
                statusLabel(a.role),
                a.student_usn ? <StudentIds s={{ usn: a.student_usn, admission_number: a.admission_number }} /> : a.club_name || a.department_code || '—',
                <Badge s={a.account_status} />,
                a.last_login_at ? formatDateTime(a.last_login_at) : <span className="text-mute">Never</span>,
                a.email === user.email ? <span className="text-xs text-mute">Your login</span> : (
                  <div className="flex flex-wrap justify-end gap-1.5">
                    <button type="button" className={GHOST_SM} disabled={!!logins} onClick={() => reset(a)} aria-label={`Reset the password of ${who(a)}`}>Reset password</button>
                    <button type="button" className={GHOST_SM} onClick={() => toggle(a)} aria-label={`${a.account_status === 'ACTIVE' ? 'Disable' : 'Enable'} ${who(a)}`}>{a.account_status === 'ACTIVE' ? 'Disable' : 'Enable'}</button>
                  </div>
                ),
              ]))} />
            <Pager noun="logins" paged={{ total, page, pages: Math.max(1, Math.ceil(total / size)), size, setSize: (n) => { setSize(n); setPage(1); }, setPage, start: (page - 1) * size, shown: items }} />
          </>
        )}
      </Card>
      <Drawer open={!!drawer} onClose={() => setDrawer(null)} title={drawer === 'batch' ? 'Logins for a student batch' : 'Create a login'}>
        {drawer === 'one' && <CreateForm clubs={clubs.data || []} departments={departments.data || []} summary={s} onDone={done} onCancel={() => setDrawer(null)} />}
        {drawer === 'batch' && <BatchForm departments={departments.data || []} onDone={done} onCancel={() => setDrawer(null)} />}
      </Drawer>
    </Page>
  );
}
