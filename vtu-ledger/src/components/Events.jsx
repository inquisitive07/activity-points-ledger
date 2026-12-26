/**
 * Event management shared by the Club Lead and Dean screens: create/edit form (in a side panel) with per-field backend
 * errors, one-step status transitions with confirmation, the events table, and event documents.
 * The backend decides who may manage an event (club lead: own club; Dean: non-club events and events they created).
 */
import { useState } from 'react';
import { CalendarPlus, FolderOpen, Pencil } from 'lucide-react';
import { useToast } from '../context/ToastContext.jsx';
import { useConfirm } from '../context/ConfirmContext.jsx';
import { api } from '../api/client.js';
import { ACCEPT_ATTR, fileProblem, uploadAndAttach } from '../api/documents.js';
import { useApi } from '../hooks/useApi.js';
import { useParam } from '../hooks/useParam.js';
import { formatDate, formatPoints, formatTime, safeHttpUrl, statusLabel } from '../utils/format.js';
import { Field, Badge, Table, row, FileAttachments, AttachmentResults, Card, FilterBar, SearchInput, Loading, ErrorState, Pager, usePaged, BTN, BTN_SM, GHOST, GHOST_SM, INPUT, LINK, SELECTED } from './ui.jsx';
import { Drawer, DrawerSection } from './Drawer.jsx';
import { SearchSelect } from './SearchSelect.jsx';
import { DocumentList } from './Documents.jsx';

export const EVENT_STATUSES = ['DRAFT', 'PUBLISHED', 'COMPLETED', 'CLOSED'];
/** The backend allows exactly one step forward (app/services/events.py NEXT_STATUS). */
export const NEXT_STATUS = { DRAFT: 'PUBLISHED', PUBLISHED: 'COMPLETED', COMPLETED: 'CLOSED' };
export const EDITABLE = ['DRAFT', 'PUBLISHED'];
const STEP = {
  PUBLISHED: { label: 'Publish', confirmLabel: 'Publish event', body: 'Students will see this event and can submit point requests for it.' },
  COMPLETED: { label: 'Mark completed', confirmLabel: 'Mark as completed', body: 'Students can still submit requests for a completed event, but it can no longer be edited.' },
  CLOSED: { label: 'Close', confirmLabel: 'Close event', body: 'A closed event stays visible to students but accepts no new requests. This is the final status.' },
};
export const STATUS_LEGEND = 'Draft: only the organiser sees it · Published: visible, accepts requests · Completed: accepts requests, no longer editable · Closed: visible, no new requests.';

const EVENT_FIELDS = ['event_name', 'event_date', 'academic_year', 'description', 'start_time', 'end_time', 'venue', 'registration_url', 'standard_points'];
const REQUIRED = ['event_name', 'event_date', 'academic_year'];

const toForm = (e) => Object.fromEntries(EVENT_FIELDS.map((f) => [f,
  f === 'start_time' || f === 'end_time' ? formatTime(e?.[f]) : e?.[f] == null ? '' : String(e[f])]));

/** Form value -> API value: trimmed text, blank optional fields become null. Points stay strings (no floats). */
function apiValue(field, value) {
  const v = String(value ?? '').trim();
  if (!v) return REQUIRED.includes(field) ? '' : null;
  return field === 'standard_points' ? formatPoints(v) : v;
}

/** Spread backend validation errors onto fields. Anything not tied to a field stays as the general message. */
function fieldErrorsFrom(err) {
  const out = {};
  Object.entries(err.fieldErrors || {}).forEach(([k, msg]) => { if (EVENT_FIELDS.includes(k)) out[k] = msg; });
  const text = typeof err.detail === 'string' ? err.detail : Array.isArray(err.detail) ? err.detail.map((d) => d.msg).join(' ') : '';
  EVENT_FIELDS.forEach((f) => { if (!out[f] && text.includes(f)) out[f] = text.replace(/^Value error, /, ''); });
  return out;
}

