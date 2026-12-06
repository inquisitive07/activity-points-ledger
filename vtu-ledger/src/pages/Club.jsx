import { useState } from 'react';
import { Link } from 'react-router-dom';
import { CalendarPlus, CheckCircle2, ClipboardCheck, History } from 'lucide-react';
import { useAuth } from '../context/AuthContext.jsx';
import { api } from '../api/client.js';
import { CLUB_DOCUMENT_TYPES, defaultEventDocumentType } from '../api/documents.js';
import { useApi } from '../hooks/useApi.js';
import { useParam } from '../hooks/useParam.js';
import { formatDate, formatDateTime, formatPoints, statusLabel } from '../utils/format.js';
import { Page, Card, Badge, Table, row, Loading, ErrorState, EmptyState, StatGroup, FilterBar, SearchInput, Pager, usePaged, BTN, GHOST, GHOST_SM, INPUT, LINK, SELECTED } from '../components/ui.jsx';
import { Tabs, TabPanel, useTabParam } from '../components/Tabs.jsx';
import { Drawer, DrawerSection } from '../components/Drawer.jsx';
import { DocumentList } from '../components/Documents.jsx';
import { EVENT_STATUSES, EventsWorkspace } from '../components/Events.jsx';
import { RequestCell, RequestEvent, RequestFacts, RequestStage, RequestTimeline, ReviewPanel, StudentCell, requestEventText, useRequestReview } from '../components/Review.jsx';
import { ISSUE_TYPES, REQUEST_TYPES } from '../domain.js';

const useClubEvents = () => useApi(({ signal }) => api.get('/events', { signal }), []);
const byOldest = (a, b) => a.created_at.localeCompare(b.created_at);

// --- dashboard -------------------------------------------------------------------------------------------------------

