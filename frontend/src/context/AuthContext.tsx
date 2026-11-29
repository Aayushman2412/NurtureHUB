import React, { createContext, useState, useEffect, useContext } from 'react';
import client from '../api/client';
import { clearOfflineCaches } from '../pwa';
import { detachPushSubscription, resyncPushSubscription } from '../pushClient';
import { applyProjectSplit } from '../lib/programme';

export interface User {
  id: number;
  email: string;
  full_name: string | null;
  age: number | null;
  date_of_birth: string | null;
  gender: string | null;
  phone: string | null;
  alternate_phone: string | null;
  state_id: number | null;
  district_id: number | null;
  block_id: number | null;
  village_id: number | null;
  village_name: string | null;
  gram_panchayat_id?: number | null;
  gram_panchayat_name?: string | null;
  gram_panchayat?: { id: number; block_id: number; name: string } | null;
  facility_id: number | null;
  qualification_id: number | null;
  experience_range_id: number | null;
  qualification_other_detail: string | null;
  state?: { id: number; name: string; is_active: boolean } | null;
  district_rel?: { id: number; state_id: number; name: string } | null;
  block?: { id: number; district_id: number; name: string; subdivision?: string | null } | null;
  village?: { id: number; block_id: number; name: string } | null;
  facility?: { id: number; block_id: number; name: string; facility_type: string } | null;
  qualification?: { id: number; qualification_name: string; has_semi_open_input: boolean } | null;
  experience_range?: { id: number; label: string; order_index: number } | null;
  department: string | null;
  role: string | null;
  work_center_type: string | null;
  work_center_name: string | null;
  district: string | null;
  avatar_initials: string | null;
  is_admin?: boolean;
  is_verified: boolean;
  program_district_id: number | null;
  program_district: { id: number; name: string; slug: string; is_active: boolean } | null;
  created_at: string;
  // Mobile-first sign-up (review of 17 Oct 2026): `email` is an internal
  // placeholder when email_is_placeholder; the learner's own address is
  // contact_email. password_weak = accepted, but easy to guess.
  email_is_placeholder?: boolean;
  phone_verified?: boolean;
  contact_email?: string | null;
  contact_email_verified?: boolean;
  password_weak?: boolean;
  is_batch_monitor?: boolean;
  /** Selected for face-to-face training: Adoptions and Growth Monitor open. */
  adoptions_open?: boolean;
  /** Her project's visit protocol (lap_2025 | lap_2026_11) and PNC split in days. */
  visit_protocol?: string;
  pnc_split_days?: number;

  // ── Learner Registration: professional-axis FKs + extension fields ──
  department_id: number | null;
  designation_id: number | null;
  facility_type_id: number | null;
  department_other: string | null;
  designation_other: string | null;
  facility_type_other: string | null;
  marital_status: string | null;
  has_children: boolean | null;
  number_children: number | null;
  residence_distance_km: number | null;
  years_service: number | null;
  years_designation: number | null;
  years_facility: number | null;
  internet_workplace: string | null;
  nutrition_training: string | null;
  pregnancy_nutrition_training: string | null;
  breastfeeding_training: string | null;
  complementary_feeding_training: string | null;
  growth_monitoring_training: string | null;
}

interface AuthContextType {
  user: User | null;
  loading: boolean;
  isAuthenticated: boolean;
  isVerified: boolean;
  isProfileComplete: boolean;
  login: (email: string, password: string) => Promise<any>;
  register: (email: string, password: string, fullName: string) => Promise<any>;
  verifyOtp: (email: string, code: string) => Promise<any>;
  forgotPassword: (email: string) => Promise<any>;
  resetPassword: (email: string, code: string, newPassword: string) => Promise<any>;
  googleLogin: (idToken: string) => Promise<any>;
  loginMobile: (phone: string, password: string) => Promise<any>;
  registerMobile: (fullName: string, phone: string, password: string, joinProject?: string | null) => Promise<any>;
  verifyPhone: (code: string) => Promise<any>;
  resendPhoneCode: () => Promise<any>;
  logout: () => void;
  updateProfile: (profileData: Partial<User> & { join_project?: string }) => Promise<User>;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

/** JWT `sub` (the user's email), or null when undecodable. */
const emailFromToken = (token: string | null): string | null => {
  if (!token) return null;
  try {
    const payload = JSON.parse(atob(token.split('.')[1]!.replace(/-/g, '+').replace(/_/g, '/')));
    return typeof payload.sub === 'string' ? payload.sub : null;
  } catch {
    return null;
  }
};

/**
 * Shared-device hygiene: when a DIFFERENT account logs in, the previous
 * user's cached API data must go (an in-flight request can even repopulate
 * the cache after logout's clear — this closes that race). Same-user
 * re-logins keep their offline cache warm.
 */
const clearCachesOnIdentityChange = async (email: string | null): Promise<void> => {
  if (!email) return;
  const previous = localStorage.getItem('nh_last_user_email');
  if (previous && previous !== email) {
    await clearOfflineCaches();
    localStorage.removeItem('nh_user_cache');
  }
  localStorage.setItem('nh_last_user_email', email);
};

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [isVerified, setIsVerified] = useState<boolean>(false);
  const [isProfileComplete, setIsProfileComplete] = useState<boolean>(false);

