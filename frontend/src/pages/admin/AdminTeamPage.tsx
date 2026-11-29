import React, { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Trash2, UserPlus } from 'lucide-react';
import { addTeamMember, listTeam, removeTeamMember, setTeamRole, type TeamMember } from '../../api/adminTeam';
import type { AdminRole } from '../../lib/adminRole';
import { useToast } from '../../context/ToastContext';
import { Badge, Button, Card, Field, Input, PageHeader, PageLoader, PasswordInput, SelectField } from '../../components/ui';

const ROLES: AdminRole[] = ['monitor', 'super_admin'];
const errorText = (err: unknown, fallback: string): string =>
  (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail?.toString() || fallback;

/**
 * Team accounts (review of 29 Nov 2026: "you may get a request to create a few
 * accounts for team members … monitor must be able to see test results, live
 * monitor, tutorial tracking, learner details, dashboard … edit features must
 * be there only with the super admin"). A super admin adds an account as a
 * view-only Monitor or another Super admin, changes a role, or removes access.
 */
const AdminTeamPage: React.FC = () => {
  const { t } = useTranslation('admin');
  const { showToast } = useToast();
  const [team, setTeam] = useState<TeamMember[] | null>(null);
  const [form, setForm] = useState({ name: '', email: '', password: '', role: 'monitor' as AdminRole });
  const [saving, setSaving] = useState(false);

  const load = () => listTeam().then(setTeam).catch(err => showToast(errorText(err, t('team.loadFailed')), 'error'));
  useEffect(() => { void load(); }, []);  // eslint-disable-line react-hooks/exhaustive-deps

  const add = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      await addTeamMember(form);
      showToast(t('team.added', { name: form.name }), 'success');
      setForm({ name: '', email: '', password: '', role: 'monitor' });
      await load();
    } catch (err) {
      showToast(errorText(err, t('team.addFailed')), 'error');
    } finally {
      setSaving(false);
    }
  };

  const change = async (m: TeamMember, role: AdminRole) => {
    try { await setTeamRole(m.id, role); await load(); } catch (err) { showToast(errorText(err, t('team.saveFailed')), 'error'); }
  };

  const remove = async (m: TeamMember) => {
    if (!window.confirm(t('team.confirmRemove', { name: m.name || m.email }))) return;
    try { await removeTeamMember(m.id); await load(); } catch (err) { showToast(errorText(err, t('team.saveFailed')), 'error'); }
  };

  if (!team) return <PageLoader label={t('team.loading')} />;
  const roleOptions = ROLES.map(r => ({ value: r, label: t(`team.role.${r}`) }));

  return (
    <div className="mx-auto flex max-w-4xl flex-col gap-6">
      <PageHeader title={t('team.title')} description={t('team.subtitle')} />

      <Card className="overflow-hidden p-0">
        <ul className="divide-y divide-border">
          {team.map(m => (
            <li key={m.id} className="flex flex-wrap items-center gap-3 px-5 py-3">
              <div className="min-w-0 flex-1">
                <p className="font-semibold text-ink">{m.name || m.email} {m.is_me && <Badge>{t('team.you')}</Badge>}</p>
                <p className="truncate text-sm text-ink-muted">{m.email}</p>
              </div>
              <div className="w-48">
                <SelectField label={t('team.roleLabel')} placeholder={t('team.roleLabel')} value={m.role} options={roleOptions} disabled={m.is_me}
                  onChange={v => void change(m, v as AdminRole)} />
              </div>
              <Button variant="ghost" size="sm" disabled={m.is_me} onClick={() => void remove(m)}
                aria-label={t('team.remove', { name: m.name || m.email })}>
                <Trash2 className="size-4" />
              </Button>
            </li>
          ))}
        </ul>
      </Card>

      <Card className="p-5">
        <h2 className="mb-1 font-display text-lg font-semibold text-ink">{t('team.addTitle')}</h2>
        <p className="mb-4 text-sm text-ink-muted">{t('team.addHint')}</p>
        <form onSubmit={add} className="grid gap-4 sm:grid-cols-2">
          <Field label={t('team.name')}>
            <Input required value={form.name} onChange={e => setForm({ ...form, name: e.target.value })} autoComplete="off" />
          </Field>
          <Field label={t('team.email')}>
            <Input required type="email" value={form.email} onChange={e => setForm({ ...form, email: e.target.value })} autoComplete="off" />
          </Field>
          <Field label={t('team.password')}>
            <PasswordInput required value={form.password} onChange={e => setForm({ ...form, password: e.target.value })} autoComplete="new-password" />
          </Field>
          <SelectField label={t('team.roleLabel')} placeholder={t('team.roleLabel')} value={form.role} options={roleOptions}
            onChange={v => setForm({ ...form, role: v as AdminRole })} />
          <div className="sm:col-span-2">
            <Button type="submit" loading={saving}><UserPlus className="size-4" />{t('team.add')}</Button>
          </div>
        </form>
      </Card>
    </div>
  );
};

export default AdminTeamPage;
