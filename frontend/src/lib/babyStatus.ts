/**
 * How a baby's growth reads to the health worker (launch review of 19 Oct 2026).
 *
 * Dr Rupal: percentiles, not z-scores; green at or above −1 SD, yellow from −1
 * to −1.5, red below −1.5; and the colour always with a word (Abhay, Saisudha:
 * colours alone are hard to read). Mirrors backend app/fieldplan.py.
 */
import type { Status, Tone } from '../api/today';

/** Error function (Abramowitz–Stegun 7.1.26, |error| < 1.5e-7). */
const erf = (x: number): number => {
  const s = Math.sign(x);
  const a = Math.abs(x);
  const t = 1 / (1 + 0.3275911 * a);
  const y = 1 - ((((1.061405429 * t - 1.453152027) * t + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.exp(-a * a);
  return s * y;
};

/** The WHO percentile for a z-score, 1–99. */
export const percentileOf = (z: number | null | undefined): number | null =>
  z == null ? null : Math.max(1, Math.min(99, Math.round(50 * (1 + erf(z / Math.SQRT2)))));

/** Weight-for-age and length-for-age percentile colours (review of 30 Nov
 *  2026, Dr Rupal: "the 50th percentile and above is the target, green … 15th
 *  to 50th yellow … less than 15th red"). Read from the percentile shown, so a
 *  "P50" is never yellow by rounding. Replaces the −1 / −1.5 SD bands of Oct. */
export const TARGET_PERCENTILE = 50;
export const RED_BELOW_PERCENTILE = 15;
export const toneOfPercentile = (pct: number | null | undefined): Tone | null =>
  pct == null ? null : pct < RED_BELOW_PERCENTILE ? 'red' : pct < TARGET_PERCENTILE ? 'yellow' : 'green';
export const toneOf = (z: number | null | undefined): Tone | null => toneOfPercentile(percentileOf(z));

/** The same weight-for-length rule from the server's grade (mild is still above −2: green). */
export const toneOfWflGrade = (grade: 'normal' | 'mild' | 'moderate' | 'severe' | null | undefined): Tone | null =>
  grade == null ? null : grade === 'severe' ? 'red' : grade === 'moderate' ? 'yellow' : 'green';

/** Weight-for-length is read as a z-score, as WHO does for acute malnutrition:
 *  −2 and above green, −2 to −3 yellow (MAM), below −3 red (SAM, refer to the NRC). */
export const wflToneOf = (z: number | null | undefined): Tone | null =>
  z == null ? null : z < -3 ? 'red' : z < -2 ? 'yellow' : 'green';

/** Fixed colours (not theme tokens) so a downloaded chart keeps them. */
export const TONE_HEX: Record<Tone, string> = { green: '#1B6B3C', yellow: '#9A6400', red: '#C62828' };

export const TONE_CLASSES: Record<Status, { dot: string; soft: string; text: string; ring: string }> = {
  green: {
    dot: 'bg-success-500', soft: 'bg-success-50 dark:bg-success-500/15',
    text: 'text-success-600 dark:text-success-500', ring: 'ring-success-500/40',
  },
  yellow: {
    dot: 'bg-amber-500', soft: 'bg-amber-50 dark:bg-amber-500/15',
    text: 'text-amber-700 dark:text-amber-400', ring: 'ring-amber-500/40',
  },
  red: {
    dot: 'bg-error-500', soft: 'bg-error-50 dark:bg-error-500/15',
    text: 'text-error-600 dark:text-error-400', ring: 'ring-error-500/40',
  },
  none: {
    dot: 'bg-ink-faint', soft: 'bg-surface-sunken', text: 'text-ink-muted', ring: 'ring-border',
  },
};
