import client from './client';

/** Admin learner directory — search, edit, reassign, delete. */

export interface AdminLearner {
  id: number;
  email: string;
  full_name: string | null;
  phone: string | null;
  role: string | null;
  learner_category: string | null;
  work_center_name: string | null;
  is_verified: boolean;
  is_admin: boolean;
  created_at: string | null;
  program_district_id: number | null;
  program_district_name: string | null;
  /** Where they work and what they are (review of 19 Oct 2026). */
  district_name?: string | null;
  block_name?: string | null;
  cadre?: string | null;
  department_name?: string | null;
  /** MT (master trainer) or FL (facilitator), from the F2F selection. */
  trainer_role?: 'MT' | 'FL' | null;
  /** Submitted test attempts — shown before deleting so the loss is visible. */
  attempts: number;
  /** Mothers they registered; these survive the account (registrar is nulled). */
  mothers: number;
}

export interface LearnerPage {
  total: number;
  limit: number;
  offset: number;
  users: AdminLearner[];
}

export interface LearnerQuery {
  q?: string;
  /** Project id, or -1 for "not assigned to any project". */
  projectId?: number | null;
  limit?: number;
  offset?: number;
}

export const listLearners = ({ q, projectId, limit = 100, offset = 0 }: LearnerQuery): Promise<LearnerPage> => {
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  if (q) params.set('q', q);
  if (projectId !== null && projectId !== undefined) params.set('project_id', String(projectId));
  return client.get(`/api/admin/users?${params.toString()}`).then(r => r.data);
};

export interface NewLearner {
  email: string;
  password: string;
  full_name?: string;
  learner_category?: string;
  program_district_id?: number | null;
}

/** The created account, plus the plaintext password echoed back exactly once —
 *  the server only keeps a hash, so this response is the only chance to show it. */
export type CreatedLearner = AdminLearner & { password: string };

export const createLearner = (payload: NewLearner): Promise<CreatedLearner> =>
  client.post('/api/admin/users', payload).then(r => r.data);

export const updateLearner = (id: number, patch: Partial<AdminLearner>): Promise<AdminLearner> =>
  client.put(`/api/admin/users/${id}`, patch).then(r => r.data);

/** One learner's mobile and the signed-in admin's name, for WhatsApp / Call buttons. */
export interface LearnerContact { id: number; name: string | null; phone: string | null; sender: string | null }
export const getLearnerContact = (id: number): Promise<LearnerContact> =>
  client.get(`/api/admin/learners/${id}/contact`).then(r => r.data);

export const deleteLearner = (id: number): Promise<void> =>
  client.delete(`/api/admin/users/${id}`).then(() => undefined);

export const bulkAssignLearners = (
  userIds: number[],
  programDistrictId: number | null,
): Promise<{ moved: number }> =>
  client
    .post('/api/admin/users/bulk-assign', { user_ids: userIds, program_district_id: programDistrictId })
    .then(r => r.data);

/** One thing a learner did, for the admin's recent-activity view (review of
 *  19 Oct 2026) — backend GET /api/admin/growth/learners/{id}/activity. */
export interface LearnerActivityEvent {
  kind: 'form' | 'adoption' | 'video' | 'test';
  at: string;
  form_key?: string;
  assessment_date?: string | null;
  adoption_date?: string | null;
  mother?: { id: number; name: string; uid: string } | null;
  child?: { id: number; name: string; uid: string } | null;
  title?: string;
  score?: number | null;
  passed?: boolean;
}

export interface LearnerActivity {
  learner: { id: number; name: string };
  last_active: string | null;
  events: LearnerActivityEvent[];
}

export const getLearnerActivity = (id: number): Promise<LearnerActivity> =>
  client.get(`/api/admin/growth/learners/${id}/activity`).then(r => r.data);