  const refreshUser = async () => {
    const token = localStorage.getItem('nh_token');
    if (!token) {
      setUser(null);
      setLoading(false);
      return;
    }

    try {
      const response = await client.get('/api/users/me');
      setUser(response.data);
      setIsVerified(response.data.is_verified);
      setIsProfileComplete(!!response.data.role || !!response.data.is_admin);
      if (response.data.is_admin) {
        localStorage.setItem('nh_admin', 'true');
        localStorage.setItem('nh_admin_token', token);
        if (response.data.full_name) {
          localStorage.setItem('nh_admin_name', response.data.full_name);
        }
      }
      // Snapshot for offline app starts (below) — keyed to this account.
      try {
        localStorage.setItem('nh_user_cache', JSON.stringify(response.data));
      } catch { /* quota — snapshot is best-effort */ }
    } catch (error) {
      const hasResponse = (error as { response?: unknown }).response !== undefined;
      if (hasResponse) {
        // The server rejected the session — a real logout.
        console.error('Failed to fetch user:', error);
        logout();
      } else {
        // NETWORK failure (offline app start, backend down): logging the user
        // out here would lock field workers out of the offline app and wipe
        // their caches. Keep the session; hydrate from the last snapshot.
        const raw = localStorage.getItem('nh_user_cache');
        try {
          const cached = raw ? (JSON.parse(raw) as User) : null;
          if (cached && cached.email === emailFromToken(token)) {
            setUser(cached);
            setIsVerified(cached.is_verified);
            setIsProfileComplete(!!cached.role || !!cached.is_admin);
          }
        } catch { /* corrupt snapshot — stay logged out visually until online */ }
      }
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    refreshUser();
  }, []);

