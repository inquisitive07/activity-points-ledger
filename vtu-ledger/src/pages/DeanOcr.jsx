/**
 * Dean OCR pipeline: signed-list upload -> OCR batch (polled) -> record review -> confirm -> commit to the ledger.
 * Rules live in vtu-backend/app/services/ocr.py; this screen never decides what may be awarded, it explains it and
 * shows the backend's answer. OCR and confirmation only stage records: only the commit writes POINT_LEDGER.
 *
 * Batch:  QUEUED -> PROCESSING -> REVIEW | FAILED;  REVIEW -> COMMITTED | DISCARDED.  FAILED -> retry (new batch).
 *         QUEUED/PROCESSING stuck past OCR_STALE_MINUTES -> mark-failed -> FAILED -> retry.
 * Record: VALID | EXCEPTION -> confirm -> CONFIRMED;   -> reject (dismiss) -> DISMISSED;  -> correct -> re-validated.
 *         CONFIRMED | DISMISSED -> reopen -> re-validated (VALID | EXCEPTION). Only while the batch is in REVIEW.
 */
import { Fragment, useEffect, useRef, useState } from 'react';
import { Check, Lock } from 'lucide-react';
import { Link, useSearchParams } from 'react-router-dom';
import { useToast } from '../context/ToastContext.jsx';
import { useConfirm } from '../context/ConfirmContext.jsx';
import { api } from '../api/client.js';
import { ACCEPT_ATTR, fileProblem, uploadDocument } from '../api/documents.js';
import { useApi } from '../hooks/useApi.js';
import { useNow, usePoll } from '../hooks/usePoll.js';
import { announceInTitle } from '../utils/title.js';
import { SearchSelect } from '../components/SearchSelect.jsx';
import { formatBytes, formatDateTime, formatDuration, formatPoints, statusLabel } from '../utils/format.js';
import { Page, Card, Field, Stat, StatGroup, Badge, Table, row, Loading, ErrorState, Notice, FilterBar, ProgressBar, Pager, usePaged, BTN, BTN_SM, GHOST, GHOST_SM, INPUT, INPUT_AUTO, SELECTED } from '../components/ui.jsx';
import { StudentPicker } from '../components/StudentPicker.jsx';
import { DocumentPreview } from '../components/Documents.jsx';
import { useRevokeAward } from '../components/useRevokeAward.jsx';
import { AddRow, AttachEvent, LateAwards, PointsCheck, RecheckNotice, SourceDrawer, useDiscard } from '../components/ocr/BatchActions.jsx';
import { OneByOne } from '../components/ocr/OneByOne.jsx';
import { Decision, editedNote, ReadDetails, useReject } from '../components/ocr/shared.jsx';

const BATCH_STATUSES = ['QUEUED', 'PROCESSING', 'REVIEW', 'COMMITTED', 'FAILED', 'DISCARDED'];
const IN_FLIGHT = ['QUEUED', 'PROCESSING'];
const RECORD_STATUSES = ['VALID', 'EXCEPTION', 'CONFIRMED', 'DISMISSED'];
const OPEN = ['VALID', 'EXCEPTION'];
/** Issues that block confirmation, even with an override (backend validation.BLOCKING_ISSUES; each record also carries
 *  its own blocking_issues and confirm_mode from the backend, which decide the buttons). Colour only. */
const BLOCKING = ['CONFLICTING_IDS', 'MISSING_USN', 'INVALID_USN', 'UNKNOWN_USN', 'UNMATCHED_LOW_CONFIDENCE', 'NOT_MATCHED_YET', 'MISSING_POINTS', 'INVALID_POINTS', 'DUPLICATE_ROW', 'POSSIBLE_DUPLICATE_AWARD', 'OTHER'];
const issueTone = (code) => (BLOCKING.includes(code) ? 'err' : 'warn');
/** What the Dean must do for each blocking issue (vtu-backend app/ocr/validation.py BLOCKING_ISSUES). */
const RESOLVE = {
  CONFLICTING_IDS: 'the two IDs are different students: select the right one (Edit)', MISSING_USN: 'select the student (Edit)', INVALID_USN: 'select the student (Edit)', UNKNOWN_USN: 'select a registered student (Edit) or reject',
  UNMATCHED_LOW_CONFIDENCE: 'select the student (Edit)', NOT_MATCHED_YET: 're-check the list or select the student', MISSING_POINTS: 'enter the points (Edit)', INVALID_POINTS: 'correct the points (Edit)',
  DUPLICATE_ROW: 'reject or correct the other row of this student', POSSIBLE_DUPLICATE_AWARD: 'the student already has an award: reject, or use a correction request',
  OTHER: 'edit or reject the record',
};
// Why a record needs attention, grouped as the backend groups them (app/ocr/validation.py REASON_GROUPS).
const REASONS = [
  { key: 'NOT_REGISTERED', label: 'Not a registered student', codes: ['UNKNOWN_USN'], help: 'The USN is well formed but no student record has it. Only registered students can be awarded.' },
  { key: 'NOT_MATCHED_YET', label: 'Registered, not matched yet', codes: ['NOT_MATCHED_YET'], help: 'The student was added after this list was read. Re-check the list to match them.' },
  { key: 'INVALID_USN', label: 'Invalid USN format', codes: ['INVALID_USN'], help: 'The text read is not a USN in an approved format.' },
  { key: 'MISSING_USN', label: 'Missing USN', codes: ['MISSING_USN'], help: 'No USN was read on this row.' },
  { key: 'LOW_CONFIDENCE', label: 'Low OCR confidence', codes: ['LOW_CONFIDENCE', 'UNMATCHED_LOW_CONFIDENCE'], help: 'OCR was unsure of this row; a low-confidence USN is never matched automatically.' },
  { key: 'NAME_MISMATCH', label: 'Name mismatch', codes: ['NAME_MISMATCH'], help: 'The name on the list differs from the student record.' },
  { key: 'INVALID_POINTS', label: 'Invalid points', codes: ['INVALID_POINTS'] },
  { key: 'MISSING_POINTS', label: 'Missing points', codes: ['MISSING_POINTS'] },
  { key: 'DUPLICATE', label: 'Duplicate participant', codes: ['DUPLICATE_ROW'], help: 'The same student appears more than once in this list.' },
  { key: 'OTHER', label: 'Other validation errors', codes: [], help: 'Row structure, student status, an existing award, a different selected student, or other problems.' },
];
const reasonOf = (code) => (REASONS.find((g) => g.codes.includes(code)) || REASONS[REASONS.length - 1]).key;

const batchElapsed = (b, now) => formatDuration((b.completed_at ? Date.parse(b.completed_at) : now) - Date.parse(b.started_at));

// --- 1. upload ----------------------------------------------------------------------------------------------------

/** Two or three mutually exclusive choices as one compact radio group. */
function Segmented({ name, value, onChange, options, disabled, label }) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex max-w-full flex-wrap gap-0.5 rounded-lg border border-line bg-canvas p-0.5">
      {options.map((o) => (
        <label key={o.value} className={`cursor-pointer rounded-md px-3 py-1.5 text-sm font-medium transition-colors focus-within:ring-2 focus-within:ring-primary/40 ${value === o.value ? 'bg-white text-primary-dark shadow-sm ring-1 ring-line' : 'text-mute hover:text-ink'} ${disabled ? 'cursor-not-allowed opacity-60' : ''}`}>
          <input type="radio" className="sr-only" name={name} value={o.value} checked={value === o.value} disabled={disabled} onChange={() => onChange(o.value)} />
          {o.label}
        </label>
      ))}
    </div>
  );
}

const MAX_EVENT_NAME = 200, MAX_CLUB_NAME = 150;

/**
 * Upload a signed list and start OCR. The Dean either picks the existing event the list belongs to (the only way its
 * rows can ever be awarded), or types the event name as a reference when no event record exists yet. A club can be
 * associated too (existing, typed, or left unspecified); for an event that belongs to a club, the club comes from the
 * event record. Nothing here creates an event or a club (vtu-backend services/ocr.py _association).
 */
