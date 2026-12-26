import { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Archive, ArrowRight, CalendarDays, CheckCircle2, FilePlus2, MapPin, Paperclip, Users } from 'lucide-react';
import { useAuth } from '../context/AuthContext.jsx';
import { useToast } from '../context/ToastContext.jsx';
import { useConfirm } from '../context/ConfirmContext.jsx';
import { api } from '../api/client.js';
import { ACCEPT_ATTR, STUDENT_DOCUMENT_TYPES, defaultDocumentType, fileProblem, uploadAndAttach } from '../api/documents.js';
import { useApi } from '../hooks/useApi.js';
import { useParam } from '../hooks/useParam.js';
import { formatBytes, formatDate, formatDateTime, formatPoints, formatTime, safeHttpUrl, statusLabel } from '../utils/format.js';
import {
  Page, Card, Field, Badge, Table, row, FileAttachments, AttachmentResults, Loading, ErrorState, EmptyState, Notice, DetailList,
  FilterBar, SearchInput, Pager, usePaged, BTN, GHOST_SM, DANGER, INPUT, LINK, SELECTED,
} from '../components/ui.jsx';
import { Tabs, TabPanel, useTabParam } from '../components/Tabs.jsx';
import { Drawer, DrawerSection } from '../components/Drawer.jsx';
import { LedgerTable, PointsProgress } from '../components/Ledger.jsx';
import { DocumentActions, DocumentList, FileCell, PreviewDrawer } from '../components/Documents.jsx';
import { RequestCell, RequestEvent, RequestFacts, RequestStage, RequestTimeline, requestEventText } from '../components/Review.jsx';
import { semesterLabel } from '../components/StudentFilters.jsx';

/** Event statuses that accept new requests (CLAUDE.md 18.5); CLOSED is view-only, DRAFT is never shown. */
const ACCEPTS_REQUESTS = ['PUBLISHED', 'COMPLETED'];
const OPEN_REQUEST = ['PENDING_CLUB', 'PENDING_DEAN'];
const REQUEST_TYPES = [
  ['NEW_ACTIVITY', 'New activity', 'Claim points for an activity that is not in your ledger yet.'],
  ['MISSING_FROM_LIST', 'Missing from list', 'You took part in a club event, but your USN was missing from its official signed list.'],
  ['CORRECTION', 'Correction', 'One of your existing awards has the wrong number of points.'],
];
const DOCUMENT_TYPES = ['CERTIFICATE', 'PHOTO', 'OTHER', 'SIGNED_POINT_LIST', 'ATTENDANCE_SHEET', 'REPORT'];
/** Mirrors the backend Points type: NUMERIC(6,2), never negative. Kept as a string; no float arithmetic. */
const POINTS_PATTERN = /^\d{1,4}(\.\d{1,2})?$/;
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const todayIso = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; };

const useEvents = () => useApi(({ signal }) => api.get('/events', { signal }), []);
const useStudent = (usn) => useApi(({ signal }) => api.get(`/students/${encodeURIComponent(usn)}`, { signal }), [usn], { enabled: !!usn });
const useMyRequests = () => useApi(({ signal }) => api.get('/requests', { signal }), []);
const fileProps = { types: STUDENT_DOCUMENT_TYPES, accept: ACCEPT_ATTR, check: fileProblem, defaultType: defaultDocumentType };
const latestComment = (r) => (r.dean_decision_comment ? ['Dean', r.dean_decision_comment] : r.club_review_comment ? ['Club', r.club_review_comment] : null);

/** Calendar-style date block. */
const DateChip = ({ date }) => {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(date || '');
  return (
    <div className="flex h-12 w-12 shrink-0 flex-col items-center justify-center rounded-lg border border-line bg-white leading-none" aria-hidden="true">
      <span className="text-[10px] font-semibold uppercase text-primary">{m ? MONTHS[Number(m[2]) - 1] : '—'}</span>
      <span className="mt-0.5 text-lg font-semibold text-ink">{m ? Number(m[3]) : ''}</span>
    </div>
  );
};

const NotActiveNotice = ({ status }) => (status && status !== 'ACTIVE' ? (
  <Notice tone="warn" title={`Your student record is ${statusLabel(status).toLowerCase()}`}>
    Your history stays available, but only active students can submit new requests.
  </Notice>
) : null);

// --- dashboard -------------------------------------------------------------------------------------------------------

