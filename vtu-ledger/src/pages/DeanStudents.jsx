import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useToast } from '../context/ToastContext.jsx';
import { useConfirm } from '../context/ConfirmContext.jsx';
import { api } from '../api/client.js';
import { useApi } from '../hooks/useApi.js';
import { formatPoints, statusLabel } from '../utils/format.js';
import { Page, Card, Field, Badge, Table, row, Loading, ErrorState, FilterBar, SearchInput, Pager, usePaged, BTN, GHOST_SM, INPUT, SELECTED, StudentIds } from '../components/ui.jsx';
import { Tabs, TabPanel, useTabParam } from '../components/Tabs.jsx';
import { DrawerSection } from '../components/Drawer.jsx';
import { useRevokeAward } from '../components/useRevokeAward.jsx';
import { StudentDrawer } from '../components/StudentDetail.jsx';
import StudentImport from '../components/StudentImport.jsx';
import ProgramMappings from '../components/ProgramMappings.jsx';
import { AdmissionYearFilter, SemesterFilter, semesterColumn, semesterLabel, useStudentFilters } from '../components/StudentFilters.jsx';

const STUDENT_STATUSES = ['ACTIVE', 'GRADUATED', 'INACTIVE', 'ARCHIVED'];

function RevokeButton({ award, student, onDone }) {
  const revoke = useRevokeAward(onDone);
  return <button type="button" className={GHOST_SM} onClick={() => revoke({ ...award, student: `${student.name} (${student.usn})` })}>Revoke…</button>;
}

/** Dean-only lifecycle change (POST /students/{usn}/status). Records are never deleted. */
function StatusChange({ student, onChanged }) {
  const toast = useToast();
  const confirm = useConfirm();
  const [target, setTarget] = useState(student.student_status);
  const [reason, setReason] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    if (target === student.student_status) { setError('Choose a status different from the current one.'); return; }
    if (!reason.trim()) { setError('Give a reason for the change; it is recorded in the audit log.'); return; }
    setError('');
    const effect = target === 'ACTIVE'
      ? 'An active student can submit new point requests.'
      : `Only active students can submit new point requests, so ${student.name} will not be able to submit new ones.`;
    await confirm({
      title: `Change status to ${statusLabel(target)}?`,
      body: `${student.name} (${student.usn}) moves from ${statusLabel(student.student_status)} to ${statusLabel(target)}.\n${effect}`,
      details: ['Login, read access to their history, their open requests and their existing awards are not affected.', 'Nothing is deleted.'],
      confirmLabel: 'Change status',
      run: async () => {
        setBusy(true);
        try {
          const out = await api.post(`/students/${encodeURIComponent(student.usn)}/status`, { student_status: target, reason: reason.trim() });
          toast(`${out.name} is now ${statusLabel(out.student_status)}.`);
          setReason('');
          onChanged();
        } catch (err) {
          setError(err.message);           // e.g. 409 when the status is unchanged
          toast(err);
        } finally {
          setBusy(false);
        }
      },
    });
  };

  return (
    <form onSubmit={submit} className="grid gap-3 sm:grid-cols-3" noValidate>
      <Field label="New status">
        <select className={INPUT} value={target} onChange={(e) => { setTarget(e.target.value); setError(''); }} disabled={busy}>
          {STUDENT_STATUSES.map((s) => <option key={s} value={s}>{statusLabel(s)}{s === student.student_status ? ' (current)' : ''}</option>)}
        </select>
      </Field>
      <Field label="Reason *" className="sm:col-span-2">
        <input className={INPUT} maxLength={2000} value={reason} onChange={(e) => { setReason(e.target.value); setError(''); }} placeholder="e.g. Completed the programme" disabled={busy} />
      </Field>
      {error && <p className="text-sm text-err sm:col-span-3" role="alert">{error}</p>}
      <div className="flex flex-wrap items-center justify-between gap-3 sm:col-span-3">
        <p className="text-xs text-mute">Only active students may submit new requests. Nothing is deleted.</p>
        <button className={BTN} type="submit" disabled={busy}>{busy ? 'Saving…' : 'Change status'}</button>
      </div>
    </form>
  );
}

const AWAITING_USN = /^RVCE/;

/** Dean only: replace the admission number a student is registered under by the USN that VTU issued. */
function AssignUsn({ student, onAssigned }) {
  const toast = useToast();
  const confirm = useConfirm();
  const [usn, setUsn] = useState('');
  const [error, setError] = useState('');
  const submit = async (e) => {
    e.preventDefault();
    const next = usn.replace(/\s+/g, '').toUpperCase();
    if (!/^1RV\d{2}[A-Z]{2}\d{3}$/.test(next)) { setError('Enter the official USN, like 1RV25CS401.'); return; }
    await confirm({
      title: `Assign ${next} to ${student.name}?`,
      body: `The student is registered as ${student.usn}. From now on ${next} is their USN.`,
      details: ['Their points, requests, documents and login stay with them.', `${student.usn} keeps working for sign-in, search and signed lists.`, 'An official USN cannot be changed here afterwards, so check it against the VTU list.'],
      confirmLabel: 'Assign USN',
      run: async () => {
        try {
          const out = await api.post(`/students/${encodeURIComponent(student.usn)}/assign-usn`, { new_usn: next });
          toast(`${out.name} now has the USN ${out.usn}.`);
          onAssigned(out);
        } catch (err) { setError(err.message); toast(err); }
      },
    });
  };
  return (
    <form onSubmit={submit} className="flex flex-wrap items-end gap-3" noValidate>
      <Field label="USN issued by VTU" className="w-56" error={error}>
        <input className={`${INPUT} font-mono`} maxLength={20} value={usn} onChange={(e) => { setUsn(e.target.value); setError(''); }} placeholder="1RV25CS401" />
      </Field>
      <button type="submit" className={BTN} disabled={!usn.trim()}>Assign USN</button>
      <p className="w-full text-xs text-mute">This student is registered under their admission number.</p>
    </form>
  );
}