function SignedListUpload({ onStarted }) {
  const toast = useToast();
  const events = useApi(({ signal }) => api.get('/events', { signal }), []);
  const clubs = useApi(({ signal }) => api.get('/clubs', { signal }), []);
  const eligible = (events.data || []).filter((e) => ['PUBLISHED', 'COMPLETED'].includes(e.event_status));
  const [mode, setMode] = useState('EXISTING');
  const [eventId, setEventId] = useState('');
  const [manualEvent, setManualEvent] = useState('');
  const [clubMode, setClubMode] = useState('UNSPECIFIED');
  const [clubId, setClubId] = useState('');
  const [manualClub, setManualClub] = useState('');
  const [file, setFile] = useState(null);
  const [doc, setDoc] = useState(null);           // uploaded, OCR not started yet (kept so a failed start can be retried)
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const inputRef = useRef(null);
  const problem = file && fileProblem(file);
  const selectedEvent = mode === 'EXISTING' ? eligible.find((e) => String(e.event_id) === eventId) : null;
  const clubFromEvent = selectedEvent?.club_id != null;
  const locked = !!busy || !!doc;

  const association = () => ({
    event_mode: mode,
    ...(mode === 'MANUAL' ? { manual_event_name: manualEvent.trim().replace(/\s+/g, ' ') } : {}),
    ...(clubFromEvent || clubMode === 'UNSPECIFIED' ? { club_mode: 'UNSPECIFIED' }
      : clubMode === 'EXISTING' ? { club_mode: 'EXISTING', club_id: Number(clubId) }
        : { club_mode: 'MANUAL', manual_club_name: manualClub.trim().replace(/\s+/g, ' ') }),
  });

  const start = async (document) => {
    setBusy('ocr');
    try {
      const batch = await api.post('/ocr/batches', { document_id: document.document_id, association: document.association });
      toast(`OCR batch #${batch.ocr_batch_id} queued for ${document.file_name}.`);
      setDoc(null); setFile(null); setError('');
      if (inputRef.current) inputRef.current.value = '';
      onStarted(batch);
    } catch (err) {
      setError(`The signed list was uploaded (document #${document.document_id}) but OCR did not start: ${err.message}`);
      toast(err);
    } finally {
      setBusy('');
    }
  };

  const formProblem = () => {
    if (mode === 'EXISTING' && !eventId) return 'Choose the event this signed list belongs to, or enter the event name manually.';
    if (mode === 'MANUAL' && manualEvent.trim().length < 2) return 'Enter the event name as it appears on the signed list.';
    if (!clubFromEvent && clubMode === 'EXISTING' && !clubId) return 'Choose the club, or leave the club unspecified.';
    if (!clubFromEvent && clubMode === 'MANUAL' && manualClub.trim().length < 2) return 'Enter the club name, or leave the club unspecified.';
    if (!file || problem) return problem || 'Choose the signed list file.';
    return '';
  };

  const submit = async (e) => {
    e.preventDefault();
    const p = formProblem();
    if (p) { setError(p); return; }
    const assoc = association();
    setBusy('upload'); setError('');
    let uploaded;
    try {
      uploaded = await uploadDocument(file, 'SIGNED_POINT_LIST', mode === 'EXISTING' ? Number(eventId) : undefined);
    } catch (err) {
      setError(`Upload failed: ${err.message}`);
      toast(err);
      setBusy('');
      return;
    }
    const withAssoc = { ...uploaded, association: assoc };
    setDoc(withAssoc);
    await start(withAssoc);
  };

  return (
    <Card title="Upload a signed point list">
      <p className="mb-4 text-sm text-mute">
        OCR only reads the list and stages its rows for your review. Nothing is awarded until you review every row and
        commit the batch.
      </p>
      {events.error && <ErrorState error={events.error} title="Could not load events" onRetry={events.reload} />}
      <form onSubmit={submit} className="space-y-5" noValidate>
        <fieldset className="space-y-3">
          <legend className="mb-2 text-sm font-semibold text-ink">Event *</legend>
          <Segmented name="event-mode" label="How to associate the event" value={mode} disabled={locked}
            onChange={(v) => { setMode(v); setError(''); }}
            options={[{ value: 'EXISTING', label: 'Existing event' }, { value: 'MANUAL', label: 'Enter event name' }]} />
          {mode === 'EXISTING' ? (
            <div className="grid gap-3 lg:grid-cols-2">
              <Field label="Event record">
                <select className={INPUT} value={eventId} onChange={(e) => { setEventId(e.target.value); setError(''); }} disabled={locked}>
                  <option value="">{events.loading && !events.data ? 'Loading events…' : 'Select a published or completed event…'}</option>
                  {eligible.map((e) => <option key={e.event_id} value={e.event_id}>{e.event_name} · #{e.event_id} · {e.club_name || 'Non-club'} · {e.academic_year} ({statusLabel(e.event_status)})</option>)}
                </select>
              </Field>
              {selectedEvent && (
                <dl className="grid grid-cols-2 gap-x-4 gap-y-1 self-end rounded-lg border border-line bg-canvas/60 px-3 py-2 text-xs">
                  <dt className="text-mute">Event</dt><dd className="min-w-0 break-words font-medium text-ink">{selectedEvent.event_name} <span className="text-mute">#{selectedEvent.event_id}</span></dd>
                  <dt className="text-mute">Organizing club</dt><dd className="text-ink">{selectedEvent.club_name || 'Non-club event'}</dd>
                  <dt className="text-mute">Date · year</dt><dd className="text-ink">{selectedEvent.event_date} · {selectedEvent.academic_year}</dd>
                  <dt className="text-mute">Status</dt><dd><Badge s={selectedEvent.event_status} /></dd>
                </dl>
              )}
            </div>
          ) : (
            <div className="space-y-2">
              <Field label="Event name as written on the signed list" hint={`${manualEvent.trim().length}/${MAX_EVENT_NAME}`}>
                <input className={INPUT} value={manualEvent} maxLength={MAX_EVENT_NAME} disabled={locked} placeholder="For example: Rush Hours 6.0"
                  onChange={(e) => { setManualEvent(e.target.value); setError(''); }} />
              </Field>
              <Notice tone="warn" title="Reference only, not an event record">
                The name is used to check the document during OCR review. No event is created, and rows of this list cannot be
                confirmed or awarded: to award them, the event must exist and the list must be processed for that event.
              </Notice>
            </div>
          )}
        </fieldset>

        <fieldset className="space-y-3">
          <legend className="mb-2 text-sm font-semibold text-ink">Organizing club</legend>
          {clubFromEvent ? (
            <p className="text-sm text-ink">
              <b>{selectedEvent.club_name}</b> <Badge s="From event record" tone="brand" />
              <span className="mt-1 block text-xs text-mute">The club of a club event always comes from its event record.</span>
            </p>
          ) : (
            <>
              <Segmented name="club-mode" label="How to associate the club" value={clubMode} disabled={locked}
                onChange={(v) => { setClubMode(v); setError(''); }}
                options={[{ value: 'UNSPECIFIED', label: 'Not specified' }, { value: 'EXISTING', label: 'Existing club' }, { value: 'MANUAL', label: 'Enter club name' }]} />
              {clubMode === 'EXISTING' && (
                <Field label="Club record" className="max-w-md">
                  <SearchSelect value={clubId} onChange={(v) => { setClubId(v); setError(''); }} disabled={locked} label="Club record"
                    placeholder={clubs.loading && !clubs.data ? 'Loading clubs…' : 'Select a club…'} options={(clubs.data || []).map((c) => ({ value: c.club_id, label: c.club_name }))} />
                </Field>
              )}
              {clubMode === 'MANUAL' && (
                <Field label="Club name as written on the signed list" className="max-w-md" hint="Reference only: no club is created.">
                  <input className={INPUT} value={manualClub} maxLength={MAX_CLUB_NAME} disabled={locked} placeholder="For example: Rotaract Club of RVCE"
                    onChange={(e) => { setManualClub(e.target.value); setError(''); }} />
                </Field>
              )}
              {clubMode === 'UNSPECIFIED' && <p className="text-xs text-mute">Clubs the document names are listed as suggestions after OCR. Sponsors and the institution are never taken for the organizer.</p>}
            </>
          )}
        </fieldset>

        <div className="grid items-end gap-4 md:grid-cols-[minmax(0,1fr)_auto]">
          <Field label="Signed list (PDF, JPEG or PNG, max 10 MB) *">
            <input ref={inputRef} type="file" accept={ACCEPT_ATTR} className={`${INPUT} py-1.5`} disabled={!!busy}
              onChange={(e) => { setFile(e.target.files[0] || null); setDoc(null); setError(''); }} />
          </Field>
          <button className={BTN} type="submit" disabled={!!busy || !!doc}>
            {busy === 'upload' ? 'Uploading…' : busy === 'ocr' ? 'Starting OCR…' : 'Upload and start OCR'}
          </button>
        </div>
      </form>
      {file && <div className="text-xs text-mute mt-2">{file.name} · {formatBytes(file.size)}{problem && <span className="text-err"> · {problem}</span>}</div>}
      {error && <p className="text-sm text-err mt-2" role="alert">{error}</p>}
      {doc && !busy && (
        <div className="mt-3 flex flex-wrap gap-2">
          <button type="button" className={BTN} onClick={() => start(doc)}>Start OCR for document #{doc.document_id}</button>
          <button type="button" className={GHOST} onClick={() => { setDoc(null); setError(''); }}>Upload a different file</button>
        </div>
      )}
    </Card>
  );
}

// --- 2. batches ---------------------------------------------------------------------------------------------------

function BatchList({ selectedId, onOpen, reloadKey }) {
  const [status, setStatus] = useState('');
  const { data, error, loading, reload } = useApi(({ signal }) => api.get('/ocr/batches', { signal, query: { status } }), [status, reloadKey]);
  return (
    <Card title="OCR batches">
      <FilterBar className="mb-4">
        <select className={`${INPUT} w-full sm:w-44`} value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Batch status">
          <option value="">All statuses</option>
          {BATCH_STATUSES.map((s) => <option key={s} value={s}>{statusLabel(s)}</option>)}
        </select>
        <button type="button" className={GHOST} onClick={reload} disabled={loading}>{loading && data ? 'Refreshing…' : 'Refresh'}</button>
      </FilterBar>
      <p className="-mt-2 mb-3 text-xs text-mute">Counts are as extracted. “Ready to confirm” means no problem was found, not that the student is awarded; open a batch for the current review state.</p>
      {error && <ErrorState error={error} onRetry={reload} />}
      {loading && !data ? <Loading label="Loading OCR batches…" /> : (
        <Table cols={['Batch', 'Document', { label: 'Event', className: 'hidden md:table-cell' }, 'Status', { label: 'Pages', className: 'hidden xl:table-cell' }, { label: 'Detected', className: 'hidden lg:table-cell' }, { label: 'Ready to confirm', className: 'hidden lg:table-cell' }, { label: 'Need attention', className: 'hidden lg:table-cell' }, { label: 'Started', className: 'hidden xl:table-cell' }, { label: 'Completed', className: 'hidden xl:table-cell' }, { label: '', key: 'a' }]}
          empty={status ? 'No batches with this status.' : 'No OCR batches yet. Upload a signed list above.'}
          rows={(data || []).map((b) => row(b.ocr_batch_id, [
            `#${b.ocr_batch_id}`,
            <div className="min-w-[9rem] break-words">{b.file_name}<div className="text-xs text-mute">Document #{b.document_id}</div></div>,
            b.event_name || (b.association?.event_mode === 'MANUAL'
              ? <div className="min-w-[8rem]"><span className="break-words">{b.association.manual_event_name}</span><div><Badge s="Manual reference" tone="warn" /></div></div>
              : <span className="text-err text-xs">No event tag</span>),
            <div><Badge s={b.status} />{b.error_message && <div className="text-xs text-err mt-1 max-w-[14rem]">{b.error_message}</div>}</div>,
            b.pages_processed ?? '—', b.records_detected ?? '—', b.valid_records ?? '—', b.exception_count ?? '—',
            <span className="text-xs whitespace-nowrap">{formatDateTime(b.started_at)}</span>,
            <span className="text-xs whitespace-nowrap">{b.completed_at ? formatDateTime(b.completed_at) : '—'}</span>,
            <div className="flex justify-end"><button type="button" className={GHOST_SM} onClick={() => onOpen(selectedId === b.ocr_batch_id ? null : b.ocr_batch_id)}>
              {selectedId === b.ocr_batch_id ? 'Close' : b.status === 'REVIEW' ? 'Review' : 'Open'}<span className="sr-only"> batch {b.ocr_batch_id}</span>
            </button></div>,
          ], selectedId === b.ocr_batch_id ? SELECTED : ''))} />
      )}
    </Card>
  );
}

// --- 3. one batch ---------------------------------------------------------------------------------------------------

/** " · about 2 min left", from the pace of the pages read so far; '' until there is a pace to go by. */
function timeLeft(batch, progress, now) {
  const { pages_done: done, pages_total: total, updated_at: at } = progress;
  if (!done || !total || done >= total) return done && done >= total ? ' · checking the rows' : '';
  const perPage = (Date.parse(at) - Date.parse(batch.started_at)) / done;
  const seconds = (perPage * (total - done) - (now - Date.parse(at))) / 1000;
  if (!Number.isFinite(seconds)) return '';
  return seconds < 10 ? ' · a few seconds left' : seconds < 90 ? ` · about ${Math.ceil(seconds / 10) * 10} s left` : ` · about ${Math.ceil(seconds / 60)} min left`;
}

/** QUEUED/PROCESSING: poll until terminal; offer the backend's stale-batch recovery. */
function InFlight({ batch, poll, now, onChanged }) {
  const toast = useToast();
  const confirm = useConfirm();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const progress = batch.status === 'PROCESSING' ? batch.extracted_metadata?.progress : null;   // set after each page
  const markFailed = () => confirm({
    title: `Mark batch #${batch.ocr_batch_id} as failed?`,
    body: 'Use this only if processing was lost (for example the API restarted). The server allows it only after its stale period (OCR_STALE_MINUTES, 30 minutes by default) without progress, and refuses it before then.',
    details: ['The batch becomes Failed with no records and stays in the history.', 'Nothing is reprocessed automatically: retry it afterwards to queue a new batch.', 'A run that finishes late is discarded, so nothing is duplicated.'],
    confirmLabel: 'Mark as failed',
    tone: 'danger',
    run: async () => {
      setBusy(true); setError('');
      try {
        const out = await api.post(`/ocr/batches/${batch.ocr_batch_id}/mark-failed`);
        toast(`Batch #${out.ocr_batch_id} marked failed. You can retry it now.`);
        onChanged(out);
      } catch (err) {
        setError(err.message);
        toast(err);
      } finally {
        setBusy(false);
      }
    },
  });
  return (
    <div className="mb-4 rounded-xl border border-line bg-canvas p-4 text-sm" role="status">
      <div className="font-medium text-ink">
        {batch.status === 'QUEUED' ? 'Waiting to start' : 'Reading the document'} · {batchElapsed(batch, now)} since the batch was started
      </div>
      {progress && (
        <div className="mt-2">
          <div className="text-xs">
            Page {progress.pages_done}{progress.pages_total ? ` of ${progress.pages_total}` : ''} read{timeLeft(batch, progress, now)}
          </div>
          {progress.pages_total > 0 && (
            <ProgressBar className="mt-1" value={Math.min(100, (100 * progress.pages_done) / progress.pages_total)} label="Pages read" />
          )}
        </div>
      )}
      <div className="text-xs text-mute mt-1">
        Checking automatically ({poll.polls} check{poll.polls === 1 ? '' : 's'} so far; next in about {Math.round(poll.nextDelay / 1000)} s).
        The page updates when the batch is ready for review or has failed.
      </div>
      {poll.error && <div className="text-xs text-err mt-1">Last check failed: {poll.error.message} Still retrying.</div>}
      <details className="mt-2">
        <summary className="text-xs cursor-pointer text-mute">Batch stuck?</summary>
        <p className="text-xs text-mute mt-1">
          If processing was interrupted (for example the API restarted), the batch never finishes and blocks new OCR runs for
          this document. Progress is the last page read: after the server's stale period with no new page (30 minutes by
          default) you can mark it failed and then retry it.
        </p>
        <button type="button" className={`${GHOST_SM} mt-2`} disabled={busy} onClick={markFailed}>{busy ? 'Marking…' : 'Mark as failed'}</button>
        {error && <div className="text-xs text-err mt-1" role="alert">{error}</div>}
      </details>
    </div>
  );
}

function Failed({ batch, onRetried }) {
  const toast = useToast();
  const confirm = useConfirm();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const retry = () => confirm({
    title: `Retry batch #${batch.ocr_batch_id}?`,
    body: 'A new batch is queued for the same document. This failed batch and its error stay in the history.',
    confirmLabel: 'Retry as a new batch',
    run: async () => {
      setBusy(true); setError('');
      try {
        const out = await api.post(`/ocr/batches/${batch.ocr_batch_id}/retry`);
        toast(`Retry queued as batch #${out.ocr_batch_id}.`);
        onRetried(out);
      } catch (err) {
        setError(err.message);         // e.g. 409: the document has a newer batch already
        toast(err);
      } finally {
        setBusy(false);
      }
    },
  });
  return (
    <div className="mb-4 rounded-xl border border-err/20 bg-err-soft p-4 text-sm" role="alert">
      <div className="font-medium text-err">OCR failed</div>
      <div>{batch.error_message || 'No error message was recorded.'}</div>
      {batch.extracted_metadata?.retry_of_batch_id && <div className="text-xs text-mute mt-1">This batch was a retry of batch #{batch.extracted_metadata.retry_of_batch_id}.</div>}
      <button type="button" className={`${BTN} mt-3`} disabled={busy} onClick={retry}>{busy ? 'Queuing…' : 'Retry as a new batch'}</button>
      {error && <div className="text-xs text-err mt-1" role="alert">{error}</div>}
    </div>
  );
}

const MIN_REASON_CHARS = 15, MIN_REASON_WORDS = 3;
/** Mirrors the backend's rule (validation.reason_problem); the server is the authority. */
const reasonProblem = (text) => {
  const t = text.trim().replace(/\s+/g, ' ');
  const words = new Set(t.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean));
  return t.length < MIN_REASON_CHARS || words.size < MIN_REASON_WORDS
    ? `Give a reason of at least ${MIN_REASON_CHARS} characters and ${MIN_REASON_WORDS} different words, saying why this signed list belongs to the tagged event.`
    : '';
};

/** The backend's rule for an override reason (validation.override_reason_problem): 10 characters, 3 different words. */
const MIN_OVERRIDE_CHARS = 10, MIN_OVERRIDE_WORDS = 3;
const overrideReasonProblem = (text) => {
  const t = (text || '').trim().replace(/\s+/g, ' ');
  const words = new Set(t.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean));
  return t.length < MIN_OVERRIDE_CHARS || words.size < MIN_OVERRIDE_WORDS
    ? `Give a reason of at least ${MIN_OVERRIDE_CHARS} characters and ${MIN_OVERRIDE_WORDS} different words, saying why the record(s) are correct despite the warnings.`
    : '';
};

