import React, { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { ChevronRight, Layers } from 'lucide-react';
import {
  Alert, Card, Checkbox, EmptyState, Figures, PageHeader, PageLoader, TBody, THead, Table, Td, Th, Tr,
} from '../../components/ui';
import ContactButtons from '../../components/admin/ContactButtons';
import { getAdminGrowthSummary, getGrowthLevels, type GrowthSummaryRow, type LevelLearner } from '../../api/growth';
import {
  NOT_SET, PLACES, groupBy, placeId, share, totalsOf, within, type LevelTotals, type Place,
} from '../../lib/levels';
import { cn } from '../../utils/cn';

/**
 * State → district → block → learner → case (review of 29 Nov 2026, Dr
 * Nandish: "a page where state level matrixes are there, next district, next
 * block, next an individual learner and ultimately one learner one case
 * summary" — so the programme lead stops opening every form to see how a
 * place is doing). The place is in the URL, so Back walks up a level.
 */
type Path = Partial<Record<Place | 'learner', string>>;

const pathFrom = (params: URLSearchParams): Path => {
  const out: Path = {};
  for (const key of [...PLACES, 'learner'] as const) {
    const v = params.get(key);
    if (v == null) break;   // a level only counts under the one above it
    out[key] = v;
  }
  return out;
};

const hrefFor = (path: Path): string => {
  const q = new URLSearchParams(Object.entries(path).filter(([, v]) => v != null) as [string, string][]);
  return q.toString() ? `/admin/levels?${q}` : '/admin/levels';
};

const Pct: React.FC<{ part: number; whole: number; hint?: string }> = ({ part, whole, hint }) => {
  const pct = share(part, whole);
  return (
    <span className="tabular-nums">
      {part}
      {pct != null && <span className="ml-1 text-xs text-ink-muted">({pct}%)</span>}
      {hint && <span className="block text-xs text-ink-muted">{hint}</span>}
    </span>
  );
};

const LevelFigures: React.FC<{ totals: LevelTotals }> = ({ totals }) => {
  const { t } = useTranslation('admin');
  const done = share(totals.formsDone, totals.formsExpected);
  const lowTone = (n: number) => (n > 0 ? ('danger' as const) : undefined);
  return (
    <Figures columns={3} items={[
      { label: t('levels.col.learners'), value: totals.active, hint: t('levels.ofAll', { n: totals.learners }) },
      { label: t('levels.col.mothers'), value: totals.mothers,
        hint: t('levels.mothersHint', { pregnant: totals.pregnant, dropped: totals.dropped }) },
      { label: t('levels.col.babies'), value: totals.babies,
        hint: t('levels.typesHint', { anc: totals.anc, lt: totals.pncLt5, ge: totals.pncGe5 }) },
      { label: t('levels.col.forms'), value: done == null ? '—' : `${done}%`,
        hint: t('levels.formsHint', { done: totals.formsDone, expected: totals.formsExpected }) },
      { label: t('levels.col.underweight'), value: totals.underweight, tone: lowTone(totals.underweight),
        hint: t('levels.ofMeasured', { n: totals.measured }) },
      { label: t('levels.col.stuntedWasted'), value: `${totals.stunted} · ${totals.wasted}`,
        tone: lowTone(totals.stunted + totals.wasted), hint: t('levels.ofMeasured', { n: totals.measured }) },
    ]} />
  );
};

interface Row { key: string; name: string; href: string; totals: LevelTotals }

/** The roll-up takes seconds on a big programme; keep it while the admin
 *  goes down to a case and comes back, so Back is instant. */
const KEEP_MS = 5 * 60_000;
let kept: { at: number; session: string | null; learners: LevelLearner[] } | null = null;
const session = (): string | null => {
  try { return localStorage.getItem('nh_admin_token'); } catch { return null; }
};
const fresh = () => (kept && kept.session === session() && Date.now() - kept.at < KEEP_MS ? kept.learners : null);
const loadLevels = async (): Promise<LevelLearner[]> => {
  const hit = fresh();
  if (hit) return hit;
  const { learners } = await getGrowthLevels();
  kept = { at: Date.now(), session: session(), learners };
  return learners;
};

/** The same columns at every level: one row per place, or per learner in a
 *  block (where a "learners" count would always read 1, so it is left out). */
const PlaceTable: React.FC<{ rows: Row[]; nameHeading: string; perLearner: boolean }> = ({ rows, nameHeading, perLearner }) => {
  const { t } = useTranslation('admin');
  const navigate = useNavigate();
  return (
    <Card className="overflow-x-auto p-0">
      <Table density="compact" className="min-w-[56rem]">
        <THead>
          <Tr>
            <Th className="text-left">{nameHeading}</Th>
            {!perLearner && <Th className="text-right">{t('levels.col.learners')}</Th>}
            <Th className="text-right">{t('levels.col.mothers')}</Th>
            <Th className="text-right">{t('levels.col.babies')}</Th>
            <Th className="text-right">{t('levels.col.forms')}</Th>
            <Th className="text-right">{t('levels.col.measured')}</Th>
            <Th className="text-right">{t('levels.col.underweight')}</Th>
            <Th className="text-right">{t('levels.col.stunted')}</Th>
            <Th className="text-right">{t('levels.col.wasted')}</Th>
          </Tr>
        </THead>
        <TBody>
          {rows.map(r => (
            <Tr key={r.key} clickable onClick={() => navigate(r.href)}>
              <Td className="font-medium">
                <Link to={r.href} onClick={e => e.stopPropagation()} className="inline-flex items-center gap-1 text-primary-ink hover:underline">
                  {r.name}<ChevronRight className="size-3.5" aria-hidden />
                </Link>
              </Td>
              {!perLearner && <Td className="text-right"><Pct part={r.totals.active} whole={r.totals.learners} /></Td>}
              <Td className="text-right tabular-nums">{r.totals.mothers}</Td>
              <Td className="text-right tabular-nums">{r.totals.babies}</Td>
              <Td className="text-right">
                {r.totals.formsExpected > 0
                  ? <Pct part={r.totals.formsDone} whole={r.totals.formsExpected} hint={t('levels.ofExpected', { n: r.totals.formsExpected })} />
                  : '—'}
              </Td>
              <Td className="text-right tabular-nums">{r.totals.measured}</Td>
              {(['underweight', 'stunted', 'wasted'] as const).map(k => (
                <Td key={k} className={cn('text-right', r.totals[k] > 0 && 'font-semibold text-error-600')}>
                  <Pct part={r.totals[k]} whole={r.totals.measured} />
                </Td>
              ))}
            </Tr>
          ))}
        </TBody>
      </Table>
    </Card>
  );
};

const LATEST: readonly ['wfaz' | 'hfaz' | 'wfhz', string][] = [['wfaz', 'wfa'], ['hfaz', 'lfa'], ['wfhz', 'wfl']];

/** The last level: one learner's cases, each opening the case page. */
const LearnerCases: React.FC<{ learner: LevelLearner; backHref: string }> = ({ learner, backHref }) => {
  const { t } = useTranslation('admin');
  const navigate = useNavigate();
  const [rows, setRows] = useState<GrowthSummaryRow[] | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    setRows(null);
    setFailed(false);
    getAdminGrowthSummary({ learnerId: learner.id })
      .then(r => { if (live) setRows(r.rows); })
      .catch(() => { if (live) setFailed(true); });
    return () => { live = false; };
  }, [learner.id]);

  if (failed) return <Alert variant="error">{t('levels.loadFailed')}</Alert>;
  if (!rows) return <PageLoader className="min-h-40" />;
  if (rows.length === 0) {
    return <EmptyState title={t('levels.noCases')}
      description={learner.pregnant > 0 ? t('levels.pregnantOnly', { n: learner.pregnant }) : undefined} />;
  }
  return (
    <Card className="overflow-x-auto p-0">
      <Table density="compact" className="min-w-[48rem]">
        <THead>
          <Tr>
            <Th className="text-left">{t('levels.case.case')}</Th>
            <Th className="text-left">{t('levels.case.type')}</Th>
            <Th className="text-right">{t('levels.col.forms')}</Th>
            {LATEST.map(([, key]) => <Th key={key} className="text-left">{t(`levels.case.${key}`)}</Th>)}
          </Tr>
        </THead>
        <TBody>
          {rows.map(r => {
            const href = `/admin/growth/cases/${r.case_id}?from=${encodeURIComponent(backHref)}`;
            const total = r.activities.total;
            return (
              <Tr key={r.case_id} clickable onClick={() => navigate(href)}>
                <Td>
                  <Link to={href} onClick={e => e.stopPropagation()} className="font-medium text-primary-ink hover:underline">
                    {r.identity.mother_name}
                  </Link>
                  <span className="block text-xs text-ink-muted">{r.identity.child_uid}</span>
                </Td>
                <Td>{r.case_details.adoption_type ? t(`levels.type.${r.case_details.adoption_type}`) : '—'}</Td>
                <Td className="text-right">
                  {total.expected != null
                    ? <Pct part={total.actual} whole={total.expected} hint={t('levels.ofExpected', { n: total.expected })} />
                    : total.actual}
                </Td>
                {LATEST.map(([metric, key]) => {
                  const grade = r.categories?.[metric]?.lv ?? null;
                  const low = !!grade && /^(Moderate|Severe)/.test(grade);
                  return <Td key={key} className={cn(low && 'font-semibold text-error-600')}>{grade ?? '—'}</Td>;
                })}
              </Tr>
            );
          })}
        </TBody>
      </Table>
    </Card>
  );
};