/**
 * Create (event = null) or edit an event. The backend sets created_by, starts every event as DRAFT and gives a club
 * lead's event to their own club. `clubs` (Dean only) offers the organising club, which is fixed once created.
 * Editing sends only the changed fields.
 */
export function EventForm({ event, clubs, onSaved, onCancel, createLabel = 'Create draft event' }) {
  const toast = useToast();
  const original = toForm(event);
  const [form, setForm] = useState(original);
  const [club, setClub] = useState('');
  const [errors, setErrors] = useState({});
  const [general, setGeneral] = useState('');
  const [busy, setBusy] = useState(false);
  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value });

  const submit = async (e) => {
    e.preventDefault();
    if (busy) return;
    const missing = REQUIRED.filter((f) => !form[f].trim());
    if (missing.length) {
      setErrors(Object.fromEntries(missing.map((f) => [f, 'Required'])));
      setGeneral('Name, date and academic year are required.');
      return;
    }
    let body;
    if (event) {
      body = Object.fromEntries(EVENT_FIELDS.filter((f) => apiValue(f, form[f]) !== apiValue(f, original[f])).map((f) => [f, apiValue(f, form[f])]));
      if (!Object.keys(body).length) { setGeneral('Nothing has changed.'); setErrors({}); return; }
    } else {
      body = Object.fromEntries(EVENT_FIELDS.map((f) => [f, apiValue(f, form[f])]));
      if (club) body.club_id = Number(club);
    }
    setBusy(true); setErrors({}); setGeneral('');
    try {
      const saved = event ? await api.patch(`/events/${event.event_id}`, body) : await api.post('/events', body);
      toast(event ? `Saved changes to ${saved.event_name}.` : `${saved.event_name} created as a draft. Publish it when students should see it.`);
      onSaved(saved);
    } catch (err) {
      setErrors(fieldErrorsFrom(err));
      setGeneral(err.message);
      toast(err);
    } finally {
      setBusy(false);
    }
  };

  // Called as functions (not <F/>) so inputs keep focus across renders.
  const F = ({ name, label, className = '', children }) => (
    <Field label={label} className={className} error={errors[name]}>{children}</Field>
  );
  const input = (name, props = {}) => <input className={INPUT} value={form[name]} onChange={set(name)} aria-invalid={!!errors[name]} disabled={busy} {...props} />;

  return (
    <form onSubmit={submit} className="grid gap-4 sm:grid-cols-2" noValidate>
      {F({ name: 'event_name', label: 'Event name *', className: 'sm:col-span-2', children: input('event_name', { maxLength: 200 }) })}
      {clubs && !event && (
        <div className="sm:col-span-2">
          <span className="block text-xs font-medium text-ink/80">Organiser</span>
          <SearchSelect className="mt-1.5" label="Organiser of the new event" value={club} onChange={setClub} disabled={busy}
            options={[{ value: '', label: 'Non-club event' }, ...clubs.map((c) => ({ value: c.club_id, label: c.club_name }))]} />
          <span className="mt-1 block text-xs text-mute">{club ? "The club's lead can manage this event too. Claims go to the lead first, or to you if the club has no active lead." : 'Claims for a non-club event come straight to you.'} The organiser cannot be changed later.</span>
        </div>
      )}
      {F({ name: 'event_date', label: 'Date *', children: input('event_date', { type: 'date' }) })}
      {F({ name: 'academic_year', label: 'Academic year *', children: input('academic_year', { placeholder: 'e.g. 2026-27', maxLength: 20 }) })}
      {F({ name: 'start_time', label: 'Start time', children: input('start_time', { type: 'time' }) })}
      {F({ name: 'end_time', label: 'End time', children: input('end_time', { type: 'time' }) })}
      {F({ name: 'venue', label: 'Venue', children: input('venue', { maxLength: 200 }) })}
      {F({ name: 'standard_points', label: 'Advertised points', children: input('standard_points', { inputMode: 'decimal', placeholder: 'e.g. 10' }) })}
      {F({ name: 'registration_url', label: 'Registration link (http/https)', className: 'sm:col-span-2', children: input('registration_url', { placeholder: 'https://…' }) })}
      {F({ name: 'description', label: 'Description', className: 'sm:col-span-2', children: <textarea rows="4" maxLength={5000} className={INPUT} value={form.description} onChange={set('description')} disabled={busy} /> })}
      {general && <p className="text-sm text-err sm:col-span-2" role="alert">{general}</p>}
      <div className="flex flex-wrap justify-end gap-2 border-t border-line pt-4 sm:col-span-2">
        {onCancel && <button type="button" className={GHOST} onClick={onCancel} disabled={busy}>Cancel</button>}
        <button className={BTN} type="submit" disabled={busy}>{busy ? 'Saving…' : event ? 'Save changes' : createLabel}</button>
      </div>
    </form>
  );
}

