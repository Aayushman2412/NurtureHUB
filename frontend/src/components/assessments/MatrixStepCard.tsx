import React from 'react';
import { useTranslation } from 'react-i18next';
import { DateInput, Select } from '../ui';
import { inputClasses } from '../ui/Input';
import type { FlowMatrixNode, MatrixAnswer, MatrixColumn, MatrixRow } from '../../lib/flowTypes';
import { numberFlagState } from '../../lib/numericField';
import { quantityGap } from './flowRunner';
import { cn } from '../../utils/cn';

/**
 * Learner-facing render of a multi-dropdown matrix: rows (subjects) × columns
 * (dropdowns/inputs). Mirrors the Cuedwell protein-intake grid. Each cell edit
 * calls onChange(rowId, colId, value); the parent stores the whole grid as one
 * JSON-encoded answer value.
 *
 * Column behaviours the admin controls per column:
 *  - learnerHidden: the column is not rendered and collects nothing;
 *  - zeroesRow (frequency-style): when its value is 0, the row's other input
 *    columns are auto-filled with "0" and locked (PCA "0 days" skip rule).
 *
 * Rows carrying a `unit` get a read-only measure column of their own, and the
 * caller passes only the rows currently visible (see visibleMatrixRows).
 */
interface MatrixStepCardProps {
  node: FlowMatrixNode;
  /** The rows to render — already filtered by their `visibleIf`. */
  rows: MatrixRow[];
  value: MatrixAnswer;
  onChange: (rowId: string, colId: string, value: string) => void;
}

const isZero = (v: string | undefined): boolean => v !== undefined && v !== '' && parseFloat(v) === 0;

const Cell: React.FC<{
  col: MatrixColumn;
  value: string;
  disabled?: boolean;
  onChange: (v: string) => void;
}> = ({ col, value, disabled = false, onChange }) => {
  const { t } = useTranslation('assessments');

  if (col.type === 'dropdown') {
    return (
      <Select value={value} disabled={disabled} onChange={e => onChange(e.target.value)}>
        <option value="">{t('runner.selectPlaceholder')}</option>
        {(col.options ?? []).map(o => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </Select>
    );
  }
  if (col.type === 'date') {
    return <DateInput value={value} onChange={onChange} disabled={disabled} />;
  }
  if (col.type === 'datetime') {
    return (
      <input
        type="datetime-local"
        value={value}
        disabled={disabled}
        onChange={e => onChange(e.target.value)}
        className={inputClasses(false, false)}
      />
    );
  }
  if (col.type === 'number') {
    const flag = numberFlagState(value, col.numeric);
    return (
      <div>
        <input
          type="text"
          inputMode="decimal"
          autoComplete="off"
          value={value}
          disabled={disabled}
          onChange={e => onChange(e.target.value)}
          className={inputClasses(!!flag, false)}
        />
        {flag && <p className="mt-1 text-xs text-error-600">{t(`runner.${flag.key}`, flag.params)}</p>}
      </div>
    );
  }
  return (
    <input
      type="text"
      value={value}
      disabled={disabled}
      onChange={e => onChange(e.target.value)}
      className={inputClasses(false, false)}
    />
  );
};

const MatrixStepCard: React.FC<MatrixStepCardProps> = ({ node, rows, value, onChange }) => {
  const { t } = useTranslation('assessments');
  const columns = node.columns.filter(c => !c.learnerHidden);
  const zeroCol = columns.find(c => c.zeroesRow);
  const showUnits = rows.some(r => r.unit);

  /** When the frequency-style column is set to 0, zero-fill and lock the row's
   *  other input columns; clearing/raising it unlocks them (values kept). */
  const handleChange = (rowId: string, col: MatrixColumn, v: string) => {
    onChange(rowId, col.id, v);
    if (col.zeroesRow && isZero(v)) {
      for (const other of columns) {
        if (other.id !== col.id && other.type !== 'text') onChange(rowId, other.id, '0');
      }
    }
  };

  return (
    <>
    {/* Phone: one card per food, its questions one under another — no sideways
        scroll (review of 14 Nov 2026: "we can't expect them to rotate the
        phone just for this section … one cup cooked whole beans will be one
        page … below that three questions will come with the drop downs"). */}
    <div className="flex flex-col gap-3 md:hidden">
      {rows.map(row => {
        const rowZeroed = zeroCol ? isZero(value[row.id]?.[zeroCol.id]) : false;
        const gap = quantityGap(columns, value[row.id]);
        return (
          <div key={row.id} className={cn('rounded-lg border-2 bg-surface p-3.5', gap ? 'border-error-500' : 'border-border')}>
            <p className="font-display text-base font-semibold text-ink">{row.label}</p>
            {row.unit && <p className="text-xs text-ink-muted">{node.unitLabel || t('runner.standardServingUnit')}: {row.unit}</p>}
            {row.helpText && <p className="text-xs text-ink-muted">{row.helpText}</p>}
            <div className="mt-3 flex flex-col gap-3">
              {columns.map(col => (
                <label key={col.id} className="flex flex-col gap-1 text-sm font-medium text-ink">
                  <span>{col.label}{col.required && <span className="ml-0.5 text-error-600">*</span>}</span>
                  <Cell
                    col={col}
                    value={value[row.id]?.[col.id] ?? ''}
                    disabled={rowZeroed && !col.zeroesRow && col.type !== 'text'}
                    onChange={v => handleChange(row.id, col, v)}
                  />
                </label>
              ))}
            </div>
            {gap && <p role="alert" className="mt-2 text-sm font-semibold text-error-600">{t('runner.usualNeeded')}</p>}
          </div>
        );
      })}
    </div>
    <div className="hidden overflow-x-auto md:block">
      <table className="w-full min-w-[32rem] border-collapse text-sm">
        <thead>
          <tr>
            <th className="border-b border-border bg-surface-sunken px-3 py-2.5 text-left" />
            {showUnits && (
              <th className="border-b border-border bg-surface-sunken px-3 py-2.5 text-left align-bottom font-semibold text-ink">
                {node.unitLabel || t('runner.standardServingUnit')}
              </th>
            )}
            {columns.map(col => (
              <th
                key={col.id}
                className="border-b border-border bg-surface-sunken px-3 py-2.5 text-center align-bottom font-semibold text-ink"
              >
                {col.label}
                {col.required && <span className="ml-0.5 text-error-600">*</span>}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map(row => {
            const rowZeroed = zeroCol ? isZero(value[row.id]?.[zeroCol.id]) : false;
            return (
              <tr key={row.id} className="align-top">
                <td className="border-b border-border px-3 py-3 text-left font-medium text-ink">
                  {row.label}
                  {row.helpText && <span className="block text-xs font-normal text-ink-muted">{row.helpText}</span>}
                  {quantityGap(columns, value[row.id]) && (
                    <span role="alert" className="block text-xs font-semibold text-error-600">{t('runner.usualNeeded')}</span>
                  )}
                </td>
                {showUnits && (
                  <td className="border-b border-border px-3 py-3 text-left text-ink-muted">{row.unit || '—'}</td>
                )}
                {columns.map(col => (
                  <td key={col.id} className="border-b border-border px-3 py-3">
                    <Cell
                      col={col}
                      value={value[row.id]?.[col.id] ?? ''}
                      disabled={rowZeroed && !col.zeroesRow && col.type !== 'text'}
                      onChange={v => handleChange(row.id, col, v)}
                    />
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
    </>
  );
};

export default MatrixStepCard;
