import { useId, useState } from 'react';
import { INPUT } from './ui.jsx';

/**
 * A select that filters as you type, for long lists such as clubs. options: [{ value, label }]; `value` is one of
 * those values. Leaving the field without choosing keeps the current choice.
 */
export function SearchSelect({ options, value, onChange, label, placeholder = 'Select…', disabled, className = '' }) {
  const id = useId();
  const [text, setText] = useState(null);                 // null: closed, showing the chosen label
  const [active, setActive] = useState(0);
  const open = text !== null;
  const chosen = options.find((o) => String(o.value) === String(value));
  const term = (text || '').trim().toLowerCase();
  const shown = open ? options.filter((o) => o.label.toLowerCase().includes(term)) : [];
  const pick = (o) => { onChange(String(o.value)); setText(null); };
  const onKey = (e) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); if (open) setActive((i) => Math.min(shown.length - 1, i + 1)); else { setText(''); setActive(0); } }
    else if (e.key === 'ArrowUp' && open) { e.preventDefault(); setActive((i) => Math.max(0, i - 1)); }
    else if (e.key === 'Enter' && open) { e.preventDefault(); if (shown[active]) pick(shown[active]); }
    else if (e.key === 'Escape' && open) { e.stopPropagation(); setText(null); }
  };
  return (
    <div className={`relative ${className}`}>
      <input className={INPUT} role="combobox" aria-label={label} aria-expanded={open} aria-controls={`${id}-list`} aria-autocomplete="list"
        aria-activedescendant={open && shown[active] ? `${id}-${active}` : undefined} autoComplete="off" disabled={disabled}
        value={open ? text : chosen?.label || ''} placeholder={open && chosen ? chosen.label : placeholder}
        onFocus={() => { setText(''); setActive(0); }} onClick={() => { if (!open) setText(''); }} onBlur={() => setText(null)}
        onChange={(e) => { setText(e.target.value); setActive(0); }} onKeyDown={onKey} />
      {open && (
        <ul id={`${id}-list`} role="listbox" aria-label={label} className="absolute left-0 right-0 z-30 mt-1 max-h-64 min-w-[14rem] overflow-y-auto rounded-lg border border-line bg-white py-1 text-sm shadow-lg">
          {!shown.length && <li className="px-3 py-2 text-xs text-mute">No match.</li>}
          {shown.map((o, i) => (
            <li key={o.value} id={`${id}-${i}`} role="option" aria-selected={i === active} onMouseDown={(e) => { e.preventDefault(); pick(o); e.currentTarget.closest('div').querySelector('input').blur(); }}
              className={`cursor-pointer px-3 py-1.5 ${i === active ? 'bg-primary-tint' : 'hover:bg-canvas'} ${String(o.value) === String(value) ? 'font-medium' : ''}`}>{o.label}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
