import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  Check,
  CheckCircle2,
  ListChecks,
  Plus,
  Share2,
} from 'lucide-react';
import { Alert, Badge, Button, Card, PageLoader, ProgressRing, Tabs } from '../../components/ui';
import { cn } from '../../utils/cn';
import { getFormDefinition, getResponse } from '../../api/forms';
import type { FlowSchema, FormResponseDetail, QuestionDisplayOverride } from '../../lib/flowTypes';
import {
  DEFAULT_DISPLAY,
  DEFAULT_VERDICTS,
  PROTEIN_HIGH_TOTAL_G,
  PROTEIN_REPEAT_DAYS,
  PROTEIN_TARGET_HQ_G,
  PROTEIN_TARGET_TOTAL_G,
  findVerdict,
  resolveDisplay,
  resolveQuestionDisplay,
  resolveVerdicts,
} from '../../lib/flowTypes';
import ActionCard from '../../components/assessments/ActionCard';
import SendClipsToMother from '../../components/assessments/SendClipsToMother';
import { nextInFlow, parseFlow } from '../../lib/careFlow';
import { formatDisplayDate } from '../../components/assessments/flowRunner';

const AssessmentPlanPage: React.FC = () => {
  const { responseId } = useParams();
  const id = Number(responseId);
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const flow = parseFlow(searchParams.get('flow'));
  const { t, i18n } = useTranslation('assessments');

  const [resp, setResp] = useState<FormResponseDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [display, setDisplay] = useState(DEFAULT_DISPLAY);
  const [verdictDefs, setVerdictDefs] = useState(DEFAULT_VERDICTS);
  /** questionId -> that question's display override (from the definition). */
  const [overrides, setOverrides] = useState<Record<string, QuestionDisplayOverride>>({});

  /** Effective settings for one answered question (form defaults + override). */
  const displayFor = useCallback(
    (nodeId: string) => resolveQuestionDisplay(display, overrides[nodeId]),
    [display, overrides],
  );

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setLoadError(false);
    getResponse(id)
      .then(async r => {
        if (cancelled) return;
        setResp(r);
        // The admin's learner-visibility switches live on the form definition.
        // A failure here must not break the plan — fall back to showing everything.
        try {
          const def = await getFormDefinition(r.form_key);
          if (cancelled) return;
          const s = def.schema_json as FlowSchema;
          setDisplay(resolveDisplay(s?.display));
          setVerdictDefs(resolveVerdicts(s?.verdicts));
          const map: Record<string, QuestionDisplayOverride> = {};
          for (const node of Object.values(s?.nodes ?? {})) {
            const qs = node.kind === 'section' ? node.children : [node];
            for (const q of qs) if (q.kind === 'question' && q.display) map[q.id] = q.display;
          }
          setOverrides(map);
        } catch {
          /* keep the defaults */
        }
      })
      .catch(() => {
        if (!cancelled) setLoadError(true);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [id]);

  // Green answers ("doing well") and red answers with NO attached action —
  // the actioned ones render as ActionCards instead. When the admin has hidden
  // actions there are no such cards, so every red answer falls back to here
  // rather than disappearing from the plan entirely.
  // Two windows, what needs work first (review of 14 Nov 2026: "doing well and
  // not doing well should be two windows like how the first page is there …
  // I would prefer not doing appropriately to be the first … if I see all the
  // greens I may be tempted to press next").
  const [side, setSide] = useState<'attention' | 'well'>('attention');
  const { doingWell, reviewItems } = useMemo(() => {
    const well: { key: string; question: string; labels: string[] }[] = [];
    const review: { key: string; question: string; label: string }[] = [];
    // Score by the verdict's polarity, not its id — a form may define its own
    // verdicts, and only `scoring` says which side of the ledger they fall on.
    const scoringOf = (v: string | null) => findVerdict(verdictDefs, v)?.scoring ?? 'neutral';
    for (const ans of resp?.answers_json ?? []) {
      const positives = ans.selected.filter(s => scoringOf(s.verdict) === 'positive');
      if (positives.length > 0) {
        well.push({ key: ans.nodeId, question: ans.question, labels: positives.map(s => s.label) });
      }
      for (const sel of ans.selected) {
        const negative = scoringOf(sel.verdict) === 'negative';
        if (negative && (!displayFor(ans.nodeId).actions || sel.action.type === 'none')) {
          review.push({ key: `${ans.nodeId}-${sel.optionId}`, question: ans.question, label: sel.label });
        }
      }
    }
    return { doingWell: well, reviewItems: review };
  }, [resp, displayFor, verdictDefs]);

  if (loading) return <PageLoader label={t('plan.loading')} className="min-h-60" />;

  if (loadError || !resp) {
    return (
      <div className="mx-auto flex max-w-3xl flex-col gap-4">
        <Alert variant="error" title={t('common.loadFailedTitle')}>
          {t('common.loadFailedBody')}
        </Alert>
        <div>
          <Button variant="outline" onClick={() => navigate('/mothers')}>
            {t('common.back')}
          </Button>
        </div>
      </div>
    );
  }

  const summary = resp.summary_json ?? { green: 0, red: 0, neutral: 0, answered: 0, total: 0 };
  const denom = summary.green + summary.red;
  const pct = denom > 0 ? (summary.green / denom) * 100 : 100;
  const allGreen = summary.red === 0 && summary.green > 0;
  // Admin can hide coaching actions form-wide or per question; still stored.
  const actions = (resp.actions_json ?? []).filter(a => displayFor(a.nodeId).actions);
  const isDraft = resp.status === 'draft';

  // Mother-level responses (child_id null) link to the mother-level assessment
  // path; child-level ones keep the child in the path.
  const historyUrl = resp.child_id != null
    ? `/mothers/${resp.mother_id}/children/${resp.child_id}/assessments/${resp.form_key}`
    : `/mothers/${resp.mother_id}/assessments/${resp.form_key}`;
  const runUrl = `${historyUrl}/run`;
  // In a guided run (lib/careFlow) the plan's one button goes on to the next
  // form of the visit — the worker does not go back to look for it.
  const nextStep = flow ? (flow.rest[0] ?? 'done') : null;
  const formTitle = t(`common.formTitle.${resp.form_key}`, { defaultValue: resp.form_key });

  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-6">
      {isDraft && (
        <Alert variant="warning" title={t('plan.draftNotice')}>
          <button
            type="button"
            onClick={() => navigate(`${runUrl}?responseId=${resp.id}`)}
            className="cursor-pointer font-semibold text-primary-ink underline underline-offset-2"
          >
            {t('plan.continueDraft')}
          </button>
        </Alert>
      )}

      {/* Score header */}
      <Card accent={allGreen ? 'success' : undefined} className="relative overflow-hidden p-6 sm:p-8">
        <div className="flex flex-col items-center gap-5 text-center sm:flex-row sm:gap-6 sm:text-left">
          {/* A form with no LAP verdicts has nothing to score — "0 of 0 as per
              LAP" meant nothing to the reader (review of 30 Oct 2026). */}
          {denom > 0 ? (
            <ProgressRing
              value={pct}
              size={108}
              strokeWidth={9}
              className="shrink-0 text-success-500"
              label={
                <span className="text-lg">
                  {summary.green}
                  <span className="text-sm text-ink-muted">/{denom}</span>
                </span>
              }
            />
          ) : (
            <CheckCircle2 aria-hidden className="size-14 shrink-0 text-success-500" />
          )}
          <div className="min-w-0">
            <h2 className="font-display text-xl font-semibold text-ink sm:text-2xl">
              {denom > 0 ? t('plan.scoreTitle', { green: summary.green, total: denom }) : t('plan.savedTitle')}
            </h2>
            <p className="mt-1 text-sm text-ink-muted">
              {formTitle}
              {(resp.child_name ?? resp.mother_name) ? ` · ${resp.child_name ?? resp.mother_name}` : ''} ·{' '}
              {formatDisplayDate(resp.assessment_date, i18n.language)}
            </p>
            {allGreen ? (
              <p className="mt-2 inline-flex items-center gap-1.5 text-sm font-semibold text-success-600 dark:text-success-500">
                <CheckCircle2 className="size-4" aria-hidden />
                {t('plan.allGreen')}
              </p>
            ) : (
              summary.red > 0 && (
                <p className="mt-2 text-sm text-ink-muted">
                  {t('plan.scoreSub', { red: summary.red })}
                </p>
              )
            )}
          </div>
        </div>
      </Card>

      {/* Computed protein-intake totals (protein form only) */}
      {summary.protein && (
        <Card className="p-5">
          <h3 className="font-display text-lg font-semibold text-ink">{t('plan.proteinTitle')}</h3>
          <p className="mt-0.5 text-sm text-ink-muted">{t('plan.proteinSub')}</p>
          <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
            {(
              [
                ['proteinTotal24', summary.protein.total24],
                ['proteinHq24', summary.protein.hq24],
                ['proteinDailyAvg', summary.protein.dailyAvg],
                ['proteinHqDailyAvg', summary.protein.hqDailyAvg],
              ] as const
            ).map(([key, grams]) => {
              // The 24-hour total is the number the review threshold is about.
              const flagged = key === 'proteinTotal24' && summary.protein?.high24;
              return (
                <div
                  key={key}
                  className={cn(
                    'rounded-lg border px-3 py-3 text-center',
                    flagged
                      ? 'border-error-500/50 bg-error-50 dark:bg-error-500/10'
                      : 'border-border bg-surface-sunken/50',
                  )}
                >
                  <div className={cn('font-display text-xl font-semibold', flagged ? 'text-error-600' : 'text-ink')}>
                    {grams}g
                  </div>
                  <div className="mt-0.5 text-[12px] font-semibold leading-snug text-ink-muted">
                    {t(`plan.${key}`)}
                  </div>
                </div>
              );
            })}
          </div>
          {summary.protein.high24 && (
            <Alert variant="error" title={t('plan.proteinHighTitle')} className="mt-4">
              {t('plan.proteinHighBody', {
                grams: summary.protein.total24,
                threshold: PROTEIN_HIGH_TOTAL_G,
              })}
            </Alert>
          )}
          <ProteinAction total={summary.protein.total24} hq={summary.protein.hq24} assessedOn={resp.assessment_date} />
        </Card>
      )}

      {/* What went well vs what needs work, side by side. The two lists are
          peers — burying the positives behind an expander made every plan read
          as a list of failures. Left = doing well, right = needs attention. */}
      {(doingWell.length > 0 || actions.length > 0 || reviewItems.length > 0) && (
        <div className="flex flex-col gap-5">
          <Tabs<'attention' | 'well'>
            value={side}
            onChange={setSide}
            className="[&>button]:min-h-12 [&>button]:flex-1 [&>button]:justify-center [&>button]:text-base"
            items={[
              { value: 'attention', label: `${t('plan.needsAttentionTitle')} (${actions.length + reviewItems.length})`, icon: <AlertCircle className="size-4 text-error-500" /> },
              { value: 'well', label: `${t('plan.doingWellTitle')} (${doingWell.length})`, icon: <CheckCircle2 className="size-4 text-success-500" /> },
            ]}
          />
          {/* Doing well */}
          {side === 'well' && (
          <section>
            <div className="flex items-center gap-2">
              <CheckCircle2 className="size-5 text-success-500" aria-hidden />
              <h3 className="font-display text-lg font-semibold text-ink">{t('plan.doingWellTitle')}</h3>
              <Badge variant="success">{doingWell.length}</Badge>
            </div>
            <p className="mt-1 text-sm text-ink-muted">{t('plan.doingWellSub')}</p>
            {doingWell.length === 0 ? (
              <Card className="mt-4 p-5 text-sm text-ink-muted">{t('plan.doingWellEmpty')}</Card>
            ) : (
              <Card className="mt-4 flex flex-col gap-3 p-5">
                {doingWell.map(item => (
                  <div key={item.key}>
                    <div className="text-sm font-semibold text-ink">{item.question}</div>
                    <div className="mt-0.5 flex items-start gap-1.5 text-sm text-success-600 dark:text-success-500">
                      <Check className="mt-0.5 size-3.5 shrink-0" aria-hidden />
                      <span>{item.labels.join(', ')}</span>
                    </div>
                  </div>
                ))}
              </Card>
            )}
          </section>
          )}

          {/* Needs attention — the coaching to-do list, plus any red answer that
              carries no coaching action of its own. */}
          {side === 'attention' && (
          <section>
            <div className="flex items-center gap-2">
              <AlertCircle className="size-5 text-error-500" aria-hidden />
              <h3 className="font-display text-lg font-semibold text-ink">
                {t('plan.needsAttentionTitle')}
              </h3>
              <Badge variant="error">{actions.length + reviewItems.length}</Badge>
            </div>
            <p className="mt-1 text-sm text-ink-muted">{t('plan.needsAttentionSub')}</p>
            {resp.mother_id != null && (
              <div className="mt-4"><SendClipsToMother motherId={resp.mother_id} actions={actions} /></div>
            )}
            {actions.length === 0 && reviewItems.length === 0 ? (
              <Card className="mt-4 p-5 text-sm text-ink-muted">{t('plan.needsAttentionEmpty')}</Card>
            ) : (
              <div className="mt-4 flex flex-col gap-4">
                {actions.map((a, i) => (
                  <ActionCard
                    key={`${a.nodeId}-${a.optionId}-${i}`}
                    item={a}
                    index={i}
                    verdictDef={
                      displayFor(a.nodeId).verdictTiming !== 'never'
                        ? findVerdict(verdictDefs, a.verdict)
                        : null
                    }
                  />
                ))}
                {reviewItems.length > 0 && (
                  <Card className="p-5">
                    <div className="flex items-center gap-2">
                      <ListChecks className="size-5 text-error-500" aria-hidden />
                      <h3 className="font-display font-semibold text-ink">{t('plan.reviewTitle')}</h3>
                      <Badge variant="error">{reviewItems.length}</Badge>
                    </div>
                    <p className="mt-1 text-sm text-ink-muted">{t('plan.reviewSub')}</p>
                    <ul className="mt-3 flex flex-col gap-2.5">
                      {reviewItems.map(item => (
                        <li key={item.key} className="flex items-start gap-2.5 text-sm">
                          <span
                            aria-hidden
                            className="mt-1.5 size-2 shrink-0 rounded-full bg-error-500/70"
                          />
                          <span>
                            <span className="font-semibold text-ink">{item.question}</span>
                            <span className="text-ink-muted"> — {item.label}</span>
                          </span>
                        </li>
                      ))}
                    </ul>
                  </Card>
                )}
              </div>
            )}
          </section>
          )}
        </div>
      )}

      {/* Footer navigation */}
      {nextStep ? (
        <div className="sticky bottom-0 z-10 -mx-5 border-t border-border bg-surface px-5 py-3 sm:mx-0 sm:rounded-lg sm:border">
          <Button size="lg" fullWidth onClick={() => navigate(nextInFlow(flow, resp.mother_id ?? 0, resp.child_id ?? null), { replace: true })}
            iconRight={<ArrowRight className="size-5" />}>
            {t(`flow.next.${nextStep}`)}
          </Button>
        </div>
      ) : (
      <div className="flex flex-col gap-3 sm:flex-row">
        <Button
          variant="outline"
          onClick={() => navigate(historyUrl)}
          iconLeft={<ArrowLeft className="size-4" />}
        >
          {t('plan.backToAssessments')}
        </Button>
        <Button onClick={() => navigate(runUrl)} iconLeft={<Plus className="size-4" />}>
          {t('plan.newAssessment')}
        </Button>
      </div>
      )}
    </div>
  );
};

