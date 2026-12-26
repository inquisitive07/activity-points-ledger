import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useAuth } from '../context/AuthContext.jsx';
import { api } from '../api/client.js';
import { useApi } from '../hooks/useApi.js';
import { formatPoints, progressPercent, statusLabel } from '../utils/format.js';
import { Page, Card, Badge, Table, row, Loading, ErrorState, StatGroup, ProgressBar, FilterBar, SearchInput, Pager, usePaged, GHOST, GHOST_SM, INPUT, INPUT_AUTO, SELECTED, StudentIds } from '../components/ui.jsx';
import { Tabs, TabPanel, useTabParam } from '../components/Tabs.jsx';
import { Drawer, DrawerSection } from '../components/Drawer.jsx';
import { StudentDrawer } from '../components/StudentDetail.jsx';
import { DocumentList } from '../components/Documents.jsx';
import { RequestCell, RequestEvent, RequestFacts, RequestStage, RequestTimeline, StudentCell, requestEventText } from '../components/Review.jsx';
import { AdmissionYearFilter, SemesterFilter, semesterColumn, semesterLabel, useStudentFilters } from '../components/StudentFilters.jsx';
import { ExportButtons } from '../components/ExportButtons.jsx';
import { REQUEST_TYPES } from '../domain.js';

const TARGET_FILTERS = { ALL: 'All students', BELOW: 'Below target', NEAR: 'Close to target (75%+)', REACHED: 'Target reached' };
const REQUEST_STATUSES = ['PENDING_CLUB', 'PENDING_DEAN', 'APPROVED', 'REJECTED', 'RESOLVED', 'WITHDRAWN'];
/** Display grouping only: at least 75% of the requirement earned but the target not yet reached. */
const isNear = (s) => !s.target_reached && progressPercent(s.earned_points, s.required_points) >= 75;
const byTarget = (filter) => (s) => filter === 'ALL' || (filter === 'REACHED' ? s.target_reached : filter === 'NEAR' ? isNear(s) : !s.target_reached);

