/**
 * Point-request presentation and review, shared by the club queue (VERIFY / REJECT), Dean approvals (APPROVE / REJECT)
 * and the read-only student and HOD views. A rejection needs a comment: it is checked here before any confirmation
 * is shown, and the backend refuses an empty one independently (422).
 */
import { useState } from 'react';
import { Check, Clock, Minus, X } from 'lucide-react';
import { useToast } from '../context/ToastContext.jsx';
import { useConfirm } from '../context/ConfirmContext.jsx';
import { api } from '../api/client.js';
import { formatDateTime, formatPoints, statusLabel } from '../utils/format.js';
import { BTN, DANGER_GHOST, INPUT, Badge, DetailList } from './ui.jsx';

export const REJECT_COMMENT_REQUIRED = 'Enter a comment explaining the rejection. The student will see it.';

/**
 * endpoint: 'club-review' | 'dean-review'
 * describe(request, action) -> { title, body, details, confirmLabel, tone } for the confirmation dialog
 * successText(request, action, response) -> toast text
 * onDone(request, action, response | null) -> called after every confirmed attempt (refresh lists there)
 * review(request, action, { body, blocked }): `body` adds fields to the POST (the Dean's linked event_id); `blocked`
 * is a message shown instead of opening the dialog (nothing is sent).
 */
export function useRequestReview({ endpoint, describe, successText, onDone }) {
  const toast = useToast();
  const confirm = useConfirm();
  const [comments, setComments] = useState({});
  const [errors, setErrors] = useState({});
  const [acting, setActing] = useState(null);

  const review = async (r, action, { body: extra, blocked } = {}) => {
    const id = r.request_id;
    const comment = (comments[id] || '').trim();
    if (action === 'REJECT' && !comment) {             // validated before confirming: no dialog, no request
      setErrors((e) => ({ ...e, [id]: REJECT_COMMENT_REQUIRED }));
      return;
    }
    if (blocked) { setErrors((e) => ({ ...e, [id]: blocked })); return; }
    setErrors((e) => ({ ...e, [id]: '' }));
    let out = null;
    const confirmed = await confirm({
      ...describe(r, action),
      run: async () => {
        setActing(id);
        try {
          out = await api.post(`/requests/${id}/${endpoint}`, { action, comment: comment || null, ...(extra || {}) });
          toast(successText(r, action, out));
          setComments((c) => { const { [id]: _, ...rest } = c; return rest; });
        } catch (err) {
          setErrors((e) => ({ ...e, [id]: err.message }));
          toast(err);
        } finally {
          setActing(null);
        }
      },
    });
    if (confirmed) onDone(r, action, out);
  };
  const setComment = (id, value) => {
    setComments((c) => ({ ...c, [id]: value }));
    if (value.trim()) setErrors((e) => (e[id] === REJECT_COMMENT_REQUIRED ? { ...e, [id]: '' } : e));
  };
  return { review, comments, setComment, errors, acting };
}

/**
 * Comment box and decision buttons for one request (drawer footer). actions: [{ action, label, primary, body, blocked }]
 * (body and blocked are passed to reviewer.review).
 * `consequence` explains what the primary action does.
 */
export function ReviewPanel({ request, reviewer, actions, consequence }) {
  const id = request.request_id;
  const error = reviewer.errors[id];
  const busy = reviewer.acting === id;
  return (
    <div className="space-y-3">
      <label className="block">
        <span className="block text-xs font-medium text-ink/80">Comment</span>
        <textarea rows={2} maxLength={2000} className={`${INPUT} mt-1.5`} value={reviewer.comments[id] || ''} disabled={busy}
          aria-invalid={error === REJECT_COMMENT_REQUIRED} aria-describedby={`review-hint-${id}`}
          placeholder="Required to reject; optional otherwise" onChange={(e) => reviewer.setComment(id, e.target.value)} />
        <span id={`review-hint-${id}`} className="mt-1 block text-xs text-mute">The student sees this comment. {consequence}</span>
      </label>
      {error && <p className="text-sm text-err" role="alert">{error}</p>}
      <div className="flex flex-wrap justify-end gap-2">
        {actions.map((a) => (
          <button key={a.action} type="button" className={a.primary ? BTN : DANGER_GHOST} disabled={busy} onClick={() => reviewer.review(request, a.action, { body: a.body, blocked: a.blocked })}>
            {a.label}
          </button>
        ))}
      </div>
    </div>
  );
}

