import { useState } from 'react';
import { useToast } from '../context/ToastContext.jsx';
import { useConfirm } from '../context/ConfirmContext.jsx';
import { api } from '../api/client.js';
import { useApi } from '../hooks/useApi.js';
import { formatDateTime } from '../utils/format.js';
import { Card, Badge, Table, row, Loading, ErrorState, BTN_SM, GHOST_SM } from './ui.jsx';

const STATUS = {
  VERIFIED: ['Approved', 'ok'],
  UNVERIFIED: ['Awaiting approval', 'warn'],
  NO_DEPARTMENT: ['No department (excluded)', 'mute'],
  CONFLICT: ['Conflict', 'err'],
};

/**
 * Dean review of the PROGRAM ID -> department proposals (GET /students/import/mappings). The proposals come from a
 * reviewed file; approving one records who and when in the audit log and applies only to that exact proposal.
 * A proposal without a department or with a conflict cannot be approved. Approving never creates a department:
 * an import does, in its own transaction.
 */
export default function ProgramMappings({ onChanged }) {
  const toast = useToast();
  const confirm = useConfirm();
  const { data, error, loading, reload } = useApi(({ signal }) => api.get('/students/import/mappings', { signal }), []);
  const [busy, setBusy] = useState('');

  const act = async (p, kind) => {
    const send = async (body) => {
      setBusy(p.program_id);
      try {
        await api.post(`/students/import/mappings/${kind}`, body);
        toast(kind === 'approve' ? `Mapping for ${p.program_id} approved.` : `Approval of ${p.program_id} revoked.`);
        onChanged();
      } catch (err) { toast(err); } finally { setBusy(''); reload(); }
    };
    if (kind === 'approve') {
      const isNew = p.creates_department || (p.new_department && !p.department_exists);
      await confirm({
        title: 'Approve this mapping?',
        body: `Students of this PROGRAM ID can then be imported into ${p.department_code}. Your approval is recorded in the audit log.`,
        details: [`PROGRAM ID: ${p.program_id}`, `Department: ${p.department_code} · ${p.department_name}`,
          ...(isNew ? ['This is a new department. It is created only when an import that needs it is confirmed.'] : []),
          ...(p.note ? [`Note: ${p.note}`] : [])],
        confirmLabel: 'Approve mapping',
        run: () => send({ program_id: p.program_id, proposal_digest: p.proposal_digest }),
      });
    } else {
      await confirm({
        title: `Revoke the approval of ${p.program_id}?`,
        body: 'Students already imported keep their department. Future imports of this PROGRAM ID are refused until it is approved again.',
        confirmLabel: 'Revoke approval',
        tone: 'danger',
        input: { label: 'Reason', required: true, requiredMessage: 'A reason is required to revoke an approval.', maxLength: 2000, placeholder: 'Recorded in the audit log' },
        run: (reason) => send({ program_id: p.program_id, reason: reason.trim() }),
      });
    }
  };

  const programs = data?.programs || [];
  const approved = programs.filter((p) => p.status === 'VERIFIED').length;
  return (
    <Card title="PROGRAM ID to department mapping">
      <p className="mb-4 text-sm text-mute">
        Proposals from <span className="font-mono">{data?.source || 'the mapping file'}</span>. Only approved mappings can be used by an import.
        A changed proposal must be approved again. {data && `${approved} of ${programs.length} approved.`}
        {data && !data.roster_configured && ' Reference-roster counts are not shown because no reference roster is configured.'}
      </p>
      {error && <ErrorState error={error} onRetry={reload} title="Could not load the mappings" />}
      {loading && !data ? <Loading label="Loading mappings…" /> : data && (
        <Table cols={['PROGRAM ID', 'Proposed department', { label: 'Department', className: 'hidden md:table-cell' }, { label: 'Registered', className: 'hidden lg:table-cell' }, { label: 'In roster', className: 'hidden lg:table-cell' }, 'Status', { label: '', key: 'a' }]}
          rows={programs.map((p) => {
            const [label, tone] = STATUS[p.status] || [p.status, 'mute'];
            return row(p.program_id, [
              <div className="min-w-[14rem]"><div className="text-sm">{p.program_id}</div>{p.note && <div className="mt-0.5 text-xs text-mute">{p.note}</div>}</div>,
              p.department_code ? <span><span className="font-mono">{p.department_code}</span> · {p.department_name}</span> : <span className="text-mute">none</span>,
              p.department_code == null ? '–' : p.department_exists ? <span className="text-xs">Exists</span> : <span className="text-xs text-err">New (proposed)</span>,
              p.department_code ? p.registered_students : '–',
              p.roster_students ?? '–',
              <div className="min-w-[10rem]">
                <Badge s={label} tone={tone} />
                {p.verified_by && <div className="mt-0.5 text-xs text-mute">by {p.verified_by}, {formatDateTime(p.verified_at)}</div>}
                {p.approval_outdated && <div className="mt-0.5 text-xs text-err">Approved before, but the proposal has changed since.</div>}
                {p.problems.map((x) => <div key={x} className="mt-0.5 text-xs text-err">{x}</div>)}
              </div>,
              p.status === 'UNVERIFIED' ? <button type="button" className={BTN_SM} disabled={!!busy} onClick={() => act(p, 'approve')}>{busy === p.program_id ? 'Saving…' : 'Approve'}</button>
                : p.status === 'VERIFIED' ? <button type="button" className={GHOST_SM} disabled={!!busy} onClick={() => act(p, 'revoke')}>{busy === p.program_id ? 'Saving…' : 'Revoke'}</button> : null,
            ]);
          })} />
      )}
    </Card>
  );
}
