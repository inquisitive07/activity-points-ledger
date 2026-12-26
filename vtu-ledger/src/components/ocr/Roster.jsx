import { useEffect, useState } from 'react';
import { api } from '../../api/client.js';
import { useApi } from '../../hooks/useApi.js';
import { statusLabel } from '../../utils/format.js';
import { Badge, ErrorState, Field, GHOST_SM, INPUT, Loading, Pager, Stat, Table, row, usePaged } from '../ui.jsx';

// --- 5. reference-roster check (evaluation only) --------------------------------------------------------------------
//
// Compares what OCR read with the reference roster configured on the server (ROSTER_CSV_PATH). It only reports: it
// selects no student, confirms nothing and never touches the ledger. Confirming and committing stay above.

const ROSTER_CATEGORIES = ['EXACT', 'NORMALIZED', 'POSSIBLE_OCR_ERROR', 'UNKNOWN_USN', 'MISSING_USN', 'INVALID_USN', 'OTHER_COHORT'];
const ROSTER_FLAGS = ['DUPLICATE', 'NAME_MISMATCH', 'NAME_MISSING', 'DEPARTMENT_MISMATCH'];
const ROSTER_TONE = { EXACT: 'ok', NORMALIZED: 'ok', OTHER_COHORT: 'mute', POSSIBLE_OCR_ERROR: 'warn', UNKNOWN_USN: 'err', MISSING_USN: 'err', INVALID_USN: 'err' };
const ROSTER_HELP = {
  EXACT: 'The USN read is in the roster.',
  NORMALIZED: 'In the roster after removing harmless formatting (quotes, punctuation, separators).',
  POSSIBLE_OCR_ERROR: 'Not in the roster, but swapping characters OCR often confuses (O/0, I/1, S/5, B/8…) gives a roster USN. Never chosen automatically.',
  UNKNOWN_USN: 'A well-formed USN of the roster year that is not in the roster.',
  MISSING_USN: 'No USN was read on this row.',
  INVALID_USN: 'The text read is not a USN in the official format.',
  OTHER_COHORT: 'A student ID of another admission year (official 1RVyy… or RVCEyy… format): outside this roster, not an error.',
};

