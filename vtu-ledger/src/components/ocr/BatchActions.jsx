import { useState } from 'react';
import { api } from '../../api/client.js';
import { useConfirm } from '../../context/ConfirmContext.jsx';
import { useToast } from '../../context/ToastContext.jsx';
import { useApi } from '../../hooks/useApi.js';
import { formatPoints } from '../../utils/format.js';
import { Drawer } from '../Drawer.jsx';
import { SearchSelect } from '../SearchSelect.jsx';
import { StudentPicker } from '../StudentPicker.jsx';
import { Badge, BTN, BTN_SM, ErrorState, Field, GHOST, GHOST_SM, INPUT, INPUT_AUTO, Notice } from '../ui.jsx';
import { ReadDetails, ScannedRow, typedReasonProblem } from './shared.jsx';

/** Rows whose student was added after the list was read can be matched now. */
export function RecheckNotice({ batch, onDone }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  if (batch.status !== 'REVIEW' || !batch.rematch_count) return null;
  const run = async () => {
    setBusy(true);
    try {
      const out = await api.post(`/ocr/batches/${batch.ocr_batch_id}/recheck`, {});
      toast(`${out.records_matched} row(s) matched to a student; ${out.records_now_ready} are now ready to confirm. Nothing has been confirmed.`);
    } catch (err) { toast(err); } finally { setBusy(false); onDone(); }
  };
  return (
    <Notice tone="brand" className="mb-4" title={`${batch.rematch_count} row(s) can be matched now`}>
      <p>Their students were registered after this list was read. Re-checking matches exact IDs only, keeps your own choices and confirms nothing.</p>
      <button type="button" className={`${BTN_SM} mt-2`} disabled={busy} onClick={run}>{busy ? 'Checking…' : 'Re-check against students'}</button>
    </Notice>
  );
}

/** Tag a list that was uploaded without an event. */
export function AttachEvent({ batch, onDone }) {
  const toast = useToast();
  const confirm = useConfirm();
  const [eventId, setEventId] = useState('');
  const show = batch.status === 'REVIEW' && !batch.event_id;
  const events = useApi(({ signal }) => api.get('/events', { signal }), [], { enabled: show });
  if (!show) return null;
  const options = (events.data || []).filter((e) => e.event_status !== 'DRAFT').map((e) => ({ value: e.event_id, label: `${e.event_name} · ${e.academic_year}` }));
  const event = (events.data || []).find((e) => String(e.event_id) === eventId);
  const attach = () => confirm({
    title: `Attach “${event.event_name}”?`,
    body: 'The points of this list will be awarded for this event. The event cannot be changed afterwards.',
    details: ['The list is compared with the event again; if the names differ, you will be asked to confirm that it is the right one.'],
    confirmLabel: 'Attach event', busyLabel: 'Attaching…',
    run: async () => {
      await api.post(`/ocr/batches/${batch.ocr_batch_id}/attach-event`, { event_id: Number(eventId) });
      toast(`This list now belongs to ${event.event_name}.`);
      onDone();
    },
  });
  return (
    <Notice tone="warn" className="mb-4" title="This list has no event yet">
      <p>Its rows can be checked, but not confirmed or awarded until you attach the event it belongs to.{batch.association?.manual_event_name ? ` You entered “${batch.association.manual_event_name}”.` : ''}</p>
      {events.error && <ErrorState error={events.error} title="Could not load events" onRetry={events.reload} />}
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <SearchSelect className="w-full sm:w-80" label="Event of this list" placeholder="Choose the event…" options={options} value={eventId} onChange={setEventId} />
        <button type="button" className={BTN} disabled={!event} onClick={attach}>Attach event</button>
      </div>
    </Notice>
  );
}

export function useDiscard(batch, onDone) {
  const toast = useToast();
  const confirm = useConfirm();
  return () => confirm({
    title: `Discard batch #${batch.ocr_batch_id}?`, tone: 'danger',
    body: 'Closes this batch without awarding anything. Its records and the uploaded file are kept, but the batch cannot be reopened; run OCR again if you need the list.',
    input: { label: 'Reason *', required: true, requiredMessage: 'A reason is required.', validate: typedReasonProblem, placeholder: 'For example: the same list was uploaded twice.', maxLength: 1000 },
    confirmLabel: 'Discard batch', busyLabel: 'Discarding…',
    run: async (reason) => { await api.post(`/ocr/batches/${batch.ocr_batch_id}/discard`, { reason }); toast(`Batch #${batch.ocr_batch_id} discarded. Nothing was awarded.`); onDone(); },
  });
}

/** Add a participant OCR missed. line: { index, page_number, text } when it comes from a skipped line. */
export function AddRow({ batch, line, open, onClose, onDone }) {
  return <Drawer open={open} onClose={onClose} size="md" title="Add a missed row" sub="For a student who is on the paper but was not read.">{open && <AddRowForm key={line?.index ?? 'new'} batch={batch} line={line} onClose={onClose} onDone={onDone} />}</Drawer>;
}

