/**
 * Shared design system: buttons, form controls, page and card layout, status badges, tables, stats, notices,
 * loading / empty / error states, file attachments and pagination. Colours come only from the tokens in index.css.
 */
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { AlertTriangle, CheckCircle2, ChevronLeft, ChevronRight, Inbox, Info, Loader2, Paperclip, Search, Upload, X, XCircle } from 'lucide-react';
import { APP_NAME } from '../brand.js';
import { formatBytes, statusLabel } from '../utils/format.js';

// --- buttons and controls ------------------------------------------------------------------------------------------

const BASE = 'inline-flex items-center justify-center gap-1.5 rounded-lg font-medium whitespace-nowrap transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40 focus-visible:ring-offset-1 disabled:cursor-not-allowed disabled:opacity-50';
/** Primary action (one per area). */
export const BTN = `${BASE} h-9 px-3.5 text-sm bg-primary text-white shadow-sm hover:bg-primary-dark`;
/** Secondary action. */
export const GHOST = `${BASE} h-9 px-3.5 text-sm border border-line bg-white text-ink hover:bg-canvas`;
/** Destructive or final negative action (reject, archive). */
export const DANGER = `${BASE} h-9 px-3.5 text-sm bg-err text-white shadow-sm hover:bg-primary-dark`;
export const DANGER_GHOST = `${BASE} h-9 px-3.5 text-sm border border-err/30 bg-white text-err hover:bg-err-soft`;
/** Compact variants for table rows. */
export const BTN_SM = `${BASE} h-8 px-2.5 text-xs bg-primary text-white hover:bg-primary-dark`;
export const GHOST_SM = `${BASE} h-8 px-2.5 text-xs border border-line bg-white text-ink hover:bg-canvas`;
/** Square icon button; always give it an aria-label. */
export const ICON_BTN = `${BASE} h-9 w-9 text-mute hover:bg-canvas hover:text-ink`;
export const LINK = 'font-medium text-primary underline-offset-2 hover:text-primary-dark hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40 rounded';
const CONTROL = 'block rounded-lg border border-line bg-white px-3 py-2 text-sm text-ink placeholder:text-mute/70 focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/20 disabled:bg-canvas disabled:text-mute aria-[invalid=true]:border-err';
/** Text input, select or textarea filling its container. */
export const INPUT = `${CONTROL} w-full`;
/** Same control at its natural width (give it a width class). */
export const INPUT_AUTO = CONTROL;
/** Row class for the selected row of a table. */
export const SELECTED = 'bg-primary-tint/70';

// --- status badges ---------------------------------------------------------------------------------------------------

const TONE = {
  ok: 'bg-ok-soft text-ok ring-ok/20',
  warn: 'bg-warn-soft text-warn ring-warn/25',
  err: 'bg-err-soft text-err ring-err/20',
  info: 'bg-gray-100 text-gray-700 ring-gray-300/70',
  mute: 'bg-gray-50 text-mute ring-gray-200',
  brand: 'bg-primary-tint text-primary-dark ring-primary/20',
};
const TEXT_TONE = { ok: 'text-ok', warn: 'text-warn', err: 'text-err', brand: 'text-primary', info: 'text-ink', mute: 'text-mute' };

/**
 * Badge tone for every backend status value (app/models.py enums). The same value means the same thing in every
 * domain where it appears (e.g. ACTIVE for students, accounts, documents and ledger rows), so one map serves all.
 * Every badge shows a readable label: colour is never the only signal.
 */
export const STATUS_TONE = {
  // ledger rows
  ACTIVE: 'ok', SUPERSEDED: 'mute', REVOKED: 'err',
  // point requests
  PENDING_CLUB: 'warn', PENDING_DEAN: 'info', APPROVED: 'ok', REJECTED: 'err', RESOLVED: 'ok', WITHDRAWN: 'mute',
  CORRECTION: 'info',
  // events
  DRAFT: 'mute', PUBLISHED: 'brand', COMPLETED: 'ok', CLOSED: 'mute',
  // documents
  ARCHIVED: 'mute', DELETED: 'err',
  // OCR batches and records
  QUEUED: 'mute', PROCESSING: 'info', REVIEW: 'warn', COMMITTED: 'ok', FAILED: 'err', DISCARDED: 'mute',
  VALID: 'ok', EXCEPTION: 'err', CONFIRMED: 'ok', DISMISSED: 'mute',
  // students and accounts
  GRADUATED: 'info', INACTIVE: 'warn', DISABLED: 'err',
};

