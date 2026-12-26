import { useState } from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import { api } from '../api/client.js';
import { useApi } from '../hooks/useApi.js';
import { formatDateTime, formatPoints, progressPercent } from '../utils/format.js';
import { Page, Card, Field, Badge, Table, row, Loading, ErrorState, FilterBar, ProgressBar, BTN, GHOST, GHOST_SM, INPUT, INPUT_AUTO, SELECTED, Pager, usePaged, StudentIds } from '../components/ui.jsx';
import { Tabs, TabPanel, useTabParam } from '../components/Tabs.jsx';
import { ExportButtons } from '../components/ExportButtons.jsx';
import { Drawer, DrawerSection } from '../components/Drawer.jsx';

/**
 * Suggestions only (the filters accept any text): the action and entity names the backend currently writes
 * (app/audit.py callers). The backend matches action case-insensitively, entity_type exactly, user_email lower-cased.
 */
const KNOWN_ACTIONS = [
  'LOGIN', 'LOGIN_FAILED', 'LOGIN_REJECTED', 'LOGOUT',
  'ACCOUNT_CREATED', 'ACCOUNT_STATUS_CHANGED', 'PASSWORD_RESET', 'PASSWORD_CHANGED', 'DEMO_STUDENT_ACCOUNTS_CREATED', 'DEAN_ACCOUNT_CREATED', 'REAL_DATABASE_CREATED',
  'STUDENT_STATUS_CHANGED', 'STUDENT_USN_ASSIGNED', 'STUDENT_ADMISSION_NUMBERS_FILLED', 'STUDENT_SEMESTERS_ASSUMED', 'REPORT_EXPORTED', 'CLUB_CREATED', 'CLUB_UPDATED', 'STUDENTS_IMPORTED', 'PROGRAM_MAPPING_VERIFIED', 'PROGRAM_MAPPING_REVOKED',
  'EVENT_CREATED', 'EVENT_UPDATED', 'EVENT_STATUS_CHANGED',
  'DOCUMENT_UPLOADED', 'DOCUMENT_ARCHIVED', 'DOCUMENT_DELETED',
  'REQUEST_SUBMITTED', 'REQUEST_WITHDRAWN', 'REQUEST_DOCUMENT_ATTACHED', 'REQUEST_CLUB_VERIFIED', 'REQUEST_CLUB_REJECTED',
  'REQUEST_APPROVED', 'REQUEST_REJECTED', 'REQUEST_RESOLVED',
  'LEDGER_AWARD_CREATED', 'LEDGER_AWARD_SUPERSEDED', 'LEDGER_AWARD_REVOKED', 'LEDGER_DOCUMENT_LINKED',
  'OCR_BATCH_CREATED', 'OCR_BATCH_PROCESSING', 'OCR_BATCH_REVIEW_READY', 'OCR_BATCH_FAILED', 'OCR_BATCH_MARKED_FAILED',
  'OCR_BATCH_RETRIED', 'OCR_BATCH_VALID_CONFIRMED', 'OCR_BATCH_COMMITTED',
  'OCR_BATCH_RECHECKED', 'OCR_BATCH_BULK_CONFIRMED', 'OCR_BATCH_BULK_DISMISSED', 'OCR_BATCH_BULK_REOPENED', 'OCR_BATCH_DISCARDED', 'OCR_BATCH_LATE_AWARDS', 'OCR_EVENT_ATTACHED', 'OCR_RECORD_ADDED',
  'OCR_RECORD_CORRECTED', 'OCR_RECORD_CONFIRMED', 'OCR_RECORD_DISMISSED', 'OCR_RECORD_REOPENED',
];
const KNOWN_ENTITIES = ['user_account', 'student', 'event', 'document', 'point_request', 'point_ledger', 'ocr_batch', 'ocr_record', 'program_mapping', 'club', 'report'];
const PAGE_SIZES = [25, 50, 100, 200];                  // backend limit is 1-200
const EMPTY_FILTERS = { action: '', entity_type: '', entity_id: '', user_email: '' };

/** JSON text with object keys sorted, so two values compare equal regardless of key order. */
function stable(value) {
  if (value === undefined) return 'undefined';
  return JSON.stringify(value, (_, v) => (v && typeof v === 'object' && !Array.isArray(v)
    ? Object.fromEntries(Object.keys(v).sort().map((k) => [k, v[k]])) : v));
}

/** One JSONB value: absent key, null, scalar, or nested object/array (pretty-printed). */
function JsonValue({ value }) {
  if (value === undefined) return <span className="text-mute italic">absent</span>;
  if (value === null) return <span className="text-mute font-mono">null</span>;
  if (typeof value === 'object') return <pre className="font-mono text-xs whitespace-pre-wrap break-all">{JSON.stringify(value, null, 2)}</pre>;
  if (typeof value === 'string') return <span className="font-mono text-xs break-all">"{value}"</span>;
  return <span className="font-mono text-xs">{String(value)}</span>;
}