export function RosterCheck({ batch, reloadKey }) {
  const batchId = batch.ocr_batch_id;
  const [open, setOpen] = useState(false);
  const [program, setProgram] = useState('');
  const [view, setView] = useState('REVIEW');
  const roster = useApi(({ signal }) => api.get('/ocr/roster', { signal }), [], { enabled: open });
  const configured = !!roster.data?.configured;
  const match = useApi(({ signal }) => api.get(`/ocr/batches/${batchId}/roster-match`, { signal, query: { program_id: program } }),
    [batchId, program, reloadKey], { enabled: open && configured });

  useEffect(() => { setProgram(''); setView('REVIEW'); }, [batchId]);
  const s = match.data?.summary;
  const rows = (match.data?.rows || []).filter((r) => (view === '' ? true : view === 'REVIEW' ? r.needs_review
    : ROSTER_FLAGS.includes(view) ? r.flags.includes(view) : r.category === view));
  const rosterPaged = usePaged(rows, `${batchId}|${program}|${view}`, 50);   // before the early return: hooks order

  if (!open) {
    return (
      <div className="mt-4">
        <button type="button" className={GHOST_SM} onClick={() => setOpen(true)}>Check against reference roster</button>
      </div>
    );
  }
  const pct = (v) => (v == null ? 'not available' : `${v}%`);

  return (
    <section className="mt-6 border-t border-line pt-4" aria-label="Reference roster check">
      <div className="flex flex-wrap items-center gap-2 mb-2">
        <span className="text-sm font-semibold">Reference roster check</span>
        <span className="text-xs text-mute">Evaluation only: nothing here selects a student, confirms a record or awards points.</span>
        <button type="button" className={`${GHOST_SM} ml-auto`} onClick={() => setOpen(false)}>Hide</button>
      </div>
      {roster.error && <ErrorState error={roster.error} title="Could not load the reference roster" onRetry={roster.reload} />}
      {roster.loading && !roster.data && <Loading label="Loading roster…" />}
      {roster.data && !configured && <p className="text-sm text-mute">No reference roster is configured on the server.</p>}
      {configured && (
        <>
          <div className="flex flex-wrap gap-2 mb-3 items-end">
            <Field label="Admission year" className="w-36">
              <select className={INPUT} value={roster.data.admission_year} disabled aria-label="Admission year">
                <option value={roster.data.admission_year}>{roster.data.admission_year}</option>
              </select>
            </Field>
            <Field label="Department (PROGRAM ID)" className="min-w-[16rem] flex-1 max-w-xl">
              <select className={INPUT} value={program} onChange={(e) => setProgram(e.target.value)}>
                <option value="">All departments ({roster.data.total_students} students)</option>
                {roster.data.departments.map((d) => <option key={d.program_id} value={d.program_id}>{d.program_id} ({d.students})</option>)}
              </select>
            </Field>
            <Field label="Show" className="w-56">
              <select className={INPUT} value={view} onChange={(e) => setView(e.target.value)}>
                <option value="REVIEW">Needs review</option>
                <option value="">All rows</option>
                <optgroup label="Category">{ROSTER_CATEGORIES.map((c) => <option key={c} value={c}>{statusLabel(c)}</option>)}</optgroup>
                <optgroup label="Flag">{ROSTER_FLAGS.map((f) => <option key={f} value={f}>{statusLabel(f)}</option>)}</optgroup>
              </select>
            </Field>
          </div>
          {match.error && <ErrorState error={match.error} title="Could not check this batch" onRetry={match.reload} />}
          {match.loading && !match.data && <Loading label="Checking rows against the roster…" />}
          {s && (
            <>
              <div className="grid grid-cols-2 md:grid-cols-5 gap-3 mb-2">
                <Stat n={s.roster_students} label={program ? 'Roster students in department' : 'Roster students'} />
                <Stat n={s.matched_rows} label={`Rows matched (${s.matched_students} students)`} tone="ok" />
                <Stat n={pct(s.roster_match_rate_pct)} label={`Match rate (of ${s.eligible_rows} checkable ${match.data.admission_year} USNs)`} />
                <Stat n={pct(s.ocr_usn_extraction_coverage_pct)} label="Rows with a usable USN" />
                <Stat n={s.needs_review} label="Need review" tone={s.needs_review ? 'err' : 'ok'} />
              </div>
              <div className="flex flex-wrap gap-1 mb-2 text-xs items-center">
                {ROSTER_CATEGORIES.map((c) => <button key={c} type="button" title={ROSTER_HELP[c]} onClick={() => setView(c)}><Badge s={`${statusLabel(c)} · ${s.categories[c]}`} tone={ROSTER_TONE[c]} /></button>)}
                {ROSTER_FLAGS.map((f) => <button key={f} type="button" onClick={() => setView(f)}><Badge s={`${statusLabel(f)} · ${s.flags[f]}`} tone={s.flags[f] ? 'warn' : 'mute'} /></button>)}
              </div>
              {s.departments.length > 0 && (
                <details className="text-xs mb-2">
                  <summary className="cursor-pointer text-mute">Matched students by department</summary>
                  <ul className="mt-1">{s.departments.map((d) => <li key={d.program_id}>{d.program_id}: {d.students} student(s) in {d.rows} row(s), of {d.roster_students} in the roster</li>)}</ul>
                </details>
              )}
              <Table cols={['#', 'Page / row', 'OCR read', 'Roster result', 'Roster student', 'Candidates', 'Review status']}
                empty="No rows in this view."
                rows={rosterPaged.shown.map((r) => row(r.ocr_record_id, [
                  `#${r.ocr_record_id}`,
                  <span className="whitespace-nowrap">p{r.page_number}{r.row_number != null && ` · r${r.row_number}`}</span>,
                  <div className="min-w-[8rem]"><div className="font-mono text-xs">{r.extracted_usn || <span className="text-mute">no USN read</span>}</div><div className="text-xs">{r.extracted_name || <span className="text-mute">no name read</span>}</div></div>,
                  <div className="flex flex-col gap-1 items-start">
                    <span title={ROSTER_HELP[r.category]}><Badge s={r.category} tone={ROSTER_TONE[r.category]} /></span>
                    {r.flags.map((f) => <Badge key={f} s={f} tone="warn" />)}
                    {r.normalization.length > 0 && <span className="text-xs text-mute">{r.normalization.map(statusLabel).join(', ')}</span>}
                    {r.admission_year_read && r.category === 'OTHER_COHORT' && <span className="text-xs text-mute">Admitted {r.admission_year_read}{r.id_format === 'RVCE' ? ' · RVCE-format ID' : ''}</span>}
                  </div>,
                  r.roster_usn ? (
                    <div className="min-w-[9rem] text-xs">
                      <div className="font-mono">{r.roster_usn}</div>
                      <div>{r.roster_name} {r.name_check === 'SPACING_ONLY' && <span className="text-mute">(same name, different spacing)</span>}</div>
                      <div className="text-mute">{r.roster_program_id}</div>
                    </div>
                  ) : <span className="text-mute">—</span>,
                  r.candidates.length ? (
                    <ul className="text-xs min-w-[10rem]">{r.candidates.map((c) => (
                      <li key={c.usn}><span className="font-mono">{c.usn}</span> {c.name} <span className="text-mute">· {c.differences.map((d) => `${d.read}→${d.roster}`).join(' ')} · name {Math.round(c.name_similarity * 100)}% similar</span></li>
                    ))}</ul>
                  ) : r.duplicate_of.length ? <span className="text-xs text-mute">Also at #{r.duplicate_of.join(', #')}</span> : <span className="text-mute">—</span>,
                  <Badge s={r.validation_status} />,
                ]))} />
              <Pager paged={rosterPaged} noun="rows" />
              <p className="text-xs text-mute mt-2">
                To act on a row, use the records table above: select the student there if you have checked the signed list. Candidates and
                name similarity are suggestions only. Students missing from the roster are not necessarily OCR errors.
              </p>
            </>
          )}
        </>
      )}
    </section>
  );
}