/** Department overview: tallies of backend values (target_reached, status), never a points calculation. */
function Overview({ students, requests, departmentName, onOpen, goTo }) {
  const all = students.data || [];
  const reached = all.filter((s) => s.target_reached).length;
  const active = all.filter((s) => s.student_status === 'ACTIVE').length;
  const near = all.filter(isNear).sort((a, b) => progressPercent(b.earned_points, b.required_points) - progressPercent(a.earned_points, a.required_points));
  const reqs = requests.data || [];
  const pct = all.length ? Math.round((reached / all.length) * 100) : 0;
  const bySem = [1, 2, 3, 4, 5, 6, 7, 8, null].map((sem) => {
    const inSem = all.filter((s) => s.current_semester === sem);
    return { sem, total: inSem.length, reached: inSem.filter((s) => s.target_reached).length };
  }).filter((x) => x.total);

  if (students.error && !students.data) return <ErrorState error={students.error} title="Could not load the department" onRetry={students.reload} />;
  if (students.loading && !students.data) return <Loading label="Loading your department…" />;
  return (
    <>
      <StatGroup items={[
        { label: 'Students', value: all.length.toLocaleString('en-IN'), hint: `${active.toLocaleString('en-IN')} active · ${(all.length - active).toLocaleString('en-IN')} other status` },
        { label: 'Target reached', value: reached.toLocaleString('en-IN'), hint: `${pct}% of the department`, tone: 'ok' },
        { label: 'Below target', value: (all.length - reached).toLocaleString('en-IN'), hint: `${near.length} close to target`, tone: all.length - reached ? 'warn' : 'ok' },
        { label: 'Open requests', value: reqs.filter((r) => ['PENDING_CLUB', 'PENDING_DEAN'].includes(r.status)).length, hint: 'Pending club or Dean' },
      ]} />
      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Completion by semester" sub={`${departmentName}: share of students who reached their target`}>
          <ul className="space-y-3">
            {bySem.map((x) => (
              <li key={String(x.sem)}>
                <div className="mb-1 flex justify-between text-xs"><span className="text-ink">{x.sem == null ? 'Semester not recorded' : `Semester ${x.sem}`}</span><span className="tabular-nums text-mute">{x.reached} of {x.total}</span></div>
                <ProgressBar value={progressPercent(x.reached, x.total)} tone="brand" label={`${x.sem == null ? 'Semester not recorded' : `Semester ${x.sem}`} completion`} />
              </li>
            ))}
          </ul>
        </Card>
        <Card title="Request status" sub="Requests from students of your department">
          {requests.error ? <ErrorState error={requests.error} onRetry={requests.reload} /> : requests.loading && !requests.data ? <Loading compact /> : (
            <ul className="-my-2 divide-y divide-line">
              {REQUEST_STATUSES.map((st) => (
                <li key={st} className="flex items-center justify-between gap-3 py-2.5">
                  <Badge s={st} />
                  <button type="button" className="text-sm font-semibold tabular-nums text-ink hover:text-primary" onClick={() => goTo('requests', st)}>
                    {reqs.filter((r) => r.status === st).length}<span className="sr-only"> {statusLabel(st)} requests: show</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
      <Card title="Close to target" sub="Below target with at least 75% of the required points" actions={near.length > 0 && <button type="button" className={GHOST_SM} onClick={() => goTo('students', 'NEAR')}>Show all</button>}>
        <Table cols={['Student', { label: 'Semester', className: 'hidden sm:table-cell' }, 'Points', { label: '', key: 'a' }]} empty="No student is close to the target right now."
          rows={near.slice(0, 8).map((s) => row(s.usn, [
            <div><div className="font-medium text-ink">{s.name}</div><StudentIds s={s} /></div>,
            semesterLabel(s.current_semester),
            <span className="whitespace-nowrap tabular-nums">{formatPoints(s.earned_points)} / {formatPoints(s.required_points)} <span className="text-xs text-mute">({formatPoints(s.remaining_points)} to go)</span></span>,
            <div className="flex justify-end"><button type="button" className={GHOST_SM} onClick={() => onOpen(s.usn)}>Open<span className="sr-only"> {s.name}</span></button></div>,
          ]))} />
      </Card>
    </>
  );
}

/**
 * Student list. Without a search, semester filter or sort it reuses the department list already loaded for the
 * overview; only a narrowed or sorted view asks the backend again.
 */
function Students({ students, target, setTarget, selected, onOpen }) {
  const f = useStudentFilters();
  const narrowed = f.filtered || !!f.order;
  const list = useApi(({ signal }) => api.get('/students', { signal, query: f.query }), f.deps, { enabled: narrowed });
  const source = narrowed ? list : students;
  const shown = (source.data || []).filter(byTarget(target));
  const paged = usePaged(shown, JSON.stringify([f.query, target]));
  const [lookup, setLookup] = useState('');

  return (
    <Card>
      <FilterBar className="mb-4">
        <SearchInput value={f.q} onChange={f.setQ} placeholder="Name, USN or admission number…" label="Search students" />
        <SemesterFilter value={f.semester} onChange={f.setSemester} />
        <AdmissionYearFilter value={f.year} onChange={f.setYear} />
        <select className={`${INPUT} w-full sm:w-52`} value={target} onChange={(e) => setTarget(e.target.value)} aria-label="Target">
          {Object.entries(TARGET_FILTERS).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
        </select>
        <form className="flex w-full gap-2 sm:ml-auto sm:w-auto" onSubmit={(e) => { e.preventDefault(); if (lookup.trim()) onOpen(lookup.trim().toUpperCase()); }}>
          <input className={`${INPUT_AUTO} w-full font-mono sm:w-36`} placeholder="Open by USN" aria-label="Open a student by USN" value={lookup} onChange={(e) => setLookup(e.target.value)} />
          <button type="submit" className={GHOST} disabled={!lookup.trim()}>Open</button>
        </form>
      </FilterBar>
      {source.data && <p className="-mt-2 mb-3 text-xs text-mute" role="status">{source.loading ? 'Searching…' : `${shown.length.toLocaleString('en-IN')} student(s)`}</p>}
      {source.error && <ErrorState error={source.error} title="Could not load students" onRetry={source.reload} />}
      {source.loading && !source.data ? <Loading label="Loading students…" /> : (
        <>
          <Table cols={['Student', { ...semesterColumn(f.order, f.cycleOrder), className: 'hidden sm:table-cell' }, { label: 'Entry', className: 'hidden lg:table-cell' }, { label: 'Status', className: 'hidden md:table-cell' }, 'Points', { label: '', key: 'a' }]}
            empty={f.filtered || target !== 'ALL' ? 'No students match these filters.' : 'No students in your department.'}
            rows={paged.shown.map((s) => row(s.usn, [
              <div className="min-w-[9rem]"><div className="font-medium text-ink">{s.name}</div><StudentIds s={s} /></div>,
              s.current_semester == null ? <span className="text-xs text-mute">{semesterLabel(null)}</span> : s.current_semester,
              statusLabel(s.entry_type),
              <Badge s={s.student_status} />,
              <div className="whitespace-nowrap"><span className="font-semibold tabular-nums text-ink">{formatPoints(s.earned_points)}</span><span className="text-xs text-mute"> / {formatPoints(s.required_points)}</span>
                <div className="mt-0.5"><Badge s={s.target_reached ? 'Target reached' : 'Below target'} tone={s.target_reached ? 'ok' : 'warn'} /></div></div>,
              <div className="flex justify-end"><button type="button" className={GHOST_SM} onClick={() => onOpen(s.usn)}>Open<span className="sr-only"> {s.name}</span></button></div>,
            ], selected === s.usn ? SELECTED : ''))} />
          <Pager paged={paged} noun="students" />
        </>
      )}
    </Card>
  );
}

function Requests({ requests, status, setStatus }) {
  const [type, setType] = useState('');
  const [q, setQ] = useState('');
  const [open, setOpen] = useState(null);
  const term = q.trim().toLowerCase();
  const list = (requests.data || [])
    .filter((r) => !status || r.status === status).filter((r) => !type || r.request_type === type)
    .filter((r) => !term || `${r.student_name} ${r.usn} ${r.event_name || ''} ${r.claimed_event_name || ''}`.toLowerCase().includes(term))
    .sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  const paged = usePaged(list, `${status}|${type}|${term}`, 25);
  return (
    <Card>
      <FilterBar className="mb-4">
        <SearchInput value={q} onChange={setQ} placeholder="Search student or event…" label="Search requests" />
        <select className={`${INPUT} w-full sm:w-44`} value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status">
          <option value="">All statuses</option>
          {REQUEST_STATUSES.map((s) => <option key={s} value={s}>{statusLabel(s)}</option>)}
        </select>
        <select className={`${INPUT} w-full sm:w-44`} value={type} onChange={(e) => setType(e.target.value)} aria-label="Request type">
          <option value="">All request types</option>
          {REQUEST_TYPES.map((t) => <option key={t} value={t}>{statusLabel(t)}</option>)}
        </select>
      </FilterBar>
      {requests.error && <ErrorState error={requests.error} title="Could not load requests" onRetry={requests.reload} />}
      {requests.loading && !requests.data ? <Loading label="Loading requests…" /> : (
        <>
          <Table cols={['Request', 'Student', { label: 'Event', className: 'hidden md:table-cell' }, { label: 'Claimed', className: 'hidden sm:table-cell' }, 'Progress', { label: '', key: 'a' }]}
            empty="No requests match these filters."
            rows={paged.shown.map((r) => row(r.request_id, [
              <RequestCell request={r} />, <StudentCell request={r} />, <RequestEvent request={r} />, formatPoints(r.claimed_points), <RequestStage request={r} />,
              <div className="flex justify-end"><button type="button" className={GHOST_SM} onClick={() => setOpen(r)}>Details<span className="sr-only"> of request {r.request_id}</span></button></div>,
            ], open?.request_id === r.request_id ? SELECTED : ''))} />
          <Pager paged={paged} noun="requests" />
        </>
      )}
      <Drawer open={!!open} onClose={() => setOpen(null)} size="xl" title={open ? `Request #${open.request_id} · ${open.student_name}` : ''} sub={open ? `${statusLabel(open.request_type)} · ${requestEventText(open)} · read-only` : null}>
        {open && (
          <>
            <RequestFacts request={open} />
            <DrawerSection title="Supporting documents"><DocumentList key={open.request_id} query={{ request_id: open.request_id }} empty="No documents are attached to this request." /></DrawerSection>
            <DrawerSection title="Progress"><RequestTimeline request={open} /></DrawerSection>
          </>
        )}
      </Drawer>
    </Card>
  );
}

/** HOD · department view. Strictly read-only; the backend restricts every call to the HOD's department. */
export default function Hod() {
  const { user } = useAuth();
  const [params, setParams] = useSearchParams();
  const [tab] = useTabParam(['overview', 'students', 'requests']);
  const selected = params.get('usn');
  const [reqStatus, setReqStatus] = useState('');
  const update = (fn) => setParams((p) => { const n = new URLSearchParams(p); fn(n); return n; }, { replace: true });
  const target = TARGET_FILTERS[params.get('target')] ? params.get('target') : 'ALL';
  const setTarget = (v) => update((n) => { if (v === 'ALL') n.delete('target'); else n.set('target', v); });
  const setTab = (k) => update((n) => { if (k === 'overview') n.delete('tab'); else n.set('tab', k); });
  const openStudent = (usn) => update((n) => { if (usn) n.set('usn', usn); else n.delete('usn'); });

  const students = useApi(({ signal }) => api.get('/students', { signal }), []);
  const requests = useApi(({ signal }) => api.get('/requests', { signal }), []);
  const departments = useApi(({ signal }) => api.get('/departments', { signal }), []);
  const dept = (departments.data || []).find((d) => d.department_code === user.department_code);
  const departmentName = dept ? dept.department_name : user.department_code;
  const goTo = (k, filter) => { if (k !== 'students') setReqStatus(filter); update((n) => { n.set('tab', k); if (k === 'students') n.set('target', filter); }); };

  return (
    <Page title={departmentName} sub={`Read-only view of ${user.department_code}: students, awards, requests and documents of your department only.`}
      actions={<><ExportButtons report="students" label="Students" /><ExportButtons report="requests" label="Requests" /></>}>
      <Tabs id="hod" label="Department" value={tab} onChange={setTab} tabs={[
        { key: 'overview', label: 'Overview' },
        { key: 'students', label: 'Students', count: students.data ? students.data.length : null },
        { key: 'requests', label: 'Requests', count: requests.data ? requests.data.length : null },
      ]} />
      <TabPanel id="hod" tab={tab}>
        {tab === 'overview' && <Overview students={students} requests={requests} departmentName={departmentName} onOpen={openStudent} goTo={goTo} />}
        {tab === 'students' && <Students students={students} target={target} setTarget={setTarget} selected={selected} onOpen={openStudent} />}
        {tab === 'requests' && <Requests requests={requests} status={reqStatus} setStatus={setReqStatus} />}
      </TabPanel>
      <StudentDrawer usn={selected} onClose={() => openStudent(null)} departmentName={(c) => (c === user.department_code && dept ? dept.department_name : null)}>
        {(s) => (
          <DrawerSection title="Requests">
            <Table cols={['Request', { label: 'Event', className: 'hidden sm:table-cell' }, 'Progress']} empty="No requests from this student."
              rows={(requests.data || []).filter((r) => r.usn === s.usn).map((r) => row(r.request_id, [<RequestCell request={r} />, <RequestEvent request={r} />, <RequestStage request={r} />]))} />
          </DrawerSection>
        )}
      </StudentDrawer>
    </Page>
  );
}
