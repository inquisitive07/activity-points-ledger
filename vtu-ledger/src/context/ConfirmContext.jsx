import { createContext, useCallback, useContext, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { AlertTriangle, HelpCircle, Loader2 } from 'lucide-react';
import { useFocusTrap, useScrollLock } from '../hooks/useFocusTrap.js';
import { useToast } from './ToastContext.jsx';
import { BTN, DANGER, GHOST, INPUT } from '../components/ui.jsx';

const Ctx = createContext(null);

/**
 * Accessible confirmation dialog, replacing window.confirm / window.prompt.
 *
 *   const confirm = useConfirm();
 *   await confirm({ title, body, details: [...], confirmLabel: 'Approve and create award', tone: 'danger',
 *                   run: async () => { ...the API call... } });
 *
 * Resolves to true when confirmed, false when cancelled. With `input: { label, required }` it asks for text and
 * resolves to the text or null. `input.validate(text)` may return an error message that keeps the dialog open.
 * `choice: { label, options: [{ value, label }], initial, requiredMessage }` adds a required select; `run(text, choice)` and
 * `input.validate(text, choice)` receive the chosen value.
 * With `acknowledge: { label, requiredMessage }` a checkbox must be ticked before confirming. `run` is awaited inside
 * the dialog, which shows a busy state and cannot be closed meanwhile; cancelling never calls `run`, so it never
 * sends a request.
 */
export const useConfirm = () => useContext(Ctx);

export function ConfirmProvider({ children }) {
  const [req, setReq] = useState(null);
  const confirm = useCallback((opts) => new Promise((resolve) => setReq({ opts, resolve, id: Date.now() })), []);
  return (
    <Ctx.Provider value={confirm}>
      {children}
      {req && <ConfirmDialog key={req.id} opts={req.opts} resolve={req.resolve} onClose={() => setReq(null)} />}
    </Ctx.Provider>
  );
}

const paragraphs = (body) => (typeof body === 'string' ? body.split('\n').filter(Boolean).map((p, i) => <p key={i}>{p}</p>) : body);

function ConfirmDialog({ opts, resolve, onClose }) {
  const { title, body, details, confirmLabel = 'Confirm', cancelLabel = 'Cancel', tone = 'primary', run, input, busyLabel, acknowledge, choice, wide = false } = opts;
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const [value, setValue] = useState(input?.initial || '');
  const [error, setError] = useState('');
  const [chosen, setChosen] = useState(choice?.initial || '');
  const [choiceError, setChoiceError] = useState('');
  const [acked, setAcked] = useState(false);
  const [ackError, setAckError] = useState('');
  const panel = useRef(null);
  const cancelRef = useRef(null);
  const inputRef = useRef(null);
  const choiceRef = useRef(null);
  const id = useId();

  const cancel = () => {
    if (busy) return;
    resolve(input ? null : false);
    onClose();
  };
  useFocusTrap(panel, true, { onEscape: cancel, initialFocus: choice ? choiceRef : input ? inputRef : cancelRef });
  useScrollLock(true);

  const accept = async (e) => {
    e.preventDefault();
    if (busy) return;
    const text = value.trim();
    if (input?.required && !text) { setError(input.requiredMessage || 'This field is required.'); inputRef.current?.focus(); return; }
    if (choice && !chosen) { setChoiceError(choice.requiredMessage || 'Choose an option.'); return; }
    const invalid = input?.validate?.(text, chosen);
    if (invalid) { setError(invalid); inputRef.current?.focus(); return; }
    if (acknowledge && !acked) { setAckError(acknowledge.requiredMessage || 'Tick the box to confirm.'); return; }
    if (run) {
      setBusy(true);
      try { await run(input ? text : undefined, chosen); } catch (err) { toast(err); }
    }
    resolve(input ? text : true);
    onClose();
  };

  const danger = tone === 'danger';
  const Icon = danger ? AlertTriangle : HelpCircle;
  return createPortal(
    <div className="fixed inset-0 z-[60] flex items-end justify-center p-4 sm:items-center">
      <div className="absolute inset-0 bg-gray-900/40" aria-hidden="true" onClick={cancel} />
      <form ref={panel} onSubmit={accept} role="alertdialog" aria-modal="true" aria-labelledby={`${id}-t`} aria-describedby={`${id}-d`} tabIndex={-1} noValidate
        className={`relative flex max-h-[calc(100dvh-2rem)] w-full flex-col overflow-hidden rounded-xl bg-white shadow-xl focus:outline-none ${wide ? 'max-w-2xl' : 'max-w-md'}`}>
        <div className="flex min-h-0 gap-4 overflow-y-auto p-5">
          <span className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-full ${danger ? 'bg-err-soft text-err' : 'bg-primary-tint text-primary'}`}><Icon size={20} aria-hidden="true" /></span>
          <div className="min-w-0 flex-1">
            <h2 id={`${id}-t`} className="text-base font-semibold text-ink">{title}</h2>
            <div id={`${id}-d`} className="mt-2 space-y-2 text-sm text-ink/80">
              {paragraphs(body)}
              {details?.length > 0 && <ul className="list-disc space-y-1 pl-5">{details.map((d, i) => <li key={i}>{d}</li>)}</ul>}
            </div>
            {choice && (
              <label className="mt-4 block">
                <span className="block text-xs font-medium text-ink/80">{choice.label}</span>
                <select ref={choiceRef} className={`${INPUT} mt-1.5`} value={chosen} disabled={busy} aria-invalid={!!choiceError} onChange={(e) => { setChosen(e.target.value); setChoiceError(''); setError(''); }}>
                  <option value="">Choose…</option>
                  {choice.options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
                </select>
                {choiceError && <span role="alert" className="mt-1 block text-xs text-err">{choiceError}</span>}
              </label>
            )}
            {input && (
              <label className="mt-4 block">
                <span className="block text-xs font-medium text-ink/80">{input.label}</span>
                <textarea ref={inputRef} rows={3} maxLength={input.maxLength || 2000} className={`${INPUT} mt-1.5`} value={value} disabled={busy}
                  placeholder={input.placeholder} aria-invalid={!!error} onChange={(e) => { setValue(e.target.value); setError(''); }} />
                {error && <span role="alert" className="mt-1 block text-xs text-err">{error}</span>}
              </label>
            )}
            {acknowledge && (
              <label className="mt-3 flex items-start gap-2 text-xs text-ink">
                <input type="checkbox" className="mt-0.5 h-4 w-4 shrink-0 rounded border-line accent-primary" checked={acked} disabled={busy}
                  aria-invalid={!!ackError} onChange={(e) => { setAcked(e.target.checked); setAckError(''); }} />
                <span>{acknowledge.label}</span>
              </label>
            )}
            {ackError && <span role="alert" className="mt-1 block text-xs text-err">{ackError}</span>}
          </div>
        </div>
        <div className="flex shrink-0 flex-col-reverse gap-2 rounded-b-xl border-t border-line bg-canvas/60 px-5 py-3 sm:flex-row sm:justify-end">
          <button type="button" ref={cancelRef} className={GHOST} onClick={cancel} disabled={busy}>{cancelLabel}</button>
          <button type="submit" className={danger ? DANGER : BTN} disabled={busy}>
            {busy && <Loader2 size={16} className="animate-spin" aria-hidden="true" />}
            {busy ? (busyLabel || `${confirmLabel}…`) : confirmLabel}
          </button>
        </div>
      </form>
    </div>,
    document.body,
  );
}
