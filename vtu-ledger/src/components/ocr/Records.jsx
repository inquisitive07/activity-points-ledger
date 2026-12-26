import { Fragment, useEffect, useRef, useState } from 'react';
import { api } from '../../api/client.js';
import { useConfirm } from '../../context/ConfirmContext.jsx';
import { useToast } from '../../context/ToastContext.jsx';
import { useApi } from '../../hooks/useApi.js';
import { formatPoints, statusLabel } from '../../utils/format.js';
import { StudentPicker } from '../StudentPicker.jsx';
import { BTN_SM, Badge, ErrorState, GHOST_SM, INPUT, INPUT_AUTO, Loading, Notice, Pager, SELECTED, Table, row, usePaged } from '../ui.jsx';
import { useRevokeAward } from '../useRevokeAward.jsx';
import { SourceDrawer } from './BatchActions.jsx';
import { overrideReasonProblem, reasonProblem } from './EventCheck.jsx';
import { OneByOne } from './OneByOne.jsx';
import { OPEN, REASONS, RECORD_STATUSES, RESOLVE, issueTone, reasonOf } from './constants.js';
import { Decision, ReadDetails, editedNote, useReject } from './shared.jsx';

// --- 4. records ---------------------------------------------------------------------------------------------------

const editForm = (r) => ({ matched_student_usn: r.matched_student_usn || '', extracted_name: r.extracted_name || '', extracted_points: r.extracted_points == null ? '' : formatPoints(r.extracted_points) });

/** Labels for the backend's bulk-preview reason groups (services/ocr.py bulk_preview), in display order. */
const BULK_GROUPS = [
  ...REASONS.map((g) => [g.key, g.label]),
  ['ALREADY_CONFIRMED', 'Already confirmed'], ['DISMISSED', 'Rejected'], ['BATCH_BLOCKED', 'Batch cannot be confirmed yet'], ['NOT_IN_BATCH', 'Not in this batch'],
];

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

export function RecordTable({ batch, reloadKey, onActed, compact = false, points = null, clearPoints }) {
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