/** Status pill. `s` is a backend value ('PENDING_CLUB') or display text; the label is readable either way. */
export const Badge = ({ s, tone, dot = true }) => (
  <span className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${TONE[tone || STATUS_TONE[s] || 'mute']}`}>
    {dot && <span className="h-1.5 w-1.5 rounded-full bg-current opacity-75" aria-hidden="true" />}
    {statusLabel(s)}
  </span>
);

// --- page structure --------------------------------------------------------------------------------------------------

/** Page header (title, one-line description, actions) over the page content. Also sets the document title. */
export function Page({ title, sub, actions, children }) {
  useEffect(() => { document.title = `${title} · ${APP_NAME}`; }, [title]);
  return (
    <div className="mx-auto w-full max-w-7xl px-4 py-6 md:px-6 lg:px-8">
      <header className="mb-6 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-xl font-semibold tracking-tight text-ink">{title}</h1>
          {sub && <p className="mt-1 max-w-3xl text-sm text-mute">{sub}</p>}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </header>
      <div className="space-y-6">{children}</div>
    </div>
  );
}

/** A white panel with an optional header (title, short description, actions). `flush` removes the body padding. */
export function Card({ title, sub, actions, children, className = '', flush = false }) {
  return (
    <section className={`min-w-0 rounded-xl border border-line bg-white ${className}`}>
      {(title || actions) && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-3 sm:px-5">
          <div className="min-w-0">
            {title && <h2 className="text-sm font-semibold text-ink">{title}</h2>}
            {sub && <p className="mt-0.5 text-xs text-mute">{sub}</p>}
          </div>
          {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
        </div>
      )}
      <div className={flush ? '' : 'p-4 sm:p-5'}>{children}</div>
    </section>
  );
}

/** Labelled form control. The label wraps the control, so it is its accessible name. */
export const Field = ({ label, children, className = '', hint, error }) => (
  <label className={`block min-w-0 ${className}`}>
    <span className="block text-xs font-medium text-ink/80">{label}</span>
    <div className="mt-1.5">{children}</div>
    {hint && <span className="mt-1 block text-xs text-mute">{hint}</span>}
    {error && <span className="mt-1 block text-xs text-err" role="alert">{error}</span>}
  </label>
);

/** Filter row above a list. */
export const FilterBar = ({ children, className = '' }) => (
  <div className={`flex flex-wrap items-end gap-3 ${className}`}>{children}</div>
);

/** Search box with an icon. */
export const SearchInput = ({ value, onChange, placeholder = 'Search…', label = 'Search', className = 'w-full sm:w-72' }) => (
  <div className={`relative ${className}`}>
    <Search size={16} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-mute" aria-hidden="true" />
    <input type="search" className={`${INPUT} pl-9`} placeholder={placeholder} aria-label={label} value={value} onChange={(e) => onChange(e.target.value)} />
  </div>
);

/** Label / value pairs (profile and detail panels). Falsy items are skipped. */
export const DetailList = ({ items, className = 'sm:grid-cols-2' }) => (
  <dl className={`grid grid-cols-1 gap-x-6 gap-y-3 ${className}`}>
    {items.filter(Boolean).map(([k, v]) => (
      <div key={k} className="min-w-0">
        <dt className="text-xs text-mute">{k}</dt>
        <dd className="mt-0.5 break-words text-sm text-ink">{v}</dd>
      </div>
    ))}
  </dl>
);

/** Horizontal progress bar (display only; the numbers it shows come from the backend). */
export const ProgressBar = ({ value, label, tone = 'brand', className = '' }) => (
  <div className={`h-2 overflow-hidden rounded-full bg-gray-100 ${className}`} role="progressbar" aria-label={label}
    aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(value)}>
    <div className={`h-full rounded-full ${tone === 'ok' ? 'bg-ok' : 'bg-primary'}`} style={{ width: `${Math.max(0, Math.min(100, value))}%` }} />
  </div>
);

/** A student's ID(s): the USN and, when it is a different one, the admission number. */
export const StudentIds = ({ s, className = 'text-xs text-mute' }) => (
  <div className={`font-mono ${className}`}>{s.usn}{s.admission_number && s.admission_number !== s.usn && <span className="block text-[11px] opacity-80" title="Admission number">{s.admission_number}</span>}</div>
);

// --- numbers ---------------------------------------------------------------------------------------------------------

/**
 * A group of key figures in one panel. items: [{ label, value, hint, tone, to }]; `to` makes a figure a link.
 * `cols` must divide the item count at every breakpoint (e.g. 4 items: 'grid-cols-2 lg:grid-cols-4').
 */
export function StatGroup({ items, cols = 'grid-cols-2 lg:grid-cols-4' }) {
  return (
    <div className={`grid gap-px overflow-hidden rounded-xl border border-line bg-line ${cols}`}>
      {items.map((it) => {
        const body = (
          <>
            <div className="text-xs font-medium text-mute">{it.label}</div>
            <div className={`mt-1 text-2xl font-semibold tabular-nums tracking-tight ${TEXT_TONE[it.tone] || 'text-ink'}`}>{it.value}</div>
            {it.hint && <div className="mt-0.5 text-xs text-mute">{it.hint}</div>}
          </>
        );
        return it.to
          ? <Link key={it.label} to={it.to} className="block bg-white p-4 transition-colors hover:bg-primary-tint/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary/40">{body}</Link>
          : <div key={it.label} className="bg-white p-4">{body}</div>;
      })}
    </div>
  );
}

/** A single figure (use StatGroup for several). `tone` is ok | warn | err | brand. */
export const Stat = ({ n, label, tone }) => (
  <div className="rounded-xl border border-line bg-white p-3">
    <div className={`text-xl font-semibold tabular-nums ${TEXT_TONE[tone] || 'text-ink'}`}>{n}</div>
    <div className="text-xs text-mute">{label}</div>
  </div>
);

// --- feedback states -------------------------------------------------------------------------------------------------

/** Placeholder while loading: grey rows about the size of a list, so the page does not jump when the data arrives. */
export const Loading = ({ label = 'Loading…', compact = false, spinner = compact }) => (!spinner ? (
  <div role="status" className="space-y-3 py-2">
    <span className="sr-only">{label}</span>
    {[92, 78, 85, 70, 88, 74].map((w, i) => (
      <div key={i} className="flex animate-pulse gap-4 motion-reduce:animate-none" aria-hidden="true">
        <div className="h-9 w-1/4 rounded bg-gray-100" /><div className="h-9 flex-1"><div className="h-9 rounded bg-gray-100" style={{ width: `${w}%` }} /></div>
      </div>
    ))}
  </div>
) : (
  <div role="status" className={`flex items-center justify-center gap-2 text-sm text-mute ${compact ? 'py-3' : 'py-10'}`}>
    <Loader2 size={16} className="animate-spin text-primary" aria-hidden="true" /> {label}
  </div>
));

/** Inline error panel for a failed load; shows the backend's message and an optional retry. */
export const ErrorState = ({ error, title = 'Could not load this page', onRetry }) => (
  <div role="alert" className="mb-4 flex items-start gap-3 rounded-xl border border-err/20 bg-err-soft/70 p-4">
    <AlertTriangle size={18} className="mt-0.5 shrink-0 text-err" aria-hidden="true" />
    <div className="min-w-0 flex-1">
      <div className="text-sm font-medium text-err">{title}</div>
      <div className="break-words text-sm text-ink/80">{error?.message || String(error)}</div>
    </div>
    {onRetry && <button type="button" className={GHOST_SM} onClick={onRetry}>Retry</button>}
  </div>
);

export const EmptyState = ({ icon: Icon = Inbox, title, children, action }) => (
  <div className="flex flex-col items-center px-4 py-10 text-center">
    <span className="mb-3 flex h-10 w-10 items-center justify-center rounded-full bg-canvas text-mute"><Icon size={18} aria-hidden="true" /></span>
    <div className="text-sm font-medium text-ink">{title}</div>
    {children && <div className="mt-1 max-w-sm text-sm text-mute">{children}</div>}
    {action && <div className="mt-4">{action}</div>}
  </div>
);

const NOTICE = {
  info: ['border-line bg-white', Info, 'text-mute'],
  brand: ['border-primary/15 bg-primary-tint', Info, 'text-primary'],
  ok: ['border-ok/20 bg-ok-soft', CheckCircle2, 'text-ok'],
  warn: ['border-warn/25 bg-warn-soft', AlertTriangle, 'text-warn'],
  err: ['border-err/20 bg-err-soft', XCircle, 'text-err'],
};
/** Inline message banner. */
export function Notice({ tone = 'info', title, children, onDismiss, role, className = '' }) {
  const [box, Icon, iconTone] = NOTICE[tone] || NOTICE.info;
  return (
    <div role={role || (tone === 'err' || tone === 'warn' ? 'alert' : 'status')} className={`flex items-start gap-3 rounded-xl border px-4 py-3 text-sm ${box} ${className}`}>
      <Icon size={18} className={`mt-0.5 shrink-0 ${iconTone}`} aria-hidden="true" />
      <div className="min-w-0 flex-1 text-ink/90">
        {title && <div className="font-medium text-ink">{title}</div>}
        {children}
      </div>
      {onDismiss && <button type="button" className="-m-1 rounded p-1 text-mute hover:text-ink" onClick={onDismiss} aria-label="Dismiss"><X size={16} /></button>}
    </div>
  );
}

// --- tables ----------------------------------------------------------------------------------------------------------

const colKey = (c, i) => (typeof c === 'string' ? c : c.key || c.label || i);
const colLabel = (c) => (typeof c === 'string' ? c : c.node ?? c.label);
const colClass = (c) => (typeof c === 'object' && c?.className) || '';

/**
 * Data table with controlled horizontal scrolling. A column is a label, or { label | node, key, className, ariaSort };
 * a column's className (e.g. 'hidden md:table-cell') applies to its header and cells, to drop columns on small screens.
 */
export const Table = ({ cols, rows, empty = 'Nothing here yet.', caption }) => (
  <div className="relative max-h-[80vh] overflow-auto">  {/* a long table scrolls here, under its fixed header row; relative: clips sr-only labels too, else they widen the page */}
    <table className="w-full text-sm">
      {caption && <caption className="sr-only">{caption}</caption>}
      <thead>
        <tr className="border-b border-line">
          {cols.map((c, i) => (
            <th key={colKey(c, i)} scope="col" aria-sort={typeof c === 'string' ? undefined : c.ariaSort}
              className={`sticky top-0 z-10 whitespace-nowrap bg-white px-3 py-2.5 text-left shadow-[inset_0_-1px_0] shadow-line text-xs font-medium uppercase tracking-wide text-mute ${colClass(c)}`}>{colLabel(c)}</th>
          ))}
        </tr>
      </thead>
      <tbody className="divide-y divide-line">
        {rows.length ? rows.map((r) => (
          <tr key={r.key} className={`transition-colors hover:bg-canvas/70 ${r.cls || ''}`}>
            {r.cells.map((c, i) => <td key={i} className={`px-3 py-3 align-top ${colClass(cols[i])}`}>{c}</td>)}
          </tr>
        )) : <tr><td colSpan={cols.length} className="px-3 py-10 text-center text-sm text-mute">{empty}</td></tr>}
      </tbody>
    </table>
  </div>
);
export const row = (key, cells, cls) => ({ key, cells, cls });

// --- files -----------------------------------------------------------------------------------------------------------

/**
 * Files to upload with a request or award. Each file gets a backend document type; the event is set by the caller
 * (shown as `eventLabel`), never chosen per file. There is no "purpose": a document becomes evidence by being linked.
 * files: [{ key, file, documentType, problem }]   (problem: client-side check result, or null)
 */
export function FileAttachments({ files, setFiles, types, eventLabel, accept, check, defaultType, disabled, label = 'Choose files' }) {
  const add = (e) => {
    const next = [...e.target.files].map((file, i) => ({
      key: `${Date.now()}-${i}-${file.name}`, file, documentType: defaultType(file), problem: check(file),
    }));
    setFiles([...files, ...next]); e.target.value = '';
  };
  const patch = (key, p) => setFiles(files.map((f) => (f.key === key ? { ...f, ...p } : f)));
  return (
    <div className="space-y-2">
      <label className={`flex items-center justify-center gap-2 rounded-lg border border-dashed border-line bg-canvas/50 px-4 py-4 text-sm text-mute focus-within:ring-2 focus-within:ring-primary/30 ${disabled ? 'opacity-60' : 'cursor-pointer hover:border-primary/40 hover:bg-primary-tint/40'}`}>
        <Upload size={16} aria-hidden="true" />
        <span><span className="font-medium text-primary">{label}</span> · PDF, JPEG or PNG, up to 10 MB each</span>
        <input type="file" multiple accept={accept} onChange={add} disabled={disabled} className="sr-only" />
      </label>
      {files.map((f) => (
        <div key={f.key} className={`flex flex-wrap items-end gap-3 rounded-lg border px-3 py-2 ${f.problem ? 'border-err/30 bg-err-soft/50' : 'border-line bg-white'}`}>
          <div className="min-w-0 flex-1 text-sm">
            <div className="flex items-center gap-1.5 truncate font-medium"><Paperclip size={14} className="shrink-0 text-mute" aria-hidden="true" />{f.file.name}</div>
            <div className="text-xs text-mute">{formatBytes(f.file.size)}{eventLabel ? ` · tagged to ${eventLabel}` : ''}</div>
            {f.problem && <div className="text-xs text-err" role="alert">{f.problem}</div>}
          </div>
          <Field label="Document type" className="w-44">
            <select className={INPUT} value={f.documentType} disabled={disabled} onChange={(e) => patch(f.key, { documentType: e.target.value })}>
              {types.map((t) => <option key={t} value={t}>{statusLabel(t)}</option>)}
            </select>
          </Field>
          <button type="button" className={ICON_BTN} disabled={disabled} aria-label={`Remove ${f.file.name}`} onClick={() => setFiles(files.filter((x) => x.key !== f.key))}><X size={16} /></button>
        </div>
      ))}
    </div>
  );
}

/** Per-file outcome of uploadAndAttach(): which files failed, at which step, and why. */
export function AttachmentResults({ results, onRetry, onDismiss, retrying, okText = 'attached', noun = 'attachment(s)' }) {
  const failed = results.filter((r) => !r.ok);
  if (!failed.length) return null;
  return (
    <Notice tone="err" title={`${failed.length} of ${results.length} ${noun} failed`} className="mt-3">
      <ul className="mb-2 mt-1 space-y-1">
        {results.map((r) => (
          <li key={r.item.key} className="flex gap-2">
            <span className={r.ok ? 'text-ok' : 'text-err'} aria-hidden="true">{r.ok ? '✓' : '✗'}</span>
            <span className="min-w-0 break-words">
              <b>{r.item.file.name}</b>{' '}
              {r.ok ? okText
                : r.stage === 'upload' ? `not uploaded: ${r.error.message}`
                : `uploaded to your vault (document #${r.documentId}) but not attached: ${r.error.message}`}
            </span>
          </li>
        ))}
      </ul>
      <div className="flex flex-wrap gap-2">
        {onRetry && <button type="button" className={BTN_SM} disabled={retrying} onClick={onRetry}>{retrying ? 'Retrying…' : 'Retry failed files'}</button>}
        {onDismiss && <button type="button" className={GHOST_SM} disabled={retrying} onClick={onDismiss}>Dismiss</button>}
      </div>
    </Notice>
  );
}