const DAY_MS = 86_400_000;
const plusDays = (iso: string, n: number) =>
  new Date(Date.parse(`${iso.slice(0, 10)}T00:00:00Z`) + n * DAY_MS).toISOString().slice(0, 10);

/**
 * What the worker does next about the mother's protein (review of 14 Nov
 * 2026: "if it is less than 80 grams … or less than 40 of high quality
 * protein then … show the video … share the recipes on WhatsApp … after 15
 * days fill the protein form again"). Below either target: the action and
 * the date of the next form. Both met: one more such form ends the protein
 * form for good (the LAP needs two in a row).
 */
const ProteinAction: React.FC<{ total: number; hq: number; assessedOn: string }> = ({ total, hq, assessedOn }) => {
  const { t, i18n } = useTranslation('assessments');
  const next = formatDisplayDate(plusDays(assessedOn, PROTEIN_REPEAT_DAYS), i18n.language);
  const met = total >= PROTEIN_TARGET_TOTAL_G && hq >= PROTEIN_TARGET_HQ_G;
  if (met) {
    return (
      <Alert variant="success" title={t('plan.proteinMetTitle')} className="mt-4">
        {t('plan.proteinMetBody', { date: next })}
      </Alert>
    );
  }
  const share = `https://wa.me/?text=${encodeURIComponent(t('plan.proteinShareText'))}`;
  return (
    <Alert variant="warning" title={t('plan.proteinActionTitle')} className="mt-4">
      <p>{t('plan.proteinActionGap', { total, hq, totalTarget: PROTEIN_TARGET_TOTAL_G, hqTarget: PROTEIN_TARGET_HQ_G })}</p>
      <ol className="mt-2 list-decimal space-y-1 pl-5">
        <li>{t('plan.proteinStepVideo')}</li>
        <li>{t('plan.proteinStepShare')}</li>
        <li>{t('plan.proteinStepRepeat', { date: next })}</li>
      </ol>
      <a
        href={share}
        target="_blank"
        rel="noopener noreferrer"
        className="mt-3 inline-flex min-h-11 items-center gap-2 rounded-lg bg-success-600 px-4 text-sm font-semibold text-white hover:bg-success-700"
      >
        <Share2 className="size-4" aria-hidden />
        {t('plan.proteinShare')}
      </a>
    </Alert>
  );
};

export default AssessmentPlanPage;
