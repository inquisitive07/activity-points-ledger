import { useCallback } from 'react';
import { useSearchParams } from 'react-router-dom';

/** One URL search parameter as state (other parameters are kept). Setting null/'' removes it. */
export function useParam(name) {
  const [params, setParams] = useSearchParams();
  const value = params.get(name);
  const set = useCallback((next) => {
    setParams((p) => {
      const n = new URLSearchParams(p);
      if (next == null || next === '') n.delete(name); else n.set(name, String(next));
      return n;
    }, { replace: true });
  }, [name, setParams]);
  return [value, set];
}
