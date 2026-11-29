import { Link, Navigate, useSearchParams } from 'react-router-dom';
import { CheckCircle2, ScanLine } from 'lucide-react';
import { api } from '../api/client.js';
import { useApi } from '../hooks/useApi.js';
import { formatDateTime, formatPoints, progressPercent, statusLabel } from '../utils/format.js';
import { Page, Card, Badge, Table, row, Loading, ErrorState, EmptyState, StatGroup, ProgressBar, BTN, GHOST, LINK } from '../components/ui.jsx';
import { RequestCell, RequestEvent, StudentCell } from '../components/Review.jsx';

/** Commit-ready: in review, no unacknowledged warning, nothing left open, and at least one confirmed record. */
export const isCommitReady = (b) => b.status === 'REVIEW' && !b.event_acknowledgment_required
  && !(b.record_counts?.VALID || 0) && !(b.record_counts?.EXCEPTION || 0) && (b.record_counts?.CONFIRMED || 0) > 0;

/** Attention row: a count with a short explanation and a link. Zero counts are shown as clear, not hidden. */
const AttentionItem = ({ count, title, detail, to, action }) => (
  <li className="flex items-center gap-3 py-3">
    <span className={`flex h-9 min-w-[2.25rem] items-center justify-center rounded-lg px-2 text-sm font-semibold tabular-nums ${count ? 'bg-primary-tint text-primary-dark' : 'bg-ok-soft text-ok'}`}>{count}</span>
    <div className="min-w-0 flex-1">
      <div className="text-sm font-medium text-ink">{title}</div>
      <div className="text-xs text-mute">{count ? detail : 'Nothing waiting.'}</div>
    </div>
    {count > 0 && <Link to={to} className={`${LINK} shrink-0 text-sm`}>{action}</Link>}
  </li>
);

/**
 * Dean overview. Every number comes from existing endpoints (/students, /departments, /requests, /ocr/batches,
 * /clubs/accountability, /audit); nothing is stored or invented.
 */