const MATCH = {
  MATCHED: ['Matched', 'ok'], PARTIAL: ['Partially matched', 'warn'], MISMATCH: ['Mismatch', 'err'],
  NOT_DETECTED: ['Not detected', 'mute'], UNRESOLVED: ['Requires Dean review', 'warn'], NOT_APPLICABLE: ['Not applicable', 'mute'],
};
const EVENT_MODE = { EXISTING: 'Existing event', MANUAL: 'Manual entry', NONE: 'No event associated' };
const CLUB_MODE = { EVENT: 'From event record', EXISTING: 'Existing club', MANUAL: 'Manual entry', NON_CLUB_EVENT: 'Non-club event', UNSPECIFIED: 'Not specified' };
const EXCLUDED_ROLE = { SPONSOR: 'Sponsor', PARTNER: 'Partner', INSTITUTION: 'Institution', DEPARTMENT: 'Department' };

/** Older reports (before candidates were extracted) only have event_status / club_status. */
const fallbackSide = (status, name, mode) => ({ mode, name, match: status === 'NO_EVENT_TAG' ? 'NOT_APPLICABLE' : status || 'NOT_DETECTED', explanation: '', candidates: [], legacy: true });

function MatchBadge({ match }) {
  const [label, tone] = MATCH[match] || [statusLabel(match || 'NOT_DETECTED'), 'mute'];
  return <Badge s={label} tone={tone} />;
}

