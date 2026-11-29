import client from './client';
import type { FormResponseDetail } from '../lib/flowTypes';
import type { BabyStatus } from './today';
import type { EntryChecks } from './growthStatus';

/** One x-point of a WHO percentile table (x = age in days, or length in cm). */
export interface GrowthStandardPoint {
  x: number;
  p3: number;
  p15: number;
  p50: number;
  p85: number;
  p97: number;
}

export type GrowthIndicator = 'wfa' | 'lfa' | 'wfl';
export type GrowthSex = 'boys' | 'girls';
export type GrowthStandards = Record<GrowthIndicator, Record<GrowthSex, GrowthStandardPoint[]>>;

/** One LAP visit: all form responses filed for a child on one date. */
export interface GrowthVisit {
  date: string;
  age_days: number | null;
  weight: number | null;
  length: number | null;
  /** Form keys filed that day (determines the point/line color). */
  sources: string[];
  /** form_key → response id, for the visit-detail drill-down. */
  forms: Record<string, number>;
}

/** A learner-mother-child triple with its chronological visit series. */
export interface GrowthCase {
  child: {
    id: number;
    uid: string;
    name: string;
    gender: string | null;
    dob: string | null;
    birth_weight: number | null;
    birth_length: number | null;
    /** Drives the chart cohort: adopted <150 days old → young charts. */
    adoption_date: string | null;
  };
  mother: { id: number; uid: string; name: string };
  /** learner is null for an orphaned case (registering account removed). */
  learner: { id: number | null; name: string | null; email: string | null; district: string | null };
  visits: GrowthVisit[];
  /** anc | pnc_lt5 | pnc_ge5 | unknown — by the MASD rule (review of 19 Oct 2026). */
  adoption_type?: string | null;
}

// ── Learner-level summary table ───────────────────────────────────────────────

/** Expected / Actual / Incomplete counts (+ %) for one form group. */
export interface ActivityBlock {
  expected: number | null;
  actual: number;
  incomplete: number | null;
  actual_pct: number | null;
  incomplete_pct: number | null;
}

/** A metric at Baseline / Assessment (mid) / Last visit. */
export interface ZTriplet {
  bv: number | null;
  av: number | null;
  lv: number | null;
}

/** One learner-mother-child row of the growth-monitor summary table. */
/** Identifiers of a summary row (names and IDs — admins only). */
export interface GrowthRowIds {
  learner_id?: number | null;
  learner_mobile?: string | null;
  learner_cadre?: string | null;
  learner_block?: string | null;
  learner_district?: string | null;
  learner_facility?: string | null;
  mother_uid?: string | null;
  child_name?: string | null;
  case_village?: string | null;
  case_block?: string | null;
  case_district?: string | null;
  case_hwc?: string | null;
  case_phc?: string | null;
}

export type ZCategories = Record<'wfaz' | 'hfaz' | 'wfhz', Record<'bv' | 'av' | 'lv', string | null>>;

export interface GrowthSummaryRow {
  case_id: number;
  learner_id: number | null;
  identity: {
    learner_name: string | null;
    role_group: string | null;
    mother_name: string;
    child_uid: string;
  };
  ids?: GrowthRowIds;
  /** Normal / mild / moderate / severe, from each z-score (analysts' grading). */
  categories?: ZCategories;
  case_details: {
    /** 'anc' | 'pnc_lt5' | 'pnc_ge5' — typed by the MASD programme rules. */
    adoption_type: string | null;
    /** 1 or 2: which round of adoption the case belongs to. */
    tranche?: number | null;
    age_of_adoption_days: number | null;
    adoption_duration_days: number | null;
    /** Follow-up segments (days) the expected counts come from — the case's
     *  own follow-up: in pregnancy, of the baby, and before / after 195 days
     *  of age (and after 150, when complementary-feeding counselling starts). */
    fu_pregnancy?: number | null;
    fu_baby?: number | null;
    fu_to_195?: number | null;
    fu_from_195?: number | null;
    fu_from_150?: number | null;
  };
  activities: {
    total: ActivityBlock; cg: ActivityBlock; bf: ActivityBlock; cf: ActivityBlock;
    /** Mother-level checks: antenatal care and protein count. */
    anc?: ActivityBlock; protein?: ActivityBlock;
  };
  outcomes: { wfaz: ZTriplet; hfaz: ZTriplet; wfhz: ZTriplet };
  meta: {
    sex: string | null;
    district: string | null;
    department: string | null;
    /** Any of these true → that column is a demo/mock value (GROWTH_SUMMARY_MOCK). */
    expected_is_mock: boolean;
    adoption_type_is_mock: boolean;
    timing_is_mock: boolean;
    z_is_mock: boolean;
  };
}

