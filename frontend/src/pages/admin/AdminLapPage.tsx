import React, { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Printer } from 'lucide-react';
import { Alert, Button, Card, PageHeader, PageLoader } from '../../components/ui';
import { Decision, Down, Flow, FormChip, Forms, Step } from '../../components/lap/FlowParts';
import { getLapProtocol, type LapProtocol } from '../../api/lap';

/**
 * The Learning Action Protocol as one flowchart, for stakeholders (30 Nov
 * 2026: "how can I show the whole flow chart on the website"). Every number
 * on it comes from the server, read from the code that runs the protocol
 * (app/lap_summary.py) — so what is shown is what the app does, and a rule
 * changed in the code changes the chart. Prints as a handout.
 */
const SECTIONS = ['overview', 'anc', 'pncLt', 'pncGe', 'cf', 'bf', 'protein', 'growth'] as const;
/** The legend: the code's form keys (app/visit_protocol.py) — mother, baby, feeding. */
const FORM_KEYS = ['mf', 'anc', 'protein', 'chf', 'gm', 'bf', 'cf'] as const;
type Section = (typeof SECTIONS)[number];

const z = (n: number) => String(n).replace('-', '−');
const pct = (n: number) => `${Math.round(n * 100)} %`;

const Block: React.FC<{ id: Section; children: React.ReactNode }> = ({ id, children }) => {
  const { t } = useTranslation('admin');
  return (
    <Card id={id} className="scroll-mt-20 p-5 break-inside-avoid sm:p-6">
      <h2 className="font-display text-xl font-semibold text-ink">{t(`lap.${id}.title`)}</h2>
      <p className="mt-1 text-sm text-ink-muted">{t(`lap.${id}.sub`)}</p>
      <div className="mt-5">{children}</div>
      <p className="mt-5 border-t border-border pt-3 text-xs text-ink-muted">{t(`lap.${id}.inApp`)}</p>
    </Card>
  );
};

const See: React.FC<{ to: Section }> = ({ to }) => {
  const { t } = useTranslation('admin');
  return <a href={`#${to}`} className="text-primary-ink underline">{t('lap.see')}</a>;
};

const Overview: React.FC<{ p: LapProtocol }> = ({ p }) => {
  const { t } = useTranslation('admin');
  const s = p.schedule;
  return (
    <Block id="overview">
      <Flow>
        <Step tone="start" title={t('lap.overview.adopted')}>{t('lap.overview.adoptedSub')}</Step>
        <Down />
        <Decision
          question={t('lap.overview.pregnant')}
          yes={<Step title={t('lap.anc.title')}><See to="anc" /></Step>}
          no={
            <Decision
              question={t('lap.overview.babyAge', { days: s.split_days })}
              yes={<Step title={t('lap.pncGe.title')}><See to="pncGe" /></Step>}
              no={<Step title={t('lap.pncLt.title')}><See to="pncLt" /></Step>}
            />
          }
        />
      </Flow>
      <ul className="mx-auto mt-5 max-w-2xl list-disc space-y-1 pl-5 text-sm text-ink">
        <li>{t('lap.overview.tolerance', { days: s.tolerance_days })}</li>
        <li>{t('lap.overview.projects', { old: s.legacy_split_days, days: s.split_days })}</li>
      </ul>
    </Block>
  );
};

const Anc: React.FC<{ p: LapProtocol }> = ({ p }) => {
  const { t } = useTranslation('admin');
  const s = p.schedule;
  return (
    <Block id="anc">
      <Flow>
        <Step tone="start" title={t('lap.day0')}><Forms forms={s.registration.anc} /></Step>
        <Down label={t('lap.everyDays', { days: s.anc_every_days })} />
        <Step title={t('lap.anc.visit')}><Forms forms={s.no_delivery_path} /></Step>
        <Down label={t('lap.anc.fromWeeks', { weeks: s.delivery_question_from_weeks })} />
        <Decision
          question={t('lap.anc.delivered')}
          yes={<Step tone="end" title={t('lap.anc.yes')}><Forms forms={s.delivery_path} /><span className="w-full">{t('lap.anc.moves')}</span></Step>}
          no={<Step title={t('lap.anc.no')}><Forms forms={s.no_delivery_path} /></Step>}
        />
      </Flow>
    </Block>
  );
};

