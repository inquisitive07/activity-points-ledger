import { useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { ArrowDown, ArrowUp, ChevronsUpDown } from 'lucide-react';
import { INPUT } from './ui.jsx';

/** Semesters the backend accepts (STUDENT.current_semester is 1-8, or null when it is not recorded). */
export const SEMESTERS = [1, 2, 3, 4, 5, 6, 7, 8];
export const UNKNOWN_SEMESTER = 'Not recorded';
export const semesterLabel = (s) => (s == null ? UNKNOWN_SEMESTER : String(s));

/** Admission years offered as a filter: this year and the seven before it. */
const ADMISSION_YEARS = Array.from({ length: 8 }, (_, i) => new Date().getFullYear() - i);

/**
 * Search, semester and admission-year filters and semester sort for a student directory (GET /students). They live
 * in the URL (?q, sem, year, order), so a refresh or Back keeps them.
 * The backend does the filtering and the ordering (scoped to the caller first); this only builds the query.
 * Sorting by semester cycles ascending -> descending -> back to the default USN order. Students without a semester
 * are always listed last, and equal semesters are ordered by USN, both decided by the backend.
 */
export function useStudentFilters() {
  const [params, setParams] = useSearchParams();
  const latest = useRef(setParams);
  latest.current = setParams;
  const setParam = (k, v) => latest.current((p) => { const n = new URLSearchParams(p); if (v) n.set(k, v); else n.delete(k); return n; }, { replace: true });
  const search = params.get('q') || '';
  const semester = params.get('sem') || 'ALL';               // 'ALL' | '1'..'8' | 'UNKNOWN'
  const year = params.get('year') || '';
  const order = params.get('order') || null;                 // null (USN order) | 'asc' | 'desc'
  const [q, setQ] = useState(search);
  useEffect(() => {
    if (q.trim() === search) return undefined;
    const t = setTimeout(() => setParam('q', q.trim()), 300);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q]);

  const query = useMemo(() => ({
    q: search,
    ...(semester === 'UNKNOWN' ? { semester_unknown: 'true' } : semester !== 'ALL' ? { semester } : {}),
    ...(year ? { admission_year: year } : {}),
    ...(order ? { sort: 'semester', order } : {}),
  }), [search, semester, year, order]);

  return {
    q, setQ, search, semester, setSemester: (v) => setParam('sem', v === 'ALL' ? '' : v), year, setYear: (v) => setParam('year', v), order,
    cycleOrder: () => setParam('order', order === null ? 'asc' : order === 'asc' ? 'desc' : ''),
    query, deps: [search, semester, year, order],
    filtered: !!search || semester !== 'ALL' || !!year,
  };
}

export function AdmissionYearFilter({ value, onChange, className = 'w-full sm:w-40' }) {
  return (
    <div className={className}>
      <select className={INPUT} value={value} onChange={(e) => onChange(e.target.value)} aria-label="Admission year">
        <option value="">All admissions</option>
        {ADMISSION_YEARS.map((y) => <option key={y} value={String(y)}>Admitted {y}</option>)}
      </select>
    </div>
  );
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
