import { useRef, useState } from 'react';
import { api } from '../../api/client.js';
import { ACCEPT_ATTR, fileProblem, uploadDocument } from '../../api/documents.js';
import { useToast } from '../../context/ToastContext.jsx';
import { useApi } from '../../hooks/useApi.js';
import { formatBytes, statusLabel } from '../../utils/format.js';
import { SearchSelect } from '../SearchSelect.jsx';
import { BTN, Badge, Card, ErrorState, Field, GHOST, INPUT, Notice } from '../ui.jsx';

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
export function SignedListUpload({ onStarted }) {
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