const PncLt: React.FC<{ p: LapProtocol }> = ({ p }) => {
  const { t } = useTranslation('admin');
  const s = p.schedule;
  return (
    <Block id="pncLt">
      <Flow>
        <Step tone="start" title={t('lap.day0')}><Forms forms={s.registration.pnc_lt} /></Step>
        <Down />
        <Step title={t('lap.pncLt.days')}>
          {s.b2_days.map(d => (
            <span key={d} className="rounded-full border border-border bg-surface-sunken px-2 py-0.5 text-xs font-semibold tabular-nums text-ink">
              {t('lap.dayN', { n: d })}
            </span>
          ))}
          <span className="text-xs">{t('lap.thenEvery', { days: s.monthly_days })}</span>
          <span className="w-full">{t('lap.pncLt.atEvery')} <FormChip form="gm" /> · <FormChip form="bf" /> {t('lap.pncLt.byRule')}</span>
        </Step>
        <Down label={t('lap.pncLt.atAge', { days: s.cf_switch_age_days })} />
        <Step tone="action" title={t('lap.pncLt.cfStarts')}>
          <See to="cf" />
          <span className="w-full">{t('lap.pncLt.bfJoins', { n: p.feeding.bf_forms_target })}</span>
        </Step>
      </Flow>
    </Block>
  );
};

interface DayRow { day: number; forms: string[]; numbered: Record<string, number> }

/** Day → forms rows: the days of the breastfeeding and CF series, numbered.
 *  `first` is the adoption visit's forms (Bucket 3), or null for the CF schedule alone. */
const seriesRows = (s: LapProtocol['schedule'], first: string[] | null): DayRow[] => {
  const days = [...new Set([...(first ? s.b3_bf_days : []), ...s.cf_days])].sort((a, b) => a - b);
  return days.map(day => {
    const bf = first ? s.b3_bf_days.indexOf(day) : -1;
    const cf = s.cf_days.indexOf(day);
    const forms = day === 0 && first ? first : ['gm', ...(bf >= 0 ? ['bf'] : []), ...(cf >= 0 ? ['cf'] : [])];
    return { day, forms, numbered: { ...(bf >= 0 ? { bf: bf + 1 } : {}), ...(cf >= 0 ? { cf: cf + 1 } : {}) } };
  });
};

const DayTable: React.FC<{ rows: DayRow[]; dayKey: string; p: LapProtocol }> = ({ rows, dayKey, p }) => {
  const { t } = useTranslation('admin');
  const s = p.schedule;
  const cell = 'px-4 py-2';
  return (
    <div className="mx-auto max-w-2xl overflow-hidden rounded-lg border border-border">
      <table className="w-full text-sm">
        <thead className="bg-surface-sunken text-left text-xs font-semibold text-ink-muted">
          <tr><th className={cell}>{t(dayKey)}</th><th className={cell}>{t('lap.formsCol')}</th></tr>
        </thead>
        <tbody>
          {rows.map(r => (
            <tr key={r.day} className="border-t border-border">
              <td className={`${cell} font-semibold tabular-nums text-ink`}>{r.day}</td>
              <td className={cell}><Forms forms={r.forms} numbered={r.numbered} /></td>
            </tr>
          ))}
          <tr className="border-t border-border">
            <td className={`${cell} text-ink`}>{t('lap.thenEvery', { days: s.monthly_days })}</td>
            <td className={cell}><Forms forms={['gm', 'cf']} /> <span className="text-xs text-ink-muted">{t('lap.untilOne')}</span></td>
          </tr>
          <tr className="border-t border-border">
            <td className={`${cell} text-ink`}>{t('lap.afterOne')}</td>
            <td className={cell}><Forms forms={['gm', 'cf']} /> <span className="text-xs text-ink-muted">{t('lap.everyMonths', { n: s.quarterly_days / 30 })}</span></td>
          </tr>
        </tbody>
      </table>
    </div>
  );
};