// --- timeline --------------------------------------------------------------------------------------------------------

/** The request's progress from its recorded review fields; nothing is inferred beyond what the API returns. */
export function requestSteps(r) {
  const steps = [{ key: 'submitted', title: 'Submitted', at: r.created_at, state: 'done' }];
  const rejectedByClub = r.status === 'REJECTED' && r.club_reviewed_at && !r.dean_decided_at;
  if (r.club_id == null) steps.push({ key: 'club', title: 'Club review not required', note: 'Non-club event: goes straight to the Dean.', state: 'skip' });
  else if (r.club_reviewed_at) steps.push({ key: 'club', title: rejectedByClub ? 'Rejected by the club' : 'Verified by the club', at: r.club_reviewed_at, by: r.club_reviewed_by, comment: r.club_review_comment, state: rejectedByClub ? 'bad' : 'done' });
  else if (r.status === 'PENDING_CLUB') steps.push({ key: 'club', title: 'Awaiting club review', state: 'current' });
  else steps.push({ key: 'club', title: 'Club review', note: r.status === 'WITHDRAWN' ? 'Not reviewed: withdrawn.' : r.status === 'RESOLVED' ? 'Not needed: resolved by a signed list.' : 'Not reviewed.', state: 'skip' });

  // RESOLVED first: a committed signed list records the Dean as the decider (dean_decided_at is set), but the request
  // was resolved by the list, not approved or rejected individually.
  if (r.status === 'RESOLVED') steps.push({ key: 'dean', title: 'Resolved by a signed list', at: r.dean_decided_at || r.updated_at, by: r.dean_decided_by, comment: r.dean_decision_comment, state: 'done', note: r.ledger_id != null ? `Official award #${r.ledger_id}.` : 'Points were awarded through the official signed-list workflow.' });
  else if (r.dean_decided_at) {
    const approved = r.status === 'APPROVED';
    steps.push({ key: 'dean', title: approved ? 'Approved by the Dean' : 'Rejected by the Dean', at: r.dean_decided_at, by: r.dean_decided_by, comment: r.dean_decision_comment, state: approved ? 'done' : 'bad', note: approved && r.ledger_id != null ? `Official award #${r.ledger_id} created.` : null });
  } else if (r.status === 'WITHDRAWN') steps.push({ key: 'dean', title: 'Withdrawn by the student', at: r.updated_at, state: 'skip' });
  else if (r.status === 'PENDING_DEAN') steps.push({ key: 'dean', title: 'Awaiting the Dean’s decision', state: 'current' });
  else if (rejectedByClub) steps.push({ key: 'dean', title: 'Dean decision', note: 'Not reached: the club rejected the request.', state: 'skip' });
  else steps.push({ key: 'dean', title: 'Dean decision', state: 'upcoming' });
  return steps;
}

const STEP_ICON = {
  done: [Check, 'bg-ok-soft text-ok ring-ok/20'],
  bad: [X, 'bg-err-soft text-err ring-err/20'],
  current: [Clock, 'bg-warn-soft text-warn ring-warn/25'],
  skip: [Minus, 'bg-gray-50 text-mute ring-gray-200'],
  upcoming: [null, 'bg-white text-mute ring-gray-200'],
};