function AddRowForm({ batch, line, onClose, onDone }) {
  const toast = useToast();
  const [usn, setUsn] = useState('');
  const [points, setPoints] = useState('');
  const [page, setPage] = useState('1');
  const [reason, setReason] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const pages = batch.pages_processed || 1;
  const submit = async (e) => {
    e.preventDefault();
    const problem = !usn.trim() ? 'Choose the student.' : !/^\d+(\.\d{1,2})?$/.test(points.trim()) ? 'Enter the points as a number.' : typedReasonProblem(reason);
    if (problem) { setError(problem); return; }
    setBusy(true); setError('');
    try {
      const out = await api.post(`/ocr/batches/${batch.ocr_batch_id}/records`, {
        matched_student_usn: usn.trim(), extracted_points: points.trim(), reason: reason.trim(), ...(line ? { line_index: line.index } : { page_number: Number(page) }),
      });
      toast(`Row added as record #${out.ocr_record_id}. It still has to be confirmed.`);
      onDone(); onClose();
    } catch (err) { setError(err.message); } finally { setBusy(false); }
  };
  return (
    <form onSubmit={submit} className="space-y-4" noValidate>
      {line && <p className="rounded-lg bg-canvas/70 p-3 text-xs text-ink">Page {line.page_number}: “{line.text}”</p>}
      <div><div className="mb-1.5 text-xs font-medium text-ink/80">Student *</div><StudentPicker value={usn} onChange={setUsn} label="Student" disabled={busy} /></div>
      <Field label="Points *"><input className={`${INPUT_AUTO} w-28`} inputMode="decimal" value={points} disabled={busy} onChange={(e) => setPoints(e.target.value)} /></Field>
      {!line && <Field label="Page of the list *"><select className={`${INPUT_AUTO} w-28`} value={page} disabled={busy} onChange={(e) => setPage(e.target.value)}>{Array.from({ length: pages }, (_, i) => <option key={i} value={i + 1}>{i + 1}</option>)}</select></Field>}
      <Field label="Why is it added? *"><textarea className={INPUT} rows={3} maxLength={1000} value={reason} disabled={busy} placeholder="For example: row 14 on the paper, hidden under the stamp." onChange={(e) => setReason(e.target.value)} /></Field>
      {error && <p className="text-sm text-err" role="alert">{error}</p>}
      <div className="flex gap-2"><button type="submit" className={BTN} disabled={busy}>{busy ? 'Adding…' : 'Add row'}</button><button type="button" className={GHOST} disabled={busy} onClick={onClose}>Cancel</button></div>
    </form>
  );
}

const FLAG = { ODD_READING: 'Odd reading', RARE: 'Rare on this list', ABOVE_STANDARD: 'Above the event’s points' };