const PncGe: React.FC<{ p: LapProtocol }> = ({ p }) => {
  const { t } = useTranslation('admin');
  return (
    <Block id="pncGe">
      <DayTable rows={seriesRows(p.schedule, p.schedule.registration.pnc_ge)} dayKey="lap.dayCol" p={p} />
      <p className="mx-auto mt-3 max-w-2xl text-sm text-ink">{t('lap.pncGe.missed', { n: p.feeding.bf_forms_target })}</p>
    </Block>
  );
};

const Cf: React.FC<{ p: LapProtocol }> = ({ p }) => {
  const { t } = useTranslation('admin');
  return (
    <Block id="cf">
      <DayTable rows={seriesRows(p.schedule, null)} dayKey="lap.cfDayCol" p={p} />
      <p className="mx-auto mt-3 max-w-2xl text-sm text-ink">{t('lap.cf.never')}</p>
    </Block>
  );
};

const Bf: React.FC<{ p: LapProtocol }> = ({ p }) => {
  const { t } = useTranslation('admin');
  const f = p.feeding;
  return (
    <Block id="bf">
      <Flow>
        <Step tone="start" title={t('lap.bf.filled')}><FormChip form="bf" /></Step>
        <Down />
        <Step title={t('lap.bf.dropOut')} />
        <Down />
        <Decision
          question={t('lap.bf.stopQ', { z: z(f.bf_p30_z) })}
          yes={
            <Flow>
              <Step tone="end" title={t('lap.bf.stops')} />
              <Down label={t('lap.later')} />
              <Decision question={t('lap.bf.reopenQ')}
                yes={<Step tone="action" title={t('lap.bf.reopens')} />}
                no={<Step title={t('lap.bf.staysStopped')} />} />
            </Flow>
          }
          no={<Step title={t('lap.bf.repeats')} />}
        />
      </Flow>
      <Flow className="mt-8">
        <Step tone="action" title={t('lap.bf.notBf')} />
        <Down />
        <Step title={t('lap.bf.counsel')} />
        <Down />
        <Decision question={t('lap.bf.stillQ', { n: f.drop_out_after_visits })}
          yes={<Step tone="stop" title={t('lap.bf.dropOutAdoption')} />}
          no={<Step title={t('lap.bf.continues')} />} />
      </Flow>
      <p className="mx-auto mt-5 max-w-2xl text-sm text-ink">{t('lap.bf.at180', { days: p.schedule.split_days, n: f.bf_forms_target })}</p>
    </Block>
  );
};

const Protein: React.FC<{ p: LapProtocol }> = ({ p }) => {
  const { t } = useTranslation('admin');
  const f = p.feeding;
  return (
    <Block id="protein">
      <Flow>
        <Step tone="start" title={t('lap.protein.first')}><FormChip form="protein" /></Step>
        <Down label={t('lap.protein.every', { days: f.pf_every_days, gap: f.pf_min_gap_days })} />
        <Step title={t('lap.protein.worked')} />
        <Down />
        <Decision
          question={t('lap.protein.metQ', { total: f.pf_total_g, hq: f.pf_hq_g })}
          yes={
            <Decision question={t('lap.protein.againQ')}
              yes={<Step tone="end" title={t('lap.protein.stops')} />}
              no={<Step title={t('lap.protein.oneMore')} />} />
          }
          no={<Step tone="action" title={t('lap.protein.action')}>{t('lap.protein.actionSub', { days: f.pf_every_days })}</Step>}
        />
      </Flow>
    </Block>
  );
};