/** One-step status change with an explanatory confirmation. Returns { advance(event), moving }. */
export function useEventTransition(onDone) {
  const toast = useToast();
  const confirm = useConfirm();
  const [moving, setMoving] = useState(null);
  const advance = async (e) => {
    const target = NEXT_STATUS[e.event_status];
    if (!target) return;
    const confirmed = await confirm({
      title: `${STEP[target].confirmLabel}?`,
      body: `“${e.event_name}” moves from ${statusLabel(e.event_status)} to ${statusLabel(target)}.\n${STEP[target].body}`,
      confirmLabel: STEP[target].confirmLabel,
      run: async () => {
        setMoving(e.event_id);
        try {
          const saved = await api.post(`/events/${e.event_id}/status`, { event_status: target });
          toast(`${saved.event_name} is now ${statusLabel(saved.event_status)}.`);
        } catch (err) {
          toast(err);
        } finally {
          setMoving(null);
        }
      },
    });
    if (confirmed) onDone(e);
  };
  return { advance, moving };
}

/** Date and time of an event. */
export const EventWhen = ({ event }) => {
  const times = [formatTime(event.start_time), formatTime(event.end_time)].filter(Boolean).join('–');
  return <div className="whitespace-nowrap">{formatDate(event.event_date)}{times && <div className="text-xs text-mute">{times}</div>}</div>;
};

/**
 * Events table. `canManage(event)` decides whether Edit / next-status controls appear (the backend enforces it
 * independently); other events are shown read-only with `readOnlyNote`.
 */
export function EventTable({ events, showClub = false, canManage = () => true, readOnlyNote = 'Read-only', onEdit, transition, docsFor, onDocs, empty }) {
  return (
    <Table cols={['Event', ...(showClub ? [{ label: 'Organiser', className: 'hidden lg:table-cell' }] : []), 'Date', { label: 'Points', className: 'hidden sm:table-cell' }, 'Status', { label: 'Actions', key: 'actions' }]} empty={empty}
      rows={events.map((e) => {
        const next = NEXT_STATUS[e.event_status];
        const url = safeHttpUrl(e.registration_url);
        const manage = canManage(e);
        return row(e.event_id, [
          <div className="min-w-[10rem]">
            <div className="font-medium text-ink">{e.event_name}</div>
            <div className="text-xs text-mute">{[e.academic_year, e.venue].filter(Boolean).join(' · ')}{url && <> · <a href={url} target="_blank" rel="noopener noreferrer" className={LINK}>Registration</a></>}</div>
          </div>,
          ...(showClub ? [e.club_name || <span className="text-mute">Non-club</span>] : []),
          <EventWhen event={e} />,
          e.standard_points == null ? '—' : formatPoints(e.standard_points),
          <Badge s={e.event_status} />,
          <div className="flex flex-wrap items-center justify-end gap-1.5">
            {manage && EDITABLE.includes(e.event_status) && <button type="button" className={GHOST_SM} onClick={() => onEdit(e)} aria-label={`Edit ${e.event_name}`}><Pencil size={13} aria-hidden="true" />Edit</button>}
            {manage && next && <button type="button" className={BTN_SM} disabled={transition.moving === e.event_id} onClick={() => transition.advance(e)}>{transition.moving === e.event_id ? 'Saving…' : STEP[next].label}</button>}
            {!manage && <span className="text-xs text-mute">{readOnlyNote}</span>}
            {onDocs && <button type="button" className={GHOST_SM} onClick={() => onDocs(e)} aria-label={`Documents for ${e.event_name}`}><FolderOpen size={13} aria-hidden="true" />Documents</button>}
          </div>,
        ], docsFor?.event_id === e.event_id ? SELECTED : '');
      })} />
  );
}

