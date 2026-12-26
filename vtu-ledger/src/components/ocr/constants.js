import { formatDuration } from '../../utils/format.js';

export const BATCH_STATUSES = ['QUEUED', 'PROCESSING', 'REVIEW', 'COMMITTED', 'FAILED', 'DISCARDED'];
export const IN_FLIGHT = ['QUEUED', 'PROCESSING'];
export const RECORD_STATUSES = ['VALID', 'EXCEPTION', 'CONFIRMED', 'DISMISSED'];
export const OPEN = ['VALID', 'EXCEPTION'];
/** Issues that block confirmation, even with an override (backend validation.BLOCKING_ISSUES; each record also carries
 *  its own blocking_issues and confirm_mode from the backend, which decide the buttons). Colour only. */
const BLOCKING = ['CONFLICTING_IDS', 'MISSING_USN', 'INVALID_USN', 'UNKNOWN_USN', 'UNMATCHED_LOW_CONFIDENCE', 'NOT_MATCHED_YET', 'MISSING_POINTS', 'INVALID_POINTS', 'DUPLICATE_ROW', 'POSSIBLE_DUPLICATE_AWARD', 'OTHER'];
export const issueTone = (code) => (BLOCKING.includes(code) ? 'err' : 'warn');
/** What the Dean must do for each blocking issue (vtu-backend app/ocr/validation.py BLOCKING_ISSUES). */
export const RESOLVE = {
  CONFLICTING_IDS: 'the two IDs are different students: select the right one (Edit)', MISSING_USN: 'select the student (Edit)', INVALID_USN: 'select the student (Edit)', UNKNOWN_USN: 'select a registered student (Edit) or reject',
  UNMATCHED_LOW_CONFIDENCE: 'select the student (Edit)', NOT_MATCHED_YET: 're-check the list or select the student', MISSING_POINTS: 'enter the points (Edit)', INVALID_POINTS: 'correct the points (Edit)',
  DUPLICATE_ROW: 'reject or correct the other row of this student', POSSIBLE_DUPLICATE_AWARD: 'the student already has an award: reject, or use a correction request',
  OTHER: 'edit or reject the record',
};
// Why a record needs attention, grouped as the backend groups them (app/ocr/validation.py REASON_GROUPS).
export const REASONS = [
  { key: 'NOT_REGISTERED', label: 'Not a registered student', codes: ['UNKNOWN_USN'], help: 'The USN is well formed but no student record has it. Only registered students can be awarded.' },
  { key: 'NOT_MATCHED_YET', label: 'Registered, not matched yet', codes: ['NOT_MATCHED_YET'], help: 'The student was added after this list was read. Re-check the list to match them.' },
  { key: 'INVALID_USN', label: 'Invalid USN format', codes: ['INVALID_USN'], help: 'The text read is not a USN in an approved format.' },
  { key: 'MISSING_USN', label: 'Missing USN', codes: ['MISSING_USN'], help: 'No USN was read on this row.' },
  { key: 'LOW_CONFIDENCE', label: 'Low OCR confidence', codes: ['LOW_CONFIDENCE', 'UNMATCHED_LOW_CONFIDENCE'], help: 'OCR was unsure of this row; a low-confidence USN is never matched automatically.' },
  { key: 'NAME_MISMATCH', label: 'Name mismatch', codes: ['NAME_MISMATCH'], help: 'The name on the list differs from the student record.' },
  { key: 'INVALID_POINTS', label: 'Invalid points', codes: ['INVALID_POINTS'] },
  { key: 'MISSING_POINTS', label: 'Missing points', codes: ['MISSING_POINTS'] },
  { key: 'DUPLICATE', label: 'Duplicate participant', codes: ['DUPLICATE_ROW'], help: 'The same student appears more than once in this list.' },
  { key: 'OTHER', label: 'Other validation errors', codes: [], help: 'Row structure, student status, an existing award, a different selected student, or other problems.' },
];
export const reasonOf = (code) => (REASONS.find((g) => g.codes.includes(code)) || REASONS[REASONS.length - 1]).key;

export const batchElapsed = (b, now) => formatDuration((b.completed_at ? Date.parse(b.completed_at) : now) - Date.parse(b.started_at));