/** Dashboard: totals and ledger from GET /students/{usn}; nothing is summed in the browser. */
export function StudentHome() {
  const { user } = useAuth();
  const usn = user.student_usn;
  const me = useStudent(usn);
  const requests = useMyRequests();
  const events = useEvents();

  if (!usn) return <Page title="Dashboard"><ErrorState error="This account is not linked to a student record." title="No student record" /></Page>;
  const s = me.data;
  const pending = (requests.data || []).filter((r) => OPEN_REQUEST.includes(r.status)).sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  const today = todayIso();
  const open = (events.data || []).filter((e) => ACCEPTS_REQUESTS.includes(e.event_status));
  const upcoming = open.filter((e) => e.event_status === 'PUBLISHED' && e.event_date >= today).sort((a, b) => a.event_date.localeCompare(b.event_date));
  const others = open.filter((e) => !upcoming.includes(e)).sort((a, b) => b.event_date.localeCompare(a.event_date));
  const shownEvents = [...upcoming, ...others].slice(0, 4);

  return (
    <Page title={s ? `Welcome, ${s.name.split(/\s+/)[0]}` : 'Dashboard'} sub="Your official Activity Point progress, open requests and events."
      actions={<Link to="/student/claims" className={BTN}><FilePlus2 size={16} aria-hidden="true" />New claim</Link>}>
      {!s ? (me.error ? <ErrorState error={me.error} onRetry={me.reload} /> : <Loading label="Loading your activity points…" />) : (
        <>
          {me.error && <ErrorState error={me.error} title="Could not refresh" onRetry={me.reload} />}
          <NotActiveNotice status={s.student_status} />
          <div className="grid gap-6 lg:grid-cols-3">
            <Card title="Activity point progress" className="lg:col-span-2">
              <PointsProgress summary={s} />
              <div className="mt-5 grid grid-cols-3 gap-px overflow-hidden rounded-lg border border-line bg-line text-center">
                {[['Earned', s.earned_points], ['Required', s.required_points], ['Remaining', s.remaining_points]].map(([k, v]) => (
                  <div key={k} className="bg-white px-2 py-3"><div className="text-lg font-semibold tabular-nums text-ink">{formatPoints(v)}</div><div className="text-xs text-mute">{k}</div></div>
                ))}
              </div>
            </Card>
            <Card title="Profile">
              <DetailList className="grid-cols-2 lg:grid-cols-1 xl:grid-cols-2" items={[
                ['Name', s.name],
                ['USN', <span className="font-mono">{s.usn}</span>],
                s.admission_number && s.admission_number !== s.usn && ['Admission number', <span className="font-mono">{s.admission_number}</span>],
                ['Department', s.department_code],
                ['Entry type', `${statusLabel(s.entry_type)} entry`],
                ['Semester', semesterLabel(s.current_semester)],
                ['Status', <Badge s={s.student_status} />],
              ]} />
            </Card>
          </div>
        </>
      )}

      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Pending requests" sub={requests.data ? `${pending.length} awaiting a decision` : null}
          actions={<Link to="/student/claims?tab=requests" className={`${LINK} text-sm`}>All requests</Link>}>
          {requests.error && <ErrorState error={requests.error} title="Could not load your requests" onRetry={requests.reload} />}
          {requests.loading && !requests.data ? <Loading compact /> : !pending.length ? (
            <EmptyState icon={CheckCircle2} title="No pending requests">Requests you submit appear here until the club and the Dean have decided.</EmptyState>
          ) : (
            <ul className="-my-2 divide-y divide-line">
              {pending.slice(0, 4).map((r) => {
                const c = latestComment(r);
                return (
                  <li key={r.request_id} className="flex items-start justify-between gap-3 py-3">
                    <div className="min-w-0">
                      <div className="truncate text-sm font-medium text-ink"><RequestEvent request={r} /></div>
                      <div className="text-xs text-mute">#{r.request_id} · {statusLabel(r.request_type)} · {formatPoints(r.claimed_points)} points · updated {formatDateTime(r.updated_at)}</div>
                      {c && <div className="mt-1 truncate text-xs text-ink/80">{c[0]}: “{c[1]}”</div>}
                    </div>
                    <div className="flex shrink-0 flex-col items-end gap-1.5">
                      <Badge s={r.status} />
                      <Link to={`/student/claims?tab=requests&request=${r.request_id}`} className={`${LINK} text-xs`}>View<span className="sr-only"> request {r.request_id}</span></Link>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </Card>

        <Card title="Upcoming and open events" actions={<Link to="/student/events" className={`${LINK} text-sm`}>All events</Link>}>
          {events.error && <ErrorState error={events.error} title="Could not load events" onRetry={events.reload} />}
          {events.loading && !events.data ? <Loading compact /> : !shownEvents.length ? (
            <EmptyState icon={CalendarDays} title="No open events">Published events that accept requests appear here.</EmptyState>
          ) : (
            <ul className="-my-2 divide-y divide-line">
              {shownEvents.map((e) => (
                <li key={e.event_id} className="flex items-center gap-3 py-3">
                  <DateChip date={e.event_date} />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-sm font-medium text-ink">{e.event_name}</div>
                    <div className="truncate text-xs text-mute">{e.club_name || 'Non-club activity'}{e.venue ? ` · ${e.venue}` : ''}</div>
                  </div>
                  <div className="flex shrink-0 flex-col items-end gap-1.5">
                    <Badge s={upcoming.includes(e) ? 'Upcoming' : 'Open for claims'} tone={upcoming.includes(e) ? 'brand' : 'mute'} />
                    <Link to={`/student/events?event=${e.event_id}`} className={`${LINK} text-xs`}>Details<span className="sr-only"> for {e.event_name}</span></Link>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>

      {s && <Card title="Activity Points Ledger" sub="Official awards. Superseded and revoked awards are kept for history but not counted." flush><div className="p-2 sm:p-3"><LedgerTable ledger={s.ledger || []} /></div></Card>}
    </Page>
  );
}

// --- events ----------------------------------------------------------------------------------------------------------

function EventDetail({ event: e }) {
  const url = safeHttpUrl(e.registration_url);
  const open = ACCEPTS_REQUESTS.includes(e.event_status);
  const times = [formatTime(e.start_time), formatTime(e.end_time)].filter(Boolean).join('–');
  return (
    <>
      <div className="flex flex-wrap gap-2">
        <Badge s={e.event_status} />
        <Badge s={open ? 'Accepts requests' : 'View only'} tone={open ? 'ok' : 'mute'} />
      </div>
      <DetailList items={[
        ['Date', formatDate(e.event_date)],
        ['Time', times || 'Not given'],
        ['Venue', e.venue || 'Not given'],
        ['Organiser', e.club_name || 'Non-club activity'],
        ['Advertised points', e.standard_points == null ? 'Not given' : formatPoints(e.standard_points)],
        ['Academic year', e.academic_year],
      ]} />
      <DrawerSection title="About this event">
        {e.description ? <p className="whitespace-pre-line break-words text-sm text-ink/90">{e.description}</p> : <p className="text-sm text-mute">No description was provided.</p>}
      </DrawerSection>
      <Notice tone="info">
        Advertised points are what the organiser expects to award. The official amount is decided by the Dean and appears in your ledger once awarded.
        {e.club_id ? ' The club checks your request before the Dean decides; if the club has no lead at the moment, it goes straight to the Dean.' : ' Requests for non-club activities go straight to the Dean.'}
      </Notice>
      {url && <a href={url} target="_blank" rel="noopener noreferrer" className={LINK}>Open the registration page</a>}
    </>
  );
}

/** Published events (students never see DRAFT); shows which ones still take new requests. */
export function StudentEvents() {
  const { data, error, loading, reload } = useEvents();
  const [show, setShow] = useState('ALL');
  const [organiser, setOrganiser] = useState('');
  const [q, setQ] = useState('');
  const [eventParam, setEventParam] = useParam('event');
  const visible = (data || []).filter((e) => e.event_status !== 'DRAFT');
  const clubs = [...new Set(visible.map((e) => e.club_name).filter(Boolean))].sort();
  const term = q.trim().toLowerCase();
  const events = visible
    .filter((e) => show === 'ALL' || (show === 'OPEN') === ACCEPTS_REQUESTS.includes(e.event_status))
    .filter((e) => !organiser || (organiser === 'none' ? !e.club_name : e.club_name === organiser))
    .filter((e) => `${e.event_name} ${e.club_name || ''} ${e.venue || ''}`.toLowerCase().includes(term))
    .sort((a, b) => b.event_date.localeCompare(a.event_date));
  const paged = usePaged(events, `${show}|${organiser}|${term}`, 25);
  const selected = visible.find((e) => String(e.event_id) === eventParam) || null;
  const selectedOpen = selected && ACCEPTS_REQUESTS.includes(selected.event_status);

  return (
    <Page title="Events" sub="Club and non-club activities. Published and completed events accept point requests.">
      <Card>
        <FilterBar className="mb-4">
          <SearchInput value={q} onChange={setQ} placeholder="Search event, club or venue…" label="Search events" />
          <select className={`${INPUT} w-full sm:w-48`} value={show} onChange={(e) => setShow(e.target.value)} aria-label="Availability">
            <option value="ALL">All events</option><option value="OPEN">Accepting requests</option><option value="VIEW">View only</option>
          </select>
          <select className={`${INPUT} w-full sm:w-52`} value={organiser} onChange={(e) => setOrganiser(e.target.value)} aria-label="Organiser">
            <option value="">All organisers</option><option value="none">Non-club activities</option>
            {clubs.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </FilterBar>
        {error && <ErrorState error={error} onRetry={reload} />}
        {loading && !data ? <Loading label="Loading events…" /> : !events.length ? (
          <EmptyState icon={CalendarDays} title={visible.length ? 'No events match these filters' : 'No events published yet'} />
        ) : (
          <>
            <ul className="divide-y divide-line">
              {paged.shown.map((e) => {
                const open = ACCEPTS_REQUESTS.includes(e.event_status);
                const times = [formatTime(e.start_time), formatTime(e.end_time)].filter(Boolean).join('–');
                return (
                  <li key={e.event_id} className="flex flex-wrap items-center gap-4 py-4 sm:flex-nowrap">
                    <DateChip date={e.event_date} />
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium text-ink">{e.event_name}</span>
                        <Badge s={e.event_status} />
                      </div>
                      <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-xs text-mute">
                        <span className="inline-flex items-center gap-1"><Users size={13} aria-hidden="true" />{e.club_name || 'Non-club activity'}</span>
                        {e.venue && <span className="inline-flex items-center gap-1"><MapPin size={13} aria-hidden="true" />{e.venue}</span>}
                        <span>{formatDate(e.event_date)}{times ? ` · ${times}` : ''}</span>
                        {e.standard_points != null && <span>{formatPoints(e.standard_points)} advertised points</span>}
                      </div>
                      {e.description && <p className="mt-1 line-clamp-1 text-xs text-mute">{e.description}</p>}
                    </div>
                    <div className="flex w-full shrink-0 gap-2 sm:w-auto">
                      <button type="button" className={GHOST_SM} onClick={() => setEventParam(e.event_id)}>Details<span className="sr-only"> for {e.event_name}</span></button>
                      {open ? <Link to={`/student/claims?event=${e.event_id}`} className={GHOST_SM}>Claim points<span className="sr-only"> for {e.event_name}</span></Link>
                        : <span className="self-center text-xs text-mute">View only</span>}
                    </div>
                  </li>
                );
              })}
            </ul>
            <Pager paged={paged} noun="events" />
          </>
        )}
      </Card>
      <Drawer open={!!selected} onClose={() => setEventParam(null)} title={selected?.event_name} sub={selected ? `${selected.club_name || 'Non-club activity'} · ${formatDate(selected.event_date)}` : null}
        footer={selectedOpen ? <div className="flex justify-end"><Link to={`/student/claims?event=${selected.event_id}`} className={BTN}>Claim points<ArrowRight size={16} aria-hidden="true" /></Link></div> : null}>
        {selected && <EventDetail event={selected} />}
      </Drawer>
    </Page>
  );
}

// --- claims ----------------------------------------------------------------------------------------------------------

function NewClaim({ events, student, requests, initialEvent }) {
  const toast = useToast();
  const eligible = (events.data || []).filter((e) => ACCEPTS_REQUESTS.includes(e.event_status));
  const activeAwards = (student.data?.ledger || []).filter((l) => l.status === 'ACTIVE');
  // eventMode: EXISTING (a registered event from the list) or MANUAL (a typed event name, new activity claims only).
  const blank = { type: 'NEW_ACTIVITY', eventMode: 'EXISTING', eventId: '', eventName: '', points: '', reason: '', ledgerId: '' };
  const [form, setForm] = useState(() => ({ ...blank, eventId: initialEvent || '' }));
  const [files, setFiles] = useState([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const [results, setResults] = useState(null);
  const [done, setDone] = useState(null);
  const set = (k) => (e) => { setForm({ ...form, [k]: e.target.value }); setError(''); };

  // Which events fit the chosen type: signed lists exist only for club events; a correction needs an active award.
  const awardEvents = new Set(activeAwards.map((l) => l.event_id));
  const fits = (e) => (form.type === 'MISSING_FROM_LIST' ? e.club_id != null : form.type === 'CORRECTION' ? awardEvents.has(e.event_id) : true);
  const options = eligible.filter(fits);
  const selected = options.find((e) => String(e.event_id) === form.eventId) || null;
  const chosen = eligible.find((e) => String(e.event_id) === form.eventId) || null;     // possibly not fitting the type
  const correctable = selected ? activeAwards.filter((l) => l.event_id === selected.event_id) : [];
  const ledgerId = correctable.some((l) => String(l.ledger_id) === form.ledgerId) ? form.ledgerId
    : correctable.length === 1 ? String(correctable[0].ledger_id) : '';
  const typeDisabled = (t) => (t === 'MISSING_FROM_LIST' && chosen && chosen.club_id == null) || (t === 'CORRECTION' && !activeAwards.length);
  // A typed event name is possible only for a new activity: the other types concern a registered event.
  const manual = form.type === 'NEW_ACTIVITY' && form.eventMode === 'MANUAL';
  const typedName = form.eventName.trim().replace(/\s+/g, ' ');
  const listedMatch = manual && typedName ? eligible.find((e) => e.event_name.trim().toLowerCase() === typedName.toLowerCase()) : null;
  const setMode = (mode) => { setForm({ ...form, eventMode: mode }); setError(''); };

  const problem = () => {
    if (form.type === 'MISSING_FROM_LIST' && chosen && chosen.club_id == null) return 'Missing-from-list requests apply only to club events, because only club events have official signed lists.';
    if (manual) {
      if (typedName.length < 3) return 'Enter the event name (at least 3 characters), or choose an event from the list.';
    } else if (!selected) return form.type === 'CORRECTION' ? 'Choose an event for which you have an active award.' : 'Choose an event that accepts requests.';
    if (!POINTS_PATTERN.test(form.points.trim())) return 'Claimed points must be a number from 0 to 9999.99 with at most two decimal places.';
    if (form.reason.trim().length < 3) return 'Please give a reason (at least 3 characters).';
    if (form.type === 'CORRECTION' && !ledgerId) return 'Select the award you want corrected.';
    if (files.some((f) => f.problem)) return 'Remove the files marked with a problem before submitting.';
    return '';
  };

  const submit = async (e) => {
    e.preventDefault();
    if (busy) return;
    const p = problem();
    setError(p);
    if (p) return;
    setBusy('Submitting request…'); setResults(null); setDone(null);
    let req;
    try {
      req = await api.post('/requests', {
        ...(manual ? { claimed_event_name: typedName } : { event_id: selected.event_id }),
        request_type: form.type, claimed_points: form.points.trim(), reason: form.reason.trim(),
        ...(form.type === 'CORRECTION' ? { correction_of_ledger_id: Number(ledgerId) } : {}),
      });
    } catch (err) {
      setError(err.message); toast(err); setBusy('');
      return;
    }
    const route = req.status === 'PENDING_CLUB' ? 'sent to the club for verification' : 'sent to the Dean';
    let list = [];
    if (files.length) {
      setBusy(`Uploading ${files.length} attachment(s)…`);
      list = await uploadAndAttach(files, req.event_id, { kind: 'request', id: req.request_id });
    }
    const failed = list.filter((r) => !r.ok);
    if (failed.length) {
      setResults({ id: req.request_id, eventId: req.event_id, list });
      toast(`Request #${req.request_id} was submitted, but ${failed.length} of ${list.length} attachment(s) failed. See the details below.`, 'warning');
    } else {
      toast(`Request #${req.request_id} submitted and ${route}.`);
    }
    setDone({ id: req.request_id, route, files: list.filter((r) => r.ok).length });
    setForm({ ...blank }); setFiles([]); setBusy('');
    requests.reload();
  };

  const retry = async () => {
    const failed = results.list.filter((r) => !r.ok).map((r) => ({ ...r.item, documentId: r.documentId ?? undefined }));
    setBusy('Retrying attachments…');
    const again = await uploadAndAttach(failed, results.eventId, { kind: 'request', id: results.id });
    const merged = results.list.map((r) => again.find((a) => a.item.key === r.item.key) || r);
    if (merged.some((r) => !r.ok)) { setResults({ ...results, list: merged }); toast('Some attachments still failed.', 'error'); } else { setResults(null); toast(`All attachments are now attached to request #${results.id}.`); }
    setBusy('');
    requests.reload();
  };

  if (events.error) return <ErrorState error={events.error} title="Could not load events" onRetry={events.reload} />;
  if (events.loading && !events.data) return <Loading label="Loading events…" />;
  return (
    <div className="grid gap-6 lg:grid-cols-3">
      <Card title="New point request" sub="Your request is reviewed before any points are awarded." className="lg:col-span-2">
        <form onSubmit={submit} className="space-y-5" noValidate>
          <fieldset>
            <legend className="text-xs font-medium text-ink/80">Request type</legend>
            <div className="mt-1.5 grid gap-2 sm:grid-cols-3">
              {REQUEST_TYPES.map(([value, label, help]) => {
                const disabled = typeDisabled(value);
                const checked = form.type === value;
                return (
                  <label key={value} className={`relative flex cursor-pointer flex-col rounded-lg border p-3 text-sm transition-colors focus-within:ring-2 focus-within:ring-primary/30 ${checked ? 'border-primary bg-primary-tint' : 'border-line hover:bg-canvas'} ${disabled ? 'cursor-not-allowed opacity-50' : ''}`}>
                    <input type="radio" name="request-type" value={value} checked={checked} disabled={disabled || !!busy} className="sr-only"
                      onChange={() => { setForm({ ...form, type: value, ledgerId: '', eventMode: value === 'NEW_ACTIVITY' ? form.eventMode : 'EXISTING' }); setError(''); }} />
                    <span className="font-medium text-ink">{label}</span>
                    <span className="mt-0.5 text-xs text-mute">{help}</span>
                    {disabled && <span className="mt-1 text-xs text-warn">{value === 'CORRECTION' ? 'You have no active award to correct.' : 'Not available for a non-club event.'}</span>}
                  </label>
                );
              })}
            </div>
          </fieldset>

          {form.type === 'NEW_ACTIVITY' && (
            <fieldset>
              <legend className="text-xs font-medium text-ink/80">How do you want to identify the event?</legend>
              <div className="mt-1.5 inline-flex w-full rounded-lg border border-line p-0.5 sm:w-auto" role="radiogroup">
                {[['EXISTING', 'Select an existing event'], ['MANUAL', 'Enter event name manually']].map(([mode, label]) => (
                  <label key={mode} className={`flex-1 cursor-pointer rounded-md px-3 py-1.5 text-center text-sm transition-colors focus-within:ring-2 focus-within:ring-primary/30 sm:flex-none ${form.eventMode === mode ? 'bg-primary text-white' : 'text-ink hover:bg-canvas'}`}>
                    <input type="radio" name="event-mode" value={mode} checked={form.eventMode === mode} disabled={!!busy} className="sr-only" onChange={() => setMode(mode)} />
                    {label}
                  </label>
                ))}
              </div>
            </fieldset>
          )}

          <div className="grid gap-4 sm:grid-cols-2">
            {manual ? (
              <Field label="Event name" className="sm:col-span-2"
                hint="Use this only if the event is not in the list. A typed name does not create an event: your request goes to the Dean, who checks it and links it to a registered event before any points are awarded.">
                <input type="text" className={INPUT} value={form.eventName} onChange={set('eventName')} maxLength={200} placeholder="e.g. Rush Hours 6.0" disabled={!!busy} />
              </Field>
            ) : (
              <Field label="Event" className="sm:col-span-2"
                hint={form.type === 'MISSING_FROM_LIST' ? 'Only club events are listed: only they have official signed lists.' : form.type === 'CORRECTION' ? 'Only events for which you have an active award are listed.' : 'Not in the list? Choose “Enter event name manually” above.'}>
                <select className={INPUT} value={selected ? form.eventId : ''} onChange={set('eventId')} disabled={!!busy}>
                  <option value="">{options.length ? 'Select an event…' : 'No event fits this request type right now'}</option>
                  {options.map((v) => <option key={v.event_id} value={v.event_id}>{v.event_name} · {formatDate(v.event_date)} · {v.club_name || 'Non-club'}</option>)}
                </select>
              </Field>
            )}
            {listedMatch && (
              <p className="-mt-2 text-xs text-warn sm:col-span-2" role="status">
                “{listedMatch.event_name}” is in the list of registered events.{' '}
                <button type="button" className={`${LINK} text-xs`} onClick={() => setForm({ ...form, eventMode: 'EXISTING', eventId: String(listedMatch.event_id) })}>Select it instead</button>
              </p>
            )}
            <Field label="Claimed points" hint={!manual && selected?.standard_points != null ? `Advertised: ${formatPoints(selected.standard_points)} points` : null}>
              <input type="text" inputMode="decimal" className={INPUT} value={form.points} onChange={set('points')} placeholder="e.g. 10" disabled={!!busy} />
            </Field>
            {form.type === 'CORRECTION' && (
              <Field label="Award to correct">
                <select className={INPUT} value={ledgerId} onChange={set('ledgerId')} disabled={!correctable.length || !!busy}>
                  <option value="">{!selected ? 'Choose an event first' : 'Select your active award…'}</option>
                  {correctable.map((l) => <option key={l.ledger_id} value={l.ledger_id}>Award #{l.ledger_id} · {formatPoints(l.points_awarded)} pts · {formatDate(l.award_date)}</option>)}
                </select>
              </Field>
            )}
            <Field label="Reason" className="sm:col-span-2" hint="Explain what you did and why the points are due. Reviewers read this first.">
              <textarea rows="3" maxLength={2000} className={INPUT} value={form.reason} onChange={set('reason')} disabled={!!busy} />
            </Field>
          </div>

          <div>
            <div className="mb-1.5 text-xs font-medium text-ink/80">Supporting documents <span className="font-normal text-mute">{manual ? '(optional; not tagged to any event, because the event is not registered)' : '(optional; tagged to the selected event)'}</span></div>
            <FileAttachments files={files} setFiles={setFiles} eventLabel={manual ? null : selected?.event_name} disabled={!!busy} {...fileProps} />
          </div>

          {error && <p className="text-sm text-err" role="alert">{error}</p>}
          <div className="flex flex-wrap items-center justify-end gap-3 border-t border-line pt-4">
            {busy && <span className="text-sm text-mute" role="status">{busy}</span>}
            <button className={BTN} type="submit" disabled={!!busy}>{busy ? 'Submitting…' : 'Submit request'}</button>
          </div>
        </form>
        {results && <AttachmentResults results={results.list} onRetry={retry} onDismiss={() => setResults(null)} retrying={!!busy} />}
      </Card>

      <div className="space-y-6">
        {done && (
          <Notice tone="ok" title={`Request #${done.id} submitted`} onDismiss={() => setDone(null)}>
            It was {done.route}{done.files ? ` with ${done.files} attachment(s)` : ''}. <Link to={`/student/claims?tab=requests&request=${done.id}`} className={LINK}>Track it</Link>
          </Notice>
        )}
        <Card title="What happens next">
          <ol className="space-y-3 text-sm">
            <li className="flex gap-3"><span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-primary-tint text-xs font-semibold text-primary-dark">1</span><span>{selected ? (selected.club_id ? `${selected.club_name} checks your request and evidence. If it has no lead at the moment, the Dean does.` : 'Non-club activity: no club review.') : 'For a club event, the club checks your request first.'}</span></li>
            <li className="flex gap-3"><span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-primary-tint text-xs font-semibold text-primary-dark">2</span><span>The Dean makes the final decision.</span></li>
            <li className="flex gap-3"><span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-primary-tint text-xs font-semibold text-primary-dark">3</span><span>If approved, an official award appears in your ledger.</span></li>
          </ol>
          <p className="mt-4 text-xs text-mute">You can withdraw a request while it is pending. Already have the points? Use “Add evidence” instead.</p>
        </Card>
      </div>
    </div>
  );
}

function AddEvidence({ student }) {
  const toast = useToast();
  const activeAwards = (student.data?.ledger || []).filter((l) => l.status === 'ACTIVE');
  const [awardId, setAwardId] = useState('');
  const [evidence, setEvidence] = useState([]);
  const [busy, setBusy] = useState('');
  const [results, setResults] = useState(null);
  const award = activeAwards.find((l) => String(l.ledger_id) === awardId) || null;

  const finish = (list, target) => {
    const failed = list.filter((r) => !r.ok);
    if (failed.length) { setResults({ ...target, list }); toast(`${failed.length} of ${list.length} file(s) were not attached. See the details below.`, 'error'); } else { setResults(null); toast(`Evidence attached to award #${target.id} (${target.name}). No request was created and your points are unchanged.`); }
  };
  const attach = async () => {
    if (!award || !evidence.length || busy) return;
    if (evidence.some((f) => f.problem)) { toast('Remove the files marked with a problem first.', 'error'); return; }
    setBusy('Uploading evidence…'); setResults(null);
    const list = await uploadAndAttach(evidence, award.event_id, { kind: 'ledger', id: award.ledger_id });
    finish(list, { id: award.ledger_id, eventId: award.event_id, name: award.event_name });
    setEvidence([]); setBusy('');
  };
  const retry = async () => {
    const failed = results.list.filter((r) => !r.ok).map((r) => ({ ...r.item, documentId: r.documentId ?? undefined }));
    setBusy('Retrying…');
    const again = await uploadAndAttach(failed, results.eventId, { kind: 'ledger', id: results.id });
    finish(results.list.map((r) => again.find((a) => a.item.key === r.item.key) || r), results);
    setBusy('');
  };

  return (
    <div className="grid gap-6 lg:grid-cols-3">
      <Card title="Add evidence to an existing award" className="lg:col-span-2">
        {student.error && <ErrorState error={student.error} title="Could not load your awards" onRetry={student.reload} />}
        {student.loading && !student.data ? <Loading label="Loading your awards…" /> : !activeAwards.length ? (
          <EmptyState icon={Paperclip} title="No active awards yet">Once you have an official award, you can attach certificates or photos to it here.</EmptyState>
        ) : (
          <div className="space-y-4">
            <Field label="Award" className="max-w-lg">
              <select className={INPUT} value={award ? awardId : ''} onChange={(e) => setAwardId(e.target.value)} disabled={!!busy}>
                <option value="">Select an award…</option>
                {activeAwards.map((l) => <option key={l.ledger_id} value={l.ledger_id}>{l.event_name} · {formatPoints(l.points_awarded)} pts · award #{l.ledger_id}</option>)}
              </select>
            </Field>
            {award && <FileAttachments files={evidence} setFiles={setEvidence} eventLabel={award.event_name} disabled={!!busy} {...fileProps} />}
            <div className="flex flex-wrap items-center justify-end gap-3 border-t border-line pt-4">
              {busy && <span className="text-sm text-mute" role="status">{busy}</span>}
              <button type="button" className={BTN} disabled={!award || !evidence.length || !!busy} onClick={attach}>Attach evidence</button>
            </div>
          </div>
        )}
        {results && <AttachmentResults results={results.list} onRetry={retry} onDismiss={() => setResults(null)} retrying={!!busy} />}
      </Card>
      <Notice tone="brand" title="This is not a claim">
        Evidence is added to an award you already have. It does not create a request and does not change your points. The files appear in your
        document vault and are visible to the reviewers allowed to see that award.
      </Notice>
    </div>
  );
}

function MyRequests({ requests, selectedId, onSelect }) {
  const toast = useToast();
  const confirm = useConfirm();
  const [status, setStatus] = useState('');
  const [withdrawing, setWithdrawing] = useState(null);
  const all = requests.data || [];
  const list = all.filter((r) => !status || (status === 'OPEN' ? OPEN_REQUEST.includes(r.status) : r.status === status));
  const paged = usePaged(list, status, 25);
  const selected = all.find((r) => String(r.request_id) === String(selectedId)) || null;

  const withdraw = async (r) => {
    const ok = await confirm({
      title: `Withdraw request #${r.request_id}?`,
      body: `Your ${statusLabel(r.request_type).toLowerCase()} request for ${requestEventText(r)} stops here. A withdrawn request cannot be reopened, but you can submit a new one while the event accepts requests.`,
      confirmLabel: 'Withdraw request',
      tone: 'danger',
      run: async () => {
        setWithdrawing(r.request_id);
        try { await api.post(`/requests/${r.request_id}/withdraw`); toast(`Request #${r.request_id} withdrawn.`); } catch (err) { toast(err); } finally { setWithdrawing(null); }
      },
    });
    if (ok) requests.reload();
  };

  return (
    <Card>
      <FilterBar className="mb-4">
        <select className={`${INPUT} w-full sm:w-56`} value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status">
          <option value="">All requests</option><option value="OPEN">Pending (club or Dean)</option>
          {['APPROVED', 'REJECTED', 'RESOLVED', 'WITHDRAWN'].map((s) => <option key={s} value={s}>{statusLabel(s)}</option>)}
        </select>
        {requests.loading && requests.data && <span className="text-xs text-mute" role="status">Refreshing…</span>}
      </FilterBar>
      {requests.error && <ErrorState error={requests.error} title="Could not load your requests" onRetry={requests.reload} />}
      {requests.loading && !requests.data ? <Loading label="Loading your requests…" /> : (
        <>
          <Table cols={['Request', 'Event', { label: 'Claimed', className: 'hidden sm:table-cell' }, 'Progress', { label: 'Submitted', className: 'hidden md:table-cell' }, { label: '', key: 'actions' }]}
            empty={status ? 'No requests match this filter.' : 'You have not submitted any requests yet.'}
            rows={paged.shown.map((r) => row(r.request_id, [
              <RequestCell request={r} />,
              <span className="font-medium text-ink"><RequestEvent request={r} /></span>,
              <span className="tabular-nums">{formatPoints(r.claimed_points)}</span>,
              <RequestStage request={r} />,
              <span className="whitespace-nowrap text-xs">{formatDateTime(r.created_at)}</span>,
              <div className="flex justify-end gap-1.5">
                <button type="button" className={GHOST_SM} onClick={() => onSelect(r.request_id)}>Details<span className="sr-only"> of request {r.request_id}</span></button>
                {OPEN_REQUEST.includes(r.status) && <button type="button" className={GHOST_SM} disabled={withdrawing === r.request_id} onClick={() => withdraw(r)}>{withdrawing === r.request_id ? 'Withdrawing…' : 'Withdraw'}</button>}
              </div>,
            ], selected?.request_id === r.request_id ? SELECTED : ''))} />
          <Pager paged={paged} noun="requests" />
        </>
      )}
      <Drawer open={!!selected} onClose={() => onSelect(null)} title={selected ? `Request #${selected.request_id}` : ''} sub={selected ? `${statusLabel(selected.request_type)} · ${requestEventText(selected)}` : null}
        footer={selected && OPEN_REQUEST.includes(selected.status) ? <div className="flex justify-end"><button type="button" className={DANGER} disabled={withdrawing === selected.request_id} onClick={() => withdraw(selected)}>Withdraw request</button></div> : null}>
        {selected && (
          <>
            <RequestFacts request={selected} showStudent={false} />
            <DrawerSection title="Progress"><RequestTimeline request={selected} /></DrawerSection>
            <DrawerSection title="Supporting documents">
              <DocumentList key={selected.request_id} query={{ request_id: selected.request_id }} empty="No documents are attached to this request." />
            </DrawerSection>
          </>
        )}
      </Drawer>
    </Card>
  );
}

/** Point requests, evidence-only uploads and the student's request history, as three tabs. */
export function Claims() {
  const { user } = useAuth();
  const events = useEvents();
  const student = useStudent(user.student_usn);
  const requests = useMyRequests();
  const [tab] = useTabParam(['claim', 'evidence', 'requests']);
  const [params, setParams] = useSearchParams();
  const eventParam = params.get('event');
  const requestParam = params.get('request');
  const activeTab = requestParam ? 'requests' : tab;
  // One URL update per change, so the tab and the open request never overwrite each other.
  const go = (nextTab, request = null) => setParams((p) => {
    const n = new URLSearchParams(p);
    if (nextTab === 'claim') n.delete('tab'); else n.set('tab', nextTab);
    if (request) n.set('request', String(request)); else n.delete('request');
    return n;
  }, { replace: true });
  const pendingCount = (requests.data || []).filter((r) => OPEN_REQUEST.includes(r.status)).length;

  return (
    <Page title="Claims & evidence" sub="Request Activity Points, add evidence to awards you already have, and follow your requests.">
      <NotActiveNotice status={student.data?.student_status} />
      <Tabs id="claims" label="Claims and evidence" value={activeTab} onChange={(k) => go(k)} tabs={[
        { key: 'claim', label: 'New claim' },
        { key: 'evidence', label: 'Add evidence' },
        { key: 'requests', label: 'My requests', count: requests.data ? requests.data.length : null },
      ]} />
      {activeTab === 'claim' && <TabPanel id="claims" tab="claim"><NewClaim events={events} student={student} requests={requests} initialEvent={eventParam} /></TabPanel>}
      {activeTab === 'evidence' && <TabPanel id="claims" tab="evidence"><AddEvidence student={student} /></TabPanel>}
      {activeTab === 'requests' && (
        <TabPanel id="claims" tab="requests">
          {pendingCount > 0 && <p className="text-sm text-mute">{pendingCount} request(s) pending a decision.</p>}
          <MyRequests requests={requests} selectedId={requestParam} onSelect={(id) => go('requests', id)} />
        </TabPanel>
      )}
    </Page>
  );
}

// --- vault -----------------------------------------------------------------------------------------------------------

/** The student's vault: documents they uploaded or that back their requests/awards (scope enforced by the API). */
export function Vault() {
  const { user } = useAuth();
  const toast = useToast();
  const confirm = useConfirm();
  const [type, setType] = useState('');
  const [status, setStatus] = useState('');
  const [q, setQ] = useState('');
  const { data, error, loading, reload } = useApi(
    ({ signal }) => api.get('/documents', { signal, query: { document_type: type, status } }), [type, status]);
  const [preview, setPreview] = useState(null);
  const [archiving, setArchiving] = useState(null);
  const term = q.trim().toLowerCase();
  const list = (data || []).filter((d) => `${d.file_name} ${d.event_name || ''}`.toLowerCase().includes(term));
  const paged = usePaged(list, `${type}|${status}|${term}`, 25);
  const filtered = type || status || term;

  const archive = async (d) => {
    const ok = await confirm({
      title: 'Archive this document?',
      body: `“${d.file_name}” stays in your vault, marked Archived. Its links to requests or awards are not changed and the file is not deleted.\nThere is no option to make an archived document active again.`,
      confirmLabel: 'Archive document',
      tone: 'danger',
      run: async () => {
        setArchiving(d.document_id);
        try { await api.post(`/documents/${d.document_id}/archive`); toast(`${d.file_name} archived.`); } catch (err) { toast(err); } finally { setArchiving(null); }
      },
    });
    if (ok) reload();
  };

  return (
    <Page title="Document vault" sub="Your certificates and evidence, and the official signed documents behind your awards.">
      <Card>
        <FilterBar className="mb-4">
          <SearchInput value={q} onChange={setQ} placeholder="Search file or event…" label="Search documents" />
          <select className={`${INPUT} w-full sm:w-48`} value={type} onChange={(e) => setType(e.target.value)} aria-label="Document type">
            <option value="">All types</option>
            {DOCUMENT_TYPES.map((t) => <option key={t} value={t}>{statusLabel(t)}</option>)}
          </select>
          <select className={`${INPUT} w-full sm:w-44`} value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Document status">
            <option value="">Active and archived</option><option value="ACTIVE">Active</option><option value="ARCHIVED">Archived</option>
          </select>
          {loading && data && <span className="text-xs text-mute" role="status">Refreshing…</span>}
        </FilterBar>
        {error && <ErrorState error={error} onRetry={reload} />}
        {loading && !data ? <Loading label="Loading your documents…" /> : (
          <>
            <Table cols={['File', { label: 'Type', className: 'hidden sm:table-cell' }, { label: 'Uploaded', className: 'hidden md:table-cell' }, 'Status', { label: '', key: 'actions' }]}
              empty={filtered ? 'No documents match these filters.' : 'Your vault is empty. Files you upload with claims or as evidence appear here.'}
              rows={paged.shown.map((d) => {
                const mine = d.uploaded_by === user.email;
                return row(d.document_id, [
                  <FileCell doc={d} note={`${d.event_name || 'No event'} · ${formatBytes(d.file_size_bytes)} · ${mine ? 'uploaded by you' : `uploaded by ${d.uploaded_by}`}`} />,
                  statusLabel(d.document_type),
                  <span className="whitespace-nowrap text-xs">{formatDateTime(d.uploaded_at)}</span>,
                  <Badge s={d.document_status} />,
                  <DocumentActions doc={d} onView={setPreview}
                    extra={mine && d.document_status === 'ACTIVE' ? (
                      <button type="button" className={GHOST_SM} disabled={archiving === d.document_id} onClick={() => archive(d)} aria-label={`Archive ${d.file_name}`}>
                        <Archive size={14} aria-hidden="true" />{archiving === d.document_id ? 'Archiving…' : 'Archive'}
                      </button>
                    ) : null} />,
                ], d.document_status === 'ARCHIVED' ? 'bg-canvas/60 text-mute' : '');
              })} />
            <Pager paged={paged} noun="documents" />
          </>
        )}
        <p className="mt-4 text-xs text-mute">You can archive documents you uploaded yourself. Archived documents stay listed here and remain linked to their requests or awards.</p>
      </Card>
      <PreviewDrawer doc={preview} onClose={() => setPreview(null)} />
    </Page>
  );
}

