import React from 'react';
import { useTranslation } from 'react-i18next';
import { AlertTriangle } from 'lucide-react';
import type { GrowthVisitDetail } from '../../api/growth';
import type { EntryChecks } from '../../api/growthStatus';
import { formatAge } from '../../lib/growthChart';
import { percentileOf, TONE_CLASSES, toneOf, wflToneOf } from '../../lib/babyStatus';
import { cn } from '../../utils/cn';

/** A percentile in its traffic-light colour, or a dash. */
const Pct: React.FC<{ z: number | null | undefined }> = ({ z }) => {
  const pct = percentileOf(z);
  const tone = toneOf(z);
  return pct == null || !tone ? <span className="text-ink-faint">—</span>
    : <span className={cn('font-semibold tabular-nums', TONE_CLASSES[tone].text)}>P{pct}</span>;
};

/** Weight-for-length as a z-score (review of 30 Nov 2026: "for SAM it will be
 *  z-score … below −3 that child needs to go to NRC"), in its WHO colour. */
const Z: React.FC<{ z: number | null | undefined }> = ({ z }) => {
  const tone = wflToneOf(z);
  return z == null || !tone ? <span className="text-ink-faint">—</span>
    : <span className={cn('font-semibold tabular-nums', TONE_CLASSES[tone].text)}>{z > 0 ? '+' : z < 0 ? '−' : ''}{Math.abs(z).toFixed(1)}</span>;
};

/** The measurement checks flagged when this visit's growth check was saved
 *  (visit protocol, Nov 2026; app/growth_entry_checks.py), and whether the
 *  worker confirmed the value — for whoever reads the numbers next. */
const CheckRow: React.FC<{ checks: EntryChecks }> = ({ checks }) => {
  const { t } = useTranslation('growth');
  const refer = checks.flags.some(f => f.action === 'refer_today');
  return (
    <tr>
      <td colSpan={7} className={cn('border-l-[3px] bg-surface-sunken px-3 py-1.5 text-xs text-ink',
        refer ? 'border-l-error-500' : 'border-l-amber-500')}>
        <AlertTriangle className={cn('mr-1 inline size-3.5 align-[-2px]', refer ? 'text-error-600' : 'text-amber-600')} />
        <span className="font-semibold">{t('visitTable.check.label')}:</span>{' '}
        {checks.flags.map(f => t(`visitTable.check.${f.code}`)).join(', ')}
        {' — '}{t(checks.all_confirmed ? 'visitTable.check.confirmed' : 'visitTable.check.notConfirmed')}
      </td>
    </tr>
  );
};

/**
 * Every measured visit in one table beside the charts (review of 30 Oct 2026:
 * "give a table adjacent to this graph in the form of visit date, age at
 * visit, weight, height and the corresponding percentiles"). Percentiles, not
 * z-scores, as Dr Rupal asked for the worker's view.
 */
const GrowthVisitTable: React.FC<{ visits: GrowthVisitDetail[]; className?: string }> = ({ visits, className }) => {
  const { t } = useTranslation('growth');
  const measured = visits.filter(v => v.weight != null || v.length != null)
    .sort((a, b) => (a.date < b.date ? 1 : -1));
  if (measured.length === 0) return null;
  return (
    <div className={cn('overflow-x-auto rounded-lg border border-border bg-surface', className)}>
      <table className="w-full text-sm">
        <caption className="px-3 pt-2.5 text-left font-display text-sm font-semibold text-ink">{t('visitTable.title')}</caption>
        <thead>
          <tr className="text-left text-xs text-ink-muted">
            <th className="px-3 py-2 font-semibold">{t('visitTable.date')}</th>
            <th className="px-2 py-2 font-semibold">{t('visitTable.age')}</th>
            <th className="px-2 py-2 text-right font-semibold">{t('visitTable.weight')}</th>
            <th className="px-2 py-2 text-right font-semibold">{t('visitTable.length')}</th>
            <th className="px-2 py-2 text-right font-semibold">{t('visitTable.wfa')}</th>
            <th className="px-2 py-2 text-right font-semibold">{t('visitTable.lfa')}</th>
            <th className="px-3 py-2 text-right font-semibold">{t('visitTable.wflz')}</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {measured.map(v => (
            <React.Fragment key={v.date}>
              <tr>
                <td className="whitespace-nowrap px-3 py-1.5 tabular-nums text-ink">{v.date.split('-').reverse().join('/')}</td>
                <td className="whitespace-nowrap px-2 py-1.5 text-ink-muted">{v.age_days != null ? formatAge(v.age_days, v.date) : '—'}</td>
                <td className="px-2 py-1.5 text-right tabular-nums text-ink">{v.weight ?? '—'}</td>
                <td className="px-2 py-1.5 text-right tabular-nums text-ink">{v.length ?? '—'}</td>
                <td className="px-2 py-1.5 text-right"><Pct z={v.z?.wfaz} /></td>
                <td className="px-2 py-1.5 text-right"><Pct z={v.z?.hfaz} /></td>
                <td className="px-3 py-1.5 text-right"><Z z={v.z?.wfhz} /></td>
              </tr>
              {!!v.checks?.flags.length && <CheckRow checks={v.checks} />}
            </React.Fragment>
          ))}
        </tbody>
      </table>
    </div>
  );
};

export default GrowthVisitTable;
