import React from 'react';
import { useTranslation } from 'react-i18next';
import type { UrgentBaby } from '../../api/today';
import { cn } from '../../utils/cn';

type Grades = NonNullable<NonNullable<UrgentBaby['priority']>['grades']>;

const RED = 'bg-error-500 text-white';
const YELLOW = 'bg-amber-400 text-gray-950';

/**
 * The baby's malnutrition in the words health workers know, each on its
 * colour (review of 30 Nov 2026, Dr Rupal: "they understand what is SAM, SUW,
 * MUW … if you write it, it becomes easier … rather than guessing what is red,
 * what is yellow"). Severe is red, moderate yellow; a normal or mildly low
 * measure gets no badge ("if baby is normal then you don't need to put a
 * green flag").
 */
const NutritionBadges: React.FC<{ grades?: Grades; faltering?: boolean; className?: string }> = ({
  grades, faltering, className,
}) => {
  const { t } = useTranslation('dashboard');
  const badges: { key: string; tone: string }[] = [];
  const add = (indicator: keyof Grades, severe: string, moderate: string) => {
    const g = grades?.[indicator];
    if (g === 'severe') badges.push({ key: severe, tone: RED });
    else if (g === 'moderate') badges.push({ key: moderate, tone: YELLOW });
  };
  add('wasting', 'sam', 'mam');
  add('underweight', 'suw', 'muw');
  add('stunting', 'severeStunting', 'moderateStunting');
  if (faltering) badges.push({ key: 'faltering', tone: YELLOW });
  if (badges.length === 0) return null;
  return (
    <span className={cn('flex flex-wrap gap-1', className)}>
      {badges.map(b => (
        <span key={b.key} title={t(`field.badge.${b.key}Full`)}
          className={cn('rounded-md px-1.5 py-0.5 text-xs font-bold tracking-wide', b.tone)}>
          {t(`field.badge.${b.key}`)}
        </span>
      ))}
    </span>
  );
};

export default NutritionBadges;
