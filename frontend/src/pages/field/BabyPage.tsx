import React, { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import {
  AlertTriangle, ArrowLeft, ArrowRight, CalendarDays, ChartLine, Check, ChevronRight, CircleCheck, Clock, FileText, History, Info,
  ListTodo, Pencil,
} from 'lucide-react';
import {
  getGrowthStandards, getMyGrowthCaseDetail, type GrowthStandards, type MyGrowthCaseDetail,
} from '../../api/growth';
import { FORM_KEY, formRunUrl, getToday, type BabyStatus, type FormCode, type Status, type TaskGroup, type Tone, type TodayView } from '../../api/today';
import { babyVisitForms, nextInFlow, parseFlow } from '../../lib/careFlow';
import { TONE_CLASSES, toneOfPercentile, toneOfWflGrade } from '../../lib/babyStatus';
import { Alert, Button, buttonClasses, Card, Modal, PageLoader, Tabs } from '../../components/ui';
import { useTabParam } from '../../hooks/useTabParam';
import BabyCharts from '../../components/field/BabyCharts';
import FeedingPanel from '../../components/field/FeedingPanel';
import VisitPlanCard from '../../components/field/VisitPlanCard';
import DangerCard from '../../components/field/DangerCard';
import { ageShort, formNames, shortDay, sortForms, visitUrl } from '../../components/field/fieldText';
import { getChildVisitPlan, type ChildVisitPlan } from '../../api/visits';
import { cfGateMessage, NEW_PROTOCOL, usesNewProtocol } from '../../lib/visitProtocol';
import { useAuth } from '../../context/AuthContext';
import { cn } from '../../utils/cn';

const daysSince = (ymd: string | null): number | null => {
  if (!ymd) return null;
  const [y, m, d] = ymd.slice(0, 10).split('-').map(Number);
  const born = new Date(y, m - 1, d);
  const now = new Date();
  now.setHours(0, 0, 0, 0);
  return Math.round((now.getTime() - born.getTime()) / 86_400_000);
};

/** "12 days", "3 months 5 days": exact, never weeks or "3.5 months" (review of 30 Nov 2026). */
const ageText = (days: number | null, t: TFunction): string | null => ageShort(days, t);

/** The status in words and colour: "Growing well", "Watch closely", "Needs care now". */
const StatusCard: React.FC<{ status: BabyStatus; flash?: boolean }> = ({ status, flash = false }) => {
  const { t } = useTranslation('dashboard');
  const tone = TONE_CLASSES[status.status];
  const reasons = status.reasons.filter(r => r !== 'no_growth_check');
  // Right after a growth check that is not green: what happened and what to
  // do, with a sign that keeps flashing (review of 30 Nov 2026: "can it
  // flash? … this is a very good time … they realise the baby is not growing
  // well, so exactly tell them what to do, when to see this baby again").
  const act = flash && (status.status === 'red' || status.status === 'yellow');
  return (
    <div className={cn('rounded-lg p-4 ring-2', tone.soft, tone.ring)}>
      <p className={cn('flex items-center gap-2.5 font-display text-xl font-semibold', tone.text)}>
        {act
          ? <AlertTriangle className="size-6 shrink-0 motion-safe:animate-pulse" aria-hidden />
          : <span className={cn('size-4 shrink-0 rounded-full', tone.dot)} aria-hidden />}
        {t(`field.status.${status.status}`)}
      </p>
      {act && (
        <p role="alert" className="mt-2 rounded-lg bg-surface px-3 py-2 text-sm font-semibold text-ink">
          {t(status.status === 'red' ? 'field.baby.doRed' : 'field.baby.doYellow', { count: status.see_within_days ?? 2 })}
        </p>
      )}
      {reasons.length > 0 && (
        <ul className="mt-2 flex flex-col gap-1 text-sm font-semibold text-ink">
          {reasons.map(r => <li key={r}>• {t(`field.reason.${r}`)}</li>)}
        </ul>
      )}
      {status.see_within_days != null && !act && (
        <p className="mt-2 rounded-lg bg-surface px-3 py-2 text-sm font-semibold text-ink">
          {t('field.baby.seeWithin', { count: status.see_within_days })}
        </p>
      )}
    </div>
  );
};

/** One measure as a colour and one plain word first — "Low / Weight" — the
 *  percentile under it (Learner Redesign review, 30 Oct 2026: "'P1' … hard to
 *  read for this learner. Use colour plus one plain word"; the percentile
 *  stays, as the launch review of 19 Oct asked). */
const Tile: React.FC<{ label: string; full: string; word: string; tone: Tone | null; sub?: string | null }> = ({ label, full, word, tone, sub }) => {
  const c = TONE_CLASSES[(tone ?? 'none') as Status];
  return (
    <div className={cn('flex flex-col items-center gap-0.5 rounded-lg px-2 py-3 text-center', c.soft)} title={full}>
      <span className={cn('flex items-center gap-1.5 font-display text-lg font-semibold leading-tight', c.text)}>
        <span className={cn('size-2.5 shrink-0 rounded-full', c.dot)} aria-hidden />{word}
      </span>
      <span className="text-sm font-semibold leading-tight text-ink">{label}</span>
      {sub && <span className="text-xs tabular-nums text-ink-muted">{sub}</span>}
    </div>
  );
};

const Tiles: React.FC<{ status: BabyStatus }> = ({ status }) => {
  const { t } = useTranslation('dashboard');
  const l = status.latest;
  if (!l) return null;
  const word = (tone: Tone | null) => (tone ? t(`field.tone.${tone}`) : '—');
  // The percentile colours of 30 Nov 2026 (≥ P50 green, P15–P50 yellow, < P15
  // red; weight-for-length by its z), the same as the chart and the table.
  const wfaTone = toneOfPercentile(l.wfa.pct) ?? l.wfa.tone;
  const lfaTone = toneOfPercentile(l.lfa.pct) ?? l.lfa.tone;
  const wflTone = toneOfWflGrade(l.wfl.grade) ?? l.wfl.tone;
  return (
    <div className="flex flex-col gap-2">
      <div className="grid grid-cols-3 gap-2">
        <Tile label={t('field.tile.wfa')} full={t('field.baby.wfa')} word={word(wfaTone)} tone={wfaTone}
          sub={l.wfa.pct != null ? t('field.tile.pct', { pct: l.wfa.pct }) : null} />
        <Tile label={t('field.tile.lfa')} full={t('field.baby.lfa')} word={word(lfaTone)} tone={lfaTone}
          sub={l.lfa.pct != null ? t('field.tile.pct', { pct: l.lfa.pct }) : null} />
        <Tile label={t('field.tile.wfl')} full={t('field.baby.wfl')} tone={wflTone}
          word={l.wfl.grade ? t(`field.wfl.${l.wfl.grade}`) : '—'} />
      </div>
      <p className="text-center text-xs text-ink-muted">
        {t('field.baby.lastCheck', {
          date: shortDay(l.date),
          weight: l.weight != null ? `${l.weight} kg` : '—',
          length: l.length != null ? `${l.length} cm` : '—',
        })}
      </p>
      <p className="flex items-start gap-1.5 text-xs text-ink-muted">
        <Info className="mt-px size-3.5 shrink-0" />{t('field.baby.whatIsP', { pct: l.wfa.pct ?? 50 })}
      </p>
    </div>
  );
};

/** This baby's visit from Today: due now, or the next day in the week. */
const nextVisit = (today: TodayView | null, childId: number): { group: TaskGroup; now: boolean } | null => {
  if (!today) return null;
  const now = today.today.find(g => g.child_id === childId);
  if (now) return { group: now, now: true };
  for (const day of today.week) {
    const g = day.items.find(x => x.child_id === childId);
    if (g) return { group: g, now: false };
  }
  return null;
};

/** The baby page's tabs (review of 29 Nov 2026: "instructions, pending … the
 *  next one would be charts … full details … forms: fill a new form, past
 *  forms" — "it is taking too much of time for me to scroll"). */
type BabyTab = 'todo' | 'charts' | 'forms' | 'details';
const BABY_TABS: readonly BabyTab[] = ['todo', 'charts', 'forms', 'details'];
const PAST_FORMS: readonly FormCode[] = ['gm', 'bf', 'cf'];

/** A label and value in the Details tab. */
const Fact: React.FC<{ label: string; value: React.ReactNode }> = ({ label, value }) => (
  <>
    <dt className="text-ink-muted">{label}</dt>
    <dd className="font-semibold text-ink">{value ?? '—'}</dd>
  </>
);

/**
 * One baby, for the health worker (launch review of 19 Oct 2026). Two or
 * three numbers only — weight-for-age and length-for-age percentiles and the
 * weight-for-length grade — each with its colour and word; the charts with
 * one baby on them; the next visit; and "See all details" for the full
 * record. A just-saved growth check opens the charts at once. Split into
 * tabs (To do · Charts · Forms · Details) so nothing needs a long scroll.
 */
const BabyPage: React.FC = () => {
  const { childId: param } = useParams();
  const childId = Number(param);
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const { t } = useTranslation('dashboard');
  const [detail, setDetail] = useState<MyGrowthCaseDetail | null>(null);
  const [standards, setStandards] = useState<GrowthStandards | null>(null);
  const [today, setToday] = useState<TodayView | null>(null);
  const [failed, setFailed] = useState(false);
  /** Closing the chart with the visit unfinished asks first. */
  const [askLeave, setAskLeave] = useState(false);
  const { user } = useAuth();
  const newProtocol = usesNewProtocol(user);
  /** November 2026 protocol: this baby's visit plan (routers/visits.py). */
  const [plan, setPlan] = useState<ChildVisitPlan | null>(null);
  const [tab, setTab] = useTabParam<BabyTab>(BABY_TABS);

  const saved = params.get('saved') === 'gm';
  const done = params.get('done') === '1';
  const flow = parseFlow(params.get('flow'));

  useEffect(() => {
    let alive = true;
    Promise.all([getMyGrowthCaseDetail(childId), getGrowthStandards()])
      .then(([d, s]) => { if (alive) { setDetail(d); setStandards(s); } })
      .catch(() => { if (alive) setFailed(true); });
    getToday().then(v => { if (alive) setToday(v); }).catch(() => { /* the next visit is optional */ });
    if (newProtocol) {
      getChildVisitPlan(childId).then(p => { if (alive) setPlan(p); }).catch(() => { /* falls back to Today */ });
    }
    return () => { alive = false; };
  }, [childId, newProtocol]);

  const ageDays = useMemo(() => daysSince(detail?.child.dob ?? null), [detail]);
  const visit = nextVisit(today, childId);
  const protocolPlan = plan?.protocol === NEW_PROTOCOL ? plan : null;

  if (failed) {
    return (
      <div className="mx-auto flex max-w-2xl flex-col gap-4">
        <Alert variant="error" title={t('field.baby.loadFailed')}>{t('field.loadFailed')}</Alert>
        <Link to="/dashboard" className={buttonClasses('outline')}>{t('field.backHome')}</Link>
      </div>
    );
  }
  if (!detail || !standards) return <PageLoader label={t('field.baby.loading')} className="min-h-60" />;

  const motherId = detail.mother?.id ?? detail.who_case?.mother.id ?? 0;
  const name = detail.child.name || t('field.baby');
  const status: BabyStatus = detail.status ?? { status: 'none', reasons: ['no_growth_check'], see_within_days: null, latest: null, previous: null };
  // The forms that can be filled for this baby: on the November 2026
  // protocol CF joins from 180 days (or from day 0 for a baby adopted older).
  // Every form a visit carries has its link (Learner Redesign review, 30 Oct
  // 2026: the visit included Breastfeeding, the page had no link to it).
  const forms: FormCode[] = protocolPlan
    ? ['gm', 'bf', ...((protocolPlan.bucket === 'pnc_ge' || (ageDays ?? 0) >= 180) ? ['cf' as FormCode] : [])]
    : sortForms([...babyVisitForms(ageDays), ...(visit?.group.forms.map(f => f.key) ?? [])]
      .filter(f => f === 'gm' || f === 'bf' || f === 'cf'));
  // The app does not allow a CF before its day: say when it is instead.
  const cfBlocked = protocolPlan ? cfGateMessage(protocolPlan.cf, t, shortDay) : null;
  const startVisit = (list: FormCode[]) => visitUrl(motherId, childId, list);
  const closeSaved = () => {
    const next = new URLSearchParams(params);
    next.delete('saved');
    next.delete('flow');
    setParams(next, { replace: true });
  };
  // What this visit still needs, flow or not (review of 30 Oct 2026: "the
  // moment a check growth form is filled, I must be able to directly go into
  // the complementary feeding form or breastfeeding form, whichever is
  // applicable").
  const visitDate = status.latest?.date ?? null;
  const filledThatDay = new Set<string>((detail.visits.find(v => v.date === visitDate)?.responses ?? [])
    .filter(r => r.status === 'submitted').map(r => r.form_key));
  // On the November 2026 protocol the plan says what is left of today's visit
  // — including a breastfeeding form the check just reopened.
  const pendingAfterCheck = protocolPlan
    ? (protocolPlan.today?.pending ?? []).filter(f => f !== 'gm')
    : forms.filter(f => f !== 'gm' && !filledThatDay.has(FORM_KEY[f]));
  const nextUrl = flow?.rest.length ? nextInFlow(flow, motherId, childId)
    : pendingAfterCheck.length ? visitUrl(motherId, childId, pendingAfterCheck) : null;
  const nextStep = flow?.rest[0] ?? pendingAfterCheck[0];

  return (
    <div className="mx-auto flex w-full max-w-2xl flex-col gap-5">
      <div>
        <button
          type="button"
          onClick={() => (window.history.length > 1 ? navigate(-1) : navigate('/dashboard'))}
          className="mb-2 inline-flex min-h-11 items-center gap-1.5 text-sm font-semibold text-ink-muted hover:text-ink"
        >
          <ArrowLeft className="size-4" />{t('field.back')}
        </button>
        <div className="flex items-start justify-between gap-3">
          <h1 className="font-display text-2xl font-semibold text-ink">{name}</h1>
          {/* Changing the baby's details is one tap from the top (review of 30
              Oct 2026) — a pen is enough (review of 29 Nov 2026). */}
          {motherId > 0 && (
            <Link to={`/mothers/${motherId}/children/${childId}`} title={t('field.baby.edit')} aria-label={t('field.baby.edit')}
              className={buttonClasses('outline', 'sm', 'shrink-0')}>
              <Pencil className="size-4" /><span className="sr-only sm:not-sr-only">{t('field.mother.edit')}</span>
            </Link>
          )}
        </div>
        <p className="text-sm text-ink-muted">
          {[
            detail.child.gender === 'Male' ? t('field.boy') : detail.child.gender === 'Female' ? t('field.girl') : null,
            ageText(ageDays, t),
            detail.mother?.name ? t('field.motherIs', { mother: detail.mother.name }) : null,
          ].filter(Boolean).join(' · ')}
        </p>
        {/* The colour stays in sight whichever tab is open. */}
        <p className={cn('mt-1 flex items-center gap-1.5 text-sm font-semibold', TONE_CLASSES[status.status].text)}>
          <span className={cn('size-2.5 rounded-full', TONE_CLASSES[status.status].dot)} aria-hidden />{t(`field.short.${status.status}`)}
        </p>
      </div>

      <Tabs<BabyTab>
        fill
        value={tab}
        onChange={setTab}
        items={[
          { value: 'todo', label: t('field.pageTabs.todo'), icon: <ListTodo /> },
          { value: 'charts', label: t('field.pageTabs.charts'), icon: <ChartLine /> },
          { value: 'forms', label: t('field.pageTabs.forms'), icon: <FileText /> },
          { value: 'details', label: t('field.pageTabs.details'), icon: <Info /> },
        ]}
      />

      {tab === 'todo' && (<>
      {done && (
        <p className="flex items-center gap-2 rounded-lg bg-success-50 px-4 py-3 font-semibold text-success-600 dark:bg-success-500/15 dark:text-success-500">
          <CircleCheck className="size-5 shrink-0" />{t('field.baby.visitDone')}
        </p>
      )}

      <StatusCard status={status} />
      {status.danger && (
        <DangerCard
          danger={status.danger}
          childId={childId}
          name={name}
          ageText={ageText(status.danger.age_days ?? ageDays, t)}
          hasSupervisor={plan?.has_supervisor ?? true}
        />
      )}

      {protocolPlan && (
        <FeedingPanel plan={protocolPlan} childId={childId} motherName={detail.mother?.name ?? ''} onChange={setPlan} />
      )}

      {/* The next visit, or start one now */}
      {protocolPlan ? (
        !protocolPlan.dropout && <VisitPlanCard plan={protocolPlan} motherId={motherId} childId={childId} />
      ) : (
      <Card className="flex flex-col gap-3 p-4">
        <h2 className="flex items-center gap-2 font-display text-base font-semibold text-ink">
          <CalendarDays className="size-5 text-primary-ink" />{t('field.baby.nextVisit')}
        </h2>
        {visit ? (
          <p className="text-sm text-ink">
            <b className={visit.now ? (visit.group.late_days > 0 ? 'text-error-600 dark:text-error-400' : 'text-amber-700 dark:text-amber-400') : ''}>
              {visit.now ? (visit.group.late_days > 0 ? t('field.late') : t('field.dueToday')) : shortDay(visit.group.due_on)}
            </b>
            {' — '}{formNames(visit.group.forms.map(f => f.key), t)}
          </p>
        ) : (
          <p className="text-sm text-ink-muted">{t('field.baby.noneThisWeek')}</p>
        )}
        <Link to={startVisit(visit?.now ? visit.group.forms.map(f => f.key) : forms)} className={buttonClasses('primary', 'lg', 'w-full')}>
          {t('field.baby.startVisit')}<ChevronRight className="size-5" />
        </Link>
        <p className="text-center text-xs text-ink-muted">{t('field.baby.visitIs', { forms: formNames(visit?.now ? visit.group.forms.map(f => f.key) : forms, t) })}</p>
      </Card>
      )}
      </>)}

      {tab === 'charts' && (<>
        <Tiles status={status} />
        {detail.who_case
          ? <BabyCharts who={detail.who_case} visits={detail.visits} standards={standards} />
          : <p className="rounded-lg bg-surface-sunken px-4 py-6 text-center text-sm text-ink-muted">{t('field.baby.noCharts')}</p>}
      </>)}

      {tab === 'forms' && (<>
      <h2 className="font-display text-lg font-semibold text-ink">{t('field.baby.newForm')}</h2>
      <div className="flex flex-col divide-y divide-border overflow-hidden rounded-lg border border-border bg-surface">
        {forms.map(f => (f === 'cf' && cfBlocked ? (
          <div key={f} className="flex min-h-14 items-start gap-3 px-4 py-3">
            <Clock className="mt-0.5 size-5 shrink-0 text-ink-faint" />
            <span className="flex-1">
              <span className="flex flex-wrap items-baseline gap-x-2 font-semibold text-ink-muted">
                {t('field.form.cf')}<span className="text-xs font-semibold uppercase tracking-wide text-amber-700 dark:text-amber-400">{t('field.cfGate.label')}</span>
              </span>
              <span className="block text-sm text-ink-muted">{cfBlocked}</span>
            </span>
          </div>
        ) : (
          <Link key={f} to={formRunUrl(f, motherId, childId)} className="flex min-h-14 items-center gap-3 px-4 py-3 font-semibold text-ink hover:bg-surface-sunken">
            <FileText className="size-5 text-primary-ink" />
            <span className="flex-1">{t('field.baby.fillOnly', { form: t(`field.form.${f}`) })}</span>
            <ChevronRight className="size-5 text-ink-muted" />
          </Link>
        )))}
      </div>
      {motherId > 0 && (<>
        <h2 className="font-display text-lg font-semibold text-ink">{t('field.baby.pastForms')}</h2>
        <div className="flex flex-col divide-y divide-border overflow-hidden rounded-lg border border-border bg-surface">
          {PAST_FORMS.map(f => (
            <Link key={f} to={`/mothers/${motherId}/children/${childId}/assessments/${FORM_KEY[f]}`}
              className="flex min-h-14 items-center gap-3 px-4 py-3 font-semibold text-ink hover:bg-surface-sunken">
              <History className="size-5 text-primary-ink" />
              <span className="flex-1">{t('field.baby.pastForm', { form: t(`field.form.${f}`) })}</span>
              <ChevronRight className="size-5 text-ink-muted" />
            </Link>
          ))}
        </div>
      </>)}
      </>)}

      {tab === 'details' && (<>
      <Card className="p-4">
        <h2 className="mb-2 font-display text-base font-semibold text-ink">{t('field.baby.about')}</h2>
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm">
          <Fact label={t('field.baby.dob')} value={detail.child.dob ? `${shortDay(detail.child.dob)} · ${ageText(ageDays, t) ?? ''}` : null} />
          <Fact label={t('field.baby.birthWeight')} value={detail.child.birth_weight != null ? `${detail.child.birth_weight} kg` : null} />
          <Fact label={t('field.baby.birthLength')} value={detail.child.birth_length != null ? `${detail.child.birth_length} cm` : null} />
          <Fact label={t('field.mother.adopted')} value={detail.child.adoption_date ? shortDay(detail.child.adoption_date) : null} />
        </dl>
      </Card>
      <div className="flex flex-col divide-y divide-border overflow-hidden rounded-lg border border-border bg-surface">
        <Link to={`/growth/cases/${childId}?from=baby-${childId}`} className="flex min-h-14 items-center gap-3 px-4 py-3 font-semibold text-ink hover:bg-surface-sunken">
          <Info className="size-5 text-primary-ink" />
          <span className="flex-1">{t('field.baby.allDetails')}</span>
          <ChevronRight className="size-5 text-ink-muted" />
        </Link>
        {motherId > 0 && (
          <Link to={`/mothers/${motherId}/children/${childId}`} className="flex min-h-14 items-center gap-3 px-4 py-3 font-semibold text-ink hover:bg-surface-sunken">
            <Pencil className="size-5 text-primary-ink" />
            <span className="flex-1">{t('field.baby.edit')}</span>
            <ChevronRight className="size-5 text-ink-muted" />
          </Link>
        )}
        {motherId > 0 && (
          <Link to={`/mothers/${motherId}`} className="flex min-h-14 items-center gap-3 px-4 py-3 font-semibold text-ink hover:bg-surface-sunken">
            <ArrowRight className="size-5 text-primary-ink" />
            <span className="flex-1">{t('field.baby.openMother', { mother: detail.mother?.name ?? '' })}</span>
            <ChevronRight className="size-5 text-ink-muted" />
          </Link>
        )}
      </div>
      </>)}

      {/* A growth check was just saved: the chart opens at once. */}
      <Modal
        open={saved}
        onClose={() => (nextUrl ? setAskLeave(true) : closeSaved())}
        size="lg"
        title={<span className="flex items-center gap-2"><Check className="size-5 text-success-600" />{t('field.baby.savedTitle')}</span>}
        footer={nextUrl && nextStep ? (
          <Button size="lg" fullWidth onClick={() => navigate(nextUrl, { replace: true })} iconRight={<ArrowRight className="size-5" />}>
            {t(`flow.next.${nextStep}`, { ns: 'assessments' })}
          </Button>
        ) : (
          <Button size="lg" fullWidth onClick={closeSaved}>{t('field.baby.ok')}</Button>
        )}
      >
        <div className="flex flex-col gap-4">
          <StatusCard status={status} flash />
          <Tiles status={status} />
          {detail.who_case && <BabyCharts who={detail.who_case} visits={detail.visits} standards={standards} large />}
        </div>
      </Modal>

      {/* Leaving with the visit half done (review of 30 Oct 2026: "kindly note
          that only check growth has been filled as a part of this visit —
          do you wish to proceed to fill complementary feeding?"). */}
      <Modal
        open={askLeave}
        onClose={() => setAskLeave(false)}
        size="sm"
        title={t('field.baby.leaveTitle')}
        footer={(
          <>
            <Button variant="ghost" onClick={() => { setAskLeave(false); closeSaved(); }}>{t('field.baby.later')}</Button>
            {nextUrl && <Button onClick={() => navigate(nextUrl, { replace: true })}>{t('field.baby.fillNow')}</Button>}
          </>
        )}
      >
        <p className="text-sm text-ink">{t('field.baby.leaveBody', { forms: formNames(pendingAfterCheck, t) })}</p>
      </Modal>
    </div>
  );
};

export default BabyPage;
