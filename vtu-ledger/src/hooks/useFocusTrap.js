import { useEffect, useRef } from 'react';

/** Open overlays, innermost last: only the top one reacts to Tab and Escape (a dialog over a drawer). */
const stack = [];
const FOCUSABLE = 'a[href],button:not([disabled]),textarea:not([disabled]),input:not([disabled]):not([type="hidden"]),select:not([disabled]),[tabindex]:not([tabindex="-1"])';

/**
 * Keep keyboard focus inside `ref` while `active`: focus moves in on open (to `initialFocus`, else the container),
 * Tab / Shift+Tab cycle inside, Escape calls `onEscape`, and focus returns to the previously focused element on close.
 */
export function useFocusTrap(ref, active, { onEscape, initialFocus } = {}) {
  const esc = useRef(onEscape);
  esc.current = onEscape;
  const init = useRef(initialFocus);
  init.current = initialFocus;

  useEffect(() => {
    if (!active) return undefined;
    const node = ref.current;
    if (!node) return undefined;
    const previous = document.activeElement;
    const token = {};
    stack.push(token);
    const items = () => [...node.querySelectorAll(FOCUSABLE)].filter((el) => el.getClientRects().length);
    (init.current?.current || node).focus({ preventScroll: true });

    const onKey = (e) => {
      if (stack[stack.length - 1] !== token) return;
      if (e.key === 'Escape') { e.preventDefault(); esc.current?.(); return; }
      if (e.key !== 'Tab') return;
      const list = items();
      if (!list.length) { e.preventDefault(); node.focus(); return; }
      const first = list[0];
      const last = list[list.length - 1];
      const at = document.activeElement;
      if (!node.contains(at)) { e.preventDefault(); first.focus(); } else if (e.shiftKey && (at === first || at === node)) { e.preventDefault(); last.focus(); } else if (!e.shiftKey && at === last) { e.preventDefault(); first.focus(); }
    };
    document.addEventListener('keydown', onKey, true);
    return () => {
      document.removeEventListener('keydown', onKey, true);
      const i = stack.indexOf(token);
      if (i >= 0) stack.splice(i, 1);
      if (previous instanceof HTMLElement && document.contains(previous)) previous.focus({ preventScroll: true });
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active]);
}

let locks = 0;
/** Stop the page behind an overlay from scrolling (counted, so nested overlays restore it correctly). */
export function useScrollLock(active) {
  useEffect(() => {
    if (!active) return undefined;
    locks += 1;
    if (locks === 1) document.body.style.overflow = 'hidden';
    return () => {
      locks -= 1;
      if (locks === 0) document.body.style.overflow = '';
    };
  }, [active]);
}
