import client from './client';
import type { AdminRole } from '../lib/adminRole';

/** One administrator account (review of 29 Nov 2026: team accounts, roles). */
export interface TeamMember {
  id: number;
  name: string | null;
  email: string;
  role: AdminRole;
  created_at: string | null;
  is_me: boolean;
}

export const listTeam = (): Promise<TeamMember[]> => client.get('/api/admin/team').then(r => r.data);

export const addTeamMember = (body: { name: string; email: string; password: string; role: AdminRole }): Promise<TeamMember> =>
  client.post('/api/admin/team', body).then(r => r.data);

export const setTeamRole = (id: number, role: AdminRole): Promise<TeamMember> =>
  client.put(`/api/admin/team/${id}`, { role }).then(r => r.data);

export const removeTeamMember = (id: number): Promise<void> =>
  client.delete(`/api/admin/team/${id}`).then(() => undefined);
