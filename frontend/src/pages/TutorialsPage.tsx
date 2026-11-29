import React, { useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { getStages } from '../api/tutorials';
import { getTests } from '../api/tests';
import { getResultsList, getTopicReport, type TestTopicReport } from '../api/results';
import { useToast } from '../context/ToastContext';
import { Play, Check, CheckCircle, ChevronRight, Clock, Lock } from 'lucide-react';
import { Badge, Card, Chip, EmptyState, PageLoader } from '../components/ui';
import TestPhaseCard, { type PhaseAttempt, type PhaseTest } from '../components/tests/TestPhaseCard';
import { cn } from '../utils/cn';

interface Tutorial {
  id: number;
  stage_id: number;
  title: string;
  description: string;
  module_number: string;
  duration_minutes: number;
  video_url: string;
  gradient_colors: string;
  order_index: number;
  is_completed: boolean;
}

interface Stage {
  id: number;
  title: string;
  description: string;
  order_index: number;
  stage_type?: 'tutorials' | 'test';
  is_locked: boolean;
  tutorials_completed: number;
  total_tutorials: number;
  tutorials: Tutorial[];
  test: { id: number } | null;
}

const filters = [
  { key: 'all', labelKey: 'filters.all' },
  { key: 'completed', labelKey: 'filters.completed' },
  { key: 'uncompleted', labelKey: 'filters.uncompleted' },
] as const;

type FilterKey = (typeof filters)[number]['key'];

const isTestPhase = (s: Stage) => !!s.test && (s.stage_type === 'test' || s.tutorials.length === 0);

/** Every phase at a glance, one row each; the open one is highlighted
 *  (review of 29 Nov 2026: "the moment they enter into this window they must
 *  be able to see what are the multiple stages; only then they will go into
 *  individual ones"). */
const PhaseList: React.FC<{
  stages: Stage[];
  openId: number | null;
  testDone: (s: Stage) => boolean;
  onOpen: (id: number) => void;
}> = ({ stages, openId, testDone, onOpen }) => {
  const { t } = useTranslation('tutorials');
  return (
    <nav aria-label={t('phases.title')} className="flex flex-col gap-2">
      <h2 className="font-display text-lg font-semibold text-ink">{t('phases.title')}</h2>
      <ol className="flex flex-col divide-y divide-border overflow-hidden rounded-lg border border-border bg-surface">
        {stages.map((s, i) => {
          const test = isTestPhase(s);
          const done = test ? testDone(s) : s.total_tutorials > 0 && s.tutorials_completed >= s.total_tutorials;
          const open = s.id === openId;
          const status = s.is_locked && !test ? t('locked')
            : test ? (done ? t('phases.testDone') : t('phases.test'))
            : t('phases.videos', { done: s.tutorials_completed, total: s.total_tutorials });
          return (
            <li key={s.id}>
              <button
                type="button"
                onClick={() => onOpen(s.id)}
                aria-current={open ? 'step' : undefined}
                className={cn('flex min-h-14 w-full items-center gap-3 px-4 py-2.5 text-left',
                  open ? 'bg-primary-soft' : 'hover:bg-surface-sunken')}
              >
                <span className={cn('flex size-8 shrink-0 items-center justify-center rounded-full text-sm font-semibold',
                  done ? 'bg-success-500 text-white' : open ? 'bg-primary text-white' : 'bg-surface-sunken text-ink-muted')}>
                  {done ? <Check className="size-4" /> : s.is_locked && !test ? <Lock className="size-3.5" /> : i + 1}
                </span>
                <span className="min-w-0 flex-1">
                  <span className={cn('block truncate font-semibold', open ? 'text-primary-ink' : 'text-ink')}>{s.title}</span>
                  <span className="block text-xs text-ink-muted">{status}</span>
                </span>
                <ChevronRight className="size-5 shrink-0 text-ink-faint" />
              </button>
            </li>
          );
        })}
      </ol>
    </nav>
  );
};

/**
 * Tutorials & Tests — the whole training in one place (review of 18 Oct
 * 2026: "videos and tests are alternating in the project flow … combine both
 * of them in a single section"). Video phases list their videos; test phases
 * show the test, its attempts with their reviews and the learner's
 * topic-wise score, where the old separate Assessments page used to.
 */
const TutorialsPage: React.FC = () => {
  const [stages, setStages] = useState<Stage[]>([]);
  const [tests, setTests] = useState<PhaseTest[]>([]);
  const [attempts, setAttempts] = useState<PhaseAttempt[]>([]);
  const [reports, setReports] = useState<TestTopicReport[]>([]);
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState<FilterKey>('all');
  const [params, setParams] = useSearchParams();

  const { t } = useTranslation('tutorials');
  const { showToast } = useToast();
  const navigate = useNavigate();

  const loadStages = async () => {
    try {
      const [data, testList, attemptList] = await Promise.all([
        getStages(), getTests().catch(() => []), getResultsList().catch(() => []),
      ]);
      setStages(data);
      setTests(testList);
      setAttempts(attemptList);
      getTopicReport().then(setReports).catch(() => { /* optional */ });
    } catch {
      showToast(t('toast.loadStagesFailed'), 'error');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadStages();
  }, []);

  const handleTutorialClick = (stage: Stage, tut: Tutorial) => {
    if (stage.is_locked) {
      showToast(t('toast.phaseLocked'), 'warning');
      return;
    }
    navigate(`/tutorials/${tut.id}`);
  };

  if (loading) return <PageLoader label={t('loading')} />;

  const totalModules = stages.reduce((acc, s) => acc + s.tutorials.length, 0);
  const testById = new Map(tests.map(x => [x.id, x]));
  const totalTests = stages.filter(isTestPhase).length;
  const testDone = (s: Stage) => !!s.test && attempts.some(a => a.test_id === s.test!.id);
  // The phase shown: the one asked for in the address, else where the learner
  // is now — the first open phase not yet finished — else the last open one.
  const current = stages.find(s => !s.is_locked && (isTestPhase(s) ? !testDone(s) : s.tutorials_completed < s.total_tutorials))
    ?? [...stages].reverse().find(s => !s.is_locked) ?? stages[0];
  const asked = stages.find(s => String(s.id) === params.get('phase'));
  const openId = (asked ?? current)?.id ?? null;
  const openPhase = (id: number) => {
    const p = new URLSearchParams(params);
    p.set('phase', String(id));
    setParams(p, { replace: true });
  };
  const visibleStages = stages
    .filter(stage => stage.id === openId)
    .map(stage => ({
      stage,
      filtered: stage.tutorials.filter(t => {
        if (filter === 'completed') return t.is_completed;
        if (filter === 'uncompleted') return !t.is_completed;
        return true;
      }),
    }))
    // The filter is about videos: test phases always stay in the flow.
    .filter(({ stage, filtered }) => filter === 'all' || isTestPhase(stage) || filtered.length > 0);

  return (
    <div className="flex flex-col gap-6">
      {stages.length > 1 && <PhaseList stages={stages} openId={openId} testDone={testDone} onOpen={openPhase} />}

      {/* Filters */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex gap-2">
          {filters.map(f => (
            <Chip key={f.key} selected={filter === f.key} onClick={() => setFilter(f.key)}>
              {t(f.labelKey)}
            </Chip>
          ))}
        </div>
        <p className="text-[13px] text-ink-faint">{t('curriculumCount', { total: totalModules, tests: totalTests })}</p>
      </div>

      {visibleStages.length === 0 ? (
        <EmptyState
          icon={<Play />}
          title={t('empty.title')}
          description={t('empty.description')}
        />
      ) : (
        <div className="flex flex-col gap-10">
          {visibleStages.map(({ stage, filtered }) => (
            <div key={stage.id} className="flex flex-col gap-5">
              {/* Stage header */}
              <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-1 border-b border-border pb-3">
                <div>
                  <div className="flex items-center gap-2">
                    <h3 className="font-display text-xl font-semibold text-ink">{stage.title}</h3>
                    {stage.is_locked && !isTestPhase(stage) && (
                      <Badge variant="error">
                        <Lock className="size-2.5" /> {t('locked')}
                      </Badge>
                    )}
                  </div>
                  <p className="mt-1 max-w-3xl text-sm leading-snug text-ink-muted">{stage.description}</p>
                </div>
                {!stage.is_locked && !isTestPhase(stage) && (
                  <span className="whitespace-nowrap text-[13px] font-semibold text-primary-ink">
                    {t('stageProgress', {
                      completed: stage.tutorials_completed,
                      total: stage.total_tutorials,
                    })}
                  </span>
                )}
              </div>

              {/* A test phase: the test itself, its attempts and the topic-wise score */}
              {isTestPhase(stage) ? (
                testById.get(stage.test!.id) ? (
                  <TestPhaseCard
                    test={testById.get(stage.test!.id)!}
                    attempts={attempts.filter(a => a.test_id === stage.test!.id)}
                    report={reports.find(r => r.test_id === stage.test!.id)}
                  />
                ) : (
                  <div className="rounded-lg border border-dashed border-border-control p-8 text-center text-sm text-ink-faint">
                    {t('testNotReady')}
                  </div>
                )
              ) : filtered.length === 0 ? (
                <div className="rounded-lg border border-dashed border-border-control p-8 text-center text-sm text-ink-faint">
                  {t('empty.description')}
                </div>
              ) : (
                <div className="grid grid-cols-1 gap-6 sm:grid-cols-2 xl:grid-cols-3">
                  {filtered.map(tut => (
                    <Card
                      key={tut.id}
                      interactive={!stage.is_locked}
                      locked={stage.is_locked}
                      onClick={() => handleTutorialClick(stage, tut)}
                      className="flex flex-col overflow-hidden"
                    >
                      {/* Thumbnail */}
                      <div className="group relative flex h-40 items-center justify-center bg-gray-900 text-white">
                        <span className="flex size-12 items-center justify-center rounded-full border-2 border-white/80 transition-colors group-hover:bg-white/15">
                          <Play className="ml-0.5 size-5 fill-white stroke-none" />
                        </span>
                        <span className="absolute left-3 top-3 rounded bg-gray-950/60 px-2 py-1 text-[12px] font-semibold ">
                          {tut.module_number}
                        </span>
                        {tut.is_completed && (
                          <span className="absolute right-3 top-3 flex items-center gap-1 rounded bg-success-500 px-2 py-1 text-[12px] font-semibold">
                            <CheckCircle className="size-3" /> {t('completedBadge')}
                          </span>
                        )}
                      </div>

                      {/* Body */}
                      <div className="flex flex-1 flex-col justify-between p-5">
                        <div>
                          <h4 className="mb-2 font-display text-base font-semibold leading-tight text-ink">{tut.title}</h4>
                          <p className={cn('text-[13px] leading-snug text-ink-muted', 'line-clamp-2')}>
                            {tut.description}
                          </p>
                        </div>
                        <div className="mt-4 flex items-center gap-1.5 border-t border-border pt-3 text-xs text-ink-faint">
                          <Clock className="size-3.5" />
                          <span>{t('durationMinutes', { minutes: tut.duration_minutes })}</span>
                        </div>
                      </div>
                    </Card>
                  ))}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
};

export default TutorialsPage;
