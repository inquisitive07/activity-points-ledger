import { useEffect, useMemo, useState } from 'react';
import { ArrowDown, ArrowUp, ChevronsUpDown } from 'lucide-react';
import { INPUT } from './ui.jsx';

/** Semesters the backend accepts (STUDENT.current_semester is 1-8, or null when it is not recorded). */
export const SEMESTERS = [1, 2, 3, 4, 5, 6, 7, 8];
export const UNKNOWN_SEMESTER = 'Not recorded';
export const semesterLabel = (s) => (s == null ? UNKNOWN_SEMESTER : String(s));

/**
 * Search, semester filter and semester sort for a student directory (GET /students).
 * The backend does the filtering and the ordering (scoped to the caller first); this only builds the query.
 * Sorting by semester cycles ascending -> descending -> back to the default USN order. Students without a semester
 * are always listed last, and equal semesters are ordered by USN, both decided by the backend.
 */
export function useStudentFilters() {
  const [q, setQ] = useState('');
  const [search, setSearch] = useState('');
  const [semester, setSemester] = useState('ALL');           // 'ALL' | '1'..'8' | 'UNKNOWN'
  const [order, setOrder] = useState(null);                  // null (USN order) | 'asc' | 'desc'
  useEffect(() => { const t = setTimeout(() => setSearch(q.trim()), 300); return () => clearTimeout(t); }, [q]);

  const query = useMemo(() => ({
    q: search,
    ...(semester === 'UNKNOWN' ? { semester_unknown: 'true' } : semester !== 'ALL' ? { semester } : {}),
    ...(order ? { sort: 'semester', order } : {}),
  }), [search, semester, order]);

  return {
    q, setQ, search, semester, setSemester, order,
    cycleOrder: () => setOrder((o) => (o === null ? 'asc' : o === 'asc' ? 'desc' : null)),
    query, deps: [search, semester, order],
    filtered: !!search || semester !== 'ALL',
  };
}

export function SemesterFilter({ value, onChange, className = 'w-full sm:w-40' }) {
  return (
    <div className={className}>
      <select className={INPUT} value={value} onChange={(e) => onChange(e.target.value)} aria-label="Semester">
        <option value="ALL">All semesters</option>
        {SEMESTERS.map((s) => <option key={s} value={String(s)}>Semester {s}</option>)}
        <option value="UNKNOWN">{UNKNOWN_SEMESTER}</option>
      </select>
    </div>
  );
}

/** A Table column header (see Table in ui.jsx) that sorts by semester when clicked. */
export function semesterColumn(order, onClick) {
  const Icon = order === 'asc' ? ArrowUp : order === 'desc' ? ArrowDown : ChevronsUpDown;
  const next = order === null ? 'ascending' : order === 'asc' ? 'descending' : 'the default order';
  return {
    key: 'semester',
    ariaSort: order === 'asc' ? 'ascending' : order === 'desc' ? 'descending' : 'none',
    node: (
      <button type="button" onClick={onClick} className="inline-flex items-center gap-1 font-medium hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40 rounded"
        title={`Sort by semester: next is ${next}`} aria-label={`Semester, sort: next is ${next}`}>
        Sem <Icon size={12} aria-hidden="true" />
      </button>
    ),
  };
}