export interface GrowthSummaryLearner {
  id: number;
  name: string;
  role: string | null;
  department: string | null;
  district: string | null;
  learner_category: string | null;
}

export interface GrowthSummaryFilterOptions {
  learners: GrowthSummaryLearner[];
  roles: string[];
  departments: string[];
  /** Programme groupings; each contains many learners. */
  learner_categories: string[];
}

/** The growth-monitor filters (shared by the table and the charts). */
export interface GrowthFilters {
  district?: string;
  role?: string;
  department?: string;
  /** A learner category groups many learners — the user-facing filter. */
  learnerCategory?: string;
  /** Narrow to one learner — kept for programmatic drill-downs, not a UI filter. */
  learnerId?: number | null;
  /** Hand-picked set of learners (the monitor's multi-select). Empty = all. */
  learnerIds?: number[];
  /** Narrow to a single case (child) — used by the case-detail page. */
  childId?: number | null;
}

const filterParams = (f: GrowthFilters) => ({
  ...(f.district ? { district: f.district } : {}),
  ...(f.role ? { role: f.role } : {}),
  ...(f.department ? { department: f.department } : {}),
  ...(f.learnerCategory ? { learner_category: f.learnerCategory } : {}),
  ...(f.learnerId ? { learner_id: f.learnerId } : {}),
  ...(f.learnerIds && f.learnerIds.length > 0 ? { learner_ids: f.learnerIds.join(',') } : {}),
  ...(f.childId ? { child_id: f.childId } : {}),
});

export const getGrowthStandards = (): Promise<GrowthStandards> =>
  client.get('/api/growth/standards').then(r => r.data);

export const getMyGrowthCases = (): Promise<{ cases: GrowthCase[] }> =>
  client.get('/api/growth/my-cases').then(r => r.data);

export const getAdminGrowthMonitor = (filters: GrowthFilters = {}): Promise<{ cases: GrowthCase[] }> =>
  client.get('/api/admin/growth/monitor', { params: filterParams(filters) }).then(r => r.data);

export const getAdminGrowthSummary = (
  filters: GrowthFilters = {},
): Promise<{ rows: GrowthSummaryRow[]; mock: boolean }> =>
  client.get('/api/admin/growth/summary', { params: filterParams(filters) }).then(r => r.data);

/** One learner in the level drill-down: where they work and their adoptions
 *  rolled up (GET /api/admin/growth/levels — counts only, never demo values). */
export interface LevelLearner {
  id: number;
  name: string | null;
  state_id: number | null;
  state: string | null;
  district_id: number | null;
  district: string | null;
  block_id: number | null;
  block: string | null;
  mothers: number;
  /** Mothers with no baby on record yet. */
  pregnant: number;
  dropped: number;
  babies: number;
  types: { anc: number; pnc_lt5: number; pnc_ge5: number };
  /** Forms the programme rules expect, and the ones done, over the cases whose expected count is known. */
  forms_expected: number;
  forms_done: number;
  /** Babies with a latest weight or length on record. */
  measured: number;
  /** Babies whose latest measurement is moderately or severely low. */
  underweight: number;
  stunted: number;
  wasted: number;
}

