import { useEffect, useState } from 'react';
import { Download, Eye, FileText, X } from 'lucide-react';
import { api, downloadDocument } from '../api/client.js';
import { useApi } from '../hooks/useApi.js';
import { useToast } from '../context/ToastContext.jsx';
import { formatBytes, formatDateTime, statusLabel } from '../utils/format.js';
import { Badge, ErrorState, Loading, Table, row, GHOST_SM, ICON_BTN } from './ui.jsx';
import { Drawer } from './Drawer.jsx';

export const PREVIEWABLE = ['application/pdf', 'image/jpeg', 'image/png'];

/** File name with its event underneath. */
export const FileCell = ({ doc, note }) => (
  <div className="flex min-w-[10rem] items-start gap-2">
    <FileText size={16} className="mt-0.5 shrink-0 text-mute" aria-hidden="true" />
    <div className="min-w-0">
      <div className="break-words font-medium text-ink">{doc.file_name}</div>
      <div className="text-xs text-mute">{note ?? (doc.event_name || 'No event')}</div>
    </div>
  </div>
);

/** View / Download buttons for one document (authenticated; the API checks access on every call). */
export function DocumentActions({ doc, onView, extra }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const download = async () => {
    setBusy(true);
    try { await downloadDocument(doc.document_id, doc.file_name); } catch (err) { toast(err); } finally { setBusy(false); }
  };
  return (
    <div className="flex flex-wrap justify-end gap-1.5">
      {PREVIEWABLE.includes(doc.mime_type) && <button type="button" className={GHOST_SM} onClick={() => onView(doc)} aria-label={`View ${doc.file_name}`}><Eye size={14} aria-hidden="true" />View</button>}
      <button type="button" className={GHOST_SM} disabled={busy} onClick={download} aria-label={`Download ${doc.file_name}`}><Download size={14} aria-hidden="true" />{busy ? 'Downloading…' : 'Download'}</button>
      {extra}
    </div>
  );
}

/**
 * Documents visible to the caller for a filter (GET /documents?request_id= | event_id= ...), with authenticated
 * download and preview. The backend scopes the list: a document the caller may not see is simply absent (an empty
 * list never implies that something exists). Storage keys are never part of the API.
 */
export function DocumentList({ query, empty = 'No documents.', reloadKey = 0 }) {
  const key = JSON.stringify(query);
  const { data, error, loading, reload } = useApi(({ signal }) => api.get('/documents', { signal, query }), [key, reloadKey]);
  const [preview, setPreview] = useState(null);

  if (error && !data) return <ErrorState error={error} title="Could not load documents" onRetry={reload} />;
  if (loading && !data) return <Loading label="Loading documents…" compact />;
  return (
    <>
      <Table cols={['File', { label: 'Type', className: 'hidden sm:table-cell' }, { label: 'Uploaded', className: 'hidden md:table-cell' }, 'Status', { label: '', key: 'actions' }]} empty={empty}
        rows={data.map((d) => row(d.document_id, [
          <FileCell doc={d} note={`${d.event_name ? `${d.event_name} · ` : ''}${formatBytes(d.file_size_bytes)}`} />,
          statusLabel(d.document_type),
          <div className="text-xs"><div className="whitespace-nowrap">{formatDateTime(d.uploaded_at)}</div><div className="break-all text-mute">{d.uploaded_by}</div></div>,
          <Badge s={d.document_status} />,
          <DocumentActions doc={d} onView={setPreview} />,
        ], d.document_status !== 'ACTIVE' ? 'text-mute' : ''))} />
      <PreviewDrawer doc={preview} onClose={() => setPreview(null)} />
    </>
  );
}

/** The file itself (PDF in a frame, image inline), fetched with the Bearer token. */
export function DocumentViewer({ doc }) {
  const [state, setState] = useState({ url: null, error: null });
  useEffect(() => {
    const ctrl = new AbortController();
    let url = null;
    setState({ url: null, error: null });
    api.blob(`/documents/${doc.document_id}/content`, { query: { disposition: 'inline' }, signal: ctrl.signal })
      .then(({ blob }) => {
        // Re-type with the verified MIME type from the metadata (PDF/JPEG/PNG only) before rendering.
        url = URL.createObjectURL(new Blob([blob], { type: doc.mime_type }));
        setState({ url, error: null });
      })
      .catch((error) => { if (error.name !== 'AbortError') setState({ url: null, error }); });
    return () => { ctrl.abort(); if (url) URL.revokeObjectURL(url); };
  }, [doc.document_id, doc.mime_type]);

  if (state.error) return <ErrorState error={state.error} title="Could not open this document" />;
  if (!state.url) return <Loading label="Opening document…" />;
  return doc.mime_type === 'application/pdf'
    ? <iframe title={`Preview of ${doc.file_name}`} src={state.url} className="h-[75vh] w-full rounded-lg border border-line" />
    : <img src={state.url} alt={doc.file_name} className="mx-auto max-h-[75vh] max-w-full rounded-lg" />;
}

/** Preview in a side panel. */
export function PreviewDrawer({ doc, onClose }) {
  return (
    <Drawer open={!!doc} onClose={onClose} size="xl" title={doc?.file_name || 'Document'}
      sub={doc ? `${statusLabel(doc.document_type)} · ${formatBytes(doc.file_size_bytes)}${doc.event_name ? ` · ${doc.event_name}` : ''}` : null}>
      {doc && <DocumentViewer doc={doc} />}
    </Drawer>
  );
}

/** Framed inline preview with its own header (used beside the OCR records). */
export function DocumentPreview({ doc, onClose }) {
  return (
    <div className="rounded-xl border border-line bg-white p-3">
      <div className="mb-2 flex items-center justify-between gap-2">
        <div className="truncate text-sm font-medium text-ink">Preview · {doc.file_name}</div>
        <button type="button" className={ICON_BTN} onClick={onClose} aria-label="Close preview"><X size={16} /></button>
      </div>
      <DocumentViewer doc={doc} />
    </div>
  );
}