  // Keep this device's push endpoint attached to whoever is logged in (a
  // shared phone re-homes the subscription to the new account on login).
  useEffect(() => {
    if (user) void resyncPushSubscription();
  }, [user?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  // November 2026 visit protocol: her project's PNC split labels her screens.
  useEffect(() => {
    if (user?.visit_protocol === 'lap_2026_11' && user.pnc_split_days) applyProjectSplit(user.pnc_split_days);
  }, [user?.visit_protocol, user?.pnc_split_days]);

  const login = async (email: string, password: string) => {
    const trimmedEmail = email.trim();
    const response = await client.post('/api/auth/login', { email: trimmedEmail, password });
    const { access_token, is_verified, is_profile_complete, is_admin } = response.data;

    localStorage.setItem('nh_token', access_token);
    localStorage.setItem('nh_user_email', trimmedEmail.toLowerCase());
    if (is_admin) {
      localStorage.setItem('nh_admin', 'true');
      localStorage.setItem('nh_admin_token', access_token);
      localStorage.setItem('nh_admin_name', trimmedEmail.split('@')[0]);
    }
    await clearCachesOnIdentityChange(emailFromToken(access_token) ?? trimmedEmail.toLowerCase());

    setIsVerified(is_verified);
    setIsProfileComplete(is_profile_complete);

    await refreshUser();
    return response.data;
  };

  const register = async (email: string, password: string, fullName: string) => {
    const trimmedEmail = email.trim();
    const response = await client.post('/api/auth/register', { 
      email: trimmedEmail, 
      password, 
      full_name: fullName 
    });
    const { access_token, is_verified, is_profile_complete, is_admin } = response.data;
    
    localStorage.setItem('nh_token', access_token);
    localStorage.setItem('nh_user_email', trimmedEmail.toLowerCase());
    if (is_admin) {
      localStorage.setItem('nh_admin', 'true');
      localStorage.setItem('nh_admin_token', access_token);
      localStorage.setItem('nh_admin_name', fullName || trimmedEmail.split('@')[0]);
    }
    await clearCachesOnIdentityChange(emailFromToken(access_token) ?? trimmedEmail.toLowerCase());

    setIsVerified(is_verified);
    setIsProfileComplete(is_profile_complete);

    await refreshUser();
    return response.data;
  };

  const verifyOtp = async (email: string, code: string) => {
    const trimmedEmail = email.trim();
    const response = await client.post('/api/auth/verify-otp', { email: trimmedEmail, code });
    const { access_token, is_verified, is_profile_complete, is_admin } = response.data;

    localStorage.setItem('nh_token', access_token);
    if (is_admin) {
      localStorage.setItem('nh_admin', 'true');
      localStorage.setItem('nh_admin_token', access_token);
      localStorage.setItem('nh_admin_name', trimmedEmail.split('@')[0]);
    }
    await clearCachesOnIdentityChange(emailFromToken(access_token) ?? trimmedEmail.toLowerCase());
    setIsVerified(is_verified);
    setIsProfileComplete(is_profile_complete);

    await refreshUser();
    return response.data;
  };

  const forgotPassword = async (email: string) => {
    const response = await client.post('/api/auth/forgot-password', { email: email.trim() });
    return response.data;
  };

  const resetPassword = async (email: string, code: string, newPassword: string) => {
    // The new password goes in the request BODY. It used to be a query
    // parameter, which wrote the plaintext password into the nginx access
    // log, the browser's history and every proxy in between.
    const response = await client.post('/api/auth/reset-password', {
      email: email.trim(),
      code,
      new_password: newPassword,
    });
    return response.data;
  };

  // ── Mobile number first (review of 17 Oct 2026) ──
  // The account's identity (`principal`) is an internal placeholder address
  // for a learner who signed up with a mobile number; it is what the app
  // keys its per-account caches on, never shown.
  const adoptSession = async (data: any) => {
    const { access_token, is_verified, is_profile_complete, principal } = data;
    localStorage.setItem('nh_token', access_token);
    if (principal) localStorage.setItem('nh_user_email', String(principal).toLowerCase());
    await clearCachesOnIdentityChange(emailFromToken(access_token) ?? principal ?? null);
    setIsVerified(is_verified);
    setIsProfileComplete(is_profile_complete);
    await refreshUser();
    return data;
  };

  const loginMobile = async (phone: string, password: string) => {
    const response = await client.post('/api/auth/login-mobile', { phone: phone.trim(), password });
    return adoptSession(response.data);
  };

  const registerMobile = async (fullName: string, phone: string, password: string, joinProject?: string | null) => {
    const response = await client.post('/api/auth/register-mobile', {
      full_name: fullName.trim(), phone: phone.trim(), password,
    });
    if (joinProject) localStorage.setItem('nh_join_project', joinProject);
    return adoptSession(response.data);
  };

  const verifyPhone = async (code: string) => {
    const response = await client.post('/api/auth/verify-phone', { code: code.trim() });
    return adoptSession(response.data);
  };

  const resendPhoneCode = async () => (await client.post('/api/auth/resend-phone-code')).data;

  const googleLogin = async (idToken: string) => {
    const response = await client.post('/api/auth/google', { id_token: idToken });
    const { access_token, is_verified, is_profile_complete, is_admin } = response.data;

    localStorage.setItem('nh_token', access_token);
    if (is_admin) {
      localStorage.setItem('nh_admin', 'true');
      localStorage.setItem('nh_admin_token', access_token);
    }
    await clearCachesOnIdentityChange(emailFromToken(access_token));
    setIsVerified(is_verified);
    setIsProfileComplete(is_profile_complete);

    await refreshUser();
    return response.data;
  };

  const logout = () => {
    // Tell the server first. Clearing localStorage only makes THIS browser
    // forget the token; the credential itself stayed valid for the rest of
    // its life, which matters on the shared phones field workers use and is
    // the first thing you need to be able to undo during an incident.
    // Fire-and-forget: a failed call must never trap someone in a session
    // they are trying to leave, and the token expires on its own regardless.
    const wasAdmin = localStorage.getItem('nh_admin') === 'true';
    void client.post(wasAdmin ? '/api/admin/logout' : '/api/auth/logout').catch(() => {});
    // Detach this device's push endpoint from the account (token snapshot —
    // the async call outlives the localStorage clear below).
    void detachPushSubscription(localStorage.getItem('nh_token'));
    localStorage.removeItem('nh_token');
    localStorage.removeItem('nh_user_email');
    localStorage.removeItem('nh_user_cache');
    localStorage.removeItem('nh_admin');
    localStorage.removeItem('nh_admin_token');
    localStorage.removeItem('nh_admin_name');
    localStorage.removeItem('nh_admin_role');
    localStorage.removeItem('nh_admin_district');
    // Cached API data must not survive into the next user's session. (The
    // offline queue stays — it is owner-scoped and only ever syncs under the
    // capturing account's own token.)
    void clearOfflineCaches();
    setUser(null);
    setIsVerified(false);
    setIsProfileComplete(false);
    setLoading(false);
  };

  const updateProfile = async (profileData: Partial<User> & { join_project?: string }) => {
    const response = await client.put('/api/users/me', profileData);
    setUser(response.data);
    setIsProfileComplete(!!response.data.role || !!response.data.is_admin);
    return response.data;
  };

  const value = {
    user,
    loading,
    isAuthenticated: !!user,
    isVerified,
    isProfileComplete,
    login,
    register,
    verifyOtp,
    forgotPassword,
    resetPassword,
    googleLogin,
    loginMobile,
    registerMobile,
    verifyPhone,
    resendPhoneCode,
    logout,
    updateProfile,
    refreshUser
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
};

export const useAuth = () => {
  const context = useContext(AuthContext);
  if (context === undefined) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
};
