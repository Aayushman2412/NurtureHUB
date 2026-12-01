import React, { useEffect, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import {
  Baby, CalendarDays, ChevronRight, CircleCheck, CloudUpload, FileText, History, Info, ListTodo, MessageCircle, Pencil, Plus,
} from 'lucide-react';
import { waLink } from '../../lib/whatsapp';
import { buttonClasses, Card, PageHeader, PageLoader, Tabs } from '../../components/ui';
import { useTabParam } from '../../hooks/useTabParam';
import LearnerMotherCard from '../../components/mothers/LearnerMotherCard';
import VisitRow from '../../components/field/VisitRow';
import { useToast } from '../../context/ToastContext';
import { getMother, type Mother } from '../../api/mothers';
import { listChildren, type ChildListItem } from '../../api/children';
import { formRunUrl, getToday, type CaseRow, type TodayView } from '../../api/today';
import { flowString } from '../../lib/careFlow';
import { formNames, shortDay, visitUrl } from '../../components/field/fieldText';
import { TONE_CLASSES } from '../../lib/babyStatus';
import { usePendingSync } from '../../offline/usePendingSync';
import { SYNC_DONE_EVENT } from '../../offline/sync';
import { cn } from '../../utils/cn';

const Row: React.FC<{ label: string; value: React.ReactNode }> = ({ label, value }) => (
  <div className="flex justify-between gap-4 border-b border-border py-2 text-sm last:border-b-0">
    <span className="text-ink-muted">{label}</span>
    <span className="text-right font-medium text-ink">{value ?? '—'}</span>
  </div>
);

/** The mother page's tabs, as on the baby page (review of 29 Nov 2026:
 *  "mother's forms will come into mother's section only … you can shift
 *  mother to the right because mother's details very rarely"). */
type MotherTab = 'todo' | 'babies' | 'forms' | 'details';
const MOTHER_TABS: readonly MotherTab[] = ['todo', 'babies', 'forms', 'details'];

/**
 * One mother, for the health worker (launch review of 19 Oct 2026): what to
 * do now first, then her babies (each opens the baby's page), then her own
 * forms, then her registration details — one tab each, so the worker goes
 * straight to the part she wants instead of scrolling.
 */
const MotherDetailPage: React.FC = () => {
  const { id } = useParams();
  const motherId = Number(id);
  const [params] = useSearchParams();
  const { t } = useTranslation('mother');
  const { t: tf } = useTranslation('dashboard');
  const { showToast } = useToast();
  const [mother, setMother] = useState<Mother | null>(null);
  const [children, setChildren] = useState<ChildListItem[]>([]);
  const [today, setToday] = useState<TodayView | null>(null);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useTabParam<MotherTab>(MOTHER_TABS);
  // Children registered offline under THIS mother show as "waiting to sync"
  // cards — hiding them here invited duplicate registrations.
  const { items: pendingItems } = usePendingSync();
  const pendingChildren = pendingItems.filter(
    i => i.kind === 'child' && Number(i.route.motherId) === motherId,
  );

  useEffect(() => {
    const load = () =>
      Promise.all([getMother(motherId), listChildren(motherId)])
        .then(([m, kids]) => { setMother(m); setChildren(kids); })
        .catch(() => showToast(t('detail.loadFailed'), 'error'))
        .finally(() => setLoading(false));
    void load();
    getToday().then(setToday).catch(() => { /* what to do now is optional offline */ });
    // A queued child that just synced should appear in the real list.
    const onSync = () => void load();
    window.addEventListener(SYNC_DONE_EVENT, onSync);
    return () => window.removeEventListener(SYNC_DONE_EVENT, onSync);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [motherId]);

  if (loading) return <PageLoader label={t('detail.loading')} className="min-h-60" />;
  if (!mother) return null;

  const row: CaseRow | undefined = today?.cases.find(c => c.mother_id === motherId);
  const now = today?.today.filter(g => g.mother_id === motherId) ?? [];
  // Her own forms here; each baby's visit sits on the baby's row (review of
  // 30 Oct 2026: "baby of Priyanka two times it has been repeated here").
  const motherNow = now.filter(g => g.child_id == null);
  const babyNow = (childId: number) => now.find(g => g.child_id === childId);
  // Days from today to a date (negative = past).
  const daysTo = (ymd: string) => {
    const [y, m, d] = ymd.split('-').map(Number);
    const to = new Date(y, m - 1, d);
    const from = new Date();
    from.setHours(0, 0, 0, 0);
    return Math.round((to.getTime() - from.getTime()) / 86_400_000);
  };
  const nextDue = row?.next ?? null;
  const nextIn = nextDue ? daysTo(nextDue.due_on) : null;
  const finish = today?.finish.find(f => f.mother_id === motherId);
  const statusOf = (childId: number) => row?.children.find(k => k.id === childId)?.status ?? 'none';
  const pregnant = children.length === 0 && (row?.type ?? 'anc') === 'anc';
  const babiesDue = children.filter(c => babyNow(c.id));

  /** One baby: opens the baby's page; Start when a visit is due now. */
  const babyRow = (c: ChildListItem) => {
    const st = statusOf(c.id);
    const visit = babyNow(c.id);
    return (
      <div key={c.id} className="flex min-h-16 items-center gap-3 rounded-lg border border-border bg-surface p-3.5">
        <Link to={`/babies/${c.id}`} className="flex min-w-0 flex-1 items-center gap-3">
          <span className="inline-flex shrink-0 text-primary-ink">
            <Baby className="size-5" />
          </span>
          <span className="min-w-0 flex-1">
            <span className="block truncate font-display text-base font-semibold text-ink">{c.child_name || tf('field.baby')}</span>
            <span className={cn('flex items-center gap-1.5 text-sm font-semibold', TONE_CLASSES[st].text)}>
              <span className={cn('size-2.5 rounded-full', TONE_CLASSES[st].dot)} aria-hidden />{tf(`field.short.${st}`)}
            </span>
            {visit && (
              <span className="block text-xs text-ink-muted">
                {formNames(visit.forms.map(f => f.key), tf)} · {visit.late_days > 0 ? tf('field.late') : tf('field.dueToday')}
              </span>
            )}
          </span>
        </Link>
        {visit ? (
          <Link to={visitUrl(motherId, c.id, visit.forms.map(f => f.key))} className={buttonClasses('primary', 'sm', 'shrink-0')}>
            {tf('field.start')}<ChevronRight className="size-4" />
          </Link>
        ) : <ChevronRight className="size-5 shrink-0 text-ink-faint" />}
      </div>
    );
  };

  return (
    <div className="mx-auto flex w-full max-w-2xl flex-col gap-5">
      <PageHeader
        title={mother.mother_name}
        description={[row?.type && row.type !== 'unknown' ? tf(`field.type.${row.type}`) : null, mother.village, mother.mother_uid]
          .filter(Boolean).join(' · ')}
        backTo="/mothers"
        actions={(
          <span className="flex gap-2">
            {/* The learner reaches the mother on WhatsApp, not by a phone call
                (review of 30 Nov 2026: "even for learners … if they are going
                to connect with mothers, better to go through WhatsApp"). */}
            {waLink(mother.mobile) && (
              <a href={waLink(mother.mobile, tf('field.mother.waText', { name: mother.mother_name })) ?? undefined}
                target="_blank" rel="noopener noreferrer" title={tf('field.mother.whatsapp')} aria-label={tf('field.mother.whatsapp')}
                className={buttonClasses('outline', 'sm')}>
                <MessageCircle className="size-4 text-[#128C7E]" /><span className="sr-only sm:not-sr-only">WhatsApp</span>
              </a>
            )}
            <Link to={`/mothers/${motherId}/edit`} title={tf('field.mother.edit')} aria-label={tf('field.mother.edit')}
              className={buttonClasses('outline', 'sm')}>
              <Pencil className="size-4" /><span className="sr-only sm:not-sr-only">{tf('field.mother.edit')}</span>
            </Link>
          </span>
        )}
      />

      <Tabs<MotherTab>
        fill
        value={tab}
        onChange={setTab}
        items={[
          { value: 'todo', label: tf('field.pageTabs.todo'), icon: <ListTodo /> },
          { value: 'babies', label: tf('field.pageTabs.babies'), icon: <Baby /> },
          { value: 'forms', label: tf('field.pageTabs.forms'), icon: <FileText /> },
          { value: 'details', label: tf('field.pageTabs.details'), icon: <Info /> },
        ]}
      />

      {tab === 'todo' && (<>
      {params.get('done') === '1' && (
        <p className="flex items-center gap-2 rounded-lg bg-success-50 px-4 py-3 font-semibold text-success-600 dark:bg-success-500/15 dark:text-success-500">
          <CircleCheck className="size-5 shrink-0" />{tf('field.baby.visitDone')}
        </p>
      )}

      {row && (
        <p className={cn('flex items-center gap-2.5 rounded-lg px-4 py-3 font-semibold', TONE_CLASSES[row.status].soft, TONE_CLASSES[row.status].text)}>
          <span className={cn('size-3.5 shrink-0 rounded-full', TONE_CLASSES[row.status].dot)} aria-hidden />
          {tf(`field.rowStatus.${row.status}`)} — {tf(`field.reason.${row.reason}`, { defaultValue: tf('field.reason.low') })}
        </p>
      )}

      {/* What to do now */}
      {/* Her visits at a glance (review of 30 Oct 2026: adoption date, visit
          one, the next visit with "2 days to go" — blinking when it is today
          or tomorrow). */}
      {mother.adoption_date && (
        <Card className="p-4">
          <h2 className="mb-2 flex items-center gap-2 font-display text-base font-semibold text-ink">
            <CalendarDays className="size-5 text-primary-ink" />{tf('field.mother.visits')}
          </h2>
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm">
            <dt className="text-ink-muted">{tf('field.mother.adopted')}</dt>
            <dd className="font-semibold text-ink">{shortDay(mother.adoption_date)}</dd>
            <dt className="text-ink-muted">{tf('field.mother.firstVisit')}</dt>
            <dd className="font-semibold text-ink">{shortDay(mother.adoption_date)}</dd>
            {nextDue && nextIn != null && (
              <>
                <dt className="text-ink-muted">{tf('field.mother.nextVisit')}</dt>
                <dd className={cn('font-semibold', nextIn <= 1 ? 'animate-pulse text-error-600 dark:text-error-400' : 'text-ink')}>
                  {shortDay(nextDue.due_on)} · {nextIn < 0 ? tf('field.late')
                    : nextIn === 0 ? tf('field.dueToday') : tf('field.mother.daysToGo', { count: nextIn })}
                  <span className="block text-xs font-normal text-ink-muted">{formNames(nextDue.forms, tf)}</span>
                </dd>
              </>
            )}
          </dl>
        </Card>
      )}

      {(finish || motherNow.length > 0) && (
        <section className="flex flex-col gap-2.5">
          <h2 className="font-display text-lg font-semibold text-ink">{tf('field.mother.doNow')}</h2>
          {finish && (
            <Link
              to={finish.missing === 'protein'
                ? formRunUrl('protein', motherId, null, flowString('reg', finish.then))
                : `/mothers/${motherId}/children/new?flow=${flowString('reg', finish.then)}`}
              className="flex min-h-14 items-center gap-3 rounded-lg border border-dashed border-amber-500/60 bg-surface p-3.5 hover:bg-surface-sunken"
            >
              <span className="min-w-0 flex-1 font-semibold text-amber-700 dark:text-amber-400">{tf(`field.finish.${finish.missing}`)}</span>
              <ChevronRight className="size-5 shrink-0 text-ink-muted" />
            </Link>
          )}
          {motherNow.map(g => <VisitRow key="m" g={g} />)}
        </section>
      )}

      {/* Her babies' visits due now, so everything pending is on this one tab. */}
      {babiesDue.length > 0 && (
        <section className="flex flex-col gap-2.5">
          <h2 className="font-display text-lg font-semibold text-ink">{tf('field.mother.babies')}</h2>
          {babiesDue.map(babyRow)}
        </section>
      )}
      {!finish && motherNow.length === 0 && babiesDue.length === 0 && (
        <p className="rounded-lg bg-surface-sunken px-4 py-6 text-center text-sm text-ink-muted">{tf('field.mother.nothingNow')}</p>
      )}
      </>)}

      {/* Babies */}
      {tab === 'babies' && (
      <section className="flex flex-col gap-2.5">
        {pendingChildren.map(item => (
          <div key={item.id} className="flex items-center gap-3 rounded-lg border border-dashed border-border p-3">
            <CloudUpload className="size-5 shrink-0 text-amber-600" />
            <div className="min-w-0 flex-1">
              <div className="truncate text-sm font-semibold text-ink">{item.label}</div>
              <div className="text-xs text-ink-muted">{t('pendingSyncHint', { ns: 'offline' })}</div>
            </div>
          </div>
        ))}
        {children.map(babyRow)}
        <Link to={`/mothers/${motherId}/children/new`} className={buttonClasses('outline', 'md', 'w-full min-h-12')}>
          <Plus className="size-5" />{t('detail.addChild')}
        </Link>
      </section>
      )}

      {/* Her own forms */}
      {tab === 'forms' && (
      <section className="flex flex-col gap-2.5">
        <h2 className="font-display text-lg font-semibold text-ink">{tf('field.mother.forms')}</h2>
        <div className="flex flex-col divide-y divide-border overflow-hidden rounded-lg border border-border bg-surface">
          {(pregnant ? (['anc', 'protein'] as const) : (['protein'] as const)).map(f => (
            <Link key={f} to={formRunUrl(f, motherId, null)} className="flex min-h-14 items-center gap-3 px-4 py-3 font-semibold text-ink hover:bg-surface-sunken">
              <FileText className="size-5 text-primary-ink" />
              <span className="flex-1">{tf('field.baby.fillOnly', { form: tf(`field.form.${f}`) })}</span>
              <ChevronRight className="size-5 text-ink-muted" />
            </Link>
          ))}
          <Link to={`/mothers/${motherId}/assessments/mother_protein_intake`} className="flex min-h-14 items-center gap-3 px-4 py-3 text-sm font-semibold text-ink-muted hover:bg-surface-sunken">
            <History className="size-5" />
            <span className="flex-1">{tf('field.mother.pastProtein')}</span>
            <ChevronRight className="size-5" />
          </Link>
          {pregnant && (
            <Link to={`/mothers/${motherId}/assessments/antenatal`} className="flex min-h-14 items-center gap-3 px-4 py-3 text-sm font-semibold text-ink-muted hover:bg-surface-sunken">
              <History className="size-5" />
              <span className="flex-1">{tf('field.mother.pastAnc')}</span>
              <ChevronRight className="size-5" />
            </Link>
          )}
        </div>
      </section>
      )}

      {/* Her registration details: rarely needed, so the last tab */}
      {tab === 'details' && (
        <>
          <LearnerMotherCard mother={mother} showProteinAction={false} />
          <Card className="p-5">
            <h3 className="mb-3 font-display text-lg font-semibold text-ink">{t('detail.clinical')}</h3>
            <Row label={t('detail.rowAge')} value={mother.mother_age ? t('detail.ageValue', { n: mother.mother_age }) : null} />
            <Row label={t('detail.rowWeightHeight')} value={mother.weight && mother.height ? t('detail.weightHeightValue', { weight: mother.weight, height: mother.height }) : null} />
            <Row label={t('detail.rowLmp')} value={mother.lmp} />
            <Row label={t('detail.rowEdd')} value={`${mother.edd_lmp || '—'} / ${mother.edd_records || '—'}`} />
            <Row label={t('detail.rowGestational')} value={mother.gestational_weeks != null ? t('detail.gestationalValue', { weeks: mother.gestational_weeks, days: mother.gestational_days }) : null} />
            <Row label={t('detail.rowMobile')} value={mother.mobile} />
          </Card>
        </>
      )}
    </div>
  );
};

export default MotherDetailPage;
