import { useState } from 'react';
import { api } from '../../api/client.js';
import { useConfirm } from '../../context/ConfirmContext.jsx';
import { useToast } from '../../context/ToastContext.jsx';
import { useApi } from '../../hooks/useApi.js';
import { formatDateTime, statusLabel } from '../../utils/format.js';
import { BTN, Badge, Card, ErrorState, FilterBar, GHOST, GHOST_SM, INPUT, Loading, ProgressBar, SELECTED, Table, row } from '../ui.jsx';
import { BATCH_STATUSES, batchElapsed } from './constants.js';

// --- 2. batches ---------------------------------------------------------------------------------------------------

export function BatchList({ selectedId, onOpen, reloadKey }) {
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
export function InFlight({ batch, poll, now, onChanged }) {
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

export function Failed({ batch, onRetried }) {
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
