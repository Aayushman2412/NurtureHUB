import React from 'react';
import { cn } from '../../utils/cn';
import type { FlowOption, VerdictDef } from '../../lib/flowTypes';
import { resolveAssetUrl } from '../../lib/flowGraph';
import VerdictChip from './VerdictChip';

export interface OptionCardProps {
  option: FlowOption;
  selected: boolean;
  onToggle: () => void;
  /** Admin switch: show the option's image (falls back to the letter tile). */
  showMedia?: boolean;
  /**
   * The resolved verdict definition to reveal on selection, or null to reveal
   * nothing (verdict timing is 'after'/'never', or the option has no verdict).
   */
  verdictDef?: VerdictDef | null;
  /** 'tile' = picture on top; 'row' = one slim line with a tick circle (no
   *  pictures to show); 'chip' = a small box, for counts like "3 days". */
  layout?: 'tile' | 'row' | 'chip';
  /** Several answers may be picked: a square box instead of a round one. */
  multi?: boolean;
}

/**
 * The box or circle beside an answer. Picked, it fills with a neutral blue —
 * no tick and no green (review of 14 Nov 2026: "instead of this tick mark just
 * make it a selected thing … it should be just a filled box … it feels as
 * though I'm going through revision of my online test which is showing me the
 * right answers"); square when several answers may be picked ("whenever you
 * have a select multiple it should be square").
 */
const Indicator: React.FC<{ selected: boolean; multi: boolean; className?: string }> = ({ selected, multi, className }) => (
  <span aria-hidden className={cn('flex size-6 shrink-0 items-center justify-center border-2',
    multi ? 'rounded-md' : 'rounded-full',
    selected ? 'border-choice-500 bg-choice-500' : 'border-ink-faint bg-surface', className)}>
    {selected && <span className={cn('size-2.5 bg-white', multi ? 'rounded-sm' : 'rounded-full')} />}
  </span>
);

/**
 * A large tappable answer card: media (image/gif) on top — or a warm initial
 * letter tile when there is none — label below, ring + check when selected,
 * and a soft verdict chip revealed after selection.
 */
const OptionCard: React.FC<OptionCardProps> = ({
  option,
  selected,
  onToggle,
  showMedia = true,
  verdictDef = null,
  layout = 'tile',
  multi = false,
}) => {
  const media = showMedia ? option.media[0] : undefined;
  const initial = (option.label.trim()[0] ?? '?').toUpperCase();

  // Without a picture, a big letter tile only pushes the other answers off the
  // screen (review of 30 Oct 2026: "this big boxes for each of the days is not
  // essential").
  if (layout !== 'tile') {
    return (
      <button
        type="button"
        onClick={onToggle}
        aria-pressed={selected}
        className={cn(
          'flex min-h-14 cursor-pointer items-center gap-3 rounded-lg border-2 bg-surface px-3.5 py-2 text-left transition-colors',
          'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/50',
          layout === 'chip' && 'justify-center px-2 text-center',
          selected ? 'border-choice-500 bg-choice-50 dark:bg-choice-500/15' : 'border-border hover:border-border-strong',
        )}
      >
        {layout === 'row' && <Indicator selected={selected} multi={multi} />}
        <span className="flex min-w-0 flex-col items-start gap-1">
          <span className="text-sm font-semibold leading-snug text-ink">{option.label}</span>
          {selected && verdictDef && <VerdictChip def={verdictDef} className="animate-overlay-in" />}
        </span>
      </button>
    );
  }

  return (
    <button
      type="button"
      onClick={onToggle}
      aria-pressed={selected}
      className={cn(
        'group relative flex cursor-pointer flex-col overflow-hidden rounded-lg border-2 bg-surface text-left',
        'transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/50 focus-visible:ring-offset-2 focus-visible:ring-offset-background',
        selected
          ? 'border-choice-500 ring-2 ring-choice-500/25'
          : 'border-border hover:border-border-strong ',
      )}
    >
      {media ? (
        <img
          src={resolveAssetUrl(media.url)}
          alt=""
          loading="lazy"
          draggable={false}
          className="aspect-[4/3] w-full select-none object-cover"
        />
      ) : (
        <div
          aria-hidden
          className="flex aspect-[4/3] w-full items-center justify-center bg-surface-sunken"
        >
          <span className="font-display text-4xl font-semibold text-brand-300 dark:text-brand-800">
            {initial}
          </span>
        </div>
      )}

      <div className="flex flex-1 flex-col items-start gap-1.5 p-3">
        <span className="text-sm font-semibold leading-snug text-ink">{option.label}</span>
        {selected && verdictDef && (
          <VerdictChip def={verdictDef} className="animate-overlay-in" />
        )}
      </div>

      {/* picked: the same filled box as the rows, top right */}
      <Indicator selected={selected} multi={multi} className="absolute right-2 top-2" />
    </button>
  );
};

export default OptionCard;
