import { useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../api/client.js';
import { useApi } from '../hooks/useApi.js';
import { useParam } from '../hooks/useParam.js';
import { formatDate, formatDateTime, formatPoints, statusLabel } from '../utils/format.js';
import { Page, Card, Table, row, Loading, ErrorState, Notice, FilterBar, SearchInput, Pager, usePaged, GHOST_SM, INPUT, LINK, SELECTED } from '../components/ui.jsx';
import { Tabs, TabPanel, useTabParam } from '../components/Tabs.jsx';
import { Drawer, DrawerSection } from '../components/Drawer.jsx';
import { DocumentList } from '../components/Documents.jsx';
import { RequestCell, RequestEvent, RequestFacts, RequestStage, RequestTimeline, ReviewPanel, StudentCell, requestEventText, useRequestReview } from '../components/Review.jsx';
import { REQUEST_TYPES } from '../domain.js';

/** Final states. RESOLVED is set only by a committed signed list (OCR), never by a Dean action here. */
const DECIDED = ['APPROVED', 'REJECTED', 'RESOLVED', 'WITHDRAWN'];
/** Events a claim naming an unregistered event may be linked to (backend request_workflow.LINKABLE). */
const LINKABLE = ['PUBLISHED', 'COMPLETED', 'CLOSED'];
const LINK_REQUIRED = 'Select the registered event this claim belongs to before approving it (or reject it).';

/**
 * A claim whose event the student typed (no event record): the Dean links it to a registered event to approve it.
 * The typed name is kept; nothing creates or matches an event automatically.
 */
function EventLink({ request, events, value, onChange }) {
  const options = (events || []).filter((e) => LINKABLE.includes(e.event_status));
  return (
    <Notice tone="warn" title="The student entered an event that is not registered">
      <p>
        The student typed “<b className="break-words">{request.claimed_event_name}</b>”. This is not proof that an official event exists.
        To approve the claim, link it to the registered event it belongs to; the award is written for that event and the typed
        name stays on the request. If the activity is not registered yet, <Link to="/dean/events" className={LINK}>create it first</Link>.
        Otherwise, reject the claim with a comment.
      </p>
      <label className="mt-2 block text-xs font-medium text-ink/80" htmlFor={`link-${request.request_id}`}>Registered event to link (needed only to approve)</label>
      <select id={`link-${request.request_id}`} className={`${INPUT} mt-1`} value={value || ''} onChange={(e) => onChange(e.target.value)}>
        <option value="">Select a registered event…</option>
        {options.map((e) => <option key={e.event_id} value={e.event_id}>{e.event_name} · {formatDate(e.event_date)} · {e.club_name || 'Non-club'} ({e.academic_year})</option>)}
      </select>
    </Notice>
  );
}

/**
 * What approving will do to the ledger, from the student's current awards (GET /students/{usn}): the award a
 * CORRECTION supersedes, or an existing ACTIVE award that makes a new award impossible (backend 409).
 */
function LedgerImpact({ request, event }) {
  const { data, error, loading } = useApi(({ signal }) => api.get(`/students/${encodeURIComponent(request.usn)}`, { signal }), [request.usn, request.request_id]);
  if (loading && !data) return <Loading label="Checking the student's ledger…" compact />;
  if (error) return <ErrorState error={error} title="Could not load the student's ledger" />;
  const ledger = data.ledger || [];
  if (request.request_type === 'CORRECTION') {
    const target = ledger.find((l) => l.ledger_id === request.correction_of_ledger_id);
    if (!target) return <Notice tone="err" title="Approval will be refused">Award #{request.correction_of_ledger_id} is not in this student's ledger.</Notice>;
    return target.status === 'ACTIVE' ? (
      <Notice tone="brand" title={`Correction of award #${target.ledger_id}`}>
        <div>{target.event_name} · <b>{formatPoints(target.points_awarded)}</b> points · awarded {formatDate(target.award_date)} · {statusLabel(target.source_type)}</div>
        <div className="mt-1">Approving keeps award #{target.ledger_id} in the ledger as <b>Superseded</b> and creates a new active award of <b>{formatPoints(request.claimed_points)}</b> points that supersedes it. Nothing is overwritten.</div>
      </Notice>
    ) : (
      <Notice tone="err" title="Approval will be refused">Award #{target.ledger_id} is {statusLabel(target.status).toLowerCase()}, so it can no longer be corrected.</Notice>
    );
  }
  // A claim that names an unregistered event: the impact depends on the event the Dean links it to.
  const eventId = request.event_id ?? event?.event_id;
  const eventName = request.event_id != null ? request.event_name : event?.event_name;
  if (eventId == null) {
    return <Notice tone="brand" title="Ledger impact">Approving creates an official award of <b>{formatPoints(request.claimed_points)}</b> points once you link the claim to a registered event below. Their current total is {formatPoints(data.earned_points)} of {formatPoints(data.required_points)}.</Notice>;
  }
  const existing = ledger.find((l) => l.event_id === eventId && l.status === 'ACTIVE');
  return existing ? (
    <Notice tone="err" title="Possible duplicate award: approval will be refused">
      {request.student_name} already has an active award for {eventName} (award #{existing.ledger_id}, {formatPoints(existing.points_awarded)} points). A change to that award needs a correction request.
    </Notice>
  ) : (
    <Notice tone="brand" title="Ledger impact">
      Approving creates an official award of <b>{formatPoints(request.claimed_points)}</b> points for {request.student_name} for {eventName}.
      Their current total is {formatPoints(data.earned_points)} of {formatPoints(data.required_points)}.
    </Notice>
  );
}

export default function DeanClaims() {
  const [tab, setTab] = useTabParam(['pending', 'decided']);
  const [requestParam, setRequestParam] = useParam('request');
  const [type, setType] = useState('');
  const [eventId, setEventId] = useState('');
  const [club, setClub] = useState('');            // '' all | 'none' non-club | club_id
  const [status, setStatus] = useState('');
  const [q, setQ] = useState('');
  const [lastApproval, setLastApproval] = useState(null);
  const [links, setLinks] = useState({});           // request id -> event id the Dean selected (manual-name claims)
  const events = useApi(({ signal }) => api.get('/events', { signal }), []);
  const clubs = useApi(({ signal }) => api.get('/clubs', { signal }), []);
  const { data, error, loading, reload } = useApi(({ signal }) => api.get('/requests', { signal, query: { request_type: type, event_id: eventId } }), [type, eventId]);
  const all = data || [];
  const term = q.trim().toLowerCase();
  // The API has no club filter: narrow by the request's club_id here.
  const list = all
    .filter((r) => (tab === 'pending' ? r.status === 'PENDING_DEAN' : DECIDED.includes(r.status) && (!status || r.status === status)))
    .filter((r) => !club || (club === 'none' ? r.club_id == null : String(r.club_id) === club))
    .filter((r) => !term || `${r.student_name} ${r.usn} ${r.event_name || ''} ${r.claimed_event_name || ''}`.toLowerCase().includes(term))
    .sort(tab === 'pending' ? (a, b) => a.updated_at.localeCompare(b.updated_at) : (a, b) => b.updated_at.localeCompare(a.updated_at));
  const paged = usePaged(list, `${tab}|${type}|${eventId}|${club}|${status}|${term}`, 25);
  const pendingCount = all.filter((r) => r.status === 'PENDING_DEAN').length;
  const clubName = (id) => (clubs.data || []).find((c) => c.club_id === id)?.club_name || `Club #${id}`;
  const selected = all.find((r) => String(r.request_id) === requestParam) || null;
  const single = useApi(({ signal }) => api.get(`/requests/${requestParam}`, { signal }), [requestParam], { enabled: !!requestParam && !!data && !selected });
  const shown = selected || (single.data && String(single.data.request_id) === requestParam ? single.data : null);
  const eventById = (id) => (events.data || []).find((e) => String(e.event_id) === String(id)) || null;
  const linkedEvent = shown && shown.event_id == null ? eventById(links[shown.request_id]) : null;

  const reviewer = useRequestReview({
    endpoint: 'dean-review',
    describe: (r, action) => {
      if (action === 'REJECT') return { title: `Reject request #${r.request_id}?`, body: `No points are awarded. ${r.student_name} will see your comment.`, confirmLabel: 'Reject request', tone: 'danger' };
      if (r.request_type === 'CORRECTION') {
        return {
          title: 'Approve this correction?',
          body: `For ${r.student_name} (${r.usn}), ${r.event_name}:`,
          details: [`Award #${r.correction_of_ledger_id} stays in the ledger as Superseded, with its values kept.`, `A new active award of ${formatPoints(r.claimed_points)} points is created and supersedes it.`, 'Nothing is overwritten.'],
          confirmLabel: 'Approve correction',
        };
      }
      if (r.event_id == null) {
        const ev = eventById(links[r.request_id]);
        return {
          title: 'Link the event and create an official award?',
          body: `This links request #${r.request_id} to the registered event “${ev?.event_name}” and creates an official ledger award of ${formatPoints(r.claimed_points)} points for ${r.student_name} (${r.usn}) for that event.\nThe student typed “${r.claimed_event_name}”; that name stays on the request. Awards are never edited; a later change needs a correction that supersedes it.`,
          confirmLabel: 'Link event and create award',
        };
      }
      return {
        title: 'Approve and create an official award?',
        body: `This creates an official ledger award of ${formatPoints(r.claimed_points)} points for ${r.student_name} (${r.usn}) for ${r.event_name}.\nAwards are never edited; a later change needs a correction that supersedes it.`,
        confirmLabel: 'Approve and create award',
      };
    },
    successText: (r, action, out) => (action === 'APPROVE' ? `Request #${r.request_id} approved: award #${out.ledger_id} created (${formatPoints(out.claimed_points)} points).` : `Request #${r.request_id} rejected.`),
    onDone: (r, action, out) => {
      if (out && action === 'APPROVE') setLastApproval({ request: out, ledgerId: out.ledger_id });
      if (out) setRequestParam(null);
      reload();
    },
  });

  const eventCell = (r) => <div className="min-w-[8rem]"><div className="text-ink"><RequestEvent request={r} /></div><div className="text-xs text-mute">{r.event_id == null ? 'No event record' : r.club_id == null ? 'Non-club' : clubName(r.club_id)}</div></div>;
  const open = (r) => <button type="button" className={GHOST_SM} onClick={() => setRequestParam(r.request_id)}>{r.status === 'PENDING_DEAN' ? 'Review' : 'Details'}<span className="sr-only"> request {r.request_id}</span></button>;

  return (
    <Page title="Claim approvals" sub="Final decisions on student requests. Approving writes the official Activity Points Ledger; rejecting needs a comment.">
      {lastApproval && (
        <Notice tone="ok" title={`Request #${lastApproval.request.request_id} approved`} onDismiss={() => setLastApproval(null)}>
          Official ledger award #{lastApproval.ledgerId} was created for {lastApproval.request.student_name} ({requestEventText(lastApproval.request)}).
        </Notice>
      )}
      <Tabs id="claims" label="Claim approvals" value={tab} onChange={setTab} tabs={[
        { key: 'pending', label: 'Awaiting decision', count: data ? pendingCount : null },
        { key: 'decided', label: 'Decided' },
      ]} />
      <TabPanel id="claims" tab={tab}>
        <Card>
          <FilterBar className="mb-4">
            <SearchInput value={q} onChange={setQ} placeholder="Search student or event…" label="Search requests" />
            <select className={`${INPUT} w-full sm:w-44`} value={type} onChange={(e) => setType(e.target.value)} aria-label="Request type">
              <option value="">All request types</option>
              {REQUEST_TYPES.map((t) => <option key={t} value={t}>{statusLabel(t)}</option>)}
            </select>
            <select className={`${INPUT} w-full sm:w-44`} value={club} onChange={(e) => setClub(e.target.value)} aria-label="Club">
              <option value="">All clubs</option><option value="none">Non-club events</option>
              {(clubs.data || []).map((c) => <option key={c.club_id} value={c.club_id}>{c.club_name}</option>)}
            </select>
            <select className={`${INPUT} w-full sm:w-52`} value={eventId} onChange={(e) => setEventId(e.target.value)} aria-label="Event">
              <option value="">All events</option>
              {(events.data || []).map((e) => <option key={e.event_id} value={e.event_id}>{e.event_name} ({e.academic_year})</option>)}
            </select>
            {tab === 'decided' && (
              <select className={`${INPUT} w-full sm:w-40`} value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Outcome">
                <option value="">All outcomes</option>
                {DECIDED.map((s) => <option key={s} value={s}>{statusLabel(s)}</option>)}
              </select>
            )}
            {loading && data && <span className="text-xs text-mute" role="status">Refreshing…</span>}
          </FilterBar>
          {error && <ErrorState error={error} onRetry={reload} />}
          {loading && !data ? <Loading label="Loading requests…" /> : (
            <>
              <Table cols={tab === 'pending'
                ? ['Request', 'Student', { label: 'Event', className: 'hidden md:table-cell' }, { label: 'Claimed', className: 'hidden sm:table-cell' }, { label: 'Club review', className: 'hidden lg:table-cell' }, { label: 'Submitted', className: 'hidden xl:table-cell' }, { label: '', key: 'a' }]
                : ['Request', 'Student', { label: 'Event', className: 'hidden md:table-cell' }, { label: 'Claimed', className: 'hidden sm:table-cell' }, 'Outcome', { label: '', key: 'a' }]}
                empty={tab === 'pending' ? (type || eventId || club || term ? 'No pending requests match these filters.' : 'Nothing is waiting for your decision.') : 'No decided requests match these filters.'}
                rows={paged.shown.map((r) => row(r.request_id, tab === 'pending' ? [
                  <RequestCell request={r} />, <StudentCell request={r} />, eventCell(r),
                  <span className="tabular-nums">{formatPoints(r.claimed_points)}</span>,
                  r.club_id == null ? <span className="text-xs text-mute">Not required</span> : r.club_reviewed_at ? <span className="text-xs">Verified · {formatDateTime(r.club_reviewed_at)}</span> : <span className="text-xs text-mute">Not club-reviewed</span>,
                  <span className="whitespace-nowrap text-xs">{formatDateTime(r.created_at)}</span>,
                  <div className="flex justify-end">{open(r)}</div>,
                ] : [
                  <RequestCell request={r} />, <StudentCell request={r} />, eventCell(r),
                  <span className="tabular-nums">{formatPoints(r.claimed_points)}</span>,
                  <RequestStage request={r} />,
                  <div className="flex justify-end">{open(r)}</div>,
                ], shown?.request_id === r.request_id ? SELECTED : ''))} />
              <Pager paged={paged} noun="requests" />
            </>
          )}
        </Card>
      </TabPanel>

      <Drawer open={!!requestParam} onClose={() => setRequestParam(null)} size="xl"
        title={shown ? `Request #${shown.request_id} · ${shown.student_name}` : `Request #${requestParam}`}
        sub={shown ? `${statusLabel(shown.request_type)} · ${requestEventText(shown)}${shown.event_id == null ? '' : shown.club_id == null ? ' · Non-club' : ` · ${clubName(shown.club_id)}`}` : null}
        footer={shown?.status === 'PENDING_DEAN' ? (
          <ReviewPanel request={shown} reviewer={reviewer}
            consequence="Approving creates the official award shown above; rejecting awards nothing."
            actions={[{ action: 'REJECT', label: 'Reject' }, shown.event_id == null
              ? { action: 'APPROVE', label: 'Link event and approve', primary: true, body: linkedEvent ? { event_id: linkedEvent.event_id } : undefined, blocked: linkedEvent ? undefined : LINK_REQUIRED }
              : { action: 'APPROVE', label: shown.request_type === 'CORRECTION' ? 'Approve correction' : 'Approve and create award', primary: true }]} />
        ) : null}>
        {!shown ? (single.error ? <ErrorState error={single.error} title="Could not load this request" /> : <Loading label="Loading request…" />) : (
          <>
            {shown.status === 'PENDING_DEAN' && shown.event_id == null && (
              <EventLink request={shown} events={events.data} value={links[shown.request_id]} onChange={(v) => setLinks((x) => ({ ...x, [shown.request_id]: v }))} />
            )}
            {shown.status === 'PENDING_DEAN' && <LedgerImpact key={shown.request_id} request={shown} event={linkedEvent} />}
            <RequestFacts request={shown} />
            <DrawerSection title="Evidence">
              <DocumentList key={shown.request_id} query={{ request_id: shown.request_id }} empty="No documents are attached to this request." />
            </DrawerSection>
            <DrawerSection title="Progress"><RequestTimeline request={shown} /></DrawerSection>
            <p className="text-xs text-mute">Student record: <Link to={`/dean/students?usn=${encodeURIComponent(shown.usn)}`} className={LINK}>{shown.usn}</Link></p>
          </>
        )}
      </Drawer>
    </Page>
  );
}