/** Counts are derived from GET /events and GET /requests (already restricted to the lead's club by the API). */
export function ClubDashboard() {
  const { user } = useAuth();
  const events = useClubEvents();
  const requests = useApi(({ signal }) => api.get('/requests', { signal }), []);
  const evs = events.data || [];
  const reqs = requests.data || [];
  const pending = reqs.filter((r) => r.status === 'PENDING_CLUB').sort(byOldest);
  const openIssues = pending.filter((r) => ISSUE_TYPES.includes(r.request_type)).length;
  const reviewed = reqs.filter((r) => r.club_reviewed_at).sort((a, b) => b.club_reviewed_at.localeCompare(a.club_reviewed_at)).slice(0, 5);
  const live = evs.filter((e) => ['PUBLISHED', 'COMPLETED'].includes(e.event_status)).sort((a, b) => b.event_date.localeCompare(a.event_date));
  const drafts = evs.filter((e) => e.event_status === 'DRAFT');
  const loadingAll = (events.loading && !events.data) || (requests.loading && !requests.data);
  const club = user.club_name || 'Club';

  return (
    <Page title={`${club}`} sub="What needs your review, and how your club's events are doing."
      actions={<>
        <Link to="/club/events?new=1" className={GHOST}><CalendarPlus size={16} aria-hidden="true" />Create event</Link>
        <Link to="/club/queue" className={BTN}><ClipboardCheck size={16} aria-hidden="true" />Verification queue</Link>
      </>}>
      {events.error && <ErrorState error={events.error} title="Could not load events" onRetry={events.reload} />}
      {requests.error && <ErrorState error={requests.error} title="Could not load requests" onRetry={requests.reload} />}
      {loadingAll ? <Loading label="Loading your club's activity…" /> : (
        <>
          <StatGroup items={[
            { label: 'Awaiting your review', value: pending.length, tone: pending.length ? 'warn' : 'ok', hint: `${openIssues} missing-from-list or correction`, to: '/club/queue' },
            { label: 'Forwarded to the Dean', value: reqs.filter((r) => r.status === 'PENDING_DEAN').length, hint: 'Verified, awaiting decision' },
            { label: 'Approved or resolved', value: reqs.filter((r) => ['APPROVED', 'RESOLVED'].includes(r.status)).length, tone: 'ok' },
            { label: 'Events open to students', value: live.length, hint: `${drafts.length} draft(s)`, to: '/club/events' },
          ]} />

          <div className="grid gap-6 lg:grid-cols-3">
            <Card title="Needs your attention" sub="Oldest first. Verify or reject each request; only the Dean awards points." className="lg:col-span-2"
              actions={pending.length > 0 && <Link to="/club/queue" className={`${LINK} text-sm`}>Open queue</Link>}>
              {!pending.length ? (
                <EmptyState icon={CheckCircle2} title="Your queue is clear">New requests for your club's events appear here.</EmptyState>
              ) : (
                <ul className="-my-2 divide-y divide-line">
                  {pending.slice(0, 5).map((r) => (
                    <li key={r.request_id} className="flex flex-wrap items-center gap-3 py-3 sm:flex-nowrap">
                      <div className="min-w-0 flex-1">
                        <div className="text-sm font-medium text-ink">{r.student_name} <span className="font-mono text-xs font-normal text-mute">{r.usn}</span></div>
                        <div className="truncate text-xs text-mute">{requestEventText(r)} · {statusLabel(r.request_type)} · {formatPoints(r.claimed_points)} points · submitted {formatDateTime(r.created_at)}</div>
                      </div>
                      <Link to={`/club/queue?request=${r.request_id}`} className={GHOST_SM}>Review<span className="sr-only"> request {r.request_id}</span></Link>
                    </li>
                  ))}
                </ul>
              )}
              {pending.length > 5 && <p className="mt-3 text-xs text-mute">And {pending.length - 5} more in the queue.</p>}
            </Card>

            <Card title="Your events" sub={EVENT_STATUSES.map((s) => `${evs.filter((e) => e.event_status === s).length} ${statusLabel(s).toLowerCase()}`).join(' · ')}
              actions={<Link to="/club/events" className={`${LINK} text-sm`}>Manage</Link>}>
              {!evs.length ? (
                <EmptyState icon={CalendarPlus} title="No events yet" action={<Link to="/club/events?new=1" className={BTN}>Create an event</Link>} />
              ) : (
                <ul className="-my-2 divide-y divide-line">
                  {[...drafts, ...live].slice(0, 5).map((e) => (
                    <li key={e.event_id} className="flex items-center justify-between gap-3 py-3">
                      <div className="min-w-0"><div className="truncate text-sm font-medium text-ink">{e.event_name}</div><div className="text-xs text-mute">{formatDate(e.event_date)}</div></div>
                      <Badge s={e.event_status} />
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </div>

          <Card title="Recently reviewed" actions={<Link to="/club/queue?tab=history" className={`${LINK} text-sm`}>Full history</Link>}>
            {!reviewed.length ? <EmptyState icon={History} title="Nothing reviewed yet" /> : (
              <Table cols={['Request', 'Student', { label: 'Event', className: 'hidden md:table-cell' }, 'Outcome', { label: 'Your comment', className: 'hidden lg:table-cell' }]}
                rows={reviewed.map((r) => row(r.request_id, [
                  <RequestCell request={r} />, <StudentCell request={r} />, <RequestEvent request={r} />, <RequestStage request={r} />,
                  <span className="text-xs text-ink/80">{r.club_review_comment || <span className="text-mute">No comment</span>}</span>,
                ]))} />
            )}
          </Card>
        </>
      )}
    </Page>
  );
}

// --- events ----------------------------------------------------------------------------------------------------------

export function ClubEvents() {
  const { user } = useAuth();
  return (
    <Page title="Events" sub={`Create ${user.club_name || 'club'} events as drafts, publish them to students, then complete and close them.`}>
      <EventsWorkspace title="Your club's events" createLabel="Create event" createTitle="Create event" canManage={() => true}
        docTypes={CLUB_DOCUMENT_TYPES} docDefaultType={defaultEventDocumentType}
        docNote="Attendance sheets, photos or reports for this event (PDF, JPEG or PNG, up to 10 MB). Uploading never awards points."
        emptyText="Your club has no events yet. Create one to get started." />
    </Page>
  );
}

// --- verification queue ----------------------------------------------------------------------------------------------

export function ClubQueue() {
  const [tab, setTab] = useTabParam(['pending', 'history']);
  const [requestParam, setRequestParam] = useParam('request');
  const [type, setType] = useState('');
  const [eventId, setEventId] = useState('');
  const [q, setQ] = useState('');
  const events = useClubEvents();
  const { data, error, loading, reload } = useApi(({ signal }) => api.get('/requests', { signal, query: { request_type: type, event_id: eventId } }), [type, eventId]);
  const term = q.trim().toLowerCase();
  const all = data || [];
  const pendingAll = all.filter((r) => r.status === 'PENDING_CLUB');
  const list = all
    .filter((r) => (tab === 'pending' ? r.status === 'PENDING_CLUB' : r.status !== 'PENDING_CLUB'))
    .filter((r) => !term || `${r.student_name} ${r.usn} ${r.event_name || ''} ${r.claimed_event_name || ''}`.toLowerCase().includes(term))
    .sort(tab === 'pending' ? byOldest : (a, b) => b.updated_at.localeCompare(a.updated_at));
  const paged = usePaged(list, `${tab}|${type}|${eventId}|${term}`, 25);
  const selected = all.find((r) => String(r.request_id) === requestParam) || null;
  const single = useApi(({ signal }) => api.get(`/requests/${requestParam}`, { signal }), [requestParam], { enabled: !!requestParam && !!data && !selected });
  const shown = selected || (single.data && String(single.data.request_id) === requestParam ? single.data : null);

  const reviewer = useRequestReview({
    endpoint: 'club-review',
    describe: (r, action) => (action === 'VERIFY'
      ? { title: 'Verify and forward to the Dean?', body: `Request #${r.request_id} from ${r.student_name} for ${requestEventText(r)} moves to the Dean, who makes the final decision.\nVerifying does not award points.`, confirmLabel: 'Verify and forward' }
      : { title: `Reject request #${r.request_id}?`, body: `${r.student_name} will see your comment. A club rejection is final; the student may submit a new request.`, confirmLabel: 'Reject request', tone: 'danger' }),
    successText: (r, action, out) => (action === 'VERIFY' ? `Request #${r.request_id} verified and forwarded to the Dean.` : `Request #${r.request_id} rejected.`),
    onDone: (r, action, out) => { if (out) setRequestParam(null); reload(); },
  });

  const filters = (
    <FilterBar className="mb-4">
      <SearchInput value={q} onChange={setQ} placeholder="Search student or event…" label="Search requests" />
      <select className={`${INPUT} w-full sm:w-48`} value={type} onChange={(e) => setType(e.target.value)} aria-label="Request type">
        <option value="">All request types</option>
        {REQUEST_TYPES.map((t) => <option key={t} value={t}>{statusLabel(t)}</option>)}
      </select>
      <select className={`${INPUT} w-full sm:w-56`} value={eventId} onChange={(e) => setEventId(e.target.value)} aria-label="Event">
        <option value="">All events</option>
        {(events.data || []).map((e) => <option key={e.event_id} value={e.event_id}>{e.event_name}</option>)}
      </select>
      {loading && data && <span className="text-xs text-mute" role="status">Refreshing…</span>}
    </FilterBar>
  );
  const open = (r) => <button type="button" className={GHOST_SM} onClick={() => setRequestParam(r.request_id)}>{tab === 'pending' ? 'Review' : 'Details'}<span className="sr-only"> request {r.request_id}</span></button>;

  return (
    <Page title="Verification queue" sub="Check each claim and its evidence, then verify it for the Dean or reject it with a comment. Only the Dean awards points.">
      <Tabs id="queue" label="Verification queue" value={tab} onChange={setTab} tabs={[
        { key: 'pending', label: 'Pending review', count: data ? pendingAll.length : null },
        { key: 'history', label: 'History' },
      ]} />
      <TabPanel id="queue" tab={tab}>
        <Card>
          {filters}
          {error && <ErrorState error={error} onRetry={reload} />}
          {loading && !data ? <Loading label="Loading requests…" /> : (
            <>
              {tab === 'pending' ? (
                <Table cols={['Request', 'Student', { label: 'Event', className: 'hidden md:table-cell' }, { label: 'Claimed', className: 'hidden sm:table-cell' }, { label: 'Files', className: 'hidden lg:table-cell' }, { label: 'Submitted', className: 'hidden lg:table-cell' }, { label: '', key: 'a' }]}
                  empty={type || eventId || term ? 'No pending requests match these filters.' : 'Your queue is clear.'}
                  rows={paged.shown.map((r) => row(r.request_id, [
                    <RequestCell request={r} />, <StudentCell request={r} />, <RequestEvent request={r} />,
                    <span className="tabular-nums">{formatPoints(r.claimed_points)}</span>, r.document_count,
                    <span className="whitespace-nowrap text-xs">{formatDateTime(r.created_at)}</span>,
                    <div className="flex justify-end">{open(r)}</div>,
                  ], shown?.request_id === r.request_id ? SELECTED : ''))} />
              ) : (
                <Table cols={['Request', 'Student', { label: 'Event', className: 'hidden md:table-cell' }, 'Progress', { label: 'Updated', className: 'hidden lg:table-cell' }, { label: '', key: 'a' }]}
                  empty="No reviewed requests yet."
                  rows={paged.shown.map((r) => row(r.request_id, [
                    <RequestCell request={r} />, <StudentCell request={r} />, <RequestEvent request={r} />, <RequestStage request={r} />,
                    <span className="whitespace-nowrap text-xs">{formatDateTime(r.updated_at)}</span>,
                    <div className="flex justify-end">{open(r)}</div>,
                  ], shown?.request_id === r.request_id ? SELECTED : ''))} />
              )}
              <Pager paged={paged} noun="requests" />
            </>
          )}
        </Card>
      </TabPanel>

      <Drawer open={!!requestParam} onClose={() => setRequestParam(null)} size="xl"
        title={shown ? `Request #${shown.request_id} · ${shown.student_name}` : `Request #${requestParam}`}
        sub={shown ? `${statusLabel(shown.request_type)} · ${requestEventText(shown)}` : null}
        footer={shown?.status === 'PENDING_CLUB' ? (
          <ReviewPanel request={shown} reviewer={reviewer}
            consequence="Verifying forwards the request to the Dean; rejecting ends it."
            actions={[{ action: 'REJECT', label: 'Reject' }, { action: 'VERIFY', label: 'Verify and forward', primary: true }]} />
        ) : null}>
        {!shown ? (single.error ? <ErrorState error={single.error} title="Could not load this request" /> : <Loading label="Loading request…" />) : (
          <>
            <RequestFacts request={shown} />
            <DrawerSection title="Evidence">
              <DocumentList key={shown.request_id} query={{ request_id: shown.request_id }} empty="No documents are attached to this request." />
            </DrawerSection>
            <DrawerSection title="Progress"><RequestTimeline request={shown} /></DrawerSection>
          </>
        )}
      </Drawer>
    </Page>
  );
}