/** How many rows have each points value; unusual ones must be ticked before the commit. */
export function PointsCheck({ check, error, onRetry, acknowledged, setAcknowledged, onShow, review }) {
  if (error) return <ErrorState error={error} title="Could not check the points" onRetry={onRetry} />;
  if (!check?.length) return null;
  const unusual = check.filter((g) => g.flags.length);
  return (
    <section className="mb-4 rounded-xl border border-line p-4" aria-labelledby="points-check">
      <h3 id="points-check" className="text-sm font-semibold text-ink">Points check</h3>
      <p className="text-xs text-mute">{unusual.length ? (review ? 'Look at the highlighted values and tick each one that is right; a wrong one can be corrected in its rows. The commit waits for this.' : 'Highlighted values were unusual for this list.') : 'No unusual values.'}</p>
      <ul className="mt-2 divide-y divide-line text-sm">
        {check.map((g) => (
          <li key={g.points} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-1.5">
            <b className="w-14 tabular-nums">{formatPoints(g.points)}</b>
            <span className="w-24 text-xs text-mute">{g.count} row{g.count === 1 ? '' : 's'}</span>
            {g.flags.map((f) => <Badge key={f} s={f === 'ODD_READING' ? `Read as ${g.read_as.join(', ')}` : FLAG[f]} tone={f === 'ODD_READING' ? 'err' : 'warn'} />)}
            <button type="button" className={GHOST_SM} onClick={() => onShow(g.points)}>Show rows</button>
            {review && g.flags.length > 0 && (
              <label className="ml-auto flex items-center gap-1.5 text-xs text-ink">
                <input type="checkbox" className="h-4 w-4 accent-primary" checked={acknowledged.includes(g.points)} onChange={(e) => setAcknowledged(e.target.checked ? [...acknowledged, g.points] : acknowledged.filter((p) => p !== g.points))} />
                Checked, it is right
              </label>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Rows of a committed list, rejected as not registered, whose student is registered now. */
export function LateAwards({ batch, reloadKey, onDone }) {
  const toast = useToast();
  const confirm = useConfirm();
  const { data, error, reload } = useApi(({ signal }) => api.get(`/ocr/batches/${batch.ocr_batch_id}/late-rows`, { signal }), [batch.ocr_batch_id, reloadKey], { enabled: batch.status === 'COMMITTED' });
  const [chosen, setChosen] = useState([]);
  const [open, setOpen] = useState(null);
  if (batch.status !== 'COMMITTED') return null;
  if (error) return <ErrorState error={error} title="Could not check for late students" onRetry={reload} />;
  if (!data?.length) return null;
  const rows = data.filter((r) => chosen.includes(r.ocr_record_id) && r.confirm_mode !== 'BLOCKED');
  const warned = rows.filter((r) => r.confirm_mode === 'OVERRIDE');
  const award = () => confirm({
    wide: true, title: `Award ${rows.length} late student(s) for “${batch.event_name}”?`,
    body: 'These are official awards, written to the ledger now, all together or none.',
    details: rows.map((r) => `${r.student_name} (${r.student_usn}): ${formatPoints(r.extracted_points)} points${r.issue_details.length ? ` · ${r.issue_details.map((d) => d.message).join('; ')}` : ''}`),
    input: warned.length ? { label: `Reason for awarding ${warned.length} row(s) with warnings *`, required: true, requiredMessage: 'A reason is required.', validate: typedReasonProblem, maxLength: 1000 } : undefined,
    acknowledge: { label: 'I have checked these rows against the signed list.', requiredMessage: 'Check the rows first, then tick the box.' },
    confirmLabel: 'Award now', busyLabel: 'Awarding…',
    run: async (reason) => {
      try {
        const out = await api.post(`/ocr/batches/${batch.ocr_batch_id}/late-awards`, { record_ids: rows.map((r) => r.ocr_record_id), reason: reason || null });
        toast(`${out.awards_created} award(s) created.`);
        setChosen([]);
      } finally { reload(); onDone(); }
    },
  });
  return (
    <section className="mb-4 rounded-xl border border-primary/30 bg-primary-tint/40 p-4" aria-labelledby="late-awards">
      <h3 id="late-awards" className="text-sm font-semibold text-ink">{data.length} rejected row(s) belong to registered students</h3>
      <p className="text-xs text-mute">They were rejected as not registered, but a student record exists now. Check each row, then award the ones that are right.</p>
      <ul className="mt-2 space-y-2">
        {data.map((r) => (
          <li key={r.ocr_record_id} className="rounded-lg border border-line bg-white p-3 text-sm">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <input type="checkbox" className="h-4 w-4 accent-primary" disabled={r.confirm_mode === 'BLOCKED'} checked={chosen.includes(r.ocr_record_id) && r.confirm_mode !== 'BLOCKED'} aria-label={`Award ${r.student_name}`}
                onChange={(e) => setChosen(e.target.checked ? [...chosen, r.ocr_record_id] : chosen.filter((x) => x !== r.ocr_record_id))} />
              <span className="font-mono text-xs">{r.student_usn}</span><span>{r.student_name}</span><b>{r.extracted_points == null ? 'no points' : `${formatPoints(r.extracted_points)} points`}</b>
              <button type="button" className={`${GHOST_SM} ml-auto`} onClick={() => setOpen(open === r.ocr_record_id ? null : r.ocr_record_id)}>{open === r.ocr_record_id ? 'Hide scan' : 'Show on the list'}</button>
            </div>
            <div className="mt-1 text-xs text-mute">On the list: {r.extracted_usn} · {r.extracted_name || 'no name'}</div>
            {r.issue_details.map((d, i) => <div key={i} className={`text-xs ${r.confirm_mode === 'BLOCKED' ? 'text-err' : 'text-warn'}`}>{d.message}</div>)}
            {open === r.ocr_record_id && <div className="mt-2"><ScannedRow record={r} /></div>}
          </li>
        ))}
      </ul>
      <button type="button" className={`${BTN} mt-3`} disabled={!rows.length} onClick={award}>Award {rows.length || ''} selected</button>
    </section>
  );
}

/** One record's source in a side panel. */
export function SourceDrawer({ record, onClose }) {
  const [view, setView] = useState('row');
  return (
    <Drawer open={!!record} onClose={onClose} size="xl" title={record ? `Record #${record.ocr_record_id} on the signed list` : ''}>
      {record && (
        <>
          <ScannedRow record={record} view={view} />
          <button type="button" className={GHOST_SM} onClick={() => setView(view === 'row' ? 'page' : 'row')}>{view === 'row' ? 'Show the whole page' : 'Show only the row'}</button>
          <ReadDetails record={record} />
        </>
      )}
    </Drawer>
  );
}