/** Key-by-key comparison of old_values and new_values; changed keys are highlighted. Either side may be null. */
function ValueDiff({ oldValues, newValues }) {
  if (oldValues == null && newValues == null) return <p className="text-xs text-mute">No values recorded for this entry.</p>;
  const keys = [...new Set([...Object.keys(oldValues || {}), ...Object.keys(newValues || {})])].sort();
  if (!keys.length) return <p className="text-xs text-mute">Empty values.</p>;
  return (
    <div className="relative overflow-x-auto rounded-lg border border-line"><table className="w-full text-xs">
      <thead><tr className="bg-canvas text-mute">
        <th className="w-40 p-2 text-left font-medium">Field</th>
        <th className="p-2 text-left font-medium">Old {oldValues == null && <span>(none recorded)</span>}</th>
        <th className="p-2 text-left font-medium">New {newValues == null && <span>(none recorded)</span>}</th>
      </tr></thead>
      <tbody>
        {keys.map((k) => {
          const before = oldValues?.[k];
          const after = newValues?.[k];
          const changed = oldValues != null && newValues != null && stable(before) !== stable(after);
          return (
            <tr key={k} className={`border-t border-line align-top ${changed ? 'bg-warn-soft' : ''}`}>
              <td className="p-2 font-mono">{k}{changed && <span className="ml-1 font-sans text-[10px] font-semibold uppercase text-warn">changed</span>}</td>
              <td className={`p-2 ${changed ? 'text-err' : ''}`}>{oldValues == null ? '' : <JsonValue value={before} />}</td>
              <td className={`p-2 ${changed ? 'text-ok' : ''}`}>{newValues == null ? '' : <JsonValue value={after} />}</td>
            </tr>
          );
        })}
      </tbody>
    </table></div>
  );
}

