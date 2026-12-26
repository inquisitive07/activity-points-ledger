/** Pieces the OCR review screens share: reasons, the reject dialog, the scanned row and what was read from it. */
import { useEffect, useState } from 'react';
import { api } from '../../api/client.js';
import { useConfirm } from '../../context/ConfirmContext.jsx';
import { formatDateTime, statusLabel } from '../../utils/format.js';
import { ErrorState, Loading } from '../ui.jsx';

/** A record's confidence below this counts as low (vtu-backend app/ocr/validation.py LOW_CONFIDENCE). */
export const LOW_CONFIDENCE = 0.9;

/** The backend's rule for a typed reason (override_reason_problem): 10 characters and 3 different words. */
export const typedReasonProblem = (text) => {
  const t = (text || '').trim().replace(/\s+/g, ' ');
  const words = new Set(t.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean));
  return t.length < 10 || words.size < 3 ? 'Give a reason of at least 10 characters and 3 different words.' : '';
};

/** Why a record is rejected (services/ocr_review.py DISMISS_REASONS). */
export const REJECT_REASONS = [
  { value: 'NOT_REGISTERED', label: 'Not a registered student' },
  { value: 'NOT_A_PARTICIPANT', label: 'Not a participant (heading, signature, stray text)' },
  { value: 'DUPLICATE', label: 'Duplicate of another row' },
  { value: 'NOT_ELIGIBLE', label: 'Struck out or not eligible' },
  { value: 'WRONG_DETAILS', label: 'Details are wrong' },
  { value: 'OTHER', label: 'Other (say why)' },
];
const REASON_LABEL = Object.fromEntries(REJECT_REASONS.map((r) => [r.value, r.label]));

const suggestedReason = (issues = []) => (issues.includes('DUPLICATE_ROW') ? 'DUPLICATE' : issues.includes('UNKNOWN_USN') ? 'NOT_REGISTERED' : '');

/** Ask why, then reject. `run({ reason, comment })` makes the call. */
export function useReject() {
  const confirm = useConfirm();
  return ({ title, body, details, issues, confirmLabel = 'Reject', run }) => confirm({
    title, body, details, tone: 'danger', confirmLabel, busyLabel: 'Rejecting…',
    choice: { label: 'Reason *', options: REJECT_REASONS, initial: suggestedReason(issues), requiredMessage: 'Choose a reason.' },
    input: { label: 'Comment (needed for “Other”)', maxLength: 2000, validate: (text, choice) => (choice === 'OTHER' && !text ? 'Say why the record is rejected.' : '') },
    run: (text, reason) => run({ reason, comment: text || null }),
  });
}

/** Who confirmed or rejected a record, when and why (from the audit log). */
export function Decision({ d }) {
  if (!d) return null;
  const how = { 'scan-check': 'checked against the scan', 'confirm-valid': 'with all ready records', 'bulk-confirm': 'in bulk', 'bulk-override': 'in bulk, over its warnings', 'late-award': 'awarded late' }[d.how];
  return (
    <p className="mt-1 text-xs text-mute">
      {d.by} · {formatDateTime(d.at)}{how ? ` · ${how}` : ''}
      {d.reason && <span className="block break-words text-ink/80">Reason: {REASON_LABEL[d.reason] || d.reason}</span>}
      {d.comment && d.comment !== d.reason && <span className="block break-words text-ink/80">Comment: {d.comment}</span>}
    </p>
  );
}

