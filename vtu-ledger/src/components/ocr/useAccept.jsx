import { api } from '../../api/client.js';
import { useConfirm } from '../../context/ConfirmContext.jsx';
import { useToast } from '../../context/ToastContext.jsx';
import { needsTypedReason, typedReasonProblem } from './shared.jsx';

/**
 * One-click "Yes, correct": selects the student (if given) and confirms (POST /ocr/records/{id}/accept). When the
 * backend says a warning needs a typed reason, asks for it and sends it again. Resolves to the record, or null.
 */
export function useAccept() {
  const confirm = useConfirm();
  const toast = useToast();
  return async (record, student) => {
    const path = `/ocr/records/${record.ocr_record_id}/accept`;
    const body = student ? { matched_student_usn: student.usn } : {};
    try {
      return await api.post(path, body);
    } catch (err) {
      if (!needsTypedReason(err)) { toast(err); throw err; }
      let saved = null;
      let failed = null;
      await confirm({
        title: 'A reason is needed for this record',
        body: err.message,
        details: [
          student ? `Student: ${student.name} (${student.usn})` : `Student: ${record.matched_student_name} (${record.matched_student_usn})`,
          `Name on the list: ${record.extracted_name || 'not read'}`,
        ],
        input: { label: 'Why is this record correct? *', required: true, requiredMessage: 'A reason is required.', validate: typedReasonProblem, placeholder: 'For example: short form of the same name; checked against the student ID card.', maxLength: 2000 },
        confirmLabel: 'Confirm record', busyLabel: 'Confirming…',
        run: async (text) => { try { saved = await api.post(path, { ...body, comment: text }); } catch (e) { failed = e; throw e; } },
      });
      if (failed) throw failed;
      return saved;
    }
  };
}
