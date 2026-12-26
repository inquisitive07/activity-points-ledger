import { formatDate, formatPoints, progressPercent, statusLabel } from '../utils/format.js';
import { Badge, ProgressBar, Table, row } from './ui.jsx';

/** Earned / required progress from a GET /students/{usn} summary. Totals come from the API, never from the rows. */
export function PointsProgress({ summary, compact = false }) {
  const done = !!summary.target_reached;
  const pct = progressPercent(summary.earned_points, summary.required_points);
  return (
    <div>
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <span className={`${compact ? 'text-2xl' : 'text-3xl'} font-semibold tabular-nums tracking-tight text-ink`}>{formatPoints(summary.earned_points)}</span>
          <span className="ml-1 text-sm text-mute">/ {formatPoints(summary.required_points)} points</span>
        </div>
        <Badge s={done ? 'Target reached' : 'In progress'} tone={done ? 'ok' : 'brand'} />
      </div>
      <ProgressBar value={pct} tone={done ? 'ok' : 'brand'} label="Activity point progress" className="mt-3" />
      <p className="mt-2 text-xs text-mute">
        {done ? 'Target reached.' : `${formatPoints(summary.remaining_points)} points remaining.`} Only official awards approved by the Dean count; pending requests do not.
      </p>
    </div>
  );
}

/**
 * Ledger history including SUPERSEDED and REVOKED rows (muted, points struck through) with the supersession links.
 * `action(row)` adds a last column. `showIds` adds the award number column (Dean/HOD views).
 */
export function LedgerTable({ ledger = [], showIds = false, action, empty = 'No official awards yet. Points appear here once the Dean approves them.' }) {
  const supersededBy = Object.fromEntries(ledger.filter((l) => l.supersedes_ledger_id != null).map((l) => [l.supersedes_ledger_id, l.ledger_id]));
  const inactive = (l) => l.status !== 'ACTIVE';
  const note = (l) => (l.status === 'SUPERSEDED' && supersededBy[l.ledger_id] ? `Replaced by award #${supersededBy[l.ledger_id]}`
    : l.supersedes_ledger_id != null ? `Corrects award #${l.supersedes_ledger_id}`
    : l.status === 'REVOKED' ? 'Revoked; not counted' : '');
  return (
    <Table cols={[...(showIds ? ['Award'] : []), 'Event', 'Points', { label: 'Awarded', className: 'hidden sm:table-cell' }, { label: 'Source', className: 'hidden md:table-cell' }, 'Status', ...(action ? [{ label: <span className="sr-only">Actions</span>, key: 'act' }] : [])]} empty={empty}
      rows={ledger.map((l) => row(l.ledger_id, [
        ...(showIds ? [`#${l.ledger_id}`] : []),
        l.event_name || '—',
        <span className={`tabular-nums ${inactive(l) ? 'line-through' : 'font-semibold text-ink'}`}>{formatPoints(l.points_awarded)}</span>,
        <span className="whitespace-nowrap">{formatDate(l.award_date)}</span>,
        statusLabel(l.source_type),
        <div><Badge s={l.status} />{note(l) && <div className="mt-1 text-xs text-mute">{note(l)}</div>}</div>,
        ...(action ? [action(l)] : []),
      ], inactive(l) ? 'text-mute' : ''))} />
  );
}
