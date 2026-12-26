import { Check, Lock } from 'lucide-react';
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../../api/client.js';
import { useConfirm } from '../../context/ConfirmContext.jsx';
import { useToast } from '../../context/ToastContext.jsx';
import { useApi } from '../../hooks/useApi.js';
import { useNow, usePoll } from '../../hooks/usePoll.js';
import { formatDateTime, formatPoints, statusLabel } from '../../utils/format.js';
import { announceInTitle } from '../../utils/title.js';
import { DocumentPreview } from '../Documents.jsx';
import { BTN, Badge, Card, ErrorState, GHOST, GHOST_SM, Loading, Notice, StatGroup } from '../ui.jsx';
import { AddRow, AttachEvent, LateAwards, PointsCheck, RecheckNotice, useDiscard } from './BatchActions.jsx';
import { Failed, InFlight } from './Batches.jsx';
import { EventVerification } from './EventCheck.jsx';
import { RecordTable } from './Records.jsx';
import { RosterCheck } from './Roster.jsx';
import { IN_FLIGHT, REASONS, batchElapsed } from './constants.js';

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

export function BatchDetail({ batchId, onChanged, onOpen }) {
  const toast = useToast();
  const confirm = useConfirm();
  const { data, error, reload } = useApi(({ signal }) => api.get(`/ocr/batches/${batchId}`, { signal }), [batchId]);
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