/** Dean · audit log (GET /audit). Read-only: the log is append-only in the database, and nothing here writes. */
function AuditLog() {
  const [draft, setDraft] = useState(EMPTY_FILTERS);
  const [filters, setFilters] = useState(EMPTY_FILTERS);
  const [limit, setLimit] = useState(50);
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState(null);
  const [problem, setProblem] = useState('');

  const key = JSON.stringify([filters, limit, offset]);
  const { data, error, loading, reload } = useApi(({ signal }) => api.get('/audit', { signal, query: { ...filters, limit, offset } }), [key]);

  const apply = (e) => {
    e.preventDefault();
    const next = Object.fromEntries(Object.entries(draft).map(([k, v]) => [k, v.trim()]));
    if (next.entity_id && !/^\d+$/.test(next.entity_id)) { setProblem('Entity ID must be a whole number.'); return; }
    setProblem(''); setFilters(next); setOffset(0); setOpen(null);
  };
  const clear = () => { setDraft(EMPTY_FILTERS); setFilters(EMPTY_FILTERS); setOffset(0); setOpen(null); setProblem(''); };
  const go = (o) => { setOffset(Math.max(0, o)); setOpen(null); };
  const set = (k) => (e) => setDraft((d) => ({ ...d, [k]: e.target.value }));
  const active = Object.values(filters).some(Boolean);

  const total = data?.total ?? 0;
  const items = data?.items || [];
  const first = items.length ? offset + 1 : 0;
  const last = offset + items.length;

  return (
    <Card title="System audit log" sub="Newest first. The log is append-only.">
      <form onSubmit={apply} className="mb-3 grid items-end gap-3 sm:grid-cols-2 lg:grid-cols-5" noValidate>
        <Field label="Action">
          <input className={INPUT} list="audit-actions" placeholder="e.g. REQUEST_APPROVED" value={draft.action} onChange={set('action')} />
          <datalist id="audit-actions">{KNOWN_ACTIONS.map((a) => <option key={a} value={a} />)}</datalist>
        </Field>
        <Field label="Entity type">
          <input className={INPUT} list="audit-entities" placeholder="e.g. point_request" value={draft.entity_type} onChange={set('entity_type')} />
          <datalist id="audit-entities">{KNOWN_ENTITIES.map((a) => <option key={a} value={a} />)}</datalist>
        </Field>
        <Field label="Entity ID">
          <input className={INPUT} inputMode="numeric" placeholder="e.g. 8" value={draft.entity_id} onChange={set('entity_id')} />
        </Field>
        <Field label="User email">
          <input className={INPUT} type="email" placeholder="name@vtu.edu.in" value={draft.user_email} onChange={set('user_email')} />
        </Field>
        <div className="flex gap-2">
          <button type="submit" className={BTN}>Apply</button>
          <button type="button" className={GHOST} onClick={clear} disabled={!active && !Object.values(draft).some((v) => v.trim())}>Clear</button>
        </div>
        {problem && <p className="text-sm text-err sm:col-span-2 lg:col-span-5" role="alert">{problem}</p>}
      </form>
      <p className="mb-4 text-xs text-mute">
        Entries keyed by text (accounts, students) have entity ID 0; the email or USN is in the values. The log is append-only.
      </p>

      {error && <ErrorState error={error} title="Could not load the audit log" onRetry={reload} />}
      {loading && !data ? <Loading label="Loading audit log…" /> : (
        <>
          <Table cols={['Time', { label: 'User', className: 'hidden md:table-cell' }, 'Action', { label: 'Entity', className: 'hidden sm:table-cell' }, { label: 'IP address', className: 'hidden xl:table-cell' }, { label: '', key: 'a' }]}
            empty={active ? 'No audit entries match these filters.' : 'The audit log is empty.'}
            rows={items.map((a) => row(a.audit_id, [
              <span className="text-xs whitespace-nowrap" title={a.created_at}>{formatDateTime(a.created_at)}</span>,
              <span className="text-xs break-all">{a.user_email || <span className="text-mute">system</span>}</span>,
              <span className="font-mono text-xs">{a.action}</span>,
              <span className="text-xs whitespace-nowrap"><span className="font-mono">{a.entity_type}</span> {a.entity_id ? `#${a.entity_id}` : <span className="text-mute" title="Keyed by text; see the values">—</span>}</span>,
              <span className="font-mono text-xs">{a.ip_address || '—'}</span>,
              (a.old_values || a.new_values)
                ? <div className="flex justify-end"><button type="button" className={GHOST_SM} onClick={() => setOpen(a.audit_id)}>Values<span className="sr-only"> of entry {a.audit_id}</span></button></div>
                : <span className="block text-right text-xs text-mute">No values</span>,
            ], open === a.audit_id ? SELECTED : ''))} />

          <div className="mt-4 flex flex-wrap items-center gap-3 border-t border-line pt-3 text-sm">
            <span className="text-xs text-mute" role="status">
              {total ? `Showing ${first}–${last} of ${total}` : ''}{loading ? ' · Loading…' : ''}
            </span>
            {offset > 0 && offset >= total && total > 0 && (
              <button type="button" className={GHOST} onClick={() => go(0)}>Back to first page</button>
            )}
            <label className="text-xs text-mute ml-auto flex items-center gap-1">Per page
              <select className={`${INPUT_AUTO} w-20`} value={limit} onChange={(e) => { setLimit(Number(e.target.value)); go(0); }}>
                {PAGE_SIZES.map((n) => <option key={n} value={n}>{n}</option>)}
              </select>
            </label>
            <button type="button" className={GHOST_SM} disabled={loading || offset === 0} onClick={() => go(offset - limit)} aria-label="Previous page"><ChevronLeft size={14} />Prev</button>
            <button type="button" className={GHOST_SM} disabled={loading || last >= total} onClick={() => go(offset + limit)} aria-label="Next page">Next<ChevronRight size={14} /></button>
          </div>
        </>
      )}
      {(() => {
        const entry = items.find((a) => a.audit_id === open);
        return (
          <Drawer open={!!entry} onClose={() => setOpen(null)} size="xl" title={entry ? `Audit entry #${entry.audit_id}` : ''}
            sub={entry ? `${entry.action} · ${entry.entity_type}${entry.entity_id ? ` #${entry.entity_id}` : ''}` : null}>
            {entry && (
              <>
                <p className="text-sm text-mute">{formatDateTime(entry.created_at)} · {entry.user_email || 'system'}{entry.ip_address ? ` · ${entry.ip_address}` : ''}</p>
                <DrawerSection title="Recorded values"><ValueDiff oldValues={entry.old_values} newValues={entry.new_values} /></DrawerSection>
              </>
            )}
          </Drawer>
        );
      })()}
    </Card>
  );
}

/** Completion report from GET /students and /departments: totals and target_reached come from the STUDENT_POINT_SUMMARY view. */
function CompletionReport() {
  const [filter, setFilter] = useState('ALL');
  const [department, setDepartment] = useState('');
  const { data, error, loading, reload } = useApi(({ signal }) => api.get('/students', { signal }), []);
  const depts = useApi(({ signal }) => api.get('/departments', { signal }), []);
  const all = data || [];
  const list = all.filter((s) => (filter === 'ALL' || (filter === 'REACHED') === !!s.target_reached)
    && (!department || s.department_code === department));
  const reached = list.filter((s) => s.target_reached).length;
  const paged = usePaged(list, `${filter}|${department}`);
  const summary = (depts.data || []).map((d) => {
    const inDept = all.filter((s) => s.department_code === d.department_code);
    return { ...d, total: inDept.length, reached: inDept.filter((s) => s.target_reached).length };
  }).sort((a, b) => b.total - a.total);

  return (
    <>
      <Card title="Department summary" sub="Students who have reached their Activity Point target, by department"
        actions={<><ExportButtons report="requests" label="All requests" /><ExportButtons report="clubs" label="Club issues" /></>}>
        {error && <ErrorState error={error} title="Could not load students" onRetry={reload} />}
        {(loading && !data) || (depts.loading && !depts.data) ? <Loading label="Loading the summary…" /> : (
          <Table cols={['Department', { label: 'Students', className: 'hidden sm:table-cell' }, 'Target reached', { label: 'Below target', className: 'hidden md:table-cell' }, { label: '', key: 'a' }]} empty="No departments."
            rows={summary.map((d) => row(d.department_code, [
              <div className="min-w-[8rem]"><div className="font-medium text-ink">{d.department_name}</div><div className="text-xs text-mute">{d.department_code}</div></div>,
              <span className="tabular-nums">{d.total.toLocaleString('en-IN')}</span>,
              <div className="min-w-[9rem]"><div className="mb-1 text-xs tabular-nums text-ink">{d.reached} · {d.total ? Math.round((d.reached / d.total) * 100) : 0}%</div><ProgressBar value={progressPercent(d.reached, d.total || 1)} label={`${d.department_name} completion`} /></div>,
              <span className="tabular-nums">{(d.total - d.reached).toLocaleString('en-IN')}</span>,
              <div className="flex justify-end"><button type="button" className={GHOST_SM} onClick={() => setDepartment(d.department_code)}>Show students<span className="sr-only"> in {d.department_name}</span></button></div>,
            ], department === d.department_code ? SELECTED : ''))} />
        )}
      </Card>
      <Card title="Student completion" actions={<ExportButtons report="students" label="Export this list" query={{ department, target_reached: filter === 'ALL' ? '' : String(filter === 'REACHED') }} />}>
        <FilterBar className="mb-4">
          <select className={`${INPUT} w-full sm:w-48`} value={filter} onChange={(e) => setFilter(e.target.value)} aria-label="Target">
            <option value="ALL">All students</option><option value="REACHED">Target reached</option><option value="BELOW">Below target</option>
          </select>
          <select className={`${INPUT} w-full sm:w-64`} value={department} onChange={(e) => setDepartment(e.target.value)} aria-label="Department">
            <option value="">All departments</option>
            {(depts.data || []).map((d) => <option key={d.department_code} value={d.department_code}>{d.department_code} · {d.department_name}</option>)}
          </select>
          {data && <span className="text-xs text-mute" role="status">{list.length.toLocaleString('en-IN')} student(s) · {reached.toLocaleString('en-IN')} reached · {(list.length - reached).toLocaleString('en-IN')} below</span>}
        </FilterBar>
        {loading && !data ? <Loading label="Loading students…" /> : (
          <>
            <Table cols={['Student', { label: 'Dept', className: 'hidden sm:table-cell' }, { label: 'Status', className: 'hidden md:table-cell' }, 'Points', { label: 'Remaining', className: 'hidden lg:table-cell' }, 'Target']}
              empty="No students match this filter."
              rows={paged.shown.map((s) => row(s.usn, [
                <div className="min-w-[9rem]"><div className="font-medium text-ink">{s.name}</div><StudentIds s={s} /></div>,
                s.department_code, <Badge s={s.student_status} />,
                <span className="whitespace-nowrap"><span className="font-semibold tabular-nums text-ink">{formatPoints(s.earned_points)}</span><span className="text-xs text-mute"> / {formatPoints(s.required_points)}</span></span>,
                formatPoints(s.remaining_points),
                <Badge s={s.target_reached ? 'Target reached' : 'Below target'} tone={s.target_reached ? 'ok' : 'warn'} />,
              ]))} />
            <Pager paged={paged} noun="students" />
          </>
        )}
      </Card>
    </>
  );
}

export default function DeanAudit() {
  const [tab, setTab] = useTabParam(['audit', 'reports']);
  return (
    <Page title="Audit & reports" sub="The append-only record of important actions, and Activity Point completion by department and student.">
      <Tabs id="audit" label="Audit and reports" value={tab} onChange={setTab} tabs={[{ key: 'audit', label: 'Audit log' }, { key: 'reports', label: 'Completion reports' }]} />
      <TabPanel id="audit" tab={tab}>
        {tab === 'audit' ? <AuditLog /> : <CompletionReport />}
      </TabPanel>
    </Page>
  );
}
