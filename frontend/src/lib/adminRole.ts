/**
 * The signed-in administrator's role (review of 29 Nov 2026): 'monitor' is a
 * view-only team account; everyone else is a super admin. The server enforces
 * it on every request (app/dependencies.get_current_admin); this copy only
 * decides what the menu offers, so a monitor is not shown doors that are shut.
 */
export type AdminRole = 'super_admin' | 'monitor';

const KEY = 'nh_admin_role';

const read = (): string | null => {
  try { return localStorage.getItem(KEY); } catch { return null; }
};

export const getAdminRole = (): AdminRole => (read() === 'monitor' ? 'monitor' : 'super_admin');
export const isMonitor = (): boolean => getAdminRole() === 'monitor';

export const setAdminRole = (role: string | null | undefined): void => {
  try { localStorage.setItem(KEY, role === 'monitor' ? 'monitor' : 'super_admin'); } catch { /* storage blocked */ }
};

export const clearAdminRole = (): void => {
  try { localStorage.removeItem(KEY); } catch { /* storage blocked */ }
};
