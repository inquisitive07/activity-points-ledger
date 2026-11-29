import { useId, useRef } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import { useFocusTrap, useScrollLock } from '../hooks/useFocusTrap.js';
import { ICON_BTN } from './ui.jsx';

const WIDTH = { md: 'sm:max-w-md', lg: 'sm:max-w-xl', xl: 'sm:max-w-2xl lg:max-w-3xl' };

/**
 * Side panel for details and forms. Full width on phones; Escape, the close button or the backdrop closes it; focus is
 * kept inside while it is open and returns to the opener afterwards. `side="left"` is used for mobile navigation.
 */
export function Drawer({ open, onClose, title, sub, side = 'right', size = 'lg', footer, children }) {
  const panel = useRef(null);
  const id = useId();
  useFocusTrap(panel, open, { onEscape: onClose });
  useScrollLock(open);
  if (!open) return null;
  const place = side === 'left' ? 'left-0 w-72 max-w-[85vw]' : `right-0 w-full ${WIDTH[size] || WIDTH.lg}`;
  return createPortal(
    <div className="fixed inset-0 z-50">
      <div className="absolute inset-0 bg-gray-900/30" aria-hidden="true" onClick={onClose} />
      <div ref={panel} role="dialog" aria-modal="true" aria-labelledby={`${id}-title`} tabIndex={-1}
        className={`absolute inset-y-0 ${place} flex flex-col bg-white shadow-xl focus:outline-none`}>
        <div className="flex items-start justify-between gap-3 border-b border-line px-5 py-4">
          <div className="min-w-0">
            <h2 id={`${id}-title`} className="text-base font-semibold text-ink">{title}</h2>
            {sub && <div className="mt-0.5 text-sm text-mute">{sub}</div>}
          </div>
          <button type="button" onClick={onClose} className={`${ICON_BTN} -mr-2 -mt-1`} aria-label="Close panel"><X size={18} /></button>
        </div>
        <div className="flex-1 space-y-6 overflow-y-auto px-5 py-5">{children}</div>
        {footer && <div className="border-t border-line bg-white px-5 py-4">{footer}</div>}
      </div>
    </div>,
    document.body,
  );
}

/** A titled section inside a drawer. */
export const DrawerSection = ({ title, children, actions }) => (
  <section className="space-y-3">
    {(title || actions) && (
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-xs font-semibold uppercase tracking-wide text-mute">{title}</h3>
        {actions}
      </div>
    )}
    {children}
  </section>
);
