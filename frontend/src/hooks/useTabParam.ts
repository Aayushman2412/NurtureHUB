import { useCallback } from 'react';
import { useSearchParams } from 'react-router-dom';

/**
 * The open tab of a page, kept in `?tab=` so the browser's Back button (from a
 * form, or a past form) returns to the same tab rather than to the first. The
 * first tab is the default and is left out of the address.
 */
export function useTabParam<T extends string>(tabs: readonly T[]): [T, (next: T) => void] {
  const [params, setParams] = useSearchParams();
  const raw = params.get('tab');
  const tab = (tabs as readonly string[]).includes(raw ?? '') ? (raw as T) : tabs[0];

  const setTab = useCallback((next: T) => {
    setParams(prev => {
      const p = new URLSearchParams(prev);
      if (next === tabs[0]) p.delete('tab'); else p.set('tab', next);
      return p;
    }, { replace: true });
  }, [setParams, tabs]);

  return [tab, setTab];
}
