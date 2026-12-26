import { useEffect, useId, useState } from 'react';
import { api } from '../api/client.js';
import { useApi } from '../hooks/useApi.js';
import { INPUT_AUTO, StudentIds } from './ui.jsx';

/**
 * Searchable student selection for OCR record correction. Searches the existing directory endpoint
 * (GET /students?q=, Dean scope) as the Dean types, instead of loading every student up front. The value is the
 * USN text: a USN can also be typed directly, and blank means "no student". Selecting never confirms anything.
 */
export function StudentPicker({ value, onChange, label = 'Matched student USN', disabled }) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [term, setTerm] = useState('');
  const [active, setActive] = useState(-1);
  useEffect(() => { const t = setTimeout(() => setTerm(value.trim()), 250); return () => clearTimeout(t); }, [value]);
  const search = useApi(({ signal }) => api.get('/students', { signal, query: { q: term } }), [term], { enabled: open && term.length >= 2 });
  const options = (search.data || []).slice(0, 8);
  useEffect(() => { setActive(-1); }, [term]);

  const pick = (s) => { onChange(s.usn); setOpen(false); };
  const onKey = (e) => {
    if (!open && e.key === 'ArrowDown') { setOpen(true); return; }
    if (e.key === 'ArrowDown') { e.preventDefault(); setActive((i) => Math.min(options.length - 1, i + 1)); } else if (e.key === 'ArrowUp') { e.preventDefault(); setActive((i) => Math.max(-1, i - 1)); } else if (e.key === 'Enter' && active >= 0 && options[active]) { e.preventDefault(); pick(options[active]); } else if (e.key === 'Escape' && open) { e.stopPropagation(); setOpen(false); }
  };
  const showList = open && term.length >= 2;

  return (
    <div className="relative w-56">
      <input className={`${INPUT_AUTO} w-full font-mono`} value={value} disabled={disabled} placeholder="Name or ID (blank = none)"
        role="combobox" aria-label={label} aria-expanded={showList} aria-controls={`${id}-list`} aria-autocomplete="list"
        aria-activedescendant={active >= 0 ? `${id}-opt-${active}` : undefined}
        onChange={(e) => { onChange(e.target.value); setOpen(true); }} onFocus={() => setOpen(true)} onBlur={() => setTimeout(() => setOpen(false), 150)} onKeyDown={onKey} />
      {showList && (
        <ul id={`${id}-list`} role="listbox" className="absolute left-0 right-0 z-20 mt-1 max-h-64 overflow-y-auto rounded-lg border border-line bg-white py-1 text-sm shadow-lg">
          {search.loading && !search.data && <li className="px-3 py-2 text-xs text-mute">Searching…</li>}
          {search.error && <li className="px-3 py-2 text-xs text-err">{search.error.message}</li>}
          {search.data && !options.length && <li className="px-3 py-2 text-xs text-mute">No registered student matches.</li>}
          {options.map((s, i) => (
            <li key={s.usn} id={`${id}-opt-${i}`} role="option" aria-selected={i === active}
              onMouseDown={(e) => { e.preventDefault(); pick(s); }}
              className={`cursor-pointer px-3 py-1.5 ${i === active ? 'bg-primary-tint' : 'hover:bg-canvas'}`}>
              <StudentIds s={s} className="text-xs text-ink" />
              <div className="text-xs text-mute">{s.name} · {s.department_code}</div>
            </li>
          ))}
          {(search.data || []).length > options.length && <li className="px-3 py-1.5 text-xs text-mute">Showing 8 of {search.data.length}; keep typing to narrow.</li>}
        </ul>
      )}
    </div>
  );
}
