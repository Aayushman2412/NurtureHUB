import React, { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Download, Maximize2, X } from 'lucide-react';
import type { GrowthStandardPoint } from '../../api/growth';
import { downloadChartPng, slugify } from '../../lib/chartExport';
import {
  clipStandards,
  formatAge,
  percentileColor,
  PERCENTILE_KEYS,
  sourceComboColor,
  type GrowthPoint,
  type GrowthSeries,
} from '../../lib/growthChart';
import { cn } from '../../utils/cn';

/**
 * One WHO growth chart: percentile background curves (P3/P15/P50/P85/P97,
 * one color each) + per-case visit polylines whose points/segments are
 * colored by the visit's data source (growth / +BF / +CF). Hovering a point
 * shows the visit metrics; clicking drills into the full visit record.
 */
interface GrowthChartProps {
  title: string;
  subtitle?: string;
  xLabel: string;
  yLabel: string;
  standards: GrowthStandardPoint[];
  xDomain: [number, number];
  xTicks: { value: number; label: string }[];
  /** 'age' formats hover x as an age; 'length' as centimetres. */
  xKind: 'age' | 'length';
  series: GrowthSeries[];
  /** Name each case at the end of its line (several cases on one chart). */
  labelSeries?: boolean;
  /** Shorter drawing and tighter card, so two charts fit one phone screen
   *  (review of 30 Oct 2026: "minimalistic space on the top and bottom so
   *  someone will be capable of seeing both weight-for-age and length-for-age
   *  in the same window"). */
  compact?: boolean;
  /** Text under each dot, and the dot's colour — the health worker's chart
   *  shows the percentile in the traffic-light colour (launch review of 19 Oct
   *  2026: "the percentile written below each dot"). */
  pointLabel?: (point: GrowthPoint) => { text: string; color: string } | null;
  onPointClick?: (point: GrowthPoint) => void;
  /** One baby's chart: the y-axis spans the baby's points and only the WHO
   *  curves next to them, so a small change is visible (review of 30 Nov 2026:
   *  "you don't want 8 kg, 10 kg for such a small baby … your growth chart will
   *  expand"). Curves outside the band are clipped. */
  yFocus?: boolean;
}

const CURVES = ['p3', 'p15', 'p50', 'p85', 'p97'] as const;

/** The curve's value nearest to x in the (clipped) standard rows. */
const curveAt = (rows: GrowthStandardPoint[], key: (typeof CURVES)[number], x: number): number => {
  let best = rows[0];
  for (const r of rows) if (Math.abs(r.x - x) < Math.abs(best.x - x)) best = r;
  return best[key];
};

/** Y from the baby's points to the nearest curve under all of them and the
 *  nearest curve over all of them; null with nothing to fit. */
const focusedYDomain = (rows: GrowthStandardPoint[], points: { x: number; y: number }[]): [number, number] | null => {
  if (rows.length === 0 || points.length === 0) return null;
  const below = [...CURVES].reverse().find(k => points.every(p => curveAt(rows, k, p.x) <= p.y));
  const above = CURVES.find(k => points.every(p => curveAt(rows, k, p.x) >= p.y));
  let lo = Math.min(...points.map(p => p.y));
  let hi = Math.max(...points.map(p => p.y));
  if (below) lo = Math.min(lo, ...rows.map(r => r[below]));
  if (above) hi = Math.max(hi, ...rows.map(r => r[above]));
  const pad = (hi - lo) * 0.08 || 0.2;
  // More room below: each dot's percentile is written under it.
  return [lo - pad * 2.5, hi + pad];
};

interface Layout {
  VIEW_W: number;
  VIEW_H: number;
  M: { top: number; right: number; bottom: number; left: number };
  PLOT_W: number;
  PLOT_H: number;
}

/**
 * The drawing's size in SVG units for a chart shown `px` pixels wide: about
 * 1.25 units per pixel, so the 15-unit labels show near 12px on a phone — a
 * fixed 760-unit drawing shrank them to 5px there (review of 19 Oct 2026: "I
 * am not able to read what it is"). Wide screens keep the 760-unit drawing.
 */
const layoutFor = (px: number, compact = false): Layout => {
  const VIEW_W = Math.round(Math.min(760, Math.max(360, px * 1.25)));
  const VIEW_H = Math.round(VIEW_W * (compact ? 0.58 : VIEW_W < 560 ? 0.82 : 0.63));
  const M = { top: 18, right: 46, bottom: 46, left: 52 };
  return { VIEW_W, VIEW_H, M, PLOT_W: VIEW_W - M.left - M.right, PLOT_H: VIEW_H - M.top - M.bottom };
};
const WIDE = layoutFor(10_000);

