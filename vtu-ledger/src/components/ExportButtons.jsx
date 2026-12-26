import { useState } from 'react';
import { Download } from 'lucide-react';
import { api, saveBlob } from '../api/client.js';
import { useToast } from '../context/ToastContext.jsx';
import { GHOST_SM } from './ui.jsx';

/** CSV and Excel downloads of one report (GET /reports/{report}); the backend limits the rows to the caller's scope. */
export function ExportButtons({ report, label, query }) {
  const toast = useToast();
  const [busy, setBusy] = useState('');
  const download = async (format) => {
    setBusy(format);
    try {
      const { blob, filename } = await api.blob(`/reports/${report}`, { query: { ...query, format } });
      saveBlob(blob, filename || `${report}.${format}`);
    } catch (err) { toast(err); }
    setBusy('');
  };
  return (
    <span className="inline-flex flex-wrap items-center gap-1.5">
      {label && <span className="text-xs text-mute">{label}</span>}
      {[['csv', 'CSV'], ['xlsx', 'Excel']].map(([format, name]) => (
        <button key={format} type="button" className={GHOST_SM} disabled={!!busy} onClick={() => download(format)} aria-label={`Download ${label || report} as ${name}`}>
          <Download size={13} aria-hidden="true" />{busy === format ? 'Preparing…' : name}
        </button>
      ))}
    </span>
  );
}
