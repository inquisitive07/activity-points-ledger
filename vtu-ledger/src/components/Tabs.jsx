import { useRef } from 'react';
import { useParam } from '../hooks/useParam.js';

/**
 * Accessible tabs (WAI-ARIA tabs pattern): role tablist/tab, aria-selected, roving tabindex, and Arrow / Home / End
 * keys move between tabs. tabs: [{ key, label, count }]. Pair with <TabPanel id tab> using the same `id`.
 */
export function Tabs({ tabs, value, onChange, label, id }) {
  const refs = useRef({});
  const keys = tabs.map((t) => t.key);
  const onKey = (e, key) => {
    const i = keys.indexOf(key);
    const next = { ArrowRight: keys[(i + 1) % keys.length], ArrowLeft: keys[(i - 1 + keys.length) % keys.length], Home: keys[0], End: keys[keys.length - 1] }[e.key];
    if (!next) return;
    e.preventDefault();
    onChange(next);
    refs.current[next]?.focus();
  };
  return (
    <div role="tablist" aria-label={label} className="flex gap-1 overflow-x-auto border-b border-line">
      {tabs.map((t) => {
        const selected = t.key === value;
        return (
          <button key={t.key} type="button" role="tab" id={`${id}-tab-${t.key}`} aria-selected={selected} aria-controls={`${id}-panel-${t.key}`}
            tabIndex={selected ? 0 : -1} ref={(el) => { refs.current[t.key] = el; }} onClick={() => onChange(t.key)} onKeyDown={(e) => onKey(e, t.key)}
            className={`-mb-px inline-flex items-center gap-2 whitespace-nowrap rounded-t border-b-2 px-3 py-2.5 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40 ${selected ? 'border-primary text-primary' : 'border-transparent text-mute hover:border-line hover:text-ink'}`}>
            {t.label}
            {t.count != null && <span className={`rounded-full px-1.5 py-0.5 text-xs tabular-nums ${selected ? 'bg-primary-tint text-primary-dark' : 'bg-gray-100 text-mute'}`}>{t.count}</span>}
          </button>
        );
      })}
    </div>
  );
}

export const TabPanel = ({ id, tab, children, className = 'space-y-6' }) => (
  <div role="tabpanel" id={`${id}-panel-${tab}`} aria-labelledby={`${id}-tab-${tab}`} tabIndex={0} className={`focus-visible:outline-none ${className}`}>
    {children}
  </div>
);

/** The selected tab kept in the URL (?tab=key) so it survives reloads and can be linked to. */
export function useTabParam(keys, fallback = keys[0]) {
  const [raw, set] = useParam('tab');
  const value = keys.includes(raw) ? raw : fallback;
  return [value, (k) => set(k === fallback ? null : k)];
}