/** One side (event or club) of the verification panel: what was associated, what the document names, how they compare. */
function VerifySide({ kind, side, modeLabel, extra }) {
  const isEvent = kind === 'event';
  const cands = side.candidates || [];
  return (
    <section className="min-w-0 rounded-xl border border-line p-4" aria-label={`${isEvent ? 'Event' : 'Club'} verification`}>
      <div className="flex flex-wrap items-center gap-1.5">
        <h4 className="mr-1 text-sm font-semibold text-ink">{isEvent ? 'Event' : 'Club'}</h4>
        <Badge s={modeLabel} tone={side.mode === 'MANUAL' ? 'warn' : 'info'} dot={false} />
        <MatchBadge match={side.match} />
        {side.requires_review && !['MATCHED', 'NOT_APPLICABLE', 'UNRESOLVED'].includes(side.match) && <Badge s="Requires Dean review" tone="warn" />}
      </div>
      <div className="mt-2 text-sm">
        <span className="text-mute">{side.mode === 'MANUAL' ? 'Supplied name: ' : 'Associated: '}</span>
        <b className="break-words">{side.name || '—'}</b>
        {isEvent && side.event_id && <span className="text-xs text-mute"> · #{side.event_id}</span>}
        {!isEvent && side.club_id && <span className="text-xs text-mute"> · #{side.club_id}</span>}
      </div>
      {side.mode === 'MANUAL' && (
        <p className="mt-1 text-xs text-warn">Manually supplied reference, not an official {isEvent ? 'event' : 'club'} record.</p>
      )}
      {side.explanation && <p className="mt-1 text-xs text-ink/80">{side.explanation}</p>}

      <div className="mt-3">
        <div className="text-xs font-medium uppercase tracking-wide text-mute">Extracted from the document</div>
        {side.legacy ? <p className="mt-1 text-xs text-mute">Not available for this batch.</p>
          : cands.length === 0 ? <p className="mt-1 text-xs text-mute">No {isEvent ? 'event' : 'club'} name was detected.</p> : (
            <ul className="mt-1 space-y-2">
              {cands.map((c) => (
                <li key={c.text} className="rounded-lg bg-canvas/70 px-3 py-2 text-xs">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="break-words font-medium text-ink">{c.text}</span>
                    {c.mentions > 0 && <span className="text-mute">· {c.mentions} mention{c.mentions === 1 ? '' : 's'}</span>}
                    {c.ambiguous && <Badge s="Ambiguous" tone="warn" />}
                  </div>
                  {c.evidence?.length > 0 && <div className="mt-0.5 text-mute">{c.evidence.filter((e) => !e.startsWith('mentioned')).join(' · ')}</div>}
                  {c.registered_matches?.length > 0 ? (
                    <ul className="mt-1 space-y-0.5">
                      {c.registered_matches.map((m) => (
                        <li key={m.event_id ?? m.club_id}>
                          <Badge s={m.level === 'EXACT' ? 'Registered' : 'Possible match'} tone={m.level === 'EXACT' ? 'ok' : 'warn'} dot={false} />{' '}
                          <span className="text-ink">{m.event_name || m.club_name}</span>
                          <span className="text-mute"> #{m.event_id ?? m.club_id}{m.academic_year ? ` · ${m.academic_year}` : ''} · {m.reason}</span>
                        </li>
                      ))}
                    </ul>
                  ) : <div className="mt-0.5 text-mute">No registered {isEvent ? 'event' : 'club'} has this name.</div>}
                  {c.ambiguous && <div className="mt-0.5 text-warn">Several registered records match equally: nothing is chosen automatically.</div>}
                </li>
              ))}
            </ul>
          )}
      </div>
      {extra}
    </section>
  );
}

/**
 * Event and club verification. A mismatch is ONE warning about the whole batch (batch.batch_warnings), shown here and
 * nowhere on the rows. While it is unacknowledged the backend refuses to confirm any record or commit the batch;
 * acknowledging records the Dean's reason (audited) and does not change any record's own validation. Candidates and
 * possible matches are suggestions: nothing here selects or creates an event or a club.
 */
function EventVerification({ batch, onAcknowledged }) {
  const toast = useToast();
  const meta = batch.extracted_metadata || {};
  const live = batch.event_check_live;
  const check = live || meta.event_check;
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  if (!check) return null;
  const warnings = batch.batch_warnings || [];
  const ack = batch.event_acknowledgment;
  const required = batch.event_acknowledgment_required;
  const review = batch.status === 'REVIEW';
  const blocked = warnings.some((w) => !w.acknowledgeable);          // untagged list: nothing can be acknowledged
  const event = check.event || fallbackSide(check.event_status, batch.event_name, batch.event_id ? 'EXISTING' : 'NONE');
  const club = check.club || fallbackSide(check.club_status, null, 'UNSPECIFIED');

  const submit = async (e) => {
    e.preventDefault();
    const problem = reasonProblem(reason);
    if (problem) { setError(problem); return; }
    setBusy(true); setError('');
    try {
      const out = await api.post(`/ocr/batches/${batch.ocr_batch_id}/acknowledge-event-mismatch`, { reason: reason.trim() });
      toast('Event warning acknowledged. Records still need their own review; nothing has been awarded.');
      setReason('');
      onAcknowledged(out);
    } catch (err) {
      setError(err.message); toast(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="mb-5" aria-labelledby={`verify-${batch.ocr_batch_id}`}>
      <h3 id={`verify-${batch.ocr_batch_id}`} className="mb-2 text-sm font-semibold text-ink">Event and club verification</h3>
      {live && (
        <p className="mb-2 text-xs text-mute">
          This batch was processed before candidate detection existed. The analysis below is recomputed from its stored OCR
          text for display only; the batch warnings and their acknowledgment are unchanged.
        </p>
      )}
      <div className="grid gap-3 lg:grid-cols-2">
        <VerifySide kind="event" side={event} modeLabel={EVENT_MODE[event.mode] || 'Event'}
          extra={event.similar_registered?.length > 0 && (
            <div className="mt-3 text-xs">
              <div className="font-medium uppercase tracking-wide text-mute">Similar registered events</div>
              <ul className="mt-1 space-y-0.5">{event.similar_registered.map((m) => (
                <li key={m.event_id}><span className="text-ink">{m.event_name}</span> <span className="text-mute">#{m.event_id} · {m.academic_year} · {m.reason}</span></li>
              ))}</ul>
              <p className="mt-1 text-mute">To award this list, process it for the registered event (Existing event).</p>
            </div>
          )} />
        <VerifySide kind="club" side={club} modeLabel={CLUB_MODE[club.mode] || 'Club'}
          extra={club.excluded?.length > 0 && (
            <div className="mt-3 text-xs">
              <div className="font-medium uppercase tracking-wide text-mute">Not treated as the organizing club</div>
              <ul className="mt-1 space-y-0.5">{club.excluded.map((x) => (
                <li key={x.text}><span className="text-ink">{x.text}</span> <span className="text-mute">· {EXCLUDED_ROLE[x.role] || statusLabel(x.role)}: {x.reason}</span></li>
              ))}</ul>
            </div>
          )} />
      </div>
      <p className="mt-2 text-xs text-mute">No confidence score is shown: matches are exact or partial name comparisons, each with its reason. Awards always go to the event the signed list is tagged to.</p>

      {warnings.length > 0 && (
        <div className={`mt-3 rounded-xl p-3 text-sm ${required || blocked ? 'bg-warn-soft' : 'bg-primary-tint'}`} role={required || blocked ? 'alert' : 'status'}>
          <div className="font-semibold">Batch warning{warnings.length > 1 ? 's' : ''} · applies to the whole signed list, not to individual rows</div>
          <ul className="list-disc pl-5 text-xs mt-1">
            {warnings.map((w) => <li key={w.code}>{w.message}</li>)}
          </ul>
          {blocked && <p className="text-xs text-err mt-2">This list is not tagged to an event record, so no record of it can be confirmed or awarded. This cannot be acknowledged.</p>}
          {!blocked && required && review && (
            <form id="event-ack" onSubmit={submit} className="mt-2 scroll-mt-24" noValidate>
              <p className="text-xs mb-1">
                Confirming records and committing this batch are blocked until you acknowledge this warning. Acknowledging does not
                validate any row: invalid, unknown, duplicate and mismatched rows keep their own problems.
              </p>
              <label className="text-xs font-semibold" htmlFor={`ack-${batch.ocr_batch_id}`}>Why does this list belong to “{batch.event_name}”? *</label>
              <textarea id={`ack-${batch.ocr_batch_id}`} className={`${INPUT} mt-1`} rows={2} maxLength={1000} value={reason} disabled={busy}
                placeholder="For example: the title was misread by OCR; checked against the club's request letter."
                onChange={(e) => { setReason(e.target.value); setError(''); }} />
              <div className="flex flex-wrap gap-2 items-center mt-1">
                <button type="submit" className={BTN} disabled={busy || !reason.trim()}>{busy ? 'Saving…' : 'Acknowledge warning'}</button>
                <span className="text-xs text-mute">The reason and your name are saved in the audit log.</span>
              </div>
              {error && <div className="text-xs text-err mt-1" role="alert">{error}</div>}
            </form>
          )}
        </div>
      )}
      {ack && (
        <div className="mt-3 rounded-xl bg-ok-soft p-3 text-xs text-ok" role="status">
          <div className="font-semibold">Warning acknowledged by {ack.acknowledged_by} · {formatDateTime(ack.acknowledged_at)}</div>
          <div className="text-ink">Reason: {ack.reason}</div>
          {required && <div className="text-err mt-1">This acknowledgment no longer applies (the tagged event changed): acknowledge again.</div>}
        </div>
      )}
    </section>
  );
}

/** Everything OCR read outside the participant table, collapsed by default so it never dominates the review. */
function ExtractedText({ batch, onAdd }) {
  const meta = batch.extracted_metadata || {};
  const lines = meta.title_lines || (meta.title_text ? [meta.title_text] : []);
  const unparsed = meta.unparsed_lines || [];
  if (!lines.length && !unparsed.length) return null;
  return (
    <details className="mt-6 rounded-xl border border-line">
      <summary className="cursor-pointer rounded-xl px-4 py-3 text-sm font-medium text-ink hover:bg-canvas/60">
        Full extracted text <span className="text-xs font-normal text-mute">· {lines.length} line{lines.length === 1 ? '' : 's'} above the table{unparsed.length ? ` · ${unparsed.length} line(s) not read as participants` : ''}</span>
      </summary>
      <div className="space-y-4 border-t border-line px-4 py-3">
        {lines.length > 0 && <pre className="max-h-96 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-canvas/70 p-3 text-xs text-ink">{lines.join('\n')}</pre>}
        {unparsed.length > 0 && (
          <div>
            <div className="mb-1 text-xs font-medium uppercase tracking-wide text-mute">Lines in the table area not read as participants</div>
            <ul className="max-h-64 space-y-1 overflow-auto text-xs">
              {unparsed.map((u, i) => <li key={i}><span className="text-mute">p{u.page_number}:</span> <span className="break-words">{u.text}</span> <span className="text-mute">({u.reason})</span>{u.added_record_id ? <span className="text-ok"> · added as #{u.added_record_id}</span> : onAdd && <button type="button" className="ml-1 font-medium text-primary-dark underline" onClick={() => onAdd({ index: i, page_number: u.page_number, text: u.text })}>Add as a row</button>}</li>)}
            </ul>
          </div>
        )}
      </div>
    </details>
  );
}

// --- workflow ------------------------------------------------------------------------------------------------------

const STEPS = ['Upload signed list', 'OCR reads the list', 'Registry validation', 'Review records', 'Confirm records', 'Commit to ledger'];

/** Where the selected batch is in the six-step workflow, derived from its status and record counts. */
function stepState(b) {
  if (!b) return { current: 0 };
  const c = b.record_counts || {};
  const open = (c.VALID || 0) + (c.EXCEPTION || 0);
  if (IN_FLIGHT.includes(b.status)) return { current: 1 };
  if (b.status === 'FAILED') return { current: 1, failed: true };
  if (b.status === 'COMMITTED') return { current: 6 };
  if (b.status === 'DISCARDED') return { current: 3, failed: true };
  if (b.event_acknowledgment_required || open) return { current: 3 };
  return { current: c.CONFIRMED ? 5 : 4 };
}

function OcrSteps({ batch }) {
  const { current, failed } = stepState(batch);
  return (
    <ol className="mb-5 grid grid-cols-2 gap-x-4 gap-y-2 rounded-xl border border-line bg-canvas/60 p-3 sm:grid-cols-3 xl:grid-cols-6" aria-label="Workflow">
      {STEPS.map((t, i) => {
        const done = i < current;
        const here = i === current;
        const bad = here && failed;
        return (
          <li key={t} className={`flex items-center gap-2 text-xs ${here ? 'font-semibold text-ink' : done ? 'text-ok' : 'text-mute'}`} aria-current={here ? 'step' : undefined}>
            <span className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[11px] ring-1 ring-inset ${bad ? 'bg-err-soft text-err ring-err/30' : here ? 'bg-primary text-white ring-primary' : done ? 'bg-ok-soft ring-ok/30' : 'bg-white ring-line'}`}>
              {done ? <Check size={12} aria-hidden="true" /> : i + 1}
            </span>
            <span>{t}{bad ? (batch.status === 'DISCARDED' ? ' (discarded)' : ' (failed)') : ''}{done ? <span className="sr-only"> (done)</span> : ''}</span>
          </li>
        );
      })}
    </ol>
  );
}

function BatchDetail({ batchId, onChanged, onOpen }) {
  const toast = useToast();
  const confirm = useConfirm();
  const { data, error, loading, reload } = useApi(({ signal }) => api.get(`/ocr/batches/${batchId}`, { signal }), [batchId]);
  const [live, setLive] = useState(null);                    // latest batch from polling / actions
  const batch = live && live.ocr_batch_id === batchId ? live : data;
  const inFlight = !!batch && IN_FLIGHT.includes(batch.status);
  const now = useNow(inFlight);
  const [recordsKey, setRecordsKey] = useState(0);
  const [showDoc, setShowDoc] = useState(false);
  const [result, setResult] = useState(null);                // confirm-valid / commit outcome
  const [busy, setBusy] = useState('');
  const [actionError, setActionError] = useState('');

  useEffect(() => { setLive(null); setResult(null); setActionError(''); }, [batchId]);

  const update = (next) => {
    const changed = !batch || next.status !== batch.status;
    setLive(next);
    if (changed) { setRecordsKey((k) => k + 1); onChanged(); }
    if (inFlight && next.status === 'REVIEW') announceInTitle(`Ready: batch #${next.ocr_batch_id}`);
    if (inFlight && next.status === 'FAILED') announceInTitle(`Failed: batch #${next.ocr_batch_id}`);
  };
  const poll = usePoll(({ signal }) => api.get(`/ocr/batches/${batchId}`, { signal }), {
    key: batchId, active: inFlight, onData: update, maxInterval: 5000,
  });
  const [acknowledged, setAcknowledged] = useState([]);       // unusual points values the Dean has checked
  const [adding, setAdding] = useState(null);                // null | {} | { line }
  const [showPoints, setShowPoints] = useState(null);        // records table shows only this points value
  const staged = !!batch && ['REVIEW', 'COMMITTED'].includes(batch.status);
  const points = useApi(({ signal }) => api.get(`/ocr/batches/${batchId}/points-check`, { signal }), [batchId, recordsKey, batch?.status], { enabled: staged });
  const discard = useDiscard(batch || { ocr_batch_id: batchId }, () => refreshAll());
  const doc = useApi(({ signal }) => api.get(`/documents/${batch.document_id}`, { signal }), [batch?.document_id], { enabled: showDoc && !!batch });

  if (!batch) {
    return <Card title={`Batch #${batchId}`}>{error ? <ErrorState error={error} onRetry={reload} /> : <Loading label="Loading batch…" />}</Card>;
  }
  const counts = batch.record_counts || {};
  const open = (counts.VALID || 0) + (counts.EXCEPTION || 0);
  const review = batch.status === 'REVIEW';

  const refreshAll = async () => {
    try { update(await api.get(`/ocr/batches/${batchId}`)); } catch (err) { toast(err); }
    setRecordsKey((k) => k + 1);
    onChanged();
  };

  const confirmValid = () => confirm({
    title: `Confirm ${counts.VALID} ready record(s)?`,
    body: `Batch #${batchId}. The backend validates the records again first; only records that still have no problem are confirmed. Records that need attention are left for individual review.`,
    details: ['Confirming is not awarding: points are written only when you commit the batch.'],
    confirmLabel: 'Confirm ready records',
    run: async () => {
      setBusy('confirm-valid'); setActionError('');
      try {
        const out = await api.post(`/ocr/batches/${batchId}/confirm-valid`, {});
        setResult({ kind: 'confirm-valid', ...out });
        toast(`${out.records_confirmed} record(s) confirmed. Nothing has been awarded yet.`);
      } catch (err) {
        setActionError(err.message); toast(err);
      } finally {
        setBusy(''); refreshAll();
      }
    },
  });

  const commit = () => confirm({
    title: 'Commit to the official ledger?',
    body: `Batch #${batchId} (${batch.file_name}) for “${batch.event_name}”.`,
    details: [
      `Each of the ${counts.CONFIRMED || 0} confirmed record(s) becomes an official ledger award for this event.`,
      'All awards are written in one transaction: if any record cannot be awarded, nothing is awarded.',
      'Open missing-from-list requests of these students for this event are marked Resolved.',
      'An existing active award is never replaced; such a record stops the commit instead.',
      `Rejected records (${counts.DISMISSED || 0}) are not awarded. A signed list can be committed only once; students registered later can still be awarded from it.`,
    ],
    confirmLabel: 'Commit awards',
    busyLabel: 'Committing…',
    run: async () => {
      setBusy('commit'); setActionError('');
      try {
        const out = await api.post(`/ocr/batches/${batchId}/commit`, { acknowledged_points: unusual.map((g) => g.points) });
        setResult({ kind: 'commit', ...out });
        toast(`Batch #${batchId} committed: ${out.awards_created} award(s) created.`);
      } catch (err) {
        setActionError(err.message); toast(err);
      } finally {
        setBusy(''); refreshAll();
      }
    },
  });

  const rerun = () => confirm({
    title: 'Run OCR again?',
    body: `A new batch is created for ${batch.file_name}; batch #${batchId} and its review stay as they are. A signed list can be committed through only one batch.`,
    confirmLabel: 'Run OCR again',
    run: async () => {
      setBusy('rerun'); setActionError('');
      try {
        const out = await api.post('/ocr/batches', { document_id: batch.document_id });
        toast(`OCR batch #${out.ocr_batch_id} queued.`);
        onChanged(); onOpen(out.ocr_batch_id);
      } catch (err) {
        setActionError(err.message); toast(err);
      } finally {
        setBusy('');
      }
    },
  });

  const unusual = (points.data || []).filter((g) => g.flags.length);
  const unchecked = unusual.filter((g) => !acknowledged.includes(g.points));
  const ackBlock = review && batch.event_acknowledgment_required ? 'Acknowledge the event warning (with a reason) before confirming records or committing.' : null;
  const commitBlock = !review ? null : ackBlock ? ackBlock : open ? `${open} record(s) still need a decision: confirm or reject every record first.`
    : !counts.CONFIRMED ? 'No record is confirmed; there is nothing to award.'
    : !points.data ? 'Checking the points…'
    : unchecked.length ? `Points check: tick ${unchecked.map((g) => formatPoints(g.points)).join(', ')} if right, or correct the rows.` : null;

  return (
    <Card title={`Batch #${batch.ocr_batch_id} · ${batch.file_name}`}>
      <div className="mb-4 flex flex-wrap items-center gap-2 text-sm">
        <Badge s={batch.status} />
        <span className="text-ink">{batch.event_name || <span className="text-err">No event tag</span>}</span>
        <span className="text-xs text-mute">Started {formatDateTime(batch.started_at)} by {batch.started_by}{batch.completed_at && ` · finished in ${batchElapsed(batch, now)}`}</span>
        <div className="flex w-full flex-wrap gap-1.5 sm:ml-auto sm:w-auto">
          <button type="button" className={GHOST_SM} onClick={() => setShowDoc(!showDoc)}>{showDoc ? 'Hide signed list' : 'Show signed list'}</button>
          {review && <button type="button" className={GHOST_SM} disabled={!!busy} onClick={rerun}>Run OCR again</button>}
          {review && <button type="button" className={GHOST_SM} disabled={!!busy} onClick={() => setAdding({})}>Add a missed row</button>}
          {review && <button type="button" className={GHOST_SM} disabled={!!busy} onClick={discard}>Discard…</button>}
          <button type="button" className={GHOST_SM} onClick={() => onOpen(null)}>Close</button>
        </div>
      </div>
      <OcrSteps batch={batch} />
      {batch.status === 'DISCARDED' && (
        <Notice tone="warn" className="mb-4" title="This batch was discarded; nothing was awarded">
          {batch.extracted_metadata?.discarded && <>By {batch.extracted_metadata.discarded.by} on {formatDateTime(batch.extracted_metadata.discarded.at)}. Reason: {batch.extracted_metadata.discarded.reason}</>}
        </Notice>
      )}
      <AttachEvent batch={batch} onDone={() => refreshAll()} />
      <RecheckNotice batch={batch} onDone={() => refreshAll()} />
      <LateAwards batch={batch} reloadKey={recordsKey} onDone={() => refreshAll()} />
      {review && <AddRow batch={batch} line={adding?.line} open={!!adding} onClose={() => setAdding(null)} onDone={() => refreshAll()} />}

      {batch.same_file_batches?.length > 0 && (
        <Notice tone="warn" className="mb-4" title="This file was uploaded before">
          The same file (identical SHA-256) is also the signed list of{' '}
          {batch.same_file_batches.map((o, i) => (
            <span key={o.ocr_batch_id}>{i > 0 && ', '}<Link to={`/dean/ocr?batch=${o.ocr_batch_id}`} className="font-medium text-primary-dark underline">batch #{o.ocr_batch_id}</Link> ({statusLabel(o.status)}, document #{o.document_id})</span>
          ))}. Review only one of them: a student who is already awarded for this event is flagged and cannot be awarded twice.
        </Notice>
      )}
      {inFlight && <InFlight batch={batch} poll={poll} now={now} onChanged={(b) => update(b)} />}
      {batch.status === 'FAILED' && <Failed batch={batch} onRetried={(b) => { onChanged(); onOpen(b.ocr_batch_id); }} />}

      {!inFlight && batch.status !== 'FAILED' && (
        <>
          <div className="mb-4">
            <StatGroup cols="grid-cols-2 sm:grid-cols-3 xl:grid-cols-6" items={[
              { label: 'Pages processed', value: batch.pages_processed ?? '—' },
              { label: 'Records detected', value: batch.records_detected ?? '—' },
              { label: 'Ready to confirm', value: counts.VALID || 0, hint: 'Open, no problem found', tone: 'ok' },
              { label: 'Need attention', value: counts.EXCEPTION || 0, hint: 'Open', tone: counts.EXCEPTION ? 'err' : 'ok' },
              { label: 'Confirmed', value: counts.CONFIRMED || 0, hint: 'Not yet awarded', tone: 'ok' },
              { label: 'Rejected', value: counts.DISMISSED || 0, hint: 'Not awarded' },
            ]} />
          </div>
          <EventVerification batch={batch} onAcknowledged={() => refreshAll()} />
          {staged && <PointsCheck check={points.data} error={points.error} onRetry={points.reload} review={review} acknowledged={acknowledged} setAcknowledged={setAcknowledged}
            onShow={(p) => { setShowPoints(p); document.getElementById('ocr-records')?.scrollIntoView({ behavior: 'smooth' }); }} />}
          {Object.values(batch.reason_counts || {}).some(Boolean) && (
            <div className="mb-4 flex flex-wrap items-center gap-1.5 text-xs" role="group" aria-label="Validation issues">
              <span className="w-full text-sm font-semibold text-ink sm:w-auto sm:mr-1">Validation issues</span>
              <span className="text-mute">Open records needing attention, by reason (a record can have several):</span>
              {REASONS.filter((g) => batch.reason_counts[g.key]).map((g) => (
                <span key={g.key} title={g.help}><Badge s={`${g.label} · ${batch.reason_counts[g.key]}`} tone={g.key === 'NOT_REGISTERED' || g.key.endsWith('USN') || g.key.endsWith('POINTS') ? 'err' : 'warn'} /></span>
              ))}
            </div>
          )}
        </>
      )}

      {result?.kind === 'confirm-valid' && (
        <Notice tone="ok" className="mb-4" onDismiss={() => setResult(null)}>
          {result.records_confirmed} record(s) confirmed{result.records_confirmed ? ` (#${result.confirmed_record_ids.join(', #')})` : ''}. Nothing has been awarded yet: commit the batch to write the ledger.
        </Notice>
      )}
      {result?.kind === 'commit' && (
        <div className="mb-4 rounded-xl border border-ok/30 bg-ok-soft px-4 py-3 text-sm text-ink" role="status">
          <div className="font-medium text-ok">Committed: {result.awards_created} official award(s) created.</div>
          <div>Ledger awards: {result.ledger_ids.map((id) => `#${id}`).join(', ') || '—'}</div>
          <div>Missing-from-list requests resolved: {result.requests_resolved}{result.requests_resolved ? ` (#${result.resolved_request_ids.join(', #')})` : ''}</div>
          <div className="text-xs">{result.records_confirmed} confirmed record(s) awarded · {result.records_dismissed} rejected record(s) not awarded.</div>
        </div>
      )}
      {actionError && <p className="text-sm text-err mb-3" role="alert">{actionError}</p>}

      {!inFlight && (
        <div className={showDoc ? 'grid xl:grid-cols-5 gap-4' : ''}>
          <div className={showDoc ? 'xl:col-span-3 min-w-0' : ''}>
            {batch.status !== 'FAILED' && <RecordTable batch={batch} reloadKey={recordsKey} onActed={refreshAll} compact={showDoc} points={showPoints} clearPoints={() => setShowPoints(null)} />}
            {batch.status !== 'FAILED' && <ExtractedText batch={batch} onAdd={review ? (line) => setAdding({ line }) : null} />}
            {['REVIEW', 'COMMITTED'].includes(batch.status) && <RosterCheck batch={batch} reloadKey={recordsKey} />}
          </div>
          {showDoc && (
            <div className="xl:col-span-2 xl:sticky xl:top-4 self-start">
              {doc.error && <ErrorState error={doc.error} title="Could not load the document" onRetry={doc.reload} />}
              {doc.data ? <DocumentPreview doc={doc.data} onClose={() => setShowDoc(false)} /> : !doc.error && <Loading label="Loading document…" />}
            </div>
          )}
        </div>
      )}
      {inFlight && showDoc && (doc.data ? <DocumentPreview doc={doc.data} onClose={() => setShowDoc(false)} /> : <Loading label="Loading document…" />)}

      {review && (
        <div className="sticky bottom-0 -mx-5 -mb-5 mt-4 flex flex-wrap items-center gap-2 rounded-b-xl border-t border-line bg-white/95 px-5 py-3 backdrop-blur sm:-mx-6 sm:px-6">
          <button type="button" className={GHOST} disabled={!!busy || !counts.VALID || !!ackBlock || !batch.event_id} title={ackBlock || (!batch.event_id ? "Attach the event of this list first." : undefined)} onClick={confirmValid}>
            {busy === 'confirm-valid' ? 'Confirming…' : `Confirm all ready (${counts.VALID || 0})`}
          </button>
          <button type="button" className={`${BTN} inline-flex items-center gap-1`} disabled={!!busy || !!commitBlock} onClick={commit}>
            {commitBlock && <Lock size={14} />}{busy === 'commit' ? 'Committing…' : 'Commit to official ledger'}
          </button>
          <span className={`text-sm ${commitBlock ? 'text-warn' : 'text-ok'}`}>{commitBlock || `Ready: ${counts.CONFIRMED} confirmed record(s) will be awarded.`}</span>
        </div>
      )}
      {batch.status === 'COMMITTED' && <p className="text-sm text-mute mt-3">This batch is committed. Its records are kept as reviewed and can no longer change; a wrong award can be revoked below or on the student’s page.</p>}
    </Card>
  );
}

// --- 4. records ---------------------------------------------------------------------------------------------------

const editForm = (r) => ({ matched_student_usn: r.matched_student_usn || '', extracted_name: r.extracted_name || '', extracted_points: r.extracted_points == null ? '' : formatPoints(r.extracted_points) });

/** Labels for the backend's bulk-preview reason groups (services/ocr.py bulk_preview), in display order. */
const BULK_GROUPS = [
  ...REASONS.map((g) => [g.key, g.label]),
  ['ALREADY_CONFIRMED', 'Already confirmed'], ['DISMISSED', 'Rejected'], ['BATCH_BLOCKED', 'Batch cannot be confirmed yet'], ['NOT_IN_BATCH', 'Not in this batch'],
];
const bulkGroupLabel = (key) => (BULK_GROUPS.find(([k]) => k === key) || [key, statusLabel(key)])[1];

/**
 * What the screen expects for confirmation, from the backend's confirm_mode for the record (the same rule the
 * confirm endpoints apply; the bulk preview remains the authority):
 *   'eligible'  NORMAL: no problem, confirmed normally (individually or in bulk);
 *   'override'  OVERRIDE: only reviewable warnings, confirmed with an explicit override and a reason;
 *   'resolve'   BLOCKED: identity or data must be corrected (Edit) or the record dismissed; never overridable;
 *   'paused'    a NORMAL/OVERRIDE record of a batch that cannot be confirmed yet (event warning not acknowledged or
 *               no event record): nothing is wrong with the record itself;
 *   'decided'   CONFIRMED / DISMISSED: cannot be selected.
 */
const bulkHint = (r, batchBlocked) => {
  const mode = r.confirm_mode || (r.validation_status === 'VALID' ? 'NORMAL' : OPEN.includes(r.validation_status) ? 'BLOCKED' : 'DECIDED');
  if (mode === 'DECIDED') return 'decided';
  if (mode === 'BLOCKED') return 'resolve';
  if (batchBlocked) return 'paused';
  return mode === 'OVERRIDE' ? 'override' : 'eligible';
};

/** The preview's categories of records that will not be confirmed, in the order they are shown. */
const EXCLUDED_CATEGORIES = [
  ['IDENTITY', 'Identity resolution required', 'Select the student (Edit) or reject the record. This cannot be overridden.'],
  ['INTEGRITY', 'Integrity correction required', 'Correct the points or resolve the duplicate (Edit or reject). This cannot be overridden.'],
  ['PAUSED', 'Paused: event acknowledgement pending', 'Acknowledge the batch event warning first.'],
  ['UNAVAILABLE', 'Already decided or unavailable', 'Already confirmed or rejected, or not in this batch.'],
];

const recordLabel = (r) => `#${r.ocr_record_id} · p${r.page_number}${r.row_number != null ? ` r${r.row_number}` : ''}`;

/** The bulk preview inside the confirmation dialog: counts per category, then every selected record in its category
 *  (normal, override with all of its warnings, and each kind of record that will be left unchanged, with reasons). */
function BulkPreview({ p }) {
  const over = p.override_required || [];
  const byCategory = (key) => p.excluded.filter((e) => (e.category || 'UNAVAILABLE') === key);
  const row = (e) => (
    <span className="flex flex-wrap gap-x-2">
      <span className="text-mute">{e.page_number != null ? recordLabel(e) : `#${e.ocr_record_id}`}</span>
      <span className="font-mono">{e.matched_student_usn || e.extracted_usn || 'no USN'}</span>
      {e.extracted_name && <span className="break-words">{e.extracted_name}</span>}
      {e.extracted_points != null && <b className="ml-auto">{formatPoints(e.extracted_points)}</b>}
    </span>
  );
  return (
    <div className="space-y-3 text-xs">
      <dl className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-3 gap-y-1 rounded-lg bg-canvas/70 p-3">
        <dt className="text-mute">Total selected</dt><dd className="text-right font-semibold text-ink">{p.total_selected}</dd>
        <dt className="text-ok">Normal confirmation</dt><dd className="text-right font-semibold text-ok">{p.eligible.length}</dd>
        <dt className="text-warn">Confirmation with override</dt><dd className="text-right font-semibold text-warn">{over.length}</dd>
        {EXCLUDED_CATEGORIES.map(([k, label]) => (byCategory(k).length > 0 && (
          <Fragment key={k}><dt className="text-mute">{label}</dt><dd className="text-right text-ink">{byCategory(k).length}</dd></Fragment>
        )))}
      </dl>
      <p className="text-ink">Confirming is not awarding: points are written only when you commit the batch. Records left out stay exactly as they are.</p>
      {p.eligible.length > 0 && (
        <div>
          <div className="mb-1 font-semibold text-ink">Normal confirmation ({p.eligible.length})</div>
          <ul className="max-h-40 space-y-0.5 overflow-y-auto rounded-lg border border-line p-2">
            {p.eligible.map((e) => <li key={e.ocr_record_id}>{row(e)}</li>)}
          </ul>
        </div>
      )}
      {over.length > 0 && (
        <div>
          <div className="mb-1 font-semibold text-warn">Confirmation with override ({over.length}): you are overriding these warnings</div>
          <ul className="max-h-56 space-y-1.5 overflow-y-auto rounded-lg border border-warn/40 bg-warn-soft/40 p-2">
            {over.map((e) => (
              <li key={e.ocr_record_id}>
                {row(e)}
                <ul className="mt-0.5 space-y-0.5">
                  {e.warnings.map((d, i) => <li key={i}><Badge s={d.code} tone="warn" /> <span className="break-words text-ink/80">{d.message}</span></li>)}
                </ul>
              </li>
            ))}
          </ul>
        </div>
      )}
      {EXCLUDED_CATEGORIES.map(([k, label, help]) => {
        const list = byCategory(k);
        if (!list.length) return null;
        return (
          <div key={k}>
            <div className="font-semibold text-ink">{label} ({list.length}): left unchanged</div>
            <p className="mb-1 text-mute">{help}</p>
            <ul className="max-h-40 space-y-1 overflow-y-auto rounded-lg border border-line p-2">
              {list.map((e) => (
                <li key={e.ocr_record_id}>
                  {row(e)}
                  <div className="break-words text-warn">{e.reasons.map((x) => x.message).join('; ')}</div>
                </li>
              ))}
            </ul>
          </div>
        );
      })}
    </div>
  );
}

function RecordTable({ batch, reloadKey, onActed, compact = false, points = null, clearPoints }) {
  const toast = useToast();
  const confirm = useConfirm();
  const reject = useReject();
  const [panel, setPanel] = useState(null);              // record ids open in the one-by-one review
  const [source, setSource] = useState(null);            // record whose place on the list is shown
  const revoke = useRevokeAward(() => onActed());
  const batchId = batch.ocr_batch_id;
  const review = batch.status === 'REVIEW';
  const batchBlocked = !batch.event_id || batch.event_acknowledgment_required;
  const pausedWhy = !batch.event_id ? 'Confirming is paused: this list is not tagged to an event record.'
    : 'Confirming is paused until the batch event warning above is acknowledged (with a reason).';
  const [filter, setFilter] = useState('');
  const [reason, setReason] = useState('');
  const { data, error, loading, reload } = useApi(({ signal }) => api.get(`/ocr/batches/${batchId}/records`, { signal, query: { validation_status: filter } }), [batchId, filter, reloadKey]);
  const [comments, setComments] = useState({});
  const [edits, setEdits] = useState({});          // record id -> form; kept until the backend accepts it
  const [errors, setErrors] = useState({});
  const [acting, setActing] = useState(null);
  const [revalidated, setRevalidated] = useState([]);
  const [selected, setSelected] = useState(() => new Set());
  const [pruned, setPruned] = useState(0);
  const [bulkBusy, setBulkBusy] = useState('');
  const [bulkResult, setBulkResult] = useState(null);   // { tone, preview?, message }
  const baseline = useRef(null);

  // After an action the backend re-validates the whole batch: report other records whose status changed.
  useEffect(() => {
    if (!data || !baseline.current) return;
    const { before, except } = baseline.current;
    baseline.current = null;
    setRevalidated(data.filter((r) => r.ocr_record_id !== except && before[r.ocr_record_id] && before[r.ocr_record_id] !== r.validation_status)
      .map((r) => ({ id: r.ocr_record_id, from: before[r.ocr_record_id], to: r.validation_status })));
  }, [data]);

  const act = async (r, action, body, done) => {
    const id = r.ocr_record_id;
    setActing(id); setErrors((e) => ({ ...e, [id]: '' }));
    baseline.current = { before: Object.fromEntries((data || []).map((x) => [x.ocr_record_id, x.validation_status])), except: id };
    try {
      const out = action === 'correct' ? await api.patch(`/ocr/records/${id}`, body) : await api.post(`/ocr/records/${id}/${action}`, body);
      toast(`Record #${id} ${action === 'correct' ? 'corrected' : `${action === 'reopen' ? 'reopened' : `${action}ed`}`} — now ${statusLabel(out.validation_status)}.`);
      setComments((c) => { const { [id]: _, ...rest } = c; return rest; });
      done?.();
    } catch (err) {
      baseline.current = null;
      setErrors((e) => ({ ...e, [id]: err.message }));
      toast(err);
    } finally {
      setActing(null);
      onActed();            // refreshes the batch counts and these records
    }
  };
  const comment = (id) => ({ comment: (comments[id] || '').trim() || null });
  // while a new filter is loading, `data` still holds the previous rows: filter them here too, so that no bulk action
  // can ever reach a row outside the chosen filter
  const filtered = (data || []).filter((r) => (!filter || r.validation_status === filter) && (!reason || r.issues.some((c) => reasonOf(c) === reason))
    && (points == null || (r.validation_status !== 'DISMISSED' && Number(r.extracted_points) === Number(points) && r.extracted_points != null)));
  const openIds = filtered.filter((r) => OPEN.includes(r.validation_status)).map((r) => r.ocr_record_id);
  const decidedIds = filtered.filter((r) => !OPEN.includes(r.validation_status)).map((r) => r.ocr_record_id);
  const narrowed = !!(filter || reason || points != null);
  const paged = usePaged(filtered, `${batchId}|${filter}|${reason}|${points}`, 50);
  const shownIds = paged.shown.map((r) => r.ocr_record_id).join(',');

  // The selection only ever refers to records on the current page: changing page, page size, filters or batch clears
  // it, and after every reload records that left the page or can no longer be selected are dropped (and said so).
  useEffect(() => { setSelected(new Set()); setPruned(0); setBulkResult(null); }, [batchId, filter, reason, points, paged.page, paged.size, review]);
  useEffect(() => {
    setSelected((prev) => {
      if (!prev.size) return prev;
      const selectable = new Set(paged.shown.filter((r) => OPEN.includes(r.validation_status)).map((r) => r.ocr_record_id));
      const next = new Set([...prev].filter((id) => selectable.has(id)));
      if (next.size !== prev.size) setPruned(prev.size - next.size);
      return next.size === prev.size ? prev : next;
    });
  }, [shownIds, data]);     // paged.shown is derived from data and shownIds

  const hintOf = (r) => bulkHint(r, batchBlocked);
  const pageEligible = paged.shown.filter((r) => hintOf(r) === 'eligible').map((r) => r.ocr_record_id);
  const pageOverride = paged.shown.filter((r) => hintOf(r) === 'override').map((r) => r.ocr_record_id);
  const pagePaused = paged.shown.filter((r) => hintOf(r) === 'paused').length;
  const chosen = paged.shown.filter((r) => selected.has(r.ocr_record_id));
  const chosenEligible = chosen.filter((r) => hintOf(r) === 'eligible').length;
  const chosenOverride = chosen.filter((r) => hintOf(r) === 'override').length;
  const chosenOther = chosen.length - chosenEligible - chosenOverride;
  const allEligibleSelected = pageEligible.length > 0 && pageEligible.every((id) => selected.has(id));
  const allOverrideSelected = pageOverride.length > 0 && pageOverride.every((id) => selected.has(id));
  const toggle = (id) => setSelected((prev) => { const next = new Set(prev); if (next.has(id)) next.delete(id); else next.add(id); return next; });
  // "Select all eligible" and "select all needing an override" are separate: overrides are never selected implicitly.
  const toggleGroup = (ids, all) => { setPruned(0); setSelected((prev) => { const next = new Set(prev); ids.forEach((id) => (all ? next.delete(id) : next.add(id))); return next; }); };
  const selectEligible = () => toggleGroup(pageEligible, allEligibleSelected);
  const selectOverride = () => toggleGroup(pageOverride, allOverrideSelected);
  const clear = () => { setSelected(new Set()); setPruned(0); };

  const reviewSelected = async () => {
    const ids = chosen.map((r) => r.ocr_record_id);
    if (!ids.length) return;
    setBulkBusy('preview'); setBulkResult(null);
    let p;
    try {
      p = await api.post(`/ocr/batches/${batchId}/bulk-confirm/preview`, { record_ids: ids });      // read-only
    } catch (err) {
      toast(err); setBulkBusy(''); return;
    }
    setBulkBusy('');
    const over = p.override_required || [];
    const total = p.eligible.length + over.length;
    if (!total) { setBulkResult({ tone: 'warn', preview: p }); return; }
    const left = p.total_selected - total;
    await confirm({
      wide: true,
      title: `Confirm ${total} of ${p.total_selected} selected record(s)?`,
      body: <BulkPreview p={p} />,
      input: over.length
        ? { label: `Reason for overriding the warnings of ${over.length} record(s) *`, required: true, requiredMessage: 'A reason is required to confirm records with an override.', validate: overrideReasonProblem, placeholder: 'For example: spellings differ on the signed list; each student checked against the register.', maxLength: 2000 }
        : { label: 'Comment (optional, saved with every confirmed record in the audit log)', maxLength: 2000 },
      acknowledge: over.length ? { label: `I have reviewed the warnings of the ${over.length} record(s) listed under “Confirmation with override” and accept responsibility for confirming them. My reason and account are saved in the audit log.`, requiredMessage: 'Tick the box to confirm that you have reviewed the warnings.' } : undefined,
      confirmLabel: over.length ? `Confirm ${total} (${over.length} with override)` : `Confirm ${total} eligible record(s)`,
      busyLabel: 'Confirming…',
      run: async (text) => {
        setBulkBusy('confirm');
        try {
          const body = { record_ids: [...p.eligible, ...over].map((e) => e.ocr_record_id), comment: over.length ? null : (text || null) };
          if (over.length) {
            body.override_record_ids = over.map((e) => e.ocr_record_id);
            body.acknowledged_warnings = Object.fromEntries(over.map((e) => [e.ocr_record_id, e.issues]));
            body.override_reason = text;
          }
          const out = await api.post(`/ocr/batches/${batchId}/bulk-confirm`, body);
          toast(`${out.records_confirmed} record(s) confirmed${over.length ? ` (${over.length} with override)` : ''}. Nothing has been awarded yet.`);
          setSelected(new Set());
          setBulkResult({ tone: 'ok', message: `${out.records_confirmed} record(s) confirmed (#${out.confirmed_record_ids.join(', #')})${over.length ? `, ${over.length} of them with your override` : ''}. ${left} selected record(s) were left unchanged. Nothing has been awarded: commit the batch to write the ledger.` });
        } catch (err) {
          setBulkResult({ tone: 'err', message: err.message });
          toast(err);
        } finally {
          setBulkBusy('');
          onActed();
        }
      },
    });
  };

  /** Reject one record, or many with one reason (all or nothing). */
  const rejectOne = (r) => reject({
    title: `Reject record #${r.ocr_record_id}?`, issues: r.issues,
    body: `${r.matched_student_name || r.extracted_name || r.extracted_usn || 'This row'} will not be awarded. You can reopen the record until the batch is committed.`,
    run: (body) => act(r, 'dismiss', body),
  });
  const changeMany = async (path, body, done) => {
    setBulkBusy('change'); setBulkResult(null);
    try {
      const out = await api.post(`/ocr/batches/${batchId}/${path}`, body);
      setBulkResult({ tone: 'ok', message: done(out.records_changed) });
      setSelected(new Set());
    } catch (err) { setBulkResult({ tone: 'err', message: err.message }); toast(err); } finally { setBulkBusy(''); onActed(); }
  };
  const rejectMany = (ids) => reject({
    title: `Reject ${ids.length} record(s)?`, issues: reason === 'NOT_REGISTERED' ? ['UNKNOWN_USN'] : reason === 'DUPLICATE' ? ['DUPLICATE_ROW'] : [],
    body: 'One reason is saved for all of them. None will be awarded; you can reopen them until the batch is committed.',
    details: reason === 'NOT_REGISTERED' ? ['If a student is registered after the commit, their row can still be awarded from this list.'] : undefined,
    confirmLabel: `Reject ${ids.length}`,
    run: (body) => changeMany('bulk-dismiss', { record_ids: ids, ...body }, (n) => `${n} record(s) rejected.`),
  });
  const reopenMany = (ids) => confirm({
    title: `Reopen ${ids.length} record(s)?`, body: 'Their decisions are undone and each record is checked again.', confirmLabel: `Reopen ${ids.length}`, busyLabel: 'Reopening…',
    run: () => changeMany('bulk-reopen', { record_ids: ids }, (n) => `${n} record(s) reopened.`),
  });

  /** The batch event acknowledgement, reachable from the toolbar: the warning, the tagged event and a required reason.
   *  On success the batch and its records are reloaded, so the buttons follow the backend's new state. */
  const acknowledgeFromToolbar = () => confirm({
    title: 'Acknowledge the event warning?',
    body: (
      <div className="space-y-2 text-xs">
        <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 rounded-lg bg-canvas/70 p-3">
          <dt className="text-mute">Batch</dt><dd className="text-ink">#{batchId}</dd>
          <dt className="text-mute">Tagged event</dt><dd className="break-words font-medium text-ink">{batch.event_name}</dd>
        </dl>
        <div className="font-semibold text-ink">Why the warning exists</div>
        <ul className="list-disc space-y-1 pl-5">{(batch.batch_warnings || []).map((w) => <li key={w.code} className="break-words">{w.message}</li>)}</ul>
        <p className="rounded-lg bg-warn-soft p-2 text-ink">Acknowledging confirms that this signed list belongs to the tagged event. It does not validate any record: each record keeps its own problems. Your reason and account are saved in the audit log.</p>
      </div>
    ),
    input: { label: `Why does this list belong to “${batch.event_name}”? *`, required: true, requiredMessage: 'A reason is required.', validate: reasonProblem, placeholder: "For example: the title was misread by OCR; checked against the club's request letter.", maxLength: 1000 },
    confirmLabel: 'Acknowledge warning',
    busyLabel: 'Saving…',
    run: async (text) => {
      try {
        await api.post(`/ocr/batches/${batchId}/acknowledge-event-mismatch`, { reason: text });
        toast('Event warning acknowledged. Records still need their own review; nothing has been awarded.');
      } finally {
        onActed();          // reload the batch and the records: confirmation follows the backend's state
      }
    },
  });

  /** Dean override: accept a record despite its reviewable warnings. The dialog shows the record and every warning and
   *  requires a reason; cancelling sends nothing. The backend re-checks everything (services/ocr.py confirm). */
  const overrideConfirm = (r) => confirm({
    title: `Confirm record #${r.ocr_record_id} with an override?`,
    body: (
      <div className="space-y-3 text-xs">
        <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 rounded-lg bg-canvas/70 p-3">
          <dt className="text-mute">Student USN</dt><dd className="font-mono text-ink">{r.matched_student_usn}</dd>
          <dt className="text-mute">Registered name</dt><dd className="break-words text-ink">{r.matched_student_name || '—'}</dd>
          <dt className="text-mute">Name on the list (OCR)</dt><dd className="break-words text-ink">{r.extracted_name || '—'}</dd>
          <dt className="text-mute">Points</dt><dd className="font-semibold text-ink">{formatPoints(r.extracted_points)}</dd>
        </dl>
        <div>
          <div className="mb-1 font-semibold text-ink">Warnings you are overriding ({r.issue_details.length})</div>
          <ul className="space-y-1">
            {r.issue_details.map((d, i) => <li key={i}><Badge s={d.code} tone="warn" /> <span className="break-words text-ink/80">{d.message}</span></li>)}
          </ul>
        </div>
        <p className="rounded-lg bg-warn-soft p-2 text-ink">
          You are accepting responsibility for confirming this record despite these warnings. Your reason, the warnings and your
          account are saved in the audit log. Confirming is not awarding: points are written only when the batch is committed.
        </p>
      </div>
    ),
    input: { label: 'Reason for the override *', required: true, requiredMessage: 'A reason is required to confirm with an override.', validate: overrideReasonProblem, placeholder: 'For example: spelling error on the list; checked against the student ID card.', maxLength: 2000 },
    confirmLabel: 'Confirm with override',
    busyLabel: 'Confirming…',
    run: (text) => act(r, 'confirm', { override: true, acknowledged_warnings: r.issues, comment: text }),
  });

  const saveEdit = (r) => {
    const form = edits[r.ocr_record_id];
    const orig = editForm(r);
    const body = {};
    if (form.matched_student_usn.trim().toUpperCase() !== orig.matched_student_usn) body.matched_student_usn = form.matched_student_usn.trim() || null;
    if (form.extracted_name.trim() !== orig.extracted_name) body.extracted_name = form.extracted_name.trim();
    if (form.extracted_points.trim() !== orig.extracted_points) body.extracted_points = form.extracted_points.trim();
    if (!Object.keys(body).length) { setErrors((e) => ({ ...e, [r.ocr_record_id]: 'Nothing has changed.' })); return; }
    act(r, 'correct', body, () => setEdits((x) => { const { [r.ocr_record_id]: _, ...rest } = x; return rest; }));
  };
  const setEdit = (id, k, v) => setEdits((x) => ({ ...x, [id]: { ...x[id], [k]: v } }));

  // --- cells, shared by the desktop table and the mobile cards ---
  const selectBox = (r) => {
    const hint = hintOf(r);
    return (
      <input type="checkbox" className="h-4 w-4 rounded border-line accent-primary disabled:opacity-40" checked={selected.has(r.ocr_record_id)}
        disabled={hint === 'decided' || !!bulkBusy} onChange={() => toggle(r.ocr_record_id)}
        aria-label={`Select record ${r.ocr_record_id}${{ override: ' (needs an override)', resolve: ' (must be resolved first)', paused: ' (paused: batch event warning)' }[hint] || ''}`} />
    );
  };
  const hintBadge = (r) => {
    const hint = hintOf(r);
    return hint === 'eligible' ? <Badge s="Bulk eligible" tone="ok" dot={false} />
      : hint === 'override' ? <Badge s="Override needed" tone="warn" dot={false} />
      : hint === 'paused' ? <Badge s={batch.event_id ? 'Paused: event warning' : 'Paused: no event record'} tone="mute" dot={false} />
      : hint === 'resolve' ? <Badge s="Resolve first" tone="err" dot={false} /> : null;
  };
  const readCell = (r) => (
    <div className="min-w-[8rem]">
      <div className="font-mono text-xs">{r.extracted_usn || <span className="text-mute">{r.raw_extraction?.added_by ? 'added by the Dean' : 'no USN read'}</span>}</div>
      {r.raw_extraction?.alt_id && <div className="font-mono text-xs text-mute" title="Second ID on the row">{r.raw_extraction.alt_id}</div>}
      {editedNote(r) && <div className="text-xs text-warn">{editedNote(r)}</div>}
      {!r.raw_extraction?.added_by && <button type="button" className="text-xs font-medium text-primary-dark underline" onClick={() => setSource(r)}>Show on the list</button>}
      <details className="text-xs text-mute">
        <summary className="cursor-pointer">What OCR read</summary>
        <div className="mt-1 max-w-[18rem]"><ReadDetails record={r} /></div>
      </details>
    </div>
  );
  const studentCell = (r) => {
    const id = r.ocr_record_id;
    const form = edits[id];
    if (form) return <StudentPicker value={form.matched_student_usn} onChange={(v) => setEdit(id, 'matched_student_usn', v)} label={`Matched student for record ${id}`} disabled={acting === id} />;
    return r.matched_student_usn ? (
      <div className="min-w-[7rem]">
        <div className="font-mono text-xs">{r.matched_student_usn}</div>
        <div className="text-xs text-mute">{r.matched_student_name}</div>
        {r.matched_student_department && <div className="text-xs text-mute" title={r.matched_student_department_name || undefined}>Dept. {r.matched_student_department}</div>}
      </div>
    ) : (
      <div className="min-w-[9rem]">
        <span className="text-xs text-err">Not matched</span>
        {OPEN.includes(r.validation_status) && r.suggested_students?.length > 0 && (
          <div className="mt-1 space-y-1">
            <div className="text-[11px] text-mute">Did the list mean:</div>
            {r.suggested_students.map((s) => (
              <button key={s.usn} type="button" disabled={acting === id} title={review ? 'Compare with the scanned row, then confirm' : undefined}
                className="block w-full rounded border border-line px-2 py-1 text-left hover:bg-primary-tint disabled:opacity-50"
                onClick={() => setPanel([id])}>
                <span className="block font-mono text-xs text-ink">{s.matches}</span><span className="block text-[11px] text-mute">{s.name} · {s.why}</span>
              </button>
            ))}
          </div>
        )}
      </div>
    );
  };
  const nameCell = (r) => (edits[r.ocr_record_id]
    ? <input className={`${INPUT} sm:w-36`} value={edits[r.ocr_record_id].extracted_name} maxLength={150} onChange={(e) => setEdit(r.ocr_record_id, 'extracted_name', e.target.value)} aria-label="Name" />
    : r.extracted_name || <span className="text-mute">—</span>);
  const pointsCell = (r) => (edits[r.ocr_record_id]
    ? <input className={`${INPUT_AUTO} w-20`} inputMode="decimal" value={edits[r.ocr_record_id].extracted_points} onChange={(e) => setEdit(r.ocr_record_id, 'extracted_points', e.target.value)} aria-label="Points" />
    : r.extracted_points == null ? <span className="text-xs text-err">Missing</span> : <b>{formatPoints(r.extracted_points)}</b>);
  const confidenceCell = (r) => {
    const low = r.issues.includes('LOW_CONFIDENCE');
    return r.confidence_score == null ? '—' : <span className={low ? 'text-err font-semibold' : ''}>{Math.round(Number(r.confidence_score) * 100)}%{low && ' (low)'}</span>;
  };
  const statusCell = (r) => {
    const isOpen = OPEN.includes(r.validation_status);
    return (
      <div className="min-w-[12rem] max-w-xs">
        <div className="flex flex-wrap gap-1"><Badge s={r.validation_status} />{review && hintBadge(r)}</div>
        {r.issue_details.length > 0 && (
          <ul className="mt-1 space-y-1">
            {r.issue_details.map((d, i) => (
              <li key={i} className="text-xs">
                <Badge s={d.code} tone={isOpen ? issueTone(d.code) : 'mute'} />
                <div className="text-mute break-words mt-0.5">{d.message}</div>
              </li>
            ))}
          </ul>
        )}
        <Decision d={r.decision} />
        {r.award && (
          <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs">
            <span>Award #{r.award.ledger_id}</span><Badge s={r.award.status} />
            {r.award.status === 'ACTIVE' && <button type="button" className="font-medium text-primary-dark underline" onClick={() => revoke({ ...r.award, event_name: batch.event_name, student: `${r.matched_student_name} (${r.matched_student_usn})` })}>Revoke…</button>}
          </div>
        )}
      </div>
    );
  };
  const reviewCell = (r) => {
    const id = r.ocr_record_id;
    const form = edits[id];
    const isOpen = OPEN.includes(r.validation_status);
    return (
      <div className="min-w-[13rem]">
        {form ? (
          <div className="flex gap-1">
            <button type="button" className={BTN_SM} disabled={acting === id} onClick={() => saveEdit(r)}>{acting === id ? 'Saving…' : 'Save'}</button>
            <button type="button" className={GHOST_SM} disabled={acting === id} onClick={() => setEdits((x) => { const { [id]: _, ...rest } = x; return rest; })}>Cancel</button>
          </div>
        ) : (
          <>
            <input className={`${INPUT} h-8 text-xs`} placeholder="Comment (optional, audited)" maxLength={2000} value={comments[id] || ''}
              onChange={(e) => setComments((c) => ({ ...c, [id]: e.target.value }))} aria-label={`Comment for record ${id}`} />
            <div className="flex flex-wrap gap-1 mt-1">
              {isOpen ? (
                <>
                  {r.confirm_mode === 'OVERRIDE' ? (
                    <button type="button" className={BTN_SM} disabled={acting === id || batchBlocked} title={batchBlocked ? pausedWhy : 'Accept this record despite its warnings, with a reason'} onClick={() => overrideConfirm(r)}>Confirm with override</button>
                  ) : r.confirm_mode !== 'BLOCKED' && (
                    <button type="button" className={BTN_SM} disabled={acting === id || batchBlocked} title={batchBlocked ? pausedWhy : undefined} onClick={() => act(r, 'confirm', comment(id))}>Confirm</button>
                  )}
                  {(r.confirm_mode !== 'NORMAL' || r.suggested_students?.length > 0) && r.has_evidence && <button type="button" className={GHOST_SM} disabled={acting === id} onClick={() => setPanel([id])}>Check against scan</button>}
                  <button type="button" className={GHOST_SM} disabled={acting === id} onClick={() => rejectOne(r)}>Reject</button>
                  <button type="button" className={GHOST_SM} disabled={acting === id} onClick={() => setEdits((x) => ({ ...x, [id]: editForm(r) }))}>Edit</button>
                </>
              ) : <button type="button" className={GHOST_SM} disabled={acting === id} onClick={() => act(r, 'reopen', comment(id))}>Reopen</button>}
              {r.validation_status === 'CONFIRMED' && <button type="button" className={GHOST_SM} disabled={acting === id} onClick={() => rejectOne(r)}>Reject</button>}
            </div>
            {isOpen && batchBlocked && r.confirm_mode !== 'BLOCKED' && <p className="mt-1 text-xs text-mute">{pausedWhy}</p>}
            {isOpen && r.confirm_mode === 'BLOCKED' && (
              <p className="mt-1 text-xs text-err">Resolve before confirming: {r.blocking_issues.map((c) => RESOLVE[c] || statusLabel(c)).join('; ')}. This cannot be overridden.</p>
            )}
          </>
        )}
        {errors[id] && <div className="text-xs text-err mt-1" role="alert">{errors[id]}</div>}
      </div>
    );
  };

  return (
    <div id="ocr-records" className="scroll-mt-24">
      {panel && <OneByOne batchId={batchId} ids={panel} reloadKey={reloadKey} blocked={batchBlocked ? pausedWhy : ''} onActed={onActed} onClose={() => setPanel(null)} />}
      <SourceDrawer record={source} onClose={() => setSource(null)} />
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <h3 className="mr-2 text-sm font-semibold text-ink">Participant records</h3>
        <select className={`${INPUT_AUTO} w-full sm:w-44`} value={filter} onChange={(e) => setFilter(e.target.value)} aria-label="Record status">
          <option value="">All records</option>
          {RECORD_STATUSES.map((s) => <option key={s} value={s}>{statusLabel(s)}</option>)}
        </select>
        <select className={`${INPUT_AUTO} w-full sm:w-60`} value={reason} onChange={(e) => setReason(e.target.value)} aria-label="Reason">
          <option value="">Any reason</option>
          {REASONS.map((g) => <option key={g.key} value={g.key}>{g.label}</option>)}
        </select>
        {points != null && <button type="button" className={GHOST_SM} onClick={clearPoints}>Only {formatPoints(points)} points ✕</button>}
        {loading && data && <span className="text-xs text-mute" role="status">Refreshing…</span>}
        {review && data && (
          <div className="flex w-full flex-wrap gap-1.5 sm:ml-auto sm:w-auto">
            {narrowed && openIds.length > 0 && <button type="button" className={GHOST_SM} disabled={!!bulkBusy || loading} onClick={() => rejectMany(openIds)}>Reject all {openIds.length} shown by this filter…</button>}
            {narrowed && decidedIds.length > 0 && !openIds.length && <button type="button" className={GHOST_SM} disabled={!!bulkBusy || loading} onClick={() => reopenMany(decidedIds)}>Reopen all {decidedIds.length} shown by this filter…</button>}
            {openIds.length > 0 && <button type="button" className={BTN_SM} disabled={loading} onClick={() => setPanel(openIds)}>Review one by one ({openIds.length})</button>}
          </div>
        )}
      </div>
      {review && (
        <p className="mb-3 text-xs text-mute">
          You can correct the matched student, name and points. Every correction is recorded in the audit log with the old and
          new values; what OCR read (USN and raw text) is never changed. Confirming is not awarding.
        </p>
      )}

      {review && data && (
        <div className="sticky top-16 z-10 mb-3 rounded-xl border border-line bg-white/95 px-3 py-2 shadow-sm backdrop-blur" role="region" aria-label="Bulk review">
          {batchBlocked && (
            <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1.5 rounded-lg bg-warn-soft px-3 py-2 text-xs text-ink" role="status">
              {batch.event_id ? (
                <>
                  <span className="min-w-0 flex-1 basis-64">
                    <b>Confirming is paused.</b> {pagePaused} record(s) on this page can be confirmed once the batch event warning
                    for “{batch.event_name}” is acknowledged: {(batch.batch_warnings || []).map((w) => w.message).join('; ')}
                  </span>
                  <button type="button" className={`${BTN_SM} shrink-0`} onClick={acknowledgeFromToolbar}>Acknowledge warning…</button>
                  <a href="#event-ack" className="shrink-0 font-medium text-primary-dark underline">Details</a>
                </>
              ) : <span><b>Confirming is not possible:</b> this list is not tagged to an event record.</span>}
            </div>
          )}
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <label className="flex items-center gap-2 text-xs font-medium text-ink">
              <input type="checkbox" className="h-4 w-4 rounded border-line accent-primary" checked={allEligibleSelected} disabled={!pageEligible.length || !!bulkBusy}
                ref={(el) => { if (el) el.indeterminate = !allEligibleSelected && pageEligible.some((id) => selected.has(id)); }}
                onChange={selectEligible} />
              Select all ready on this page ({pageEligible.length})
            </label>
            <label className="flex items-center gap-2 text-xs font-medium text-ink">
              <input type="checkbox" className="h-4 w-4 rounded border-line accent-primary" checked={allOverrideSelected} disabled={!pageOverride.length || !!bulkBusy}
                ref={(el) => { if (el) el.indeterminate = !allOverrideSelected && pageOverride.some((id) => selected.has(id)); }}
                onChange={selectOverride} />
              Select all needing override ({pageOverride.length})
            </label>
            {chosen.length > 0 ? (
              <>
                <span className="text-xs text-ink" aria-live="polite">
                  <b>{chosen.length}</b> selected · <span className="text-ok">{chosenEligible} ready</span> · <span className={chosenOverride ? 'text-warn' : 'text-mute'}>{chosenOverride} need override</span>{chosenOther > 0 && <> · <span className="text-err">{chosenOther} cannot be confirmed now</span></>}
                </span>
                <div className="flex w-full gap-1.5 sm:ml-auto sm:w-auto">
                  <button type="button" className={`${BTN_SM} flex-1 sm:flex-none`} disabled={!!bulkBusy} onClick={reviewSelected}>
                    {bulkBusy === 'preview' ? 'Checking…' : bulkBusy === 'confirm' ? 'Confirming…' : 'Review and confirm selected'}
                  </button>
                  <button type="button" className={GHOST_SM} disabled={!!bulkBusy} onClick={() => rejectMany(chosen.map((r) => r.ocr_record_id))}>Reject selected…</button>
                  <button type="button" className={GHOST_SM} disabled={!!bulkBusy} onClick={clear}>Clear</button>
                </div>
              </>
            ) : !batchBlocked && (
              <span className="text-xs text-mute">Select records to confirm them together. Records needing an override are confirmed only after you review their warnings and give a reason.</span>
            )}
          </div>
          {pruned > 0 && <p className="mt-1 text-xs text-warn" role="status">{pruned} selected record(s) were removed from the selection because they changed or are no longer shown.</p>}
        </div>
      )}
      {bulkResult?.preview && (
        <Notice tone="warn" className="mb-3" title={`None of the ${bulkResult.preview.total_selected} selected record(s) can be confirmed in bulk`} onDismiss={() => setBulkResult(null)}>
          {bulkResult.preview.batch_blocker && <p>{bulkResult.preview.batch_blocker}.</p>}
          <ul className="mt-1 list-disc pl-5 text-xs">
            {BULK_GROUPS.filter(([k]) => bulkResult.preview.summary[k]).map(([k, label]) => <li key={k}>{label}: {bulkResult.preview.summary[k]}</li>)}
          </ul>
          <p className="mt-1 text-xs">Nothing was changed. Review these records individually below.</p>
        </Notice>
      )}
      {bulkResult?.message && <Notice tone={bulkResult.tone} className="mb-3" onDismiss={() => setBulkResult(null)}>{bulkResult.message}</Notice>}
      {revalidated.length > 0 && (
        <Notice tone="warn" className="mb-3" role="status" onDismiss={() => setRevalidated([])}>
          Re-validation also changed: {revalidated.map((c) => `#${c.id} ${statusLabel(c.from)} → ${statusLabel(c.to)}`).join(', ')}.
        </Notice>
      )}
      {error && <ErrorState error={error} title="Could not load records" onRetry={reload} />}
      {loading && !data ? <Loading label="Loading records…" /> : (
        <>
          {/* Very wide screens: one table with every column and the review actions (never beside the document preview,
              where it would need sideways scrolling to reach the actions). */}
          <div className={compact ? 'hidden' : 'hidden 2xl:block'}>
            <Table cols={[...(review ? [{ label: <span className="sr-only">Select</span>, key: 'sel' }] : []), 'Record', 'OCR read', 'Matched student', 'Name on list', 'Points', 'Confidence', 'Status / reasons', ...(review ? ['Review'] : [])]}
              empty={narrowed ? 'No records match these filters.' : 'This batch has no records.'}
              rows={paged.shown.map((r) => row(r.ocr_record_id, [
                ...(review ? [selectBox(r)] : []),
                <span className="whitespace-nowrap">#{r.ocr_record_id}<div className="text-xs text-mute">p{r.page_number}{r.row_number != null && ` · r${r.row_number}`}</div></span>,
                readCell(r), studentCell(r), nameCell(r), pointsCell(r), confidenceCell(r), statusCell(r),
                ...(review ? [reviewCell(r)] : []),
              ], `${r.validation_status === 'DISMISSED' ? 'text-mute' : ''} ${selected.has(r.ocr_record_id) ? SELECTED : ''}`))} />
          </div>
          {/* Everywhere else: one compact card per record, review actions always visible. */}
          <ul className={`grid gap-3 xl:grid-cols-2 ${compact ? '' : '2xl:hidden'}`}>
            {paged.shown.length === 0 && <li className="py-8 text-center text-sm text-mute xl:col-span-2">{narrowed ? 'No records match these filters.' : 'This batch has no records.'}</li>}
            {paged.shown.map((r) => (
              <li key={r.ocr_record_id} className={`rounded-xl border p-3 ${selected.has(r.ocr_record_id) ? 'border-primary/40 bg-primary-tint/50' : 'border-line'} ${r.validation_status === 'DISMISSED' ? 'text-mute' : ''}`}>
                <div className="flex items-start gap-3">
                  {review && <div className="pt-0.5">{selectBox(r)}</div>}
                  <div className="min-w-0 flex-1 space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-xs text-mute">{recordLabel(r)}</span>
                      <span className="text-xs">Confidence {confidenceCell(r)}</span>
                    </div>
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                      <div><div className="text-[11px] uppercase tracking-wide text-mute">OCR read</div>{readCell(r)}</div>
                      <div><div className="text-[11px] uppercase tracking-wide text-mute">Matched student</div>{studentCell(r)}</div>
                      <div><div className="text-[11px] uppercase tracking-wide text-mute">Name on list</div><div className="text-sm break-words">{nameCell(r)}</div></div>
                      <div><div className="text-[11px] uppercase tracking-wide text-mute">Points</div>{pointsCell(r)}</div>
                    </div>
                    {statusCell(r)}
                    {review && reviewCell(r)}
                  </div>
                </div>
              </li>
            ))}
          </ul>
        </>
      )}
      {data && <Pager paged={paged} noun="records" />}
    </div>
  );
}

// --- page -----------------------------------------------------------------------------------------------------------

// --- 5. reference-roster check (evaluation only) --------------------------------------------------------------------
//
// Compares what OCR read with the reference roster configured on the server (ROSTER_CSV_PATH). It only reports: it
// selects no student, confirms nothing and never touches the ledger. Confirming and committing stay above.

const ROSTER_CATEGORIES = ['EXACT', 'NORMALIZED', 'POSSIBLE_OCR_ERROR', 'UNKNOWN_USN', 'MISSING_USN', 'INVALID_USN', 'OTHER_COHORT'];
const ROSTER_FLAGS = ['DUPLICATE', 'NAME_MISMATCH', 'NAME_MISSING', 'DEPARTMENT_MISMATCH'];
const ROSTER_TONE = { EXACT: 'ok', NORMALIZED: 'ok', OTHER_COHORT: 'mute', POSSIBLE_OCR_ERROR: 'warn', UNKNOWN_USN: 'err', MISSING_USN: 'err', INVALID_USN: 'err' };
const ROSTER_HELP = {
  EXACT: 'The USN read is in the roster.',
  NORMALIZED: 'In the roster after removing harmless formatting (quotes, punctuation, separators).',
  POSSIBLE_OCR_ERROR: 'Not in the roster, but swapping characters OCR often confuses (O/0, I/1, S/5, B/8…) gives a roster USN. Never chosen automatically.',
  UNKNOWN_USN: 'A well-formed USN of the roster year that is not in the roster.',
  MISSING_USN: 'No USN was read on this row.',
  INVALID_USN: 'The text read is not a USN in the official format.',
  OTHER_COHORT: 'A student ID of another admission year (official 1RVyy… or RVCEyy… format): outside this roster, not an error.',
};

function RosterCheck({ batch, reloadKey }) {
  const batchId = batch.ocr_batch_id;
  const [open, setOpen] = useState(false);
  const [program, setProgram] = useState('');
  const [view, setView] = useState('REVIEW');
  const roster = useApi(({ signal }) => api.get('/ocr/roster', { signal }), [], { enabled: open });
  const configured = !!roster.data?.configured;
  const match = useApi(({ signal }) => api.get(`/ocr/batches/${batchId}/roster-match`, { signal, query: { program_id: program } }),
    [batchId, program, reloadKey], { enabled: open && configured });

  useEffect(() => { setProgram(''); setView('REVIEW'); }, [batchId]);
  const s = match.data?.summary;
  const rows = (match.data?.rows || []).filter((r) => (view === '' ? true : view === 'REVIEW' ? r.needs_review
    : ROSTER_FLAGS.includes(view) ? r.flags.includes(view) : r.category === view));
  const rosterPaged = usePaged(rows, `${batchId}|${program}|${view}`, 50);   // before the early return: hooks order

  if (!open) {
    return (
      <div className="mt-4">
        <button type="button" className={GHOST_SM} onClick={() => setOpen(true)}>Check against reference roster</button>
      </div>
    );
  }
  const pct = (v) => (v == null ? 'not available' : `${v}%`);

  return (
    <section className="mt-6 border-t border-line pt-4" aria-label="Reference roster check">
      <div className="flex flex-wrap items-center gap-2 mb-2">
        <span className="text-sm font-semibold">Reference roster check</span>
        <span className="text-xs text-mute">Evaluation only: nothing here selects a student, confirms a record or awards points.</span>
        <button type="button" className={`${GHOST_SM} ml-auto`} onClick={() => setOpen(false)}>Hide</button>
      </div>
      {roster.error && <ErrorState error={roster.error} title="Could not load the reference roster" onRetry={roster.reload} />}
      {roster.loading && !roster.data && <Loading label="Loading roster…" />}
      {roster.data && !configured && <p className="text-sm text-mute">No reference roster is configured on the server.</p>}
      {configured && (
        <>
          <div className="flex flex-wrap gap-2 mb-3 items-end">
            <Field label="Admission year" className="w-36">
              <select className={INPUT} value={roster.data.admission_year} disabled aria-label="Admission year">
                <option value={roster.data.admission_year}>{roster.data.admission_year}</option>
              </select>
            </Field>
            <Field label="Department (PROGRAM ID)" className="min-w-[16rem] flex-1 max-w-xl">
              <select className={INPUT} value={program} onChange={(e) => setProgram(e.target.value)}>
                <option value="">All departments ({roster.data.total_students} students)</option>
                {roster.data.departments.map((d) => <option key={d.program_id} value={d.program_id}>{d.program_id} ({d.students})</option>)}
              </select>
            </Field>
            <Field label="Show" className="w-56">
              <select className={INPUT} value={view} onChange={(e) => setView(e.target.value)}>
                <option value="REVIEW">Needs review</option>
                <option value="">All rows</option>
                <optgroup label="Category">{ROSTER_CATEGORIES.map((c) => <option key={c} value={c}>{statusLabel(c)}</option>)}</optgroup>
                <optgroup label="Flag">{ROSTER_FLAGS.map((f) => <option key={f} value={f}>{statusLabel(f)}</option>)}</optgroup>
              </select>
            </Field>
          </div>
          {match.error && <ErrorState error={match.error} title="Could not check this batch" onRetry={match.reload} />}
          {match.loading && !match.data && <Loading label="Checking rows against the roster…" />}
          {s && (
            <>
              <div className="grid grid-cols-2 md:grid-cols-5 gap-3 mb-2">
                <Stat n={s.roster_students} label={program ? 'Roster students in department' : 'Roster students'} />
                <Stat n={s.matched_rows} label={`Rows matched (${s.matched_students} students)`} tone="ok" />
                <Stat n={pct(s.roster_match_rate_pct)} label={`Match rate (of ${s.eligible_rows} checkable ${match.data.admission_year} USNs)`} />
                <Stat n={pct(s.ocr_usn_extraction_coverage_pct)} label="Rows with a usable USN" />
                <Stat n={s.needs_review} label="Need review" tone={s.needs_review ? 'err' : 'ok'} />
              </div>
              <div className="flex flex-wrap gap-1 mb-2 text-xs items-center">
                {ROSTER_CATEGORIES.map((c) => <button key={c} type="button" title={ROSTER_HELP[c]} onClick={() => setView(c)}><Badge s={`${statusLabel(c)} · ${s.categories[c]}`} tone={ROSTER_TONE[c]} /></button>)}
                {ROSTER_FLAGS.map((f) => <button key={f} type="button" onClick={() => setView(f)}><Badge s={`${statusLabel(f)} · ${s.flags[f]}`} tone={s.flags[f] ? 'warn' : 'mute'} /></button>)}
              </div>
              {s.departments.length > 0 && (
                <details className="text-xs mb-2">
                  <summary className="cursor-pointer text-mute">Matched students by department</summary>
                  <ul className="mt-1">{s.departments.map((d) => <li key={d.program_id}>{d.program_id}: {d.students} student(s) in {d.rows} row(s), of {d.roster_students} in the roster</li>)}</ul>
                </details>
              )}
              <Table cols={['#', 'Page / row', 'OCR read', 'Roster result', 'Roster student', 'Candidates', 'Review status']}
                empty="No rows in this view."
                rows={rosterPaged.shown.map((r) => row(r.ocr_record_id, [
                  `#${r.ocr_record_id}`,
                  <span className="whitespace-nowrap">p{r.page_number}{r.row_number != null && ` · r${r.row_number}`}</span>,
                  <div className="min-w-[8rem]"><div className="font-mono text-xs">{r.extracted_usn || <span className="text-mute">no USN read</span>}</div><div className="text-xs">{r.extracted_name || <span className="text-mute">no name read</span>}</div></div>,
                  <div className="flex flex-col gap-1 items-start">
                    <span title={ROSTER_HELP[r.category]}><Badge s={r.category} tone={ROSTER_TONE[r.category]} /></span>
                    {r.flags.map((f) => <Badge key={f} s={f} tone="warn" />)}
                    {r.normalization.length > 0 && <span className="text-xs text-mute">{r.normalization.map(statusLabel).join(', ')}</span>}
                    {r.admission_year_read && r.category === 'OTHER_COHORT' && <span className="text-xs text-mute">Admitted {r.admission_year_read}{r.id_format === 'RVCE' ? ' · RVCE-format ID' : ''}</span>}
                  </div>,
                  r.roster_usn ? (
                    <div className="min-w-[9rem] text-xs">
                      <div className="font-mono">{r.roster_usn}</div>
                      <div>{r.roster_name} {r.name_check === 'SPACING_ONLY' && <span className="text-mute">(same name, different spacing)</span>}</div>
                      <div className="text-mute">{r.roster_program_id}</div>
                    </div>
                  ) : <span className="text-mute">—</span>,
                  r.candidates.length ? (
                    <ul className="text-xs min-w-[10rem]">{r.candidates.map((c) => (
                      <li key={c.usn}><span className="font-mono">{c.usn}</span> {c.name} <span className="text-mute">· {c.differences.map((d) => `${d.read}→${d.roster}`).join(' ')} · name {Math.round(c.name_similarity * 100)}% similar</span></li>
                    ))}</ul>
                  ) : r.duplicate_of.length ? <span className="text-xs text-mute">Also at #{r.duplicate_of.join(', #')}</span> : <span className="text-mute">—</span>,
                  <Badge s={r.validation_status} />,
                ]))} />
              <Pager paged={rosterPaged} noun="rows" />
              <p className="text-xs text-mute mt-2">
                To act on a row, use the records table above: select the student there if you have checked the signed list. Candidates and
                name similarity are suggestions only. Students missing from the roster are not necessarily OCR errors.
              </p>
            </>
          )}
        </>
      )}
    </section>
  );
}

export default function DeanOcr() {
  const [params, setParams] = useSearchParams();
  const selected = params.get('batch') ? Number(params.get('batch')) : null;
  const [listKey, setListKey] = useState(0);
  const open = (id) => setParams(id ? { batch: String(id) } : {}, { replace: true });
  const refreshList = () => setListKey((k) => k + 1);

  return (
    <Page title="OCR pipeline" sub="OCR reads a signed list, the student registry validates it, you review every record, and one transaction commits the awards.">
      <Notice tone="brand" title="Confirming a record is not awarding points">
        OCR output and confirmed records are staged only. Points are written to the official ledger when you commit a batch, all records together or none.
      </Notice>
      <SignedListUpload onStarted={(b) => { refreshList(); open(b.ocr_batch_id); }} />
      <BatchList selectedId={selected} onOpen={open} reloadKey={listKey} />
      {selected && <BatchDetail key={selected} batchId={selected} onChanged={refreshList} onOpen={open} />}
    </Page>
  );
}