const Growth: React.FC<{ p: LapProtocol }> = ({ p }) => {
  const { t } = useTranslation('admin');
  const g = p.growth;
  const [refer, week, counsel] = g.tiers.map(x => x.min_score);
  return (
    <Block id="growth">
      <Flow>
        <Step tone="start" title={t('lap.growth.saved')}><FormChip form="gm" /></Step>
        <Down />
        <Step tone="action" title={t('lap.growth.checks')}>
          <ul className="w-full list-disc space-y-0.5 pl-5 text-left">
            <li>{t('lap.growth.impossible')}</li>
            <li>{t('lap.growth.typing', { above: g.typing_above, below: g.typing_below })}</li>
            <li>{t('lap.growth.lossRefer', { p: pct(g.loss_refer) })}</li>
            <li>{t('lap.growth.lossRevisit', { lo: pct(g.loss_revisit), hi: pct(g.loss_refer), days: g.revisit_within_days })}</li>
            <li>{t('lap.growth.length', { cm: g.length_shorter_cm })}</li>
          </ul>
        </Step>
        <Down />
        <Step title={t('lap.growth.grade')} />
        <Down />
        <Step title={t('lap.growth.trend', { days: g.trend_min_days, fall: z(g.faltering_below), rise: z(g.catch_up_above) })}>
          {t('lap.growth.newborn', { days: g.newborn_under_days, p: pct(g.newborn_max_loss) })}
        </Step>
        <Down />
        <Step title={t('lap.growth.score', { x: g.all_three_multiplier })} />
        <Down />
        <div className="grid w-full gap-2 sm:grid-cols-3">
          <Step tone="stop" title={t('lap.growth.tier1')}>{t('lap.growth.scoreAtLeast', { n: refer })}</Step>
          <Step tone="action" title={t('lap.growth.tier2')}>{t('lap.growth.scoreBetween', { lo: week, hi: refer })}</Step>
          <Step title={t('lap.growth.tier3')}>{t('lap.growth.scoreBetween', { lo: counsel, hi: week })}</Step>
        </div>
        <p className="mt-2 text-center text-xs text-ink-muted">{t('lap.growth.always')}</p>
        <Down />
        <Step tone="end" title={t('lap.growth.today')}>{t('lap.growth.todaySub', { days: g.see_within_days })}</Step>
      </Flow>
    </Block>
  );
};

const AdminLapPage: React.FC = () => {
  const { t } = useTranslation('admin');
  const [p, setP] = useState<LapProtocol | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    getLapProtocol().then(r => { if (live) setP(r); }).catch(() => { if (live) setFailed(true); });
    return () => { live = false; };
  }, []);

  if (failed) return <Alert variant="error">{t('lap.loadFailed')}</Alert>;
  if (!p) return <PageLoader className="min-h-60" />;
  return (
    <div className="flex flex-col gap-5">
      <PageHeader title={t('lap.title')} description={t('lap.subtitle')}
        actions={<Button variant="outline" iconLeft={<Printer className="size-4" />} onClick={() => window.print()}>{t('lap.print')}</Button>} />
      <nav aria-label={t('lap.sections')} className="flex flex-wrap gap-2 print:hidden">
        {SECTIONS.map(s => (
          <a key={s} href={`#${s}`} className="rounded-full border border-border bg-surface px-3 py-1 text-sm font-medium text-ink hover:border-primary hover:text-primary-ink">
            {t(`lap.${s}.title`)}
          </a>
        ))}
      </nav>
      <Card className="flex flex-wrap items-center gap-x-4 gap-y-2 p-4 text-sm">
        <span className="font-semibold text-ink">{t('lap.legend')}</span>
        {FORM_KEYS.map(f => <span key={f} className="inline-flex items-center gap-1.5"><FormChip form={f} /> {t(`lap.form.${f}`)}</span>)}
      </Card>
      <Overview p={p} />
      <Anc p={p} />
      <PncLt p={p} />
      <PncGe p={p} />
      <Cf p={p} />
      <Bf p={p} />
      <Protein p={p} />
      <Growth p={p} />
    </div>
  );
};

export default AdminLapPage;