/** The part of the signed list a record was read from. view: 'row' or 'page'. */
export function ScannedRow({ record, view = 'row' }) {
  const [state, setState] = useState({ url: null, shows: null, error: null });
  const [nonce, setNonce] = useState(0);
  const id = record.ocr_record_id;
  useEffect(() => {
    const ctrl = new AbortController();
    let url = null;
    setState({ url: null, shows: null, error: null });
    api.blob(`/ocr/records/${id}/image`, { query: { view }, signal: ctrl.signal })
      .then(({ blob, evidence }) => { url = URL.createObjectURL(blob); setState({ url, shows: evidence, error: null }); })
      .catch((error) => { if (error.name !== 'AbortError') setState({ url: null, shows: null, error }); });
    return () => { ctrl.abort(); if (url) URL.revokeObjectURL(url); };
  }, [id, view, nonce]);
  if (state.error) return <ErrorState error={state.error} title="Could not show the scanned row" onRetry={() => setNonce((n) => n + 1)} />;
  if (!state.url) return <div className="flex min-h-[6rem] items-center"><Loading compact label="Opening the scanned page…" /></div>;
  const whole = state.shows !== 'row';
  return (
    <figure>
      <div className={`overflow-auto rounded-lg border border-line bg-canvas ${whole ? 'max-h-[60vh]' : ''}`}>
        <img src={state.url} alt={whole ? `Page ${record.page_number} of the signed list` : `Row as printed on page ${record.page_number} of the signed list`} className="w-full min-w-[36rem]" />
      </div>
      <figcaption className="mt-1 text-xs text-mute">
        Page {record.page_number}{record.row_number != null && `, row ${record.row_number}`}.{' '}
        {state.shows === 'page' ? 'The exact place of this row on the page is not known, so nothing is marked.'
          : state.shows === 'marked-page' ? 'The row is outlined in blue.' : 'The blue bar on the left marks this row; anything OCR was unsure of is outlined in red.'}
      </figcaption>
    </figure>
  );
}

const ROLE = { usn: 'ID', admission: 'Admission no.', name: 'Name', points: 'Points' };
const percent = (v) => `${Math.floor(Number(v) * 100)}%`;

/** What OCR read, value by value, with its confidence and the second reading of doubtful text. */
export function ReadDetails({ record: r }) {
  const raw = r.raw_extraction || {};
  if (raw.added_by) return <p className="text-xs text-mute">Added by {raw.added_by}, not read by OCR. Reason: {raw.reason}{raw.text ? ` · from the skipped line “${raw.text}”` : ''}</p>;
  // older batches did not save which cell was which: recognise it by its value
  const guess = (c) => (c.text === r.extracted_usn || c.text === raw.usn ? 'usn' : c.text === raw.name || c.text === r.extracted_name ? 'name' : c.text === raw.points ? 'points' : undefined);
  const cells = (raw.cells || []).map((c) => (c.role ? c : { ...c, role: guess(c) }));
  // the values, plus anything else on the row OCR was unsure of (it lowers the confidence of the whole row)
  const valued = cells.filter((c) => ROLE[c.role] || (c.confidence != null && c.confidence < LOW_CONFIDENCE));
  const shown = valued.length ? valued : cells;
  if (!shown.length) return raw.text ? <p className="text-xs text-mute">Read as: {raw.text}</p> : null;
  return (
    <ul className="space-y-1 text-xs">
      {shown.map((c, i) => {
        const low = c.confidence != null && c.confidence < LOW_CONFIDENCE;
        const other = (c.reads || []).filter((x) => x.text !== c.text);
        return (
          <li key={i} className={low ? 'text-err' : 'text-ink/80'}>
            {ROLE[c.role] || 'Other text on the row'} read as <span className="font-mono font-medium">{c.text || '(nothing)'}</span>
            {c.confidence != null && <>, {percent(c.confidence)} sure{low ? ' (low)' : ''}</>}
            {other.length > 0 && <span className="text-mute"> · other reading: {other.map((x) => `${x.text} (${percent(x.confidence)})`).join(', ')}</span>}
          </li>
        );
      })}
    </ul>
  );
}

/** Values the Dean changed after OCR read them, in words. */
export function editedNote(r) {
  const raw = r.raw_extraction || {};
  if (raw.added_by) return '';
  const parts = [];
  if (raw.name && r.extracted_name && raw.name.trim() !== r.extracted_name.trim()) parts.push(`name, read as “${raw.name}”`);
  if ('points' in raw && r.extracted_points != null && Number(raw.points) !== Number(r.extracted_points)) parts.push(raw.points ? `points, read as “${raw.points}”` : 'points, not read');
  return parts.length ? `Edited: ${parts.join('; ')}` : '';
}

/** A refusal the Dean can answer by typing a reason (services/ocr_review.py accept). */
export const needsTypedReason = (err) => err?.status === 422 && /type a reason|typed reason/.test(err.message);

export const issueText = (r) => (r.issues || []).map(statusLabel).join(', ');