/** Upload documents tagged to an event (no request or award link). `types` is what the caller's role may upload. */
export function EventDocumentUpload({ event, types, defaultType, note, onUploaded }) {
  const toast = useToast();
  const [files, setFiles] = useState([]);
  const [results, setResults] = useState(null);
  const [busy, setBusy] = useState(false);

  const run = async (items) => {
    setBusy(true);
    const list = await uploadAndAttach(items, event.event_id, null);
    const merged = results ? results.map((r) => list.find((x) => x.item.key === r.item.key) || r) : list;
    const failed = merged.filter((r) => !r.ok).length;
    if (failed) toast(`${failed} of ${merged.length} upload(s) failed. See the details below.`, 'error');
    else toast(`${merged.length} document(s) uploaded to ${event.event_name}.`);
    setResults(failed ? merged : null);
    setFiles([]); setBusy(false);
    if (list.some((r) => r.ok)) onUploaded();
  };

  return (
    <div className="space-y-3">
      <p className="text-xs text-mute">{note}</p>
      <FileAttachments files={files} setFiles={setFiles} types={types} accept={ACCEPT_ATTR} check={fileProblem}
        defaultType={defaultType} eventLabel={event.event_name} disabled={busy} />
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className={BTN} disabled={!files.length || busy || files.some((f) => f.problem)} onClick={() => run(files)}>
          {busy ? 'Uploading…' : `Upload${files.length ? ` ${files.length} file(s)` : ''}`}
        </button>
        {files.some((f) => f.problem) && <span className="text-xs text-err">Remove the files marked with a problem.</span>}
      </div>
      {results && <AttachmentResults results={results} okText="uploaded" noun="upload(s)" retrying={busy}
        onRetry={() => run(results.filter((r) => !r.ok).map((r) => r.item))} onDismiss={() => setResults(null)} />}
    </div>
  );
}

/**
 * The complete events screen for a Club Lead (own club) or the Dean (all events; manages non-club events and those they created):
 * filters, paged table, create/edit form and event documents in side panels. ?new=1 opens the create form.
 */
