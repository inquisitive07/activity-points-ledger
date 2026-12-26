import { useState } from 'react';
import { api } from '../../api/client.js';
import { useToast } from '../../context/ToastContext.jsx';
import { formatDateTime, statusLabel } from '../../utils/format.js';
import { BTN, Badge, INPUT } from '../ui.jsx';

const MIN_REASON_CHARS = 15, MIN_REASON_WORDS = 3;
/** Mirrors the backend's rule (validation.reason_problem); the server is the authority. */
export const reasonProblem = (text) => {
  const t = text.trim().replace(/\s+/g, ' ');
  const words = new Set(t.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean));
  return t.length < MIN_REASON_CHARS || words.size < MIN_REASON_WORDS
    ? `Give a reason of at least ${MIN_REASON_CHARS} characters and ${MIN_REASON_WORDS} different words, saying why this signed list belongs to the tagged event.`
    : '';
};

/** The backend's rule for an override reason (validation.override_reason_problem): 10 characters, 3 different words. */
const MIN_OVERRIDE_CHARS = 10, MIN_OVERRIDE_WORDS = 3;
export const overrideReasonProblem = (text) => {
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
export function EventVerification({ batch, onAcknowledged }) {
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