const AdminLevelsPage: React.FC = () => {
  const { t } = useTranslation('admin');
  const [params] = useSearchParams();
  const path = pathFrom(params);
  const { state, district, block } = path;
  const [learners, setLearners] = useState<LevelLearner[] | null>(fresh);
  const [failed, setFailed] = useState(false);
  const [activeOnly, setActiveOnly] = useState(true);

  useEffect(() => {
    let live = true;
    loadLevels()
      .then(l => { if (live) setLearners(l); })
      .catch(() => { if (live) setFailed(true); });
    return () => { live = false; };
  }, []);

  const here = useMemo(() => within(learners ?? [], { state, district, block }), [learners, state, district, block]);

  if (failed) return <Alert variant="error">{t('levels.loadFailed')}</Alert>;
  if (!learners) return <PageLoader label={t('levels.loading')} className="min-h-60" />;

  const level: Place | 'learner' | 'case' = path.learner ? 'case' : PLACES.find(p => !path[p]) ?? 'learner';
  const nameOf = (place: Place, id?: string) =>
    id === NOT_SET ? t('levels.notSet') : learners.find(l => placeId(l, place) === id)?.[place] ?? '—';
  const crumbs = [
    { label: t('levels.allStates'), href: hrefFor({}) },
    ...PLACES.filter(p => path[p]).map((p, i) => ({
      label: nameOf(p, path[p]), href: hrefFor(Object.fromEntries(PLACES.slice(0, i + 1).map(q => [q, path[q]]))),
    })),
  ];
  const learner = path.learner ? here.find(l => String(l.id) === path.learner) : undefined;
  if (learner) crumbs.push({ label: learner.name ?? `#${learner.id}`, href: hrefFor(path) });

  const shown = (activeOnly ? here.filter(l => l.mothers > 0 || l.babies > 0) : here)
    .toSorted((a, b) => b.babies + b.mothers - (a.babies + a.mothers) || (a.name ?? '').localeCompare(b.name ?? ''));
  const rows: Row[] = level === 'learner'
    ? shown.map(l => ({ key: String(l.id), name: l.name ?? `#${l.id}`, href: hrefFor({ ...path, learner: String(l.id) }), totals: totalsOf([l]) }))
    : level === 'case' ? [] : groupBy(here, level).map(g => ({
      key: g.id, name: g.id === NOT_SET ? t('levels.notSet') : g.name ?? '—',
      href: hrefFor({ ...path, [level]: g.id }), totals: g.totals,
    }));

  return (
    <div className="flex flex-col gap-5">
      <PageHeader title={t('levels.title')} description={t('levels.subtitle')} />
      <nav aria-label={t('levels.where')} className="flex flex-wrap items-center gap-1 text-sm">
        {crumbs.map((c, i) => (
          <React.Fragment key={c.href}>
            {i > 0 && <ChevronRight className="size-3.5 text-ink-faint" aria-hidden />}
            {i === crumbs.length - 1
              ? <span aria-current="page" className="font-semibold text-ink">{c.label}</span>
              : <Link to={c.href} className="text-primary-ink hover:underline">{c.label}</Link>}
          </React.Fragment>
        ))}
      </nav>
      <LevelFigures totals={totalsOf(learner ? [learner] : here)} />
      {level === 'case' ? (
        learner ? (
          <>
            <div className="flex flex-wrap items-center gap-2 text-sm text-ink-muted">
              {t('levels.contact')}
              <ContactButtons learnerId={learner.id} message={n => t('levels.msg', n)} />
            </div>
            <LearnerCases learner={learner} backHref={hrefFor(path)} />
          </>
        ) : <EmptyState icon={<Layers className="size-6" />} title={t('levels.noLearner')} />
      ) : (
        <>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="font-display text-lg font-semibold text-ink">{t(`levels.heading.${level}`)}</h2>
            {level === 'learner' && (
              <Checkbox checked={activeOnly} onChange={e => setActiveOnly(e.target.checked)} label={t('levels.activeOnly')} />
            )}
          </div>
          {rows.length === 0
            ? <EmptyState icon={<Layers className="size-6" />} title={t('levels.empty')} />
            : <PlaceTable rows={rows} nameHeading={t(`levels.name.${level}`)} perLearner={level === 'learner'} />}
        </>
      )}
    </div>
  );
};

export default AdminLevelsPage;
