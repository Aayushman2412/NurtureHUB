import React from 'react';
import { cn } from '../../utils/cn';

export interface TabItem<T extends string = string> {
  value: T;
  label: React.ReactNode;
  icon?: React.ReactNode;
}

export interface TabsProps<T extends string = string> {
  value: T;
  onChange: (value: T) => void;
  items: TabItem<T>[];
  className?: string;
  /**
   * Equal-width tabs, the icon above a short label, like the phone's bottom
   * bar — up to four fit a phone with no sideways scroll (review of 29 Nov
   * 2026: "split these things as four different windows, like how here one,
   * two, three, four are there").
   */
  fill?: boolean;
}

/** Controlled tab bar: a rule under the row, a heavier brand rule under the open tab. */
function Tabs<T extends string = string>({ value, onChange, items, className, fill = false }: TabsProps<T>) {
  return (
    <div role="tablist" className={cn('flex gap-1 border-b border-border', fill ? 'overflow-hidden' : 'overflow-x-auto', className)}>
      {items.map(item => {
        const active = item.value === value;
        return (
          <button
            key={item.value}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => onChange(item.value)}
            className={cn(
              'cursor-pointer -mb-px border-b-2 transition-colors',
              fill
                ? 'flex min-h-14 min-w-0 flex-1 flex-col items-center justify-center gap-0.5 px-1 py-1.5 text-xs leading-tight [&>svg]:size-5'
                : 'inline-flex items-center gap-2 whitespace-nowrap px-3.5 py-2.5 text-sm',
              active
                ? 'border-primary font-semibold text-primary-ink'
                : 'border-transparent font-medium text-ink-muted hover:border-border-strong hover:text-ink',
            )}
          >
            {item.icon}
            {fill ? <span className="max-w-full truncate">{item.label}</span> : item.label}
          </button>
        );
      })}
    </div>
  );
}

export default Tabs;