export function RequestTimeline({ request }) {
  const steps = requestSteps(request);
  return (
    <ol className="relative space-y-4">
      {steps.map((s, i) => {
        const [Icon, cls] = STEP_ICON[s.state];
        return (
          <li key={s.key} className="relative flex gap-3">
            {i < steps.length - 1 && <span className="absolute left-3 top-7 h-[calc(100%-0.5rem)] w-px bg-line" aria-hidden="true" />}
            <span className={`relative flex h-6 w-6 shrink-0 items-center justify-center rounded-full ring-1 ring-inset ${cls}`} aria-hidden="true">{Icon && <Icon size={13} />}</span>
            <div className="min-w-0 pb-1 text-sm">
              <div className={`font-medium ${s.state === 'upcoming' || s.state === 'skip' ? 'text-mute' : 'text-ink'}`}>{s.title}</div>
              {(s.at || s.by) && <div className="text-xs text-mute">{[formatDateTime(s.at), s.by].filter((x) => x && x !== '—').join(' · ')}</div>}
              {s.note && <div className="text-xs text-mute">{s.note}</div>}
              {s.comment && <div className="mt-1 rounded-lg bg-canvas px-3 py-2 text-sm text-ink/90">“{s.comment}”</div>}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

/** One-line progress for tables: where the request is now. */
export function RequestStage({ request: r }) {
  const steps = requestSteps(r);
  const last = [...steps].reverse().find((s) => s.state !== 'upcoming') || steps[0];
  return (
    <div className="min-w-[9rem]">
      <Badge s={r.status} />
      <div className="mt-1 text-xs text-mute">{last.title}{last.at ? ` · ${formatDateTime(last.at)}` : ''}</div>
      {r.ledger_id != null && <div className="text-xs text-mute">Award #{r.ledger_id}</div>}
    </div>
  );
}

/**
 * The event of a request, as text. A claim for an activity that is not registered carries the name the student typed
 * (claimed_event_name) and no event; the label says so, so nobody mistakes it for an official event. Once the Dean
 * links it to a registered event, the registered name is shown with what the student typed.
 */
export const requestEventText = (r) => (r.event_id == null
  ? `“${r.claimed_event_name}” (not a registered event)`
  : r.claimed_event_name ? `${r.event_name} (student entered “${r.claimed_event_name}”)` : r.event_name);

/** The event of a request for tables and panels, with a visible marker for a name typed by the student. */
export function RequestEvent({ request: r }) {
  if (r.event_id == null) {
    return (
      <span className="inline-flex min-w-0 flex-wrap items-center gap-1">
        <span className="break-words text-ink">{r.claimed_event_name}</span>
        <Badge s="Not registered · entered by student" tone="warn" dot={false} />
      </span>
    );
  }
  return (
    <span className="min-w-0">
      <span className="break-words">{r.event_name}</span>
      {r.claimed_event_name && <span className="block text-xs text-mute">Student entered “{r.claimed_event_name}”</span>}
    </span>
  );
}

/** Key facts of a request for detail panels. */
export function RequestFacts({ request: r, showStudent = true }) {
  return (
    <div className="space-y-4">
      <DetailList items={[
        showStudent && ['Student', <span>{r.student_name} <span className="font-mono text-xs text-mute">{r.usn}</span></span>],
        ['Event', <RequestEvent request={r} />],
        r.event_id == null && ['Event record', <span className="text-xs text-warn">None. The student typed this name; it is not proof that an official event exists. The Dean must link the claim to a registered event to approve it.</span>],
        ['Request type', statusLabel(r.request_type)],
        ['Claimed points', formatPoints(r.claimed_points)],
        r.correction_of_ledger_id != null && ['Corrects', `Award #${r.correction_of_ledger_id}`],
        ['Submitted', formatDateTime(r.created_at)],
        ['Supporting files', String(r.document_count)],
        ['Status', <Badge s={r.status} />],
      ]} />
      <div>
        <div className="text-xs text-mute">Reason</div>
        <p className="mt-1 whitespace-pre-line break-words rounded-lg bg-canvas px-3 py-2 text-sm text-ink/90">{r.reason}</p>
      </div>
    </div>
  );
}

/** Student name over USN. */
export const StudentCell = ({ request }) => (
  <div className="min-w-[8rem]"><div className="font-medium text-ink">{request.student_name}</div><div className="font-mono text-xs text-mute">{request.usn}</div></div>
);

/** Request number and type. */
export const RequestCell = ({ request }) => (
  <div className="whitespace-nowrap"><div className="font-medium text-ink">#{request.request_id}</div><div className="text-xs text-mute">{statusLabel(request.request_type)}</div></div>
);

/** A recorded review: when, by whom (optional) and the comment. */
export const ReviewNote = ({ at, by, comment, none = '—' }) => (at ? (
  <div className="min-w-[10rem] text-xs">
    <div className="text-mute">{formatDateTime(at)}{by ? ` · ${by}` : ''}</div>
    {comment || <span className="text-mute">No comment</span>}
  </div>
) : <span className="text-xs text-mute">{none}</span>);
