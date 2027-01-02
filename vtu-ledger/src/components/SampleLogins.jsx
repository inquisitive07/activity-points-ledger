import { useEffect, useState } from 'react';
import { Users } from 'lucide-react';
import { Drawer, DrawerSection } from './Drawer.jsx';
import { GHOST } from './ui.jsx';
import { useEnvironment } from '../hooks/useEnvironment.js';

// Written by start.sh and ignored by Git: it names real students. A production build does not contain it.
const LIST = '/src/dev/sample-logins.local.json';

/**
 * A button at the side of the login page that lists accounts to sign in with. It exists only on the development server,
 * with the presentation data open and the list in place. Choosing one fills the form; signing in still goes to the API.
 */
export function SampleLogins({ onPick }) {
  const wanted = useEnvironment() === 'presentation' && import.meta.env.DEV;
  const [list, setList] = useState(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!wanted) return undefined;
    let live = true;
    // without the file the development server answers with the page itself, which is not JSON
    fetch(LIST).then((r) => r.json()).then((v) => { if (live && v?.groups?.length) setList(v); }).catch(() => {});
    return () => { live = false; };
  }, [wanted]);
  if (!wanted || !list) return null;

  return (
    <>
      <button type="button" className={`${GHOST} fixed right-4 top-4 md:top-1/2`} onClick={() => setOpen(true)}>
        <Users size={16} aria-hidden="true" />Sample logins
      </button>
      <Drawer open={open} onClose={() => setOpen(false)} size="md" title="Sample logins" sub="Choose an account to fill in the form, then sign in.">
        {list.groups.map((g) => (
          <DrawerSection key={g.title} title={g.title}>
            <ul className="divide-y divide-line rounded-lg border border-line">
              {g.logins.map((l) => (
                <li key={l.id}>
                  <button type="button" onClick={() => { onPick(l.id, list.password); setOpen(false); }}
                    className="w-full px-3 py-2 text-left hover:bg-primary-tint focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary/40">
                    <span className="flex items-baseline justify-between gap-3">
                      <span className="text-sm font-medium text-ink">{l.label}</span>
                      <span className="shrink-0 font-mono text-xs text-mute">{l.id}</span>
                    </span>
                    <span className="block text-xs text-mute">{l.detail}</span>
                  </button>
                </li>
              ))}
            </ul>
          </DrawerSection>
        ))}
      </Drawer>
    </>
  );
}
