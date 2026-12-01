import React, { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { GrowthCase, GrowthStandards, GrowthVisitDetail } from '../../api/growth';
import {
  adoptionCohort, buildSeries, CHART_WINDOWS, cohortDomains, defaultWindow, lengthTicks, sexKeyForGender, spanTicks,
  windowDomain, type ChartWindow, type GrowthPoint,
} from '../../lib/growthChart';
import { percentileOf, TONE_HEX, toneOf, wflToneOf } from '../../lib/babyStatus';
import GrowthChart from '../growth/GrowthChart';
import GrowthVisitTable from '../growth/GrowthVisitTable';
import { cn } from '../../utils/cn';

/** Weight-for-length below this z is MAM (and below −3, SAM): only then is its chart shown. */
const WFL_CHART_BELOW_Z = -2;

const signed = (z: number) => `${z > 0 ? '+' : z < 0 ? '−' : ''}${Math.abs(z).toFixed(1)}`;

/**
 * One baby's growth charts (launch review of 19 Oct 2026): one baby per chart,
 * the percentile under each dot in its colour. Review of 30 Nov 2026: the
 * chart opens on a window fitted to the baby's age, with "2 weeks · 4 weeks ·
 * 3 months · All" to change it; `large` draws it full size at once ("instead
 * of clicking expand, the expanded thing only shows up"); weight-for-length,
 * as a z-score, appears only for a MAM or SAM baby.
 */
const BabyCharts: React.FC<{
  who: GrowthCase;
  visits: GrowthVisitDetail[];
  standards: GrowthStandards;
  large?: boolean;
}> = ({ who, visits, standards, large = false }) => {
  const { t } = useTranslation('growth');
  const sex = sexKeyForGender(who.child.gender);
  const cohort = adoptionCohort(who);
  const domains = useMemo(() => cohortDomains(cohort, [who]), [cohort, who]);
  const zByDate = useMemo(() => new Map(visits.map(v => [v.date, v.z])), [visits]);
  const measured = useMemo(() => visits.filter(v => v.weight != null || v.length != null)
    .sort((a, b) => (a.date < b.date ? 1 : -1)), [visits]);
  const latestAge = measured.find(v => v.age_days != null)?.age_days ?? null;
  const latestWfl = measured.find(v => v.z?.wfhz != null)?.z?.wfhz ?? null;
  const [win, setWin] = useState<ChartWindow>(() =>
    defaultWindow(measured.map(v => v.age_days).filter((a): a is number => a != null)));
  if (!sex) return <p className="text-sm text-ink-muted">{t('field.noSex', { ns: 'dashboard' })}</p>;

  const ageDomain = windowDomain(domains.ageDomain, latestAge, win);
  const { unit, ticks } = spanTicks(ageDomain);
  const xLabel = t({ days: 'axis.ageDays', weeks: 'axis.ageWeeks', months: 'axis.ageMonths' }[unit]);
  const label = (key: 'wfaz' | 'hfaz') => (p: GrowthPoint) => {
    const z = p.visit ? zByDate.get(p.visit.date)?.[key] : null;
    const pct = percentileOf(z);
    const tone = toneOf(z);
    return pct != null && tone ? { text: `P${pct}`, color: TONE_HEX[tone] } : null;
  };
  const wflLabel = (p: GrowthPoint) => {
    const z = p.visit ? zByDate.get(p.visit.date)?.wfhz : null;
    const tone = wflToneOf(z);
    return z != null && tone ? { text: signed(z), color: TONE_HEX[tone] } : null;
  };
  const showWfl = latestWfl != null && latestWfl < WFL_CHART_BELOW_Z;

  return (
    <div className="flex flex-col gap-2.5">
      <div role="group" aria-label={t('window.label')} className="flex flex-wrap items-center gap-1.5">
        <span className="text-xs font-semibold text-ink-muted">{t('window.label')}</span>
        {CHART_WINDOWS.map(w => (
          <button key={String(w)} type="button" onClick={() => setWin(w)} aria-pressed={win === w}
            className={cn('min-h-9 rounded-full border px-3 text-xs font-semibold',
              win === w ? 'border-primary bg-primary text-primary-fg' : 'border-border bg-surface text-ink hover:border-primary')}>
            {t(`window.${w}`)}
          </button>
        ))}
      </div>
      {(['wfa', 'lfa'] as const).map(ind => (
        <GrowthChart
          key={ind}
          title={t(`indicators.${ind}`)}
          xLabel={xLabel}
          yLabel={ind === 'lfa' ? t('axis.lengthCm') : t('axis.weightKg')}
          standards={standards[ind][sex]}
          xDomain={ageDomain}
          xTicks={ticks}
          xKind="age"
          series={[buildSeries(who, ind, cohort)].filter(s => s.points.length > 0)}
          compact={!large}
          yFocus
          pointLabel={label(ind === 'wfa' ? 'wfaz' : 'hfaz')}
        />
      ))}
      {showWfl && (
        <GrowthChart
          title={t('indicators.wfl')}
          subtitle={t('window.wflWhy')}
          xLabel={t('axis.lengthCm')}
          yLabel={t('axis.weightKg')}
          standards={standards.wfl[sex]}
          xDomain={domains.lengthDomain}
          xTicks={lengthTicks(cohort, domains.lengthDomain)}
          xKind="length"
          series={[buildSeries(who, 'wfl', cohort)].filter(s => s.points.length > 0)}
          compact={!large}
          pointLabel={wflLabel}
        />
      )}
      <GrowthVisitTable visits={visits} />
    </div>
  );
};

export default BabyCharts;