export function EventsWorkspace({ title, sub, createLabel, createTitle, showClub = false, canManage, readOnlyNote, docTypes, docDefaultType, docNote, emptyText }) {
  const { data, error, loading, reload } = useApi(({ signal }) => api.get('/events', { signal }), []);
  const clubs = useApi(({ signal }) => api.get('/clubs', { signal }), [], { enabled: showClub });
  const [isNew, setNew] = useParam('new');
  const [q, setQ] = useState('');
  const [status, setStatus] = useState('');
  const [year, setYear] = useState('');
  const [club, setClub] = useState('');                 // '' all | 'none' | club_id
  const [editing, setEditing] = useState(null);
  const [docsFor, setDocsFor] = useState(null);
  const [docsKey, setDocsKey] = useState(0);
  const transition = useEventTransition((e) => { if (editing?.event_id === e.event_id) setEditing(null); reload(); });

  const all = data || [];
  const years = [...new Set(all.map((e) => e.academic_year))].sort().reverse();
  const term = q.trim().toLowerCase();
  const events = all
    .filter((e) => !term || `${e.event_name} ${e.venue || ''} ${e.club_name || ''}`.toLowerCase().includes(term))
    .filter((e) => !status || e.event_status === status)
    .filter((e) => !year || e.academic_year === year)
    .filter((e) => !club || (club === 'none' ? e.club_id == null : String(e.club_id) === club));
  const paged = usePaged(events, `${term}|${status}|${year}|${club}`, 25);
  const counts = EVENT_STATUSES.map((s) => `${all.filter((e) => e.event_status === s).length} ${statusLabel(s).toLowerCase()}`).join(' · ');
  const formOpen = isNew === '1' || !!editing;
  const closeForm = () => { setEditing(null); setNew(null); };

  return (
    <>
      <Card title={title} sub={data ? `${all.length} event(s): ${counts}` : sub}
        actions={<button type="button" className={BTN} onClick={() => { setEditing(null); setNew('1'); }}><CalendarPlus size={16} aria-hidden="true" />{createLabel}</button>}>
        <FilterBar className="mb-4">
          <SearchInput value={q} onChange={setQ} placeholder="Search events…" label="Search events" />
          <select className={`${INPUT} w-full sm:w-40`} value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status">
            <option value="">All statuses</option>
            {EVENT_STATUSES.map((s) => <option key={s} value={s}>{statusLabel(s)}</option>)}
          </select>
          <select className={`${INPUT} w-full sm:w-36`} value={year} onChange={(e) => setYear(e.target.value)} aria-label="Academic year">
            <option value="">All years</option>
            {years.map((y) => <option key={y} value={y}>{y}</option>)}
          </select>
          {showClub && (
            <SearchSelect className="w-full sm:w-56" value={club} onChange={setClub} label="Organiser"
              options={[{ value: '', label: 'All organisers' }, { value: 'none', label: 'Non-club events' }, ...(clubs.data || []).map((c) => ({ value: c.club_id, label: c.club_name }))]} />
          )}
        </FilterBar>
        {error && <ErrorState error={error} onRetry={reload} />}
        {loading && !data ? <Loading label="Loading events…" /> : (
          <>
            <EventTable events={paged.shown} showClub={showClub} transition={transition} docsFor={docsFor} onDocs={setDocsFor}
              canManage={canManage} readOnlyNote={readOnlyNote} onEdit={(e) => { setNew(null); setEditing(e); }}
              empty={all.length ? 'No events match these filters.' : emptyText} />
            <Pager paged={paged} noun="events" />
          </>
        )}
        <p className="mt-4 text-xs text-mute">{STATUS_LEGEND}</p>
      </Card>

      <Drawer open={formOpen} onClose={closeForm} title={editing ? `Edit event` : createTitle} sub={editing ? editing.event_name : 'New events start as drafts; publish them when students should see them.'}>
        {formOpen && (
          <EventForm key={editing ? `edit-${editing.event_id}` : 'create'} event={editing} createLabel={createLabel} clubs={showClub ? clubs.data || [] : null}
            onSaved={() => { closeForm(); reload(); }} onCancel={closeForm} />
        )}
      </Drawer>

      <Drawer open={!!docsFor} onClose={() => setDocsFor(null)} size="xl" title="Event documents" sub={docsFor ? `${docsFor.event_name} · ${statusLabel(docsFor.event_status)}` : null}>
        {docsFor && (
          <>
            <DrawerSection title="Documents tagged to this event">
              <DocumentList key={docsFor.event_id} query={{ event_id: docsFor.event_id }} reloadKey={docsKey} empty="No documents are tagged to this event yet." />
            </DrawerSection>
            <DrawerSection title="Upload">
              <EventDocumentUpload key={docsFor.event_id} event={docsFor} types={docTypes} defaultType={docDefaultType} note={docNote} onUploaded={() => setDocsKey((k) => k + 1)} />
            </DrawerSection>
          </>
        )}
      </Drawer>
    </>
  );
}
