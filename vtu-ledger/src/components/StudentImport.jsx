import { useEffect, useState } from 'react';
import { useToast } from '../context/ToastContext.jsx';
import { useConfirm } from '../context/ConfirmContext.jsx';
import { api } from '../api/client.js';
import { Card, Badge, Table, row, Stat, Pager, usePaged, Notice, BTN, GHOST, INPUT_AUTO, StudentIds } from './ui.jsx';

/** Row outcomes from the backend (student_import.ACTIONS). Only NEW rows are imported; nothing existing is changed. */
const ACTIONS = [
  ['NEW', 'Ready to import', 'ok'],
  ['EXISTING_SAME', 'Already registered', 'mute'],
  ['EXISTING_DIFFERENT', 'Registered with different details (not changed)', 'warn'],
  ['DUPLICATE', 'Repeated row (skipped)', 'mute'],
  ['CONFLICT', 'Conflicting rows for one USN', 'err'],
  ['INVALID', 'Invalid or missing values', 'err'],
  ['EMAIL_IN_USE', 'Email conflict', 'err'],
  ['UNVERIFIED', 'Department mapping not approved', 'err'],
  ['UNMAPPED', 'No department mapping', 'err'],
];
const ACTION = Object.fromEntries(ACTIONS.map(([k, label, tone]) => [k, { label, tone }]));
const PROGRAM = {
  VERIFIED: ['Approved', 'ok'], UNVERIFIED: ['Not approved', 'err'], NO_DEPARTMENT: ['No department', 'err'],
  CONFLICT: ['Conflict', 'err'], NOT_IN_MAPPING: ['Not in mapping', 'err'],
};
const STAT_TONE = { ok: 'ok', err: 'err', warn: undefined, mute: undefined };
const COLUMNS = 'usn, name, program_id, admission_year, email, entry_type, student_status';

function Step({ n, title, active, done }) {
  return (
    <li className={`flex items-center gap-2 text-xs ${active ? 'font-semibold text-primary-dark' : done ? 'text-ok' : 'text-mute'}`} aria-current={active ? 'step' : undefined}>
      <span className={`inline-flex h-6 w-6 items-center justify-center rounded-full text-[11px] ring-1 ring-inset ${active ? 'bg-primary text-white ring-primary' : done ? 'bg-ok-soft ring-ok/30' : 'bg-white ring-line'}`}>{n}</span>{title}
    </li>
  );
}

/**
 * Dean-only bulk import: select CSV -> preview (writes nothing) -> resolve -> confirm -> results.
 * The confirmation sends the same file with the preview's file_sha256 and preview_digest, so the backend imports
 * exactly what was shown or refuses. `mappingVersion` changes when a mapping is approved or revoked: any preview is
 * then out of date and is cleared.
 */
