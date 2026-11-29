import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { AlertTriangle, CheckCircle2, Info, X, XCircle } from 'lucide-react';

const Ctx = createContext(null);
export const useToast = () => useContext(Ctx);

const KIND = {
  success: { icon: CheckCircle2, tone: 'text-ok', ms: 4500 },
  info: { icon: Info, tone: 'text-mute', ms: 5000 },
  warning: { icon: AlertTriangle, tone: 'text-warn', ms: 8000 },
  error: { icon: XCircle, tone: 'text-err', ms: 12000 },
};
const MAX = 5;
let seq = 0;

/**
 * Queued notifications.
 *   toast('Saved')                 -> success
 *   toast('Heads up', 'warning')   -> warning ('info' and 'error' also accepted)
 *   toast(apiError)                -> error, with the backend's `detail` as the message
 * Errors stay longest and are the last to be dropped when the queue is full; every toast can be dismissed.
 */
export function ToastProvider({ children }) {
  const [items, setItems] = useState([]);
  const timers = useRef(new Map());

  const dismiss = useCallback((id) => {
    setItems((xs) => xs.filter((t) => t.id !== id));
    clearTimeout(timers.current.get(id));
    timers.current.delete(id);
  }, []);

  const toast = useCallback((input, tone) => {
    const isError = input instanceof Error;
    const kind = KIND[tone] ? tone : isError ? 'error' : 'success';
    const id = ++seq;
    setItems((xs) => {
      const next = [...xs, { id, kind, text: isError ? input.message : String(input) }];
      while (next.length > MAX) {
        const i = next.findIndex((t) => t.kind !== 'error');
        next.splice(i >= 0 ? i : 0, 1);
      }
      return next;
    });
    timers.current.set(id, setTimeout(() => dismiss(id), KIND[kind].ms));
  }, [dismiss]);

  useEffect(() => () => timers.current.forEach(clearTimeout), []);

  return (
    <Ctx.Provider value={toast}>
      {children}
      <div className="pointer-events-none fixed inset-x-4 bottom-4 z-[70] flex flex-col items-stretch gap-2 sm:inset-x-auto sm:right-4 sm:w-96" aria-label="Notifications">
        {items.map((t) => {
          const { icon: Icon, tone } = KIND[t.kind];
          return (
            <div key={t.id} role={t.kind === 'error' || t.kind === 'warning' ? 'alert' : 'status'}
              className="pointer-events-auto flex items-start gap-3 rounded-xl border border-line bg-white p-3 text-sm text-ink shadow-lg">
              <Icon size={18} className={`mt-0.5 shrink-0 ${tone}`} aria-hidden="true" />
              <div className="min-w-0 flex-1 break-words">{t.text}</div>
              <button type="button" className="-m-1 rounded p-1 text-mute hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40" onClick={() => dismiss(t.id)} aria-label="Dismiss notification"><X size={16} /></button>
            </div>
          );
        })}
      </div>
    </Ctx.Provider>
  );
}