export const getGrowthLevels = (): Promise<{ learners: LevelLearner[] }> =>
  client.get('/api/admin/growth/levels').then(r => r.data);

export const getGrowthSummaryFilters = (): Promise<GrowthSummaryFilterOptions> =>
  client.get('/api/admin/growth/summary/filters').then(r => r.data);

/** One submitted protein assessment whose 24-hour total was implausibly high. */
export interface ProteinAlert {
  response_id: number;
  assessment_date: string | null;
  mother_id: number | null;
  mother_name: string | null;
  learner_name: string | null;
  total24: number | null;
}

export const getGrowthAlerts = (): Promise<{ alerts: ProteinAlert[]; threshold: number }> =>
  client.get('/api/admin/growth/alerts').then(r => r.data);

/** Download the (filtered) summary table as an .xlsx. Triggers the browser download. */
export const downloadGrowthSummaryXlsx = async (filters: GrowthFilters = {}): Promise<void> => {
  const res = await client.get('/api/admin/growth/summary/export', {
    params: filterParams(filters),
    responseType: 'blob',
  });
  const url = URL.createObjectURL(res.data as Blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = 'growth-summary.xlsx';
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
};

export const getAdminGrowthResponse = (responseId: number): Promise<FormResponseDetail> =>
  client.get(`/api/admin/growth/responses/${responseId}`).then(r => r.data);

// ── Case drill-down (all forms across all visits) ─────────────────────────────

/** This visit's own z-scores (real measurements only, never mock-filled). */
export interface VisitZ {
  wfaz: number | null;
  hfaz: number | null;
  wfhz: number | null;
}

export interface GrowthVisitDetail {
  date: string;
  age_days: number | null;
  weight: number | null;
  length: number | null;
  /** z of the measurements taken AT this visit. */
  z: VisitZ;
  /** BV/AV/LV triplets computed over the visits up to and including this one. */
  z_to_date: { wfaz: ZTriplet; hfaz: ZTriplet; wfhz: ZTriplet };
  /** Measurement checks flagged when the growth check was saved (null: none). */
  checks?: EntryChecks | null;
  responses: FormResponseDetail[];
}

export interface GrowthCaseDetail {
  child: {
    id: number;
    uid: string;
    name: string;
    gender: string | null;
    dob: string | null;
    birth_weight: number | null;
    birth_length: number | null;
    adoption_date: string | null;
  };
  mother: {
    id: number;
    uid: string;
    name: string;
    mobile: string | null;
    village: string | null;
    age: number | null;
  } | null;
  learner: { id: number; name: string; role: string | null; department: string | null; email: string | null } | null;
  visits: GrowthVisitDetail[];
  mother_forms: FormResponseDetail[];
}

export const getGrowthCaseDetail = (childId: number): Promise<GrowthCaseDetail> =>
  client.get(`/api/admin/growth/cases/${childId}/detail`).then(r => r.data);

/** The learner's own case page (review of 17 Oct 2026): the same drill-down
 *  the supervisors see, plus this case's summary row and WHO-chart case. */
export interface MyGrowthCaseDetail extends GrowthCaseDetail {
  summary: GrowthSummaryRow | null;
  who_case: GrowthCase | null;
  /** The latest check as the worker reads it (backend app/fieldplan.baby_status). */
  status?: BabyStatus | null;
}

export const getMyGrowthCaseDetail = (childId: number): Promise<MyGrowthCaseDetail> =>
  client.get(`/api/growth/my-cases/${childId}/detail`).then(r => r.data);

/** All the learner's own cases in one table — the supervisors' summary, one
 *  row per baby, real values only (review of 17 Oct 2026). */
export const getMyGrowthSummary = (): Promise<{ rows: GrowthSummaryRow[]; mock: boolean }> =>
  client.get('/api/growth/my-summary').then(r => r.data);