export default function StudentImport({ onImported, mappingVersion }) {
  const toast = useToast();
  const confirm = useConfirm();
  const [file, setFile] = useState(null);
  const [inputKey, setInputKey] = useState(0);
  const [preview, setPreview] = useState(null);
  const [result, setResult] = useState(null);
  const [show, setShow] = useState('PROBLEMS');
  const [acknowledged, setAcknowledged] = useState(false);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');

  useEffect(() => { setPreview(null); setAcknowledged(false); }, [mappingVersion]);

  const choose = (f) => { setFile(f); setPreview(null); setResult(null); setError(''); setAcknowledged(false); };
  const reset = () => { choose(null); setInputKey((k) => k + 1); };

  const runPreview = async () => {
    setBusy('preview'); setError(''); setAcknowledged(false); setResult(null);
    try {
      const p = await api.upload('/students/import/preview', { file });
      setPreview(p);
      setShow(p.counts.total_rows - p.counts.NEW ? 'PROBLEMS' : 'ALL');
    } catch (err) { setPreview(null); setError(err.message || String(err)); }
    setBusy('');
  };

  const c = preview?.counts;
  const needsAck = c ? c.needs_acknowledgment > 0 : false;
  const canImport = !!c && c.ready > 0 && (!needsAck || acknowledged) && !busy;

  const runCommit = async () => {
    const depts = preview.departments_to_create.map((d) => `${d.department_code} (${d.department_name})`).join(', ');
    await confirm({
      title: `Import ${c.ready} new student record(s)?`,
      body: 'Existing students are not changed, no login accounts are created and no points are awarded. The backend checks the file again and imports everything or nothing; the import is recorded in the audit log.',
      details: [...(depts ? [`New department(s) created: ${depts}`] : []), ...(needsAck ? [`${c.needs_acknowledgment} row(s) will not be imported, as listed in the preview.`] : [])],
      confirmLabel: `Import ${c.ready} student(s)`,
      run: async () => {
        setBusy('commit'); setError('');
        try {
          const out = await api.upload('/students/import/commit', {
            file, file_sha256: preview.file_sha256, preview_digest: preview.preview_digest,
            acknowledge_excluded: needsAck && acknowledged ? 'true' : 'false',
          });
          setResult(out);                               // shown only after the backend confirmed the transaction
          setPreview(null); setFile(null); setInputKey((k) => k + 1);
          toast(`${out.students_created} student record(s) imported (import #${out.import_id}).`);
          onImported();
        } catch (err) { setError(err.message || String(err)); }
        setBusy('');
      },
    });
  };

  const rows = (preview?.rows || []).filter((r) => (show === 'ALL' ? true : show === 'PROBLEMS' ? r.action !== 'NEW' : r.action === show));
  const paged = usePaged(rows, `${preview?.file_sha256}|${show}`);
  const stage = result ? 5 : preview ? (needsAck && !acknowledged ? 3 : 4) : file ? 2 : 1;

  return (
    <Card title="Import students (CSV)">
      <ol className="mb-4 flex flex-wrap gap-x-5 gap-y-2">
        {['Select CSV', 'Preview', 'Resolve issues', 'Confirm', 'Results'].map((t, i) => <Step key={t} n={i + 1} title={t} active={stage === i + 1} done={stage > i + 1} />)}
      </ol>
      <p className="mb-4 text-sm text-mute">
        Required columns: <span className="font-mono">{COLUMNS}</span>; optional <span className="font-mono">current_semester</span> (1–8) and <span className="font-mono">admission_number</span>. A student without a USN yet is registered under the admission number.
        Every value must come from the file: email must be the student's authorized college email, entry type REGULAR or LATERAL,
        status ACTIVE, GRADUATED, INACTIVE or ARCHIVED. USNs must be in the approved format. A PROGRAM ID is imported only when its
        department mapping is approved above. Previewing writes nothing.
      </p>
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <input key={inputKey} type="file" accept=".csv,text/csv" className={`${INPUT_AUTO} w-full py-1.5 sm:w-80`} aria-label="Student CSV"
          onChange={(e) => choose(e.target.files?.[0] || null)} />
        <button type="button" className={GHOST} disabled={!file || !!busy} onClick={runPreview}>{busy === 'preview' ? 'Checking…' : preview ? 'Preview again' : 'Preview'}</button>
        {(file || preview || result) && <button type="button" className={GHOST} disabled={!!busy} onClick={reset}>Clear</button>}
      </div>
      {error && <Notice tone="err" className="mb-4">{error}</Notice>}

      {result && (
        <div className="mb-4 rounded-xl border border-ok/30 bg-ok-soft/40 p-4" role="status">
          <div className="mb-3 font-semibold text-ok">Import #{result.import_id} committed</div>
          <div className="mb-3 flex flex-wrap gap-3">
            <Stat n={result.students_created} label="Students created" tone="ok" />
            <Stat n={result.existing_skipped} label="Existing students skipped" />
            <Stat n={result.duplicates_skipped} label="Repeated rows skipped" />
            <Stat n={result.rows_rejected} label="Rows rejected" tone={result.rows_rejected ? 'err' : undefined} />
          </div>
          <p className="text-xs text-mute">
            Created by department: {Object.entries(result.students_created_by_department).map(([d, n]) => `${d} ${n}`).join(', ') || 'none'}.
            {result.departments_created.length > 0 && ` New departments: ${result.departments_created.join(', ')}.`}
            {' '}Recorded in the audit log as {result.audit_action} #{result.import_id} (file SHA-256 {result.file_sha256.slice(0, 12)}…). No login accounts were created and no points were awarded.
          </p>
        </div>
      )}

      {preview && (
        <>
          <div className="mb-4 flex flex-wrap gap-3">
            <Stat n={c.total_rows} label="Rows in file" />
            <Stat n={c.ready} label="Ready to import" tone="ok" />
            {ACTIONS.filter(([k]) => k !== 'NEW' && c[k]).map(([k, label, tone]) => <Stat key={k} n={c[k]} label={label} tone={STAT_TONE[tone]} />)}
            {c.rows_with_warnings > 0 && <Stat n={c.rows_with_warnings} label="Ready rows with a warning" />}
          </div>

          <h4 className="mb-2 text-sm font-semibold text-ink">PROGRAM IDs in this file</h4>
          <Table cols={['PROGRAM ID', 'Rows', 'Department', 'Mapping']}
            rows={preview.programs.map((p) => {
              const [label, tone] = PROGRAM[p.status] || [p.status, 'err'];
              return row(p.program_id, [
                p.program_id, p.rows,
                p.department_code ? <span><span className="font-mono">{p.department_code}</span>{p.department_name ? ` · ${p.department_name}` : ''}{p.creates_department && <span className="text-xs text-err"> (will be created)</span>}</span> : <span className="text-mute">none</span>,
                <Badge s={label} tone={tone} />,
              ]);
            })} />
          {(c.unverified_programs > 0 || c.unmapped_programs > 0) && (
            <p className="text-xs text-err mt-1">
              {c.unverified_programs > 0 && `${c.unverified_programs} PROGRAM ID(s) await mapping approval. `}
              {c.unmapped_programs > 0 && `${c.unmapped_programs} PROGRAM ID(s) have no usable mapping. `}
              Their rows are not imported. Approving a mapping clears this preview; preview the file again afterwards.
            </p>
          )}

          <div className="flex flex-wrap gap-2 items-center mt-3 mb-2">
            <h4 className="text-sm font-semibold">Rows</h4>
            <select className={`${INPUT_AUTO} w-full sm:w-72`} value={show} onChange={(e) => setShow(e.target.value)} aria-label="Show rows">
              <option value="PROBLEMS">Everything not imported</option>
              <option value="ALL">All rows</option>
              {ACTIONS.map(([k, label]) => <option key={k} value={k}>{label} ({c[k] || 0})</option>)}
            </select>
          </div>
          <Table cols={['Line', 'USN', 'Name', { label: 'Email', className: 'hidden lg:table-cell' }, { label: 'PROGRAM ID', className: 'hidden xl:table-cell' }, { label: 'Dept', className: 'hidden md:table-cell' }, { label: 'Entry / status / sem.', className: 'hidden lg:table-cell' }, 'Outcome']}
            empty="No rows to show."
            rows={paged.shown.map((r) => row(r.line, [
              r.line, r.usn ? <StudentIds s={r} className="text-xs" /> : '–', r.name, <span className="text-xs">{r.email}</span>,
              <span className="text-xs">{r.program_id}</span>, r.department_code || '–',
              <span className="text-xs">{[r.entry_type, r.student_status, r.current_semester].filter(Boolean).join(' / ')}</span>,
              <div className="min-w-[12rem]">
                <Badge s={ACTION[r.action]?.label || r.action} tone={ACTION[r.action]?.tone} />
                {r.problems.map((p, i) => <div key={`p${i}`} className="text-xs text-err mt-0.5">{p.message}</div>)}
                {r.warnings.map((p, i) => <div key={`w${i}`} className="text-xs text-mute mt-0.5">{p.message}</div>)}
              </div>,
            ]))} />
          <Pager paged={paged} noun="rows" />

          <div className="border-t border-line mt-3 pt-3 flex flex-wrap gap-3 items-center">
            {needsAck && (
              <label className="flex items-start gap-2 text-sm max-w-xl">
                <input type="checkbox" className="mt-1" checked={acknowledged} onChange={(e) => setAcknowledged(e.target.checked)} />
                <span>I have reviewed the {c.needs_acknowledgment} row(s) that will not be imported and want to import only the {c.ready} ready row(s). Rejected rows can be fixed and imported later.</span>
              </label>
            )}
            <button type="button" className={BTN} disabled={!canImport} onClick={runCommit}>
              {busy === 'commit' ? 'Importing…' : `Import ${c.ready} student(s)`}
            </button>
            {c.ready === 0 && <span className="text-xs text-mute">No row is ready to import.</span>}
          </div>
        </>
      )}
    </Card>
  );
}
