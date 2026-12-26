import { useEffect, useRef, useState } from 'react';
import { Check, ChevronLeft, ChevronRight } from 'lucide-react';
import { api } from '../../api/client.js';
import { useApi } from '../../hooks/useApi.js';
import { useToast } from '../../context/ToastContext.jsx';
import { formatPoints, statusLabel } from '../../utils/format.js';
import { Drawer } from '../Drawer.jsx';
import { StudentPicker } from '../StudentPicker.jsx';
import { Badge, BTN, DANGER_GHOST, ErrorState, GHOST, GHOST_SM, INPUT, INPUT_AUTO, Loading, ProgressBar } from '../ui.jsx';
import { Decision, editedNote, ReadDetails, ScannedRow, useReject } from './shared.jsx';
import { useAccept } from './useAccept.jsx';

const OPEN = ['VALID', 'EXCEPTION'];

/**
 * Review records one at a time beside the scanned row. The list of records is fixed when the panel opens, so deciding
 * one never shuffles the rest; the records themselves are always the latest from the backend.
 * Keys (not while typing): Y or Enter = yes, R = reject, E = edit, S or right arrow = skip, left arrow = back.
 */
export function OneByOne({ batchId, ids, reloadKey, blocked, onActed, onClose }) {
  // every record of the batch: the table behind may be filtered, and a decided record must not vanish from here
  const all = useApi(({ signal }) => api.get(`/ocr/batches/${batchId}/records`, { signal }), [batchId, reloadKey]);
  const toast = useToast();
  const accept = useAccept();
  const reject = useReject();
  const [at, setAt] = useState(0);
  const [view, setView] = useState('row');
  const [choice, setChoice] = useState(null);
  const [form, setForm] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const byId = Object.fromEntries((all.data || []).map((r) => [r.ocr_record_id, r]));
  const r = byId[ids[at]];
  const suggestions = r && !r.matched_student_usn && OPEN.includes(r.validation_status) ? r.suggested_students || [] : [];
  const picked = suggestions.find((s) => s.usn === choice) || suggestions[0];
  const decided = ids.filter((id) => byId[id] && !OPEN.includes(byId[id].validation_status)).length;
  useEffect(() => { setView('row'); setChoice(null); setForm(null); setError(''); }, [at]);
  const keys = useRef(null);
  useEffect(() => { const h = (e) => keys.current?.(e); document.addEventListener('keydown', h); return () => document.removeEventListener('keydown', h); }, []);

  const next = () => setAt((i) => Math.min(ids.length - 1, i + 1));
  const run = async (fn, advance = true) => {
    setBusy(true); setError('');
    try { const done = await fn(); if (done && advance) next(); return done; } catch (err) { setError(err.message); return null; } finally { setBusy(false); onActed(); }
  };

  if (!r) return <Drawer open onClose={onClose} size="xl" title="Review one by one">{all.error ? <ErrorState error={all.error} title="Could not load records" onRetry={all.reload} /> : <Loading label="Loading records…" />}</Drawer>;
  const isOpen = OPEN.includes(r.validation_status);
  const resolvable = r.confirm_mode !== 'BLOCKED' || (picked && r.blocking_issues.every((c) => ['UNKNOWN_USN', 'INVALID_USN', 'MISSING_USN', 'UNMATCHED_LOW_CONFIDENCE', 'NOT_MATCHED_YET', 'CONFLICTING_IDS'].includes(c)));
  const canAccept = isOpen && !form && resolvable && !blocked && (r.matched_student_usn || picked);
  const yes = () => canAccept && !busy && run(() => accept(r, r.matched_student_usn ? null : picked));
  const no = () => isOpen && !busy && reject({
    title: `Reject record #${r.ocr_record_id}?`, body: 'It will not be awarded. You can reopen it until the batch is committed.', issues: r.issues,
    run: (body) => run(() => api.post(`/ocr/records/${r.ocr_record_id}/dismiss`, body)),
  });
  const edit = () => setForm({ matched_student_usn: r.matched_student_usn || '', extracted_name: r.extracted_name || '', extracted_points: r.extracted_points == null ? '' : formatPoints(r.extracted_points) });
  const save = async (e) => {
    e.preventDefault();
    const body = {};
    const usn = form.matched_student_usn.trim().toUpperCase();
    if (usn !== (r.matched_student_usn || '')) body.matched_student_usn = usn || null;
    if (form.extracted_name.trim() !== (r.extracted_name || '')) body.extracted_name = form.extracted_name.trim();
    if (form.extracted_points.trim() !== (r.extracted_points == null ? '' : formatPoints(r.extracted_points))) body.extracted_points = form.extracted_points.trim();
    if (!Object.keys(body).length) { setForm(null); return; }
    if (await run(() => api.patch(`/ocr/records/${r.ocr_record_id}`, body), false)) { setForm(null); toast('Saved. Check the row, then confirm it.'); }
  };
  keys.current = (e) => {
    // never while typing, editing, holding a key down, or while a confirmation dialog is open on top
    if (e.defaultPrevented || e.repeat || e.metaKey || e.ctrlKey || e.altKey || form || document.querySelector('[role="alertdialog"]')) return;
    if (e.target.closest?.('input, textarea, select') || (e.key === 'Enter' && e.target.closest?.('button, a, summary'))) return;
    const act = { y: yes, Y: yes, Enter: yes, r: no, R: no, e: () => isOpen && edit(), E: () => isOpen && edit(), s: next, S: next, ArrowRight: next, ArrowLeft: () => setAt((i) => Math.max(0, i - 1)) }[e.key];
    if (act) { e.preventDefault(); act(); }
  };

  return (
    <Drawer open onClose={onClose} size="xl" title={ids.length === 1 ? `Check record #${r.ocr_record_id}` : `Review one by one · ${at + 1} of ${ids.length}`} sub={ids.length === 1 ? 'Compare it with the signed list, then decide.' : `${decided} decided, ${ids.length - decided} to go`}
      footer={(
        <div className="flex flex-wrap items-center gap-2">
          {isOpen ? (
            <>
              <button type="button" className={BTN} disabled={!canAccept || busy} onClick={yes}><Check size={16} aria-hidden="true" />{!r.matched_student_usn && picked ? `Yes, it is ${picked.matches}` : 'Yes, correct'}</button>
              <button type="button" className={GHOST} disabled={busy || !!form} onClick={edit}>Edit</button>
              <button type="button" className={DANGER_GHOST} disabled={busy} onClick={no}>Reject</button>
            </>
          ) : <button type="button" className={GHOST} disabled={busy} onClick={() => run(() => api.post(`/ocr/records/${r.ocr_record_id}/reopen`, {}), false)}>Reopen</button>}
          <div className="ml-auto flex gap-2">
            <button type="button" className={GHOST} disabled={at === 0} onClick={() => setAt(at - 1)} aria-label="Previous record"><ChevronLeft size={16} /></button>
            <button type="button" className={GHOST} disabled={at === ids.length - 1} onClick={next}>{isOpen ? 'Skip' : 'Next'}<ChevronRight size={16} aria-hidden="true" /></button>
          </div>
          <p className="hidden w-full text-xs text-mute sm:block">Keys: Y yes · E edit · R reject · S skip · ← back</p>
        </div>
      )}>
      <div className="space-y-4">
        {ids.length > 1 && <ProgressBar value={(decided / ids.length) * 100} label="Records decided" />}
        <div>
          <ScannedRow key={`${r.ocr_record_id}-${view}`} record={r} view={view} />
          <button type="button" className={`${GHOST_SM} mt-2`} onClick={() => setView(view === 'row' ? 'page' : 'row')}>{view === 'row' ? 'Show the whole page' : 'Show only the row'}</button>
        </div>

        <section className="rounded-xl border border-line p-3">
          <div className="mb-2 flex flex-wrap items-center gap-2"><Badge s={r.validation_status} /><span className="text-xs text-mute">Record #{r.ocr_record_id}</span></div>
          <ReadDetails record={r} />
          {editedNote(r) && <p className="mt-1 text-xs text-warn">{editedNote(r)}</p>}
          <Decision d={r.decision} />
        </section>

        {form ? (
          <form onSubmit={save} className="space-y-3 rounded-xl border border-primary/40 p-3">
            <div className="text-xs font-medium text-ink">Student</div>
            <StudentPicker value={form.matched_student_usn} onChange={(v) => setForm({ ...form, matched_student_usn: v })} disabled={busy} />
            <label className="block text-xs font-medium text-ink">Name on the list<input className={`${INPUT} mt-1`} maxLength={150} value={form.extracted_name} disabled={busy} onChange={(e) => setForm({ ...form, extracted_name: e.target.value })} /></label>
            <label className="block text-xs font-medium text-ink">Points<input className={`${INPUT_AUTO} mt-1 w-24`} inputMode="decimal" value={form.extracted_points} disabled={busy} onChange={(e) => setForm({ ...form, extracted_points: e.target.value })} /></label>
            <div className="flex gap-2"><button type="submit" className={BTN} disabled={busy}>Save</button><button type="button" className={GHOST} disabled={busy} onClick={() => setForm(null)}>Cancel</button></div>
          </form>
        ) : (
          <section className="grid gap-3 sm:grid-cols-2">
            <div className="rounded-xl bg-canvas/70 p-3 text-sm">
              <div className="text-xs text-mute">On the list</div>
              <div className="font-mono">{r.extracted_usn || <span className="text-mute">no ID read</span>}</div>
              <div className="break-words">{r.extracted_name || <span className="text-mute">no name read</span>}</div>
              <div>{r.extracted_points == null ? <span className="text-err">Points missing</span> : <b>{formatPoints(r.extracted_points)} points</b>}</div>
            </div>
            <div className="rounded-xl bg-canvas/70 p-3 text-sm">
              <div className="text-xs text-mute">{r.matched_student_usn ? 'Registered student' : suggestions.length ? 'Did the list mean this student?' : 'Registered student'}</div>
              {r.matched_student_usn ? (
                <><div className="font-mono">{r.matched_student_usn}</div><div className="break-words">{r.matched_student_name}</div><div className="text-xs text-mute">{r.matched_student_department}</div></>
              ) : suggestions.length ? (
                <div role="radiogroup" aria-label="Suggested students" className="mt-1 space-y-1">
                  {suggestions.map((s) => (
                    <label key={s.usn} className={`flex cursor-pointer gap-2 rounded-lg border p-2 ${picked === s ? 'border-primary/50 bg-white' : 'border-transparent hover:bg-white'}`}>
                      <input type="radio" name="suggested" className="mt-1 accent-primary" checked={picked === s} onChange={() => setChoice(s.usn)} />
                      <span className="min-w-0"><span className="block font-mono">{s.matches}</span><span className="block break-words">{s.name}</span><span className="block text-xs text-mute">{s.why}</span></span>
                    </label>
                  ))}
                </div>
              ) : <div className="text-err">No registered student matches. Edit to choose one, or reject the row.</div>}
            </div>
          </section>
        )}

        {isOpen && r.issue_details.length > 0 && (
          <ul className="space-y-1 text-xs">{r.issue_details.map((d, i) => <li key={i}><Badge s={d.code} tone={r.blocking_issues.includes(d.code) ? 'err' : 'warn'} /> <span className="break-words text-ink/80">{d.message}</span></li>)}</ul>
        )}
        {blocked && isOpen && <p className="rounded-lg bg-warn-soft p-2 text-xs text-ink">{blocked} You can still edit and reject.</p>}
        {!resolvable && isOpen && !blocked && <p className="text-xs text-err">Fix first: {r.blocking_issues.map(statusLabel).join(', ')}. Use Edit, or reject the row.</p>}
        {error && <p className="text-sm text-err" role="alert">{error}</p>}
      </div>
    </Drawer>
  );
}
