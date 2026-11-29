import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate, useSearchParams, Link } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { useToast } from '../context/ToastContext';
import AuthLayout from '../components/auth/AuthLayout';
import GoogleButton from '../components/auth/GoogleButton';
import MobileInput from '../components/auth/MobileInput';
import client from '../api/client';
import { setAdminRole } from '../lib/adminRole';
import { useSignInOptions } from '../hooks/useSignInOptions';
import { Mail, ArrowLeft, Shield, Smartphone } from 'lucide-react';
import { Button, Divider, FieldLabel, Input, PasswordInput } from '../components/ui';

const BackButton: React.FC<{ onClick: () => void }> = ({ onClick }) => {
  const { t } = useTranslation('auth');
  return (
    <button
      type="button"
      onClick={onClick}
      className="mx-auto mt-2 inline-flex items-center gap-2 text-sm font-medium text-ink-muted
                 hover:text-ink transition-colors cursor-pointer"
    >
      <ArrowLeft className="size-4" /> {t('login.backToOptions')}
    </button>
  );
};

const LoginPage: React.FC = () => {
  const { t } = useTranslation('auth');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [loading, setLoading] = useState(false);
  // Mobile number first (review of 17 Oct 2026): the page opens on the
  // mobile-number form; email is the alternative, not the front door.
  const [showEmailForm, setShowEmailForm] = useState(false);
  const [mobile, setMobile] = useState('');
  const [mobilePassword, setMobilePassword] = useState('');
  const [showAdminForm, setShowAdminForm] = useState(false);
  const [adminEmail, setAdminEmail] = useState('');
  const [adminPassword, setAdminPassword] = useState('');
  // Second-factor step. The server answers the first attempt with 401
  // "mfa_required" when this administrator has an authenticator enrolled;
  // we then show the code field and resubmit the same credentials with it.
  const [mfaRequired, setMfaRequired] = useState(false);
  const [mfaCode, setMfaCode] = useState('');
  const [adminLoading, setAdminLoading] = useState(false);

  const { login, loginMobile } = useAuth();
  const options = useSignInOptions();
  const { showToast, updateToast } = useToast();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();

  // If redirected because session expired, show toast
  React.useEffect(() => {
    if (searchParams.get('expired') === 'true') {
      showToast(t('login.toast.sessionExpired'), 'warning');
    }
  }, [searchParams]);

  // Why a sign-in failed, in words that point at the real problem. Before
  // 14 Oct 2026 every failure without a server message — no connection, a
  // proxy or rate-limit page, a server error — read "Invalid credentials",
  // which sent people re-typing a password that was right.
  const failure = (err: any, fallback: string): string => {
    const res = err?.response;
    if (!res) return t('login.toast.network');
    const detail = res.data?.detail;
    if (res.status === 429) return typeof detail === 'string' ? detail : t('login.toast.tooMany');
    if (res.status >= 500) return t('login.toast.serverError');
    if (typeof detail === 'string' && detail) return detail;
    return res.status === 401 ? fallback : t('login.toast.unexpected', { status: res.status });
  };

  // An administrator who signs in on the ordinary form (a new phone, another
  // laptop, the installed app — all open on this form) is signed in at the
  // admin console instead, with the second factor asked for if they have one.
  const signInAsAdmin = async (mail: string, pass: string, code?: string): Promise<'ok' | 'mfa'> => {
    try {
      const res = await client.post('/api/admin/login', {
        email: mail, password: pass, ...(code ? { mfa_code: code } : {}),
      });
      localStorage.setItem('nh_admin', 'true');
      localStorage.setItem('nh_admin_token', res.data.access_token);
      localStorage.setItem('nh_admin_name', res.data.admin_name);
      setAdminRole(res.data.admin_role);
      localStorage.setItem('nh_token', res.data.access_token);
      localStorage.setItem('nh_user_email', mail.toLowerCase());
      return 'ok';
    } catch (err: any) {
      if (err.response?.data?.detail === 'mfa_required') return 'mfa';
      throw err;
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!email || !password) {
      showToast(t('login.toast.fillAll'), 'warning');
      return;
    }

    setLoading(true);
    const toastId = showToast(t('login.toast.signingIn'), 'loading');

    try {
      const response = await login(email, password);
      updateToast(toastId, t('login.toast.welcomeBack'), 'success');

      // Handle page routing according to user auth states
      if (response.is_admin) {
        localStorage.setItem('nh_admin', 'true');
        localStorage.setItem('nh_admin_token', response.access_token);
        navigate('/admin');
      } else if (!response.is_verified) {
        navigate('/verify');
      } else if (!response.is_profile_complete) {
        navigate('/register');
      } else {
        navigate('/dashboard');
      }
    } catch (err: any) {
      if (err.response?.data?.detail === 'use_admin_sign_in') {
        try {
          const outcome = await signInAsAdmin(email.trim(), password);
          if (outcome === 'mfa') {
            setAdminEmail(email.trim());
            setAdminPassword(password);
            setMfaRequired(true);
            setShowAdminForm(true);
            updateToast(toastId, t('login.toast.mfaRequired'), 'info');
            return;
          }
          updateToast(toastId, t('login.toast.adminGranted'), 'success');
          navigate('/admin');
        } catch (adminErr: any) {
          updateToast(toastId, failure(adminErr, t('login.toast.invalidAdmin')), 'error');
        }
        return;
      }
      updateToast(toastId, failure(err, t('login.toast.invalidCreds')), 'error');
    } finally {
      setLoading(false);
    }
  };

  const routeAfter = (response: any) => {
    if (!response.is_verified) navigate('/verify?via=whatsapp');
    else if (!response.is_profile_complete) navigate('/register');
    else navigate('/dashboard');
  };

  const handleMobileSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!mobile || !mobilePassword) {
      showToast(t('login.toast.fillAllMobile'), 'warning');
      return;
    }
    setLoading(true);
    const toastId = showToast(t('login.toast.signingIn'), 'loading');
    try {
      const response = await loginMobile(mobile, mobilePassword);
      updateToast(toastId, t('login.toast.welcomeBack'), 'success');
      routeAfter(response);
    } catch (err: any) {
      updateToast(toastId, failure(err, t('login.toast.invalidMobile')), 'error');
    } finally {
      setLoading(false);
    }
  };

  const handleAdminLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmedEmail = adminEmail.trim();
    if (!trimmedEmail || !adminPassword) {
      showToast(t('login.toast.enterAdminCreds'), 'warning');
      return;
    }
    if (mfaRequired && !mfaCode.trim()) {
      showToast(t('login.toast.enterMfaCode'), 'warning');
      return;
    }
    setAdminLoading(true);
    try {
      if (await signInAsAdmin(trimmedEmail, adminPassword, mfaCode.trim() || undefined) === 'mfa') {
        setMfaRequired(true);
        setMfaCode('');
        showToast(t('login.toast.mfaRequired'), 'info');
        return;
      }
      setMfaRequired(false);
      setMfaCode('');
      showToast(t('login.toast.adminGranted'), 'success');
      navigate('/admin');
    } catch (err: any) {
      // (A second factor being needed is not an error: signInAsAdmin answers
      // 'mfa' and the code field appears above.)
      setMfaCode('');
      showToast(failure(err, t('login.toast.invalidAdmin')), 'error');
    } finally {
      setAdminLoading(false);
    }
  };

  // Admin Login Form view
  if (showAdminForm) {
    return (
      <AuthLayout title={t('login.adminTitle')} subtitle={t('login.adminSubtitle')}>
        <form onSubmit={handleAdminLogin} className="flex flex-col gap-5">
          <div>
            <FieldLabel htmlFor="admin-email">{t('login.adminEmail')}</FieldLabel>
            <Input
              id="admin-email"
              type="email"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              autoComplete="username"
              placeholder="name@example.org"
              value={adminEmail}
              onChange={e => setAdminEmail(e.target.value)}
              required
              disabled={adminLoading}
            />
          </div>
          <div>
            <FieldLabel htmlFor="admin-password">{t('fields.password')}</FieldLabel>
            <PasswordInput
              id="admin-password"
              placeholder="••••••••"
              value={adminPassword}
              onChange={e => setAdminPassword(e.target.value)}
              required
              disabled={adminLoading}
            />
          </div>
          {mfaRequired && (
            <div>
              <FieldLabel htmlFor="admin-mfa">{t('login.mfaCode')}</FieldLabel>
              <Input
                id="admin-mfa"
                type="text"
                inputMode="numeric"
                autoComplete="one-time-code"
                pattern="[0-9]*"
                maxLength={9}
                placeholder="123456"
                value={mfaCode}
                onChange={e => setMfaCode(e.target.value)}
                autoFocus
                required
                disabled={adminLoading}
              />
              <p className="mt-1.5 text-[13px] text-muted">{t('login.mfaHelp')}</p>
            </div>
          )}
          <Button
            type="submit"
            variant="secondary"
            size="lg"
            fullWidth
            loading={adminLoading}
            iconLeft={<Shield className="size-4.5" />}
            className="mt-2"
          >
            {adminLoading ? t('login.authenticating') : t('login.loginAsAdmin')}
          </Button>
          <BackButton onClick={() => setShowAdminForm(false)} />
        </form>
      </AuthLayout>
    );
  }

  if (!showEmailForm) {
    return (
      <AuthLayout title={t('login.welcomeTitle')} subtitle={t('login.mobileSubtitle')}>
        <div className="flex w-full flex-col gap-4">
          <form onSubmit={handleMobileSubmit} className="flex flex-col gap-4">
            <div>
              <FieldLabel htmlFor="mobile-input">{t('fields.mobile')}</FieldLabel>
              <MobileInput id="mobile-input" value={mobile} onChange={setMobile} disabled={loading} autoFocus />
            </div>
            <div>
              <div className="mb-2 flex items-center justify-between">
                <label htmlFor="mobile-password" className="text-sm font-semibold text-ink">{t('fields.password')}</label>
                <Link to="/forgot-password?via=mobile" className="text-[13px] font-semibold text-primary-ink hover:text-primary-ink-hover">
                  {t('login.forgotPassword')}
                </Link>
              </div>
              <PasswordInput
                id="mobile-password" placeholder="••••••••" value={mobilePassword}
                onChange={e => setMobilePassword(e.target.value)} required disabled={loading}
              />
            </div>
            <Button type="submit" size="lg" fullWidth loading={loading} iconLeft={<Smartphone className="size-4.5" />}>
              {loading ? t('login.signingIn') : t('login.signIn')}
            </Button>
          </form>

          <p className="text-center text-sm text-ink-muted">
            {t('login.noAccount')}{' '}
            <Link to="/signup" className="font-semibold text-primary-ink hover:text-primary-ink-hover">
              {t('login.createAccount')}
            </Link>
          </p>

          <Divider label={t('login.otherWays')} />

          <Button
            type="button"
            variant="outline"
            size="lg"
            fullWidth
            iconLeft={<Mail className="size-4.5" />}
            onClick={() => setShowEmailForm(true)}
          >
            {t('login.signInWithEmail')}
          </Button>

          {/* Only when it really works (review of 17 Oct 2026). */}
          {options.google && <GoogleButton />}

          <Button
            type="button"
            variant="outline"
            size="lg"
            fullWidth
            iconLeft={<Shield className="size-4.5" />}
            onClick={() => setShowAdminForm(true)}
          >
            {t('login.loginAsAdmin')}
          </Button>
        </div>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout title={t('login.signInTitle')} subtitle={t('login.signInSubtitle')}>
      <form onSubmit={handleSubmit} className="flex flex-col gap-5">
        <div>
          <FieldLabel htmlFor="email-input">{t('fields.email')}</FieldLabel>
          <Input
            id="email-input"
            type="email"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            autoComplete="username"
            placeholder={t('fields.emailPlaceholder')}
            value={email}
            onChange={e => setEmail(e.target.value)}
            required
            disabled={loading}
          />
        </div>

        <div>
          <div className="mb-2 flex items-center justify-between">
            <label htmlFor="password-input" className="text-sm font-semibold text-ink">
              {t('fields.password')}
            </label>
            <Link to="/forgot-password" className="text-[13px] font-semibold text-primary-ink hover:text-primary-ink-hover">
              {t('login.forgotPassword')}
            </Link>
          </div>
          <PasswordInput
            id="password-input"
            placeholder="••••••••"
            value={password}
            onChange={e => setPassword(e.target.value)}
            required
            disabled={loading}
          />
        </div>

        <Button type="submit" size="lg" fullWidth loading={loading} className="mt-2">
          {loading ? t('login.signingIn') : t('login.signIn')}
        </Button>

        <BackButton onClick={() => setShowEmailForm(false)} />
      </form>
    </AuthLayout>
  );
};

export default LoginPage;
