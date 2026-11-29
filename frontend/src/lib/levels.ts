import type { LevelLearner } from '../api/growth';

/**
 * Grouping for the level drill-down (review of 29 Nov 2026: "state level …
 * next district, next block, next an individual learner and ultimately one
 * learner one case summary"). The server sends one row per learner; every
 * level above is a sum of those rows, so the numbers always add up.
 */
export type Place = 'state' | 'district' | 'block';
export const PLACES: readonly Place[] = ['state', 'district', 'block'];
/** The URL value for "no place on record". */
export const NOT_SET = 'none';

export interface LevelTotals {
  learners: number;
  /** Learners with at least one adoption. */
  active: number;
  mothers: number;
  pregnant: number;
  dropped: number;
  babies: number;
  anc: number;
  pncLt5: number;
  pncGe5: number;
  formsExpected: number;
  formsDone: number;
  measured: number;
  underweight: number;
  stunted: number;
  wasted: number;
}

export interface LevelGroup {
  id: string;
  name: string | null;
  totals: LevelTotals;
}

const EMPTY: LevelTotals = {
  learners: 0, active: 0, mothers: 0, pregnant: 0, dropped: 0, babies: 0, anc: 0, pncLt5: 0, pncGe5: 0,
  formsExpected: 0, formsDone: 0, measured: 0, underweight: 0, stunted: 0, wasted: 0,
};

export const placeId = (l: LevelLearner, place: Place): string => String(l[`${place}_id`] ?? NOT_SET);

const add = (t: LevelTotals, l: LevelLearner): LevelTotals => ({
  learners: t.learners + 1,
  active: t.active + (l.mothers > 0 || l.babies > 0 ? 1 : 0),
  mothers: t.mothers + l.mothers,
  pregnant: t.pregnant + l.pregnant,
  dropped: t.dropped + l.dropped,
  babies: t.babies + l.babies,
  anc: t.anc + l.types.anc,
  pncLt5: t.pncLt5 + l.types.pnc_lt5,
  pncGe5: t.pncGe5 + l.types.pnc_ge5,
  formsExpected: t.formsExpected + l.forms_expected,
  formsDone: t.formsDone + l.forms_done,
  measured: t.measured + l.measured,
  underweight: t.underweight + l.underweight,
  stunted: t.stunted + l.stunted,
  wasted: t.wasted + l.wasted,
});

export const totalsOf = (learners: LevelLearner[]): LevelTotals => learners.reduce(add, EMPTY);

/** The learners under a place path, e.g. {state: '3', district: '12'}. */
export const within = (learners: LevelLearner[], path: Partial<Record<Place, string>>): LevelLearner[] =>
  learners.filter(l => PLACES.every(p => path[p] == null || placeId(l, p) === path[p]));

/** One group per place at this level, the busiest first; "not set" last. */
export function groupBy(learners: LevelLearner[], place: Place): LevelGroup[] {
  // A local map, filled in place: copying the members on every learner would
  // be quadratic for a state with thousands of learners.
  const groups = new Map<string, { name: string | null; members: LevelLearner[] }>();
  for (const l of learners) {
    const id = placeId(l, place);
    const g = groups.get(id);
    if (g) {
      g.members.push(l);
      g.name = g.name ?? l[place];
    } else {
      groups.set(id, { name: l[place], members: [l] });
    }
  }
  return [...groups.entries()]
    .map(([id, g]) => ({ id, name: g.name, totals: totalsOf(g.members) }))
    .sort((a, b) => Number(a.id === NOT_SET) - Number(b.id === NOT_SET)
      || b.totals.babies + b.totals.mothers - (a.totals.babies + a.totals.mothers)
      || (a.name ?? '').localeCompare(b.name ?? ''));
}

/** A part as a whole-number percentage, or null when the whole is 0. */
export const share = (part: number, whole: number): number | null =>
  whole > 0 ? Math.round((100 * part) / whole) : null;
