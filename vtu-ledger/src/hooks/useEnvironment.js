import { useEffect, useState } from 'react';
import { api } from '../api/client.js';

let known = null;               // asked once per page load; the environment cannot change while the page is open

/** 'real' | 'presentation' | null (not known yet, or the server is unreachable), from the API's /health. */
export function useEnvironment() {
  const [value, setValue] = useState(null);
  useEffect(() => {
    let live = true;
    known ??= api.get('/health', { auth: false }).then((h) => h.environment ?? null).catch(() => { known = null; return null; });
    known.then((v) => { if (live) setValue(v); });
    return () => { live = false; };
  }, []);
  return value;
}
