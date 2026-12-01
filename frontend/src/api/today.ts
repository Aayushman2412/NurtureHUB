import client from './client';

/** The health worker's home (launch review of 19 Oct 2026) — backend
 *  GET /api/dashboard/today, app/fieldplan.py. Her own cases only. */

export type FormCode = 'gm' | 'bf' | 'cf' | 'anc' | 'protein';
export type Tone = 'green' | 'yellow' | 'red';
export type Status = Tone | 'none';

/** A baby to act on today (app/fieldplan._danger): severely low weight for
 *  age, severely thin for length, or 10 % of the weight lost since the last check. */
export interface BabyDanger {
  kind: 'very_low_weight' | 'very_thin' | 'big_loss';
  weight: number | null;
  age_days: number | null;
  loss_pct: number | null;
}

export interface BabyStatus {
  status: Status;
  /** weight_fell | not_gaining | low_wfa | low_lfa | low_wfl | no_growth_check */
  reasons: string[];
  danger?: BabyDanger | null;
  see_within_days: number | null;
  latest: {
    date: string;
    age_days: number | null;
    weight: number | null;
    length: number | null;
    wfa: { pct: number | null; tone: Tone | null };
    lfa: { pct: number | null; tone: Tone | null };
    wfl: { grade: 'normal' | 'mild' | 'moderate' | 'severe' | null; tone: Tone | null };
  } | null;
  previous: { date: string; weight: number | null; wfa_pct: number | null } | null;
}

export interface TaskForm { key: FormCode; late_days: number; missing: number }

export interface TaskGroup {
  mother_id: number;
  mother_name: string;
  child_id: number | null;
  child_name: string | null;
  forms: TaskForm[];
  late_days: number;
  due_on: string;
  /** November 2026 protocol: a pregnancy visit from 35 weeks first asks
   *  "Has the delivery happened?". */
  ask_delivery?: boolean;
  /** The baby's age today ("Baby of Komal · 5 mo"). */
  age_days?: number | null;
  /** Completed weeks of pregnancy today, for a visit to the mother. */
  weeks?: number | null;
}

export interface UrgentBaby {
  mother_id: number;
  mother_name: string;
  child_id: number;
  child_name: string;
  status: Status;
  reasons: string[];
  see_within_days: number;
  forms: FormCode[];
  last_check: string | null;
  /** The day to see the baby by ("visit by Sun"). */
  visit_by?: string;
  danger?: BabyDanger | null;
  /** Visit protocol of Nov 2026 (app/growth_priority.py): the list is ordered by it. */
  priority?: {
    tier: 1 | 2 | 3 | null;
    score: number;
    /** The latest check's grades (app/growth_priority.py), for the SAM / SUW / MUW words. */
    grades?: Partial<Record<'wasting' | 'underweight' | 'stunting', 'severe' | 'moderate' | 'mild' | 'normal'>>;
    faltering?: boolean;
  } | null;
}

/** One bar of "My progress": a form's done against expected by today, and
 *  how many fall due in the next 7 days. `anc_pf` = pregnancy check + protein. */
export interface ProgressBar { key: 'gm' | 'bf' | 'cf' | 'anc_pf'; done: number; expected: number; soon: number }

export interface ProgressView {
  /** November 2026 protocol only: visit days due by today, made, made within ±2 days. */
  visits: { due: number; made: number; on_time: number } | null;
  forms: ProgressBar[];
  /** This week's forms: done, due in all; whom to finish to be back on track. */
  week: { done: number; due: number; finish: string[]; more: number };
}

export interface CaseRow {
  mother_id: number;
  mother_name: string;
  mother_uid: string;
  type: 'anc' | 'pnc_lt5' | 'pnc_ge5' | 'sn' | 'unknown' | null;
  status: Status;
  /** all_done | late | due_today | finish_registration | edd_passed | dropped_out | a baby reason */
  reason: string;
  next: { due_on: string; forms: FormCode[]; child_id: number | null } | null;
  children: ({ id: number; name: string; uid: string; gender: string | null; age_days: number | null } & BabyStatus)[];
}

/** Today's visit begun but not finished (growth check done, feeding form left). */
export interface UnfinishedVisit {
  mother_id: number;
  mother_name: string;
  child_id: number;
  child_name: string | null;
  done: FormCode[];
  pending: FormCode[];
}

/** A form saved as a draft, waiting to be finished. */
export interface DraftForm {
  response_id: number;
  form: FormCode;
  mother_id: number;
  mother_name: string;
  child_id: number | null;
  child_name: string | null;
  saved_on: string;
}

export interface TodayView {
  available: boolean;
  as_of: string;
  /** lap_2025 | lap_2026_11 — the visit protocol of her project. */
  protocol?: string;
  project: { name: string; slug: string } | null;
  urgent: UrgentBaby[];
  unfinished: UnfinishedVisit[];
  drafts: DraftForm[];
  today: TaskGroup[];
  /** Registration not finished; `then` is what follows the missing step. */
  finish: { mother_id: number; mother_name: string; missing: 'protein' | 'baby'; then: ('baby' | 'protein')[] }[];
  targets: { type: 'anc' | 'pnc_lt5' | 'pnc_ge5'; target: number; adopted: number; more: number }[];
  week: { date: string; items: TaskGroup[] }[];
  cases: CaseRow[];
  done_this_week: number;
  nil_days: number | null;
  progress?: ProgressView;
}

/** Videos to watch again, picked from her cases (app/refresh_videos.py). */
export interface RefreshTopic {
  topic: 'sam' | 'weight' | 'breastfeeding' | 'complementary' | 'pregnancy';
  count: number;
  videos: { id: number; title: string; minutes: number | null; watched: boolean }[];
}

export const getRefreshVideos = (): Promise<{ topics: RefreshTopic[] }> =>
  client.get('/api/dashboard/refresh-videos').then(r => r.data);

export const getToday = (): Promise<TodayView> => client.get('/api/dashboard/today').then(r => r.data);

/** Where a form is filled. */
export const FORM_KEY: Record<FormCode, string> = {
  gm: 'growth_monitoring', bf: 'breastfeeding', cf: 'complementary_feeding',
  anc: 'antenatal', protein: 'mother_protein_intake',
};

export const formRunUrl = (code: FormCode, motherId: number, childId: number | null, flow?: string) => {
  const key = FORM_KEY[code];
  const base = code === 'anc' || code === 'protein' || childId == null
    ? `/mothers/${motherId}/assessments/${key}/run`
    : `/mothers/${motherId}/children/${childId}/assessments/${key}/run`;
  return flow ? `${base}?flow=${encodeURIComponent(flow)}` : base;
};