function Directory({ departments, reloadKey, onChanged }) {
  const [params, setParams] = useSearchParams();
  const department = params.get('department') || '';
  const selected = params.get('usn');
  const setParam = (k, v) => setParams((p) => { const n = new URLSearchParams(p); if (v) n.set(k, v); else n.delete(k); return n; }, { replace: true });
  const f = useStudentFilters();
  const { data, error, loading, reload } = useApi(
    ({ signal }) => api.get('/students', { signal, query: { ...f.query, ...(department ? { department } : {}) } }),
    [...f.deps, department, reloadKey]);
  const paged = usePaged(data || [], JSON.stringify([f.query, department]));
  const deptName = (code) => (departments.data || []).find((d) => d.department_code === code)?.department_name;

  return (
    <Card>
      <FilterBar className="mb-4">
        <SearchInput value={f.q} onChange={f.setQ} placeholder="Name, USN or admission number…" label="Search students" />
        <SemesterFilter value={f.semester} onChange={f.setSemester} />
        <AdmissionYearFilter value={f.year} onChange={f.setYear} />
        <select className={`${INPUT} w-full sm:w-64`} value={department} onChange={(e) => setParam('department', e.target.value)} aria-label="Department">
          <option value="">All departments</option>
          {(departments.data || []).map((d) => <option key={d.department_code} value={d.department_code}>{d.department_code} · {d.department_name} ({d.students})</option>)}
        </select>
        {data && <span className="text-xs text-mute" role="status">{loading ? 'Searching…' : `${data.length.toLocaleString('en-IN')} student(s)`}</span>}
      </FilterBar>
      {error && <ErrorState error={error} onRetry={reload} />}
      {loading && !data ? <Loading label="Loading students…" /> : (
        <>
          <Table cols={['Student', { label: 'Dept', className: 'hidden sm:table-cell' }, { ...semesterColumn(f.order, f.cycleOrder), className: 'hidden md:table-cell' }, { label: 'Entry', className: 'hidden lg:table-cell' }, { label: 'Status', className: 'hidden sm:table-cell' }, 'Points', { label: '', key: 'a' }]}
            empty={f.filtered || department ? 'No students match these filters.' : 'No students found.'}
            rows={paged.shown.map((s) => row(s.usn, [
              <div className="min-w-[9rem]"><div className="font-medium text-ink">{s.name}</div><StudentIds s={s} /></div>,
              s.department_code,
              s.current_semester == null ? <span className="text-xs text-mute">{semesterLabel(null)}</span> : s.current_semester,
              statusLabel(s.entry_type),
              <Badge s={s.student_status} />,
              <div className="whitespace-nowrap"><span className="font-semibold tabular-nums text-ink">{formatPoints(s.earned_points)}</span><span className="text-xs text-mute"> / {formatPoints(s.required_points)}</span>
                <div className="mt-0.5"><Badge s={s.target_reached ? 'Target reached' : 'Below target'} tone={s.target_reached ? 'ok' : 'warn'} /></div></div>,
              <div className="flex justify-end"><button type="button" className={GHOST_SM} onClick={() => setParam('usn', s.usn)}>Open<span className="sr-only"> {s.name}</span></button></div>,
            ], selected === s.usn ? SELECTED : ''))} />
          <Pager paged={paged} noun="students" />
        </>
      )}
      <StudentDrawer usn={selected} onClose={() => setParam('usn', null)} departmentName={deptName}
        ledgerAction={(l, s, refresh) => l.status === 'ACTIVE' && <RevokeButton award={l} student={s} onDone={() => { refresh(); reload(); onChanged(); }} />}>
        {(s, refresh) => (<>
          {AWAITING_USN.test(s.usn) && (
            <DrawerSection title="Official USN">
              <AssignUsn key={s.usn} student={s} onAssigned={(out) => { setParam('usn', out.usn); reload(); }} />
            </DrawerSection>
          )}
          <DrawerSection title="Student status">
            <StatusChange key={`${s.usn}-${s.student_status}`} student={s} onChanged={() => { refresh(); reload(); onChanged(); }} />
          </DrawerSection>
        </>)}
      </StudentDrawer>
    </Card>
  );
}

export default function DeanStudents() {
  const [tab, setTab] = useTabParam(['directory', 'mappings', 'import']);
  const [mappingVersion, setMappingVersion] = useState(0);
  const [reloadKey, setReloadKey] = useState(0);
  const departments = useApi(({ signal }) => api.get('/departments', { signal }), []);
  const refresh = () => { setReloadKey((k) => k + 1); departments.reload(); };

  return (
    <Page title="Students" sub="Every student with backend point totals. Change a lifecycle status, review department mappings or import from a CSV. Nothing is ever deleted.">
      <Tabs id="students" label="Students" value={tab} onChange={setTab} tabs={[
        { key: 'directory', label: 'Directory' },
        { key: 'mappings', label: 'Department mappings' },
        { key: 'import', label: 'Import' },
      ]} />
      <TabPanel id="students" tab={tab}>
        {tab === 'directory' && <Directory departments={departments} reloadKey={reloadKey} onChanged={() => departments.reload()} />}
        {tab === 'mappings' && <ProgramMappings onChanged={() => setMappingVersion((v) => v + 1)} />}
        {tab === 'import' && <StudentImport onImported={refresh} mappingVersion={mappingVersion} />}
      </TabPanel>
    </Page>
  );
}