/** 1-2-5 nice ticks covering [min, max]. */
const niceTicks = (min: number, max: number, target = 8): number[] => {
  const span = Math.max(max - min, 1e-9);
  const raw = span / target;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map(m => m * mag).find(s => span / s <= target) ?? 10 * mag;
  const ticks: number[] = [];
  for (let v = Math.ceil(min / step) * step; v <= max + 1e-9; v += step) {
    ticks.push(Number(v.toFixed(6)));
  }
  return ticks;
};

interface Hover {
  /** Identity of the hovered point, checked against the (re-derived) series. */
  caseId: number;
  x: number;
  y: number;
  /** SVG-space position for placing the tooltip. */
  cx: number;
  cy: number;
  point: GrowthPoint;
}

const GrowthChart: React.FC<GrowthChartProps> = ({
  title,
  subtitle,
  xLabel,
  yLabel,
  standards,
  xDomain,
  xTicks,
  xKind,
  series,
  labelSeries = false,
  compact = false,
  yFocus = false,
  pointLabel,
  onPointClick,
}) => {
  const { t } = useTranslation('growth');
  const clipId = useId();
  const [hover, setHover] = useState<Hover | null>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [boxWidth, setBoxWidth] = useState(608);

  // Measured before the first paint, then kept up to date as the card resizes.
  useLayoutEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    const take = (w: number) => { if (w) setBoxWidth(prev => (Math.abs(prev - w) > 4 ? w : prev)); };
    take(el.getBoundingClientRect().width);
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(entries => take(entries[0]?.contentRect.width ?? 0));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const small = useMemo(() => layoutFor(boxWidth, compact), [boxWidth, compact]);

  useEffect(() => {
    if (!expanded) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setExpanded(false);
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [expanded]);

  const download = async () => {
    if (svgRef.current) await downloadChartPng(svgRef.current, `${slugify(title)}.png`, title, subtitle);
  };

  // A hovered point can disappear when filters/tabs change without a mouse
  // move; drop the tooltip whenever the plotted data changes.
  useEffect(() => setHover(null), [series, xDomain, standards]);

  const clipped = useMemo(() => clipStandards(standards, xDomain), [standards, xDomain]);

  // Points outside the chart's x-domain are not drawn, so they must not stretch
  // the y-axis or suppress the empty-state message either. Everything downstream
  // derives from this clipped set.
  const visibleSeries = useMemo(
    () =>
      series
        .map(s => ({ caseId: s.caseId, points: s.points.filter(p => p.x >= xDomain[0] && p.x <= xDomain[1]) }))
        .filter(s => s.points.length > 0),
    [series, xDomain],
  );

  const yDomain = useMemo<[number, number]>(() => {
    const focused = yFocus ? focusedYDomain(clipped, visibleSeries.flatMap(s => s.points)) : null;
    if (focused) return focused;
    let lo = Infinity;
    let hi = -Infinity;
    for (const row of clipped) {
      lo = Math.min(lo, row.p3);
      hi = Math.max(hi, row.p97);
    }
    for (const s of visibleSeries) {
      for (const p of s.points) {
        lo = Math.min(lo, p.y);
        hi = Math.max(hi, p.y);
      }
    }
    if (!Number.isFinite(lo)) return [0, 1];
    const pad = (hi - lo) * 0.06 || 1;
    return [lo - pad, hi + pad];
  }, [clipped, visibleSeries, yFocus]);

  const yTicks = useMemo(() => niceTicks(yDomain[0], yDomain[1]), [yDomain]);

  const hasData = visibleSeries.length > 0;
  const hoverVisit = hover?.point.visit ?? null;

  const renderPlot = (L: Layout, ref?: React.Ref<SVGSVGElement>, idSuffix = '') => {
    const { VIEW_W, VIEW_H, M, PLOT_W, PLOT_H } = L;
    const sx = (x: number) => M.left + ((x - xDomain[0]) / (xDomain[1] - xDomain[0])) * PLOT_W;
    const sy = (y: number) => M.top + PLOT_H - ((y - yDomain[0]) / (yDomain[1] - yDomain[0])) * PLOT_H;
    const percentilePaths = PERCENTILE_KEYS.map(key => {
      const d = clipped
        .map((row, i) => `${i === 0 ? 'M' : 'L'}${sx(row.x).toFixed(1)},${sy(row[key]).toFixed(1)}`)
        .join(' ');
      const last = clipped[clipped.length - 1];
      return { key, d, labelY: last ? sy(last[key]) : 0 };
    });
    // Thin the x labels so neighbours never touch on a narrow drawing.
    const shownTicks = xTicks.filter(tk => tk.value >= xDomain[0] && tk.value <= xDomain[1]);
    const labelled = shownTicks.filter(tk => tk.label);
    const gap = labelled.length > 1 ? PLOT_W / (labelled.length - 1) : PLOT_W;
    const every = Math.max(1, Math.ceil(30 / gap));
    const keep = new Set(labelled.filter((_, i) => i % every === 0).map(tk => tk.value));
    const cid = `${clipId}${idSuffix}`;
    // Percentile labels stay ~30 units apart, newest first, so close visits do
    // not print over each other (review of 30 Oct 2026); the latest always shows.
    const labelledPoints = new Map<number, Set<number>>();
    if (pointLabel) {
      for (const s of visibleSeries) {
        const keep = new Set<number>();
        let lastX = Infinity;
        for (let i = s.points.length - 1; i >= 0; i -= 1) {
          const x = sx(s.points[i].x);
          if (lastX - x >= 30 && pointLabel(s.points[i])) { keep.add(i); lastX = x; }
        }
        labelledPoints.set(s.caseId, keep);
      }
    }
    return (
      <div className="relative">
        <svg
          ref={ref}
          viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
          className="h-auto w-full select-none"
          role="img"
          aria-label={title}
          data-growth-chart={ref ? '' : undefined}
          data-chart-title={title}
          data-chart-subtitle={subtitle ?? ''}
          onMouseLeave={() => setHover(null)}
        >
          {/* clip curves/series to the plot box so they never overdraw the
              axis tick labels or the right-margin percentile labels */}
          <defs>
            <clipPath id={cid}>
              <rect x={M.left} y={M.top} width={PLOT_W} height={PLOT_H} />
            </clipPath>
          </defs>

          {/* plot frame + grid */}
          <rect
            x={M.left}
            y={M.top}
            width={PLOT_W}
            height={PLOT_H}
            className="fill-transparent stroke-border"
          />
          {shownTicks
            .map(tk => (
              <g key={`x${tk.value}`}>
                <line
                  x1={sx(tk.value)}
                  y1={M.top}
                  x2={sx(tk.value)}
                  y2={M.top + PLOT_H}
                  className="stroke-border"
                  strokeWidth={0.6}
                />
                {tk.label && keep.has(tk.value) && (
                  <text
                    x={sx(tk.value)}
                    y={M.top + PLOT_H + 18}
                    textAnchor="middle"
                    className="fill-ink-muted text-[15px]"
                  >
                    {tk.label}
                  </text>
                )}
              </g>
            ))}
          {yTicks.map(tk => (
            <g key={`y${tk}`}>
              <line
                x1={M.left}
                y1={sy(tk)}
                x2={M.left + PLOT_W}
                y2={sy(tk)}
                className="stroke-border"
                strokeWidth={0.6}
              />
              <text
                x={M.left - 7}
                y={sy(tk) + 4}
                textAnchor="end"
                className="fill-ink-muted text-[15px]"
              >
                {tk}
              </text>
            </g>
          ))}

          {/* axis labels */}
          <text
            x={M.left + PLOT_W / 2}
            y={VIEW_H - 6}
            textAnchor="middle"
            className="fill-ink-muted text-[16px] font-semibold"
          >
            {xLabel}
          </text>
          <text
            x={13}
            y={M.top + PLOT_H / 2}
            textAnchor="middle"
            transform={`rotate(-90 13 ${M.top + PLOT_H / 2})`}
            className="fill-ink-muted text-[16px] font-semibold"
          >
            {yLabel}
          </text>

          {/* WHO percentile curves (clipped to the plot box) */}
          <g clipPath={`url(#${cid})`}>
            {percentilePaths.map(p => (
              <path
                key={p.key}
                d={p.d}
                fill="none"
                stroke={percentileColor(p.key)}
                strokeWidth={1.6}
                opacity={0.85}
              />
            ))}
          </g>
          {/* percentile labels sit in the right margin — NOT clipped; a curve that
              ends outside a focused y-axis gets no label (it would pile up at the edge) */}
          {percentilePaths.filter(p => p.labelY >= M.top - 1 && p.labelY <= M.top + PLOT_H + 1).map(p => (
            <text
              key={`lbl-${p.key}`}
              x={M.left + PLOT_W + 5}
              y={Math.max(M.top + 8, Math.min(M.top + PLOT_H, p.labelY + 3.5))}
              className="text-[13px] font-semibold"
              fill={percentileColor(p.key)}
            >
              {t(`percentiles.${p.key}`)}
            </text>
          ))}

          {/* visit series: a neutral line joins one case's visits; each dot is
              coloured by the forms filled at that visit */}
          <g clipPath={`url(#${cid})`}>
            {visibleSeries.map(s => (
              <g key={s.caseId}>
                {s.points.slice(1).map((p, i) => (
                  <line
                    key={`${s.caseId}-l${i}`}
                    x1={sx(s.points[i].x)}
                    y1={sy(s.points[i].y)}
                    x2={sx(p.x)}
                    y2={sy(p.y)}
                    className="stroke-ink-muted"
                    strokeWidth={1.8}
                    opacity={0.7}
                  />
                ))}
                {s.points.map((p, i) => {
                  const label = pointLabel?.(p) ?? null;
                  return (
                  <g key={`${s.caseId}-p${i}`}>
                  <circle
                    cx={sx(p.x)}
                    cy={sy(p.y)}
                    // Smaller dots, so the percentile curves stay readable
                    // between them (review of 30 Nov 2026: "make the dot little smaller").
                    r={hover && hover.caseId === s.caseId && hover.x === p.x && hover.y === p.y ? 6 : label ? 4.5 : 4}
                    fill={label?.color ?? sourceComboColor(p.combo)}
                    stroke="white"
                    strokeWidth={1.6}
                    className={cn(p.visit && onPointClick && 'cursor-pointer')}
                    onMouseEnter={() =>
                      setHover({ caseId: s.caseId, x: p.x, y: p.y, cx: sx(p.x), cy: sy(p.y), point: p })
                    }
                    onClick={() => p.visit && onPointClick?.(p)}
                  />
                  {label && labelledPoints.get(s.caseId)?.has(i) && (
                    <text
                      x={sx(p.x)}
                      y={sy(p.y) + 22}
                      textAnchor="middle"
                      className="stroke-surface text-[14px] font-semibold"
                      fill={label.color}
                      strokeWidth={3.5}
                      paintOrder="stroke"
                    >
                      {label.text}
                    </text>
                  )}
                  </g>
                  );
                })}
              </g>
            ))}
          </g>

          {/* each case named at its last point, when several share the chart */}
          {labelSeries && visibleSeries.map(s => {
            const last = s.points[s.points.length - 1];
            const name = last.case.child.name;
            const nearRight = sx(last.x) > M.left + PLOT_W * 0.75;
            return (
              <text
                key={`name-${s.caseId}`}
                x={sx(last.x) + (nearRight ? -8 : 8)}
                y={sy(last.y) - 8}
                textAnchor={nearRight ? 'end' : 'start'}
                className="fill-ink stroke-surface text-[13px] font-semibold"
                strokeWidth={3}
                paintOrder="stroke"
              >
                {name.length > 18 ? `${name.slice(0, 17)}…` : name}
              </text>
            );
          })}

          {!hasData && (
            <text
              x={M.left + PLOT_W / 2}
              y={M.top + PLOT_H / 2}
              textAnchor="middle"
              className="fill-ink-faint text-[15px]"
            >
              {t('chart.noData')}
            </text>
          )}
        </svg>

        {/* hover tooltip — anchored at the point, flipped away from edges so it
            stays inside the card at the plot borders */}
        {hover && (() => {
          const nearLeft = hover.cx < M.left + PLOT_W * 0.2;
          const nearRight = hover.cx > M.left + PLOT_W * 0.8;
          const nearTop = hover.cy < M.top + PLOT_H * 0.3;
          const tx = nearLeft ? '-8px' : nearRight ? 'calc(-100% + 8px)' : '-50%';
          const ty = nearTop ? '14px' : 'calc(-100% - 12px)';
          return (
          <div
            className="pointer-events-none absolute z-10 w-56 max-w-[calc(100vw-3rem)] rounded-lg border border-border
                       bg-surface-raised p-3 text-xs shadow-(--shadow-hover)"
            style={{
              left: `${(hover.cx / VIEW_W) * 100}%`,
              top: `${(hover.cy / VIEW_H) * 100}%`,
              transform: `translate(${tx}, ${ty})`,
            }}
          >
            <div className="mb-1 flex items-center gap-1.5">
              <span
                className="inline-block size-2.5 rounded-full"
                style={{ background: sourceComboColor(hover.point.combo) }}
              />
              <span className="font-semibold text-ink">{hover.point.case.child.name}</span>
            </div>
            <div className="space-y-0.5 text-ink-muted">
              <div>{t('tooltip.source')}: {t(`sources.${hover.point.combo}`)}</div>
              {hoverVisit ? (
                <>
                  <div>
                    {hoverVisit.date}
                    {hoverVisit.age_days != null && ` · ${t('tooltip.age')} ${formatAge(hoverVisit.age_days)}`}
                  </div>
                  {hoverVisit.weight != null && (
                    <div>{t('tooltip.weight')}: <b className="text-ink">{hoverVisit.weight.toFixed(3)} kg</b></div>
                  )}
                  {hoverVisit.length != null && (
                    <div>{t('tooltip.length')}: <b className="text-ink">{hoverVisit.length.toFixed(1)} cm</b></div>
                  )}
                </>
              ) : (
                <>
                  {hover.point.case.child.birth_weight != null && (
                    <div>{t('tooltip.weight')}: <b className="text-ink">{hover.point.case.child.birth_weight.toFixed(3)} kg</b></div>
                  )}
                  {hover.point.case.child.birth_length != null && (
                    <div>{t('tooltip.length')}: <b className="text-ink">{hover.point.case.child.birth_length.toFixed(1)} cm</b></div>
                  )}
                </>
              )}
              <div>
                {hover.point.case.mother.name}
                {hover.point.case.learner.name ? ` · ${hover.point.case.learner.name}` : ''}
              </div>
              {xKind === 'length' && hoverVisit?.age_days != null && (
                <div>{t('tooltip.age')}: {formatAge(hoverVisit.age_days)}</div>
              )}
            </div>
            {hoverVisit && onPointClick && (
              <div className="mt-1.5 border-t border-border pt-1.5 font-semibold text-primary-ink">
                {t('tooltip.clickForDetails')}
              </div>
            )}
          </div>
          );
        })()}
      </div>
    );
  };

  return (
    <div className={cn('rounded-lg border border-border bg-surface ', compact ? 'px-2.5 pb-1.5 pt-2' : 'p-4')}>
      <div className={cn('flex items-start justify-between gap-2', compact ? 'mb-0' : 'mb-2')}>
        <div>
          <h3 className="font-display text-sm font-semibold text-ink">{title}</h3>
          {subtitle && <p className="text-xs text-ink-muted">{subtitle}</p>}
        </div>
        <div className="flex shrink-0 gap-1">
          <button
            type="button"
            onClick={download}
            title={t('chart.download')}
            aria-label={t('chart.download')}
            className="flex size-11 items-center justify-center rounded-lg text-ink-faint transition-colors hover:bg-surface-sunken hover:text-ink sm:size-7"
          >
            <Download className="size-4" />
          </button>
          <button
            type="button"
            onClick={() => setExpanded(true)}
            title={t('chart.expand')}
            aria-label={t('chart.expand')}
            className="flex size-11 items-center justify-center rounded-lg text-ink-faint transition-colors hover:bg-surface-sunken hover:text-ink sm:size-7"
          >
            <Maximize2 className="size-4" />
          </button>
        </div>
      </div>

      <div ref={boxRef}>{renderPlot(small, svgRef)}</div>

      {expanded && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
          role="dialog"
          aria-modal="true"
          aria-label={title}
          onClick={() => setExpanded(false)}
        >
          <div
            className="max-h-[92vh] w-full max-w-5xl overflow-auto rounded-lg border border-border bg-surface p-5 shadow-(--shadow-hover)"
            onClick={e => e.stopPropagation()}
          >
            <div className="mb-3 flex items-start justify-between gap-2">
              <div>
                <h3 className="font-display text-lg font-semibold text-ink">{title}</h3>
                {subtitle && <p className="text-sm text-ink-muted">{subtitle}</p>}
              </div>
              <div className="flex shrink-0 gap-1">
                <button
                  type="button"
                  onClick={download}
                  title={t('chart.download')}
                  aria-label={t('chart.download')}
                  className="rounded-lg p-2 text-ink-muted transition-colors hover:bg-surface-sunken hover:text-ink"
                >
                  <Download className="size-5" />
                </button>
                <button
                  type="button"
                  onClick={() => setExpanded(false)}
                  title={t('chart.close')}
                  aria-label={t('chart.close')}
                  className="rounded-lg p-2 text-ink-muted transition-colors hover:bg-surface-sunken hover:text-ink"
                >
                  <X className="size-5" />
                </button>
              </div>
            </div>
            {renderPlot(WIDE, undefined, '-modal')}
          </div>
        </div>
      )}
    </div>
  );
};

export default GrowthChart;