export default function DeanHome() {
  const [params] = useSearchParams();
  const students = useApi(({ signal }) => api.get('/students', { signal }), []);
  const departments = useApi(({ signal }) => api.get('/departments', { signal }), []);
  const pending = useApi(({ signal }) => api.get('/requests', { signal, query: { status: 'PENDING_DEAN' } }), []);
  const batches = useApi(({ signal }) => api.get('/ocr/batches', { signal }), []);
  const clubs = useApi(({ signal }) => api.get('/clubs/accountability', { signal }), []);
  const audit = useApi(({ signal }) => api.get('/audit', { signal, query: { limit: 8 } }), []);

  // Old links pointed at /dean?batch=… when the OCR pipeline lived here.
  if (params.get('batch')) return <Navigate to={`/dean/ocr?${params.toString()}`} replace />;

  const all = students.data || [];
  const active = all.filter((s) => s.student_status === 'ACTIVE');
  const reached = all.filter((s) => s.target_reached).length;
  const otherStatus = all.length - active.length;
  const bs = batches.data || [];
  const inReview = bs.filter((b) => b.status === 'REVIEW');
  const ready = inReview.filter(isCommitReady);
  const needAck = inReview.filter((b) => b.event_acknowledgment_required);
  const openRecords = inReview.reduce((n, b) => n + (b.record_counts?.VALID || 0) + (b.record_counts?.EXCEPTION || 0), 0);
  const failed = bs.filter((b) => b.status === 'FAILED').length;
  const openClub = (clubs.data || []).reduce((n, c) => n + c.open_club_issues, 0);
  const reqs = (pending.data || []).slice().sort((a, b) => a.updated_at.localeCompare(b.updated_at));
  const deptRows = (departments.data || []).map((d) => {
    const inDept = all.filter((s) => s.department_code === d.department_code);
    const done = inDept.filter((s) => s.target_reached).length;
    return { ...d, active: inDept.filter((s) => s.student_status === 'ACTIVE').length, done, pct: inDept.length ? Math.round((done / inDept.length) * 100) : 0 };
  }).sort((a, b) => b.students - a.students);
  const firstLoad = (students.loading && !students.data) || (batches.loading && !batches.data) || (pending.loading && !pending.data);

  return (
    <Page title="Overview" sub="Institution-wide Activity Point status and the decisions waiting for you."
      actions={<>
        <Link to="/dean/claims" className={GHOST}>Claim approvals</Link>
        <Link to="/dean/ocr" className={BTN}><ScanLine size={16} aria-hidden="true" />OCR pipeline</Link>
      </>}>
      {[students, batches, pending].filter((x) => x.error).map((x, i) => <ErrorState key={i} error={x.error} title="Some figures could not be loaded" onRetry={x.reload} />)}
      {firstLoad ? <Loading label="Loading the overview…" /> : (
        <>
          <StatGroup items={[
            { label: 'Registered students', value: all.length.toLocaleString('en-IN'), hint: `${active.length.toLocaleString('en-IN')} active · ${otherStatus.toLocaleString('en-IN')} other status`, to: '/dean/students' },
            { label: 'Target reached', value: reached.toLocaleString('en-IN'), hint: `${all.length ? Math.round((reached / all.length) * 100) : 0}% of registered students`, tone: 'ok' },
            { label: 'Awaiting your decision', value: reqs.length, hint: 'Student requests', tone: reqs.length ? 'warn' : 'ok', to: '/dean/claims' },
            { label: 'OCR batches in review', value: inReview.length, hint: `${ready.length} ready to commit`, tone: inReview.length ? 'warn' : 'ok', to: '/dean/ocr' },
          ]} />

          <div className="grid gap-6 lg:grid-cols-5">
            <Card title="Needs attention" className="lg:col-span-2">
              <ul className="-my-3 divide-y divide-line">
                <AttentionItem count={reqs.length} title="Requests awaiting decision" detail="Approve to create an official award, or reject with a comment." to="/dean/claims" action="Review" />
                <AttentionItem count={ready.length} title="Batches ready to commit" detail={`Batch ${ready.map((b) => `#${b.ocr_batch_id}`).join(', ')}: all records reviewed.`} to={ready[0] ? `/dean/ocr?batch=${ready[0].ocr_batch_id}` : '/dean/ocr'} action="Open" />
                <AttentionItem count={needAck.length} title="Batches needing event acknowledgement" detail={`Batch ${needAck.map((b) => `#${b.ocr_batch_id}`).join(', ')}: confirm the event before records can be reviewed.`} to={needAck[0] ? `/dean/ocr?batch=${needAck[0].ocr_batch_id}` : '/dean/ocr'} action="Open" />
                <AttentionItem count={openRecords} title="OCR records still to review" detail={`Across ${inReview.length} batch(es) in review.`} to="/dean/ocr" action="Review" />
                <AttentionItem count={openClub} title="Open club issues" detail="Missing-from-list and correction requests waiting for club review." to="/dean/clubs" action="View clubs" />
                {failed > 0 && <AttentionItem count={failed} title="Failed OCR batches" detail="Processing failed; they can be retried from the pipeline." to="/dean/ocr" action="View" />}
              </ul>
            </Card>

            <Card title="Awaiting your decision" sub="Oldest first" className="lg:col-span-3"
              actions={reqs.length > 0 && <Link to="/dean/claims" className={`${LINK} text-sm`}>All requests</Link>}>
              {!reqs.length ? <EmptyState icon={CheckCircle2} title="Nothing waiting for your decision" /> : (
                <Table cols={['Request', 'Student', { label: 'Event', className: 'hidden sm:table-cell' }, { label: 'Claimed', className: 'hidden md:table-cell' }, { label: '', key: 'a' }]}
                  rows={reqs.slice(0, 6).map((r) => row(r.request_id, [
                    <RequestCell request={r} />, <StudentCell request={r} />, <RequestEvent request={r} />, formatPoints(r.claimed_points),
                    <div className="text-right"><Link to={`/dean/claims?request=${r.request_id}`} className={`${LINK} text-sm`}>Review<span className="sr-only"> request {r.request_id}</span></Link></div>,
                  ]))} />
              )}
              {reqs.length > 6 && <p className="mt-3 text-xs text-mute">And {reqs.length - 6} more.</p>}
            </Card>
          </div>

          <div className="grid gap-6 lg:grid-cols-5">
            <Card title="Departments" sub="Share of registered students who have reached their target" className="lg:col-span-3">
              {departments.error ? <ErrorState error={departments.error} onRetry={departments.reload} /> : departments.loading && !departments.data ? <Loading compact /> : (
                <Table cols={['Department', { label: 'Students', className: 'hidden sm:table-cell' }, 'Target reached', { label: '', key: 'a' }]} empty="No departments."
                  rows={deptRows.map((d) => row(d.department_code, [
                    <div className="min-w-[8rem]"><div className="font-medium text-ink">{d.department_name}</div><div className="text-xs text-mute">{d.department_code}</div></div>,
                    <div className="text-xs"><div className="tabular-nums text-ink">{d.students.toLocaleString('en-IN')}</div><div className="text-mute">{d.active.toLocaleString('en-IN')} active</div></div>,
                    <div className="min-w-[8rem]"><div className="mb-1 text-xs tabular-nums text-ink">{d.done} of {d.students} · {d.pct}%</div><ProgressBar value={progressPercent(d.done, d.students || 1)} tone={d.pct >= 100 ? 'ok' : 'brand'} label={`${d.department_name} completion`} /></div>,
                    <div className="text-right"><Link to={`/dean/students?department=${encodeURIComponent(d.department_code)}`} className={`${LINK} text-sm`}>Students<span className="sr-only"> in {d.department_name}</span></Link></div>,
                  ]))} />
              )}
            </Card>

            <Card title="Recent activity" className="lg:col-span-2" actions={<Link to="/dean/audit" className={`${LINK} text-sm`}>Audit log</Link>}>
              {audit.error ? <ErrorState error={audit.error} onRetry={audit.reload} /> : audit.loading && !audit.data ? <Loading compact /> : !(audit.data?.items || []).length ? <EmptyState title="No recorded activity" /> : (
                <ul className="-my-2 divide-y divide-line">
                  {audit.data.items.map((a) => (
                    <li key={a.audit_id} className="py-2.5">
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate text-sm font-medium text-ink">{statusLabel(a.action)}</span>
                        <span className="shrink-0 text-xs text-mute">{formatDateTime(a.created_at)}</span>
                      </div>
                      <div className="truncate text-xs text-mute">{statusLabel(a.entity_type)} #{a.entity_id}{a.user_email ? ` · ${a.user_email}` : ''}</div>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </div>
          {inReview.length > 0 && (
            <Card title="OCR batches in review" actions={<Link to="/dean/ocr" className={`${LINK} text-sm`}>Pipeline</Link>}>
              <Table cols={['Batch', 'Document', { label: 'Event', className: 'hidden md:table-cell' }, 'Records', 'Status']}
                rows={inReview.map((b) => row(b.ocr_batch_id, [
                  <Link to={`/dean/ocr?batch=${b.ocr_batch_id}`} className={LINK}>#{b.ocr_batch_id}</Link>,
                  <span className="break-all">{b.file_name}</span>,
                  b.event_name || <span className="text-mute">Not matched</span>,
                  <span className="whitespace-nowrap text-xs">{['VALID', 'EXCEPTION', 'CONFIRMED', 'DISMISSED'].map((k) => `${b.record_counts?.[k] || 0} ${statusLabel(k).toLowerCase()}`).join(' · ')}</span>,
                  isCommitReady(b) ? <Badge s="Ready to commit" tone="ok" /> : b.event_acknowledgment_required ? <Badge s="Needs acknowledgement" tone="warn" /> : <Badge s="REVIEW" />,
                ]))} />
            </Card>
          )}
        </>
      )}
    </Page>
  );
}
