import client from './client';

/** The LAP's numbers, read by the server from the code that applies them
 *  (GET /api/admin/lap-protocol, app/lap_summary.py). Form keys are the
 *  code's: mf, chf, gm (check growth), bf, cf, anc (pregnancy check), protein. */
export interface LapProtocol {
  schedule: {
    tolerance_days: number;
    split_days: number;
    legacy_split_days: number;
    anc_every_days: number;
    delivery_question_from_weeks: number;
    b2_days: number[];
    b3_bf_days: number[];
    monthly_days: number;
    quarterly_days: number;
    cf_switch_age_days: number;
    cf_days: number[];
    registration: { anc: string[]; pnc_lt: string[]; pnc_ge: string[] };
    delivery_path: string[];
    no_delivery_path: string[];
  };
  feeding: {
    bf_forms_target: number;
    bf_p30_z: number;
    drop_out_after_visits: number;
    pf_every_days: number;
    pf_min_gap_days: number;
    pf_total_g: number;
    pf_hq_g: number;
  };
  growth: {
    trend_min_days: number;
    faltering_below: number;
    catch_up_above: number;
    newborn_under_days: number;
    newborn_max_loss: number;
    trend_multiplier: Record<string, number>;
    all_three_multiplier: number;
    tiers: { tier: number; min_score: number }[];
    typing_above: number;
    typing_below: number;
    loss_refer: number;
    loss_revisit: number;
    revisit_within_days: number;
    length_shorter_cm: number;
    see_within_days: number;
  };
}

export const getLapProtocol = (): Promise<LapProtocol> =>
  client.get('/api/admin/lap-protocol').then(r => r.data);
