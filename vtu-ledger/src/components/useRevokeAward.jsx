import { api } from '../api/client.js';
import { useConfirm } from '../context/ConfirmContext.jsx';
import { useToast } from '../context/ToastContext.jsx';
import { formatPoints } from '../utils/format.js';
import { typedReasonProblem } from './ocr/shared.jsx';

/** Cancel a wrong award (Dean, POST /ledger/{id}/revoke). award: { ledger_id, points_awarded, event_name, student }. */
export function useRevokeAward(onDone) {
  const confirm = useConfirm();
  const toast = useToast();
  return (award) => confirm({
    title: `Revoke award #${award.ledger_id}?`, tone: 'danger',
    body: `${formatPoints(award.points_awarded)} points for “${award.event_name}”${award.student ? `, ${award.student}` : ''}.`,
    details: ['The points no longer count toward the total. The award stays in the history as revoked.', 'This cannot be undone; a new award would need a new claim or list.'],
    input: { label: 'Reason *', required: true, requiredMessage: 'A reason is required.', validate: typedReasonProblem, placeholder: 'For example: awarded to the wrong student; see the signed list.', maxLength: 1000 },
    confirmLabel: 'Revoke award', busyLabel: 'Revoking…',
    run: async (reason) => { await api.post(`/ledger/${award.ledger_id}/revoke`, { reason }); toast(`Award #${award.ledger_id} revoked.`); onDone(); },
  });
}
