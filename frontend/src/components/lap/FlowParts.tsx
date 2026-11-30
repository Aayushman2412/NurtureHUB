import React from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowDown, CircleHelp } from 'lucide-react';
import { cn } from '../../utils/cn';

/**
 * The pieces of the LAP flowchart (pages/admin/AdminLapPage): steps, yes/no
 * questions, arrows and the form chips. Plain HTML so it reads on a projector,
 * reflows on a phone and prints. Colour is never the only cue: every chip
 * carries its form code and every branch its Yes/No word.
 */

/** The code's form keys (app/visit_protocol.py) — mother forms, baby forms, feeding forms. */
const TONE: Record<string, string> = {
  mf: 'border-brand-200 bg-brand-50 text-brand-800 dark:border-brand-500/40 dark:bg-brand-500/10 dark:text-brand-200',
  anc: 'border-brand-200 bg-brand-50 text-brand-800 dark:border-brand-500/40 dark:bg-brand-500/10 dark:text-brand-200',
  protein: 'border-brand-200 bg-brand-50 text-brand-800 dark:border-brand-500/40 dark:bg-brand-500/10 dark:text-brand-200',
  chf: 'border-info-500/40 bg-info-50 text-info-600 dark:border-info-500/70 dark:bg-info-500/20 dark:text-ink',
  gm: 'border-info-500/40 bg-info-50 text-info-600 dark:border-info-500/70 dark:bg-info-500/20 dark:text-ink',
  bf: 'border-success-200 bg-success-50 text-success-800 dark:border-success-500/40 dark:bg-success-500/10 dark:text-success-200',
  cf: 'border-success-200 bg-success-50 text-success-800 dark:border-success-500/40 dark:bg-success-500/10 dark:text-success-200',
};

export const FormChip: React.FC<{ form: string; n?: number }> = ({ form, n }) => {
  const { t } = useTranslation('admin');
  const code = t(`lap.code.${form}`);
  return (
    <span title={t(`lap.form.${form}`)}
      className={cn('inline-flex items-center rounded-md border px-1.5 py-0.5 text-xs font-bold tabular-nums', TONE[form])}>
      {n ? `${code}-${n}` : code}
    </span>
  );
};

export const Forms: React.FC<{ forms: readonly string[]; numbered?: Record<string, number> }> = ({ forms, numbered }) => (
  <span className="inline-flex flex-wrap items-center gap-1">
    {forms.map(f => <FormChip key={f} form={f} n={numbered?.[f]} />)}
  </span>
);

export const Down: React.FC<{ label?: string }> = ({ label }) => (
  <div className="flex flex-col items-center py-1 text-ink-faint" aria-hidden={!label}>
    <span className="h-3 w-px bg-border-strong" />
    {label && <span className="my-0.5 rounded-full bg-surface-sunken px-2 text-xs font-semibold text-ink-muted">{label}</span>}
    <ArrowDown className="size-4" />
  </div>
);

type StepTone = 'start' | 'step' | 'action' | 'stop' | 'end';
const STEP_TONE: Record<StepTone, string> = {
  start: 'border-primary bg-brand-50 dark:bg-brand-500/10',
  step: 'border-border bg-surface',
  action: 'border-amber-500/60 bg-amber-50 dark:bg-amber-500/10',
  stop: 'border-error-500/60 bg-error-50 dark:bg-error-500/10',
  end: 'border-success-500/60 bg-success-50 dark:bg-success-500/10',
};

export const Step: React.FC<{ title: React.ReactNode; tone?: StepTone; children?: React.ReactNode; className?: string }> = ({
  title, tone = 'step', children, className,
}) => (
  <div className={cn('w-full rounded-lg border-2 px-4 py-3 text-center shadow-xs', STEP_TONE[tone], className)}>
    <p className="font-semibold text-ink">{title}</p>
    {children && <div className="mt-1.5 flex flex-wrap items-center justify-center gap-1.5 text-sm text-ink-muted">{children}</div>}
  </div>
);

/** A yes/no question with its two branches side by side (stacked on a phone). */
export const Decision: React.FC<{
  question: React.ReactNode;
  yes: React.ReactNode;
  no: React.ReactNode;
  yesLabel?: string;
  noLabel?: string;
}> = ({ question, yes, no, yesLabel, noLabel }) => {
  const { t } = useTranslation('admin');
  return (
    <div className="flex w-full flex-col items-center">
      <div className="flex w-full items-center justify-center gap-2 rounded-lg border-2 border-dashed border-amber-500 bg-amber-50 px-4 py-3 text-center font-semibold text-ink dark:bg-amber-500/10">
        <CircleHelp className="size-5 shrink-0 text-amber-600" aria-hidden />
        <span>{question}</span>
      </div>
      <div className="mt-1 grid w-full gap-4 sm:grid-cols-2">
        <div className="flex flex-col items-center"><Down label={yesLabel ?? t('lap.yes')} />{yes}</div>
        <div className="flex flex-col items-center"><Down label={noLabel ?? t('lap.no')} />{no}</div>
      </div>
    </div>
  );
};

/** A column of steps, centred, narrow enough to follow with the eye. */
export const Flow: React.FC<{ children: React.ReactNode; className?: string }> = ({ children, className }) => (
  <div className={cn('mx-auto flex w-full max-w-2xl flex-col items-center', className)}>{children}</div>
);
