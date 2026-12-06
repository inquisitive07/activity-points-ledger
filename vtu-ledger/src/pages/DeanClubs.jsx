import { useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { api } from '../api/client.js';
import { useApi } from '../hooks/useApi.js';
import { formatDateTime, formatPoints } from '../utils/format.js';
import { Page, Card, Badge, Table, row, Loading, ErrorState, StatGroup, FilterBar, GHOST, GHOST_SM, INPUT, SELECTED } from '../components/ui.jsx';
import { Drawer } from '../components/Drawer.jsx';
import { RequestCell, RequestStage, StudentCell } from '../components/Review.jsx';
import { ISSUE_TYPES } from '../domain.js';

/** Which requests each accountability column covers (app/routers/events.py: accountability). */
const BUCKETS = {
  OPEN: { label: 'Open club issues', statuses: ['PENDING_CLUB'] },
  DEAN: { label: 'Pending Dean', statuses: ['PENDING_DEAN'] },
  RESOLVED: { label: 'Resolved (approved, rejected or resolved)', statuses: ['APPROVED', 'REJECTED', 'RESOLVED'] },
  WITHDRAWN: { label: 'Withdrawn (not counted)', statuses: ['WITHDRAWN'] },
};

/**
 * Counts come only from GET /clubs/accountability (MISSING_FROM_LIST and CORRECTION requests, computed by the
 * backend from request status). The drill-down lists the underlying requests from GET /requests for context.
 */
export default function DeanClubs() {
  const acc = useApi(({ signal }) => api.get('/clubs/accountability', { signal }), []);
  const requests = useApi(({ signal }) => api.get('/requests', { signal }), []);
  const [club, setClub] = useState(null);
  const [bucket, setBucket] = useState('');
  const rows = (acc.data || []).slice().sort((a, b) => b.open_club_issues - a.open_club_issues || a.club_name.localeCompare(b.club_name));
  const total = (k) => rows.reduce((n, c) => n + c[k], 0);
  const issues = (requests.data || [])
    .filter((r) => club && r.club_id === club.club_id && ISSUE_TYPES.includes(r.request_type))
    .filter((r) => !bucket || BUCKETS[bucket].statuses.includes(r.status))
    .sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  const refresh = () => { acc.reload(); requests.reload(); };
  const count = (n, tone) => <Badge s={String(n)} tone={n ? tone : 'mute'} dot={false} />;

  return (
    <Page title="Club accountability" sub="Missing-from-list and correction requests per club, counted live from request status."
      actions={<button type="button" className={GHOST} onClick={refresh} disabled={acc.loading}><RefreshCw size={15} aria-hidden="true" />{acc.loading ? 'Refreshing…' : 'Refresh'}</button>}>
      {acc.error && <ErrorState error={acc.error} onRetry={acc.reload} />}
      {acc.loading && !acc.data ? <Loading label="Loading accountability…" /> : (
        <>
          <StatGroup cols="grid-cols-1 sm:grid-cols-3" items={[
            { label: 'Open club issues', value: total('open_club_issues'), hint: 'Waiting for club review', tone: total('open_club_issues') ? 'warn' : 'ok' },
            { label: 'Issues pending your decision', value: total('pending_dean_issues'), hint: 'Verified by the club' },
            { label: 'Resolved issues', value: total('resolved_issues'), tone: 'ok' },
          ]} />
          <Card title="Clubs" sub="Clubs with open issues are listed first.">
            <Table cols={['Club', 'Open', { label: 'Pending Dean', className: 'hidden sm:table-cell' }, { label: 'Resolved', className: 'hidden sm:table-cell' }, { label: '', key: 'a' }]} empty="No clubs."
              rows={rows.map((c) => row(c.club_id, [
                <span className="font-medium text-ink">{c.club_name}</span>,
                count(c.open_club_issues, 'warn'),
                count(c.pending_dean_issues, 'info'),
                count(c.resolved_issues, 'ok'),
                <div className="flex justify-end"><button type="button" className={GHOST_SM} onClick={() => { setClub(c); setBucket(''); }}>View issues<span className="sr-only"> for {c.club_name}</span></button></div>,
              ], club?.club_id === c.club_id ? SELECTED : ''))} />
          </Card>
        </>
      )}
      <Drawer open={!!club} onClose={() => setClub(null)} size="xl" title={club ? `Issues · ${club.club_name}` : ''}
        sub={club ? `${club.open_club_issues} open · ${club.pending_dean_issues} pending Dean · ${club.resolved_issues} resolved` : null}>
        <FilterBar>
          <select className={`${INPUT} w-full sm:w-72`} value={bucket} onChange={(e) => setBucket(e.target.value)} aria-label="Issue status">
            <option value="">All issue requests</option>
            {Object.entries(BUCKETS).map(([k, b]) => <option key={k} value={k}>{b.label}</option>)}
          </select>
        </FilterBar>
        <p className="text-xs text-mute">Counts come from the accountability endpoint. Withdrawn requests are listed for context but not counted.</p>
        {requests.error && <ErrorState error={requests.error} title="Could not load requests" onRetry={requests.reload} />}
        {requests.loading && !requests.data ? <Loading label="Loading requests…" /> : (
          <Table cols={['Request', 'Student', { label: 'Event', className: 'hidden md:table-cell' }, { label: 'Claimed', className: 'hidden sm:table-cell' }, 'Progress', { label: 'Updated', className: 'hidden lg:table-cell' }]}
            empty="No issue requests in this view."
            rows={issues.map((r) => row(r.request_id, [
              <RequestCell request={r} />, <StudentCell request={r} />, r.event_name, formatPoints(r.claimed_points),
              <RequestStage request={r} />, <span className="whitespace-nowrap text-xs">{formatDateTime(r.updated_at)}</span>,
            ]))} />
        )}
      </Drawer>
    </Page>
  );
}