// --- pagination ------------------------------------------------------------------------------------------------------

export const PAGE_SIZES = [25, 50, 100, 200];

/**
 * Client-side paging of a list the page already holds. `resetKey` is anything that identifies the current filters:
 * when it changes, paging returns to the first page. The page is also clamped when the list shrinks.
 */
export function usePaged(items, resetKey, initialSize = 50) {
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(initialSize);
  useEffect(() => { setPage(1); }, [resetKey, size]);
  const total = items.length;
  const pages = Math.max(1, Math.ceil(total / size));
  const current = Math.min(page, pages);
  const start = (current - 1) * size;
  return { shown: items.slice(start, start + size), total, page: current, pages, size, setSize, setPage, start };
}

const PAGE_BTN = `${BASE} h-8 w-8 border border-line bg-white text-ink hover:bg-canvas`;

/** Paging controls for usePaged; hidden when everything fits on the smallest page. */
export function Pager({ paged, noun = 'rows' }) {
  const { total, page, pages, size, setSize, setPage, start, shown } = paged;
  if (total <= PAGE_SIZES[0]) return null;
  return (
    <nav className="mt-4 flex flex-wrap items-center gap-3 border-t border-line pt-3 text-sm" aria-label="Pagination">
      <span className="text-xs text-mute">Showing <b className="font-medium text-ink">{start + 1}–{start + shown.length}</b> of <b className="font-medium text-ink">{total}</b> {noun}</span>
      <div className="ml-auto flex items-center gap-2">
        <label className="flex items-center gap-1.5 text-xs text-mute">Per page
          <select className={`${INPUT_AUTO} w-20 py-1`} value={size} onChange={(e) => setSize(Number(e.target.value))} aria-label="Rows per page">
            {PAGE_SIZES.map((n) => <option key={n} value={n}>{n}</option>)}
          </select>
        </label>
        <button type="button" className={PAGE_BTN} onClick={() => setPage(page - 1)} disabled={page <= 1} aria-label="Previous page"><ChevronLeft size={16} /></button>
        <span className="text-xs tabular-nums text-mute" aria-live="polite">Page {page} of {pages}</span>
        <button type="button" className={PAGE_BTN} onClick={() => setPage(page + 1)} disabled={page >= pages} aria-label="Next page"><ChevronRight size={16} /></button>
      </div>
    </nav>
  );
}
