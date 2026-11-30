import React, { useCallback, useEffect, useState } from 'react';
import { NavLink, useNavigate } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import {
  LayoutDashboard, FileText, Video, ClipboardList, LogOut, MapPin, ChevronDown, Building2, Sun, Moon,
  MonitorPlay, GraduationCap, Radio, Activity, Table2, FileSpreadsheet, Menu,
  DatabaseZap, Users, ShieldCheck, ChartNoAxesCombined, TrendingDown, UserCog, Layers, Workflow,
} from 'lucide-react';
import { getAdminRole } from '../../lib/adminRole';
import { useAuth } from '../../context/AuthContext';
import { defaultProject, groupProjects, listProjects, type ProjectGroups } from '../../api/projects';
import { getProjectSlug, onProjectChanged, setProjectSlug, type AdminProject } from '../../lib/adminProject';
import { useTheme } from '../../context/ThemeContext';
import { Avatar, Dropdown } from '../ui';
import PageGuide from './PageGuide';
import Logo, { BrandMark } from '../brand/Logo';
import { cn } from '../../utils/cn';

interface AdminLayoutProps {
  children: React.ReactNode;
}

// The menu in the order the work happens: set up the programme, train the
// workers, follow their field records, then analyse and protect the data.
const navGroups = [
  { key: 'programme', items: [
    { to: '/admin', icon: LayoutDashboard, key: 'dashboard', end: true },
    { to: '/admin/projects', icon: Building2, key: 'projects', end: false },
    { to: '/admin/learners', icon: Users, key: 'learners', end: false },
    { to: '/admin/team', icon: UserCog, key: 'team', end: false },
  ] },
  { key: 'training', items: [
    { to: '/admin/tutorials', icon: Video, key: 'tutorials', end: false },
    { to: '/admin/tutorial-tracking', icon: MonitorPlay, key: 'tutorialTracking', end: false },
    { to: '/admin/tests', icon: ClipboardList, key: 'testManager', end: false },
    { to: '/admin/tests', icon: Radio, key: 'liveMonitor', end: false },
    { to: '/admin/results', icon: GraduationCap, key: 'results', end: false },
  ] },
  { key: 'field', items: [
    { to: '/admin/lap', icon: Workflow, key: 'lap', end: false },
    { to: '/admin/form-builder', icon: FileText, key: 'formBuilder', end: false },
    { to: '/admin/levels', icon: Layers, key: 'levels', end: false },
    { to: '/admin/growth', icon: Activity, key: 'growthMonitor', end: false },
    { to: '/admin/faltering', icon: TrendingDown, key: 'faltering', end: false },
    { to: '/admin/masd', icon: ChartNoAxesCombined, key: 'masd', end: false },
  ] },
  // The analytics pipelines (admin-run crosstabs/MASD), the raw-data generator
  // that feeds them from the app's own form data, and the data-protection console.
  { key: 'data', items: [
    { to: '/admin/database/rawdata', icon: DatabaseZap, key: 'rawData', end: false },
    { to: '/admin/database/crosstabs', icon: Table2, key: 'crosstabsPipeline', end: false },
    { to: '/admin/database/masd', icon: FileSpreadsheet, key: 'masdPipeline', end: false },
    { to: '/admin/data-protection', icon: ShieldCheck, key: 'dataProtection', end: false },
  ] },
] as const;

// What a view-only Monitor does not see (review of 29 Nov 2026: "test manager
// will not be there … they can't edit forms and all or create forms"). The
// server refuses these anyway; hiding them keeps the menu honest.
const MONITOR_HIDDEN: ReadonlySet<string> = new Set([
  'projects', 'team', 'tutorials', 'testManager', 'formBuilder',
  'rawData', 'crosstabsPipeline', 'masdPipeline', 'dataProtection',
]);

// The open page carries a rule on its left edge, like a marked line in a register.
const navLinkClass = ({ isActive }: { isActive: boolean }) =>
  cn(
    'flex items-center gap-2.5 border-l-[3px] py-1.5 pl-[13px] pr-4 text-sm transition-colors',
    isActive
      ? 'border-primary bg-brand-50 font-semibold text-primary-ink dark:bg-brand-500/10'
      : 'border-transparent font-medium text-ink-muted hover:bg-surface-sunken hover:text-ink',
  );

const AdminLayout: React.FC<AdminLayoutProps> = ({ children }) => {
  const navigate = useNavigate();
  const { t } = useTranslation('admin');
  const { darkMode, toggleDarkMode } = useTheme();
  const { logout } = useAuth();

  // Below lg the sidebar is a slide-in drawer (same pattern as the learner
  // Sidebar); on desktop it is pinned open and this state is ignored.
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [groups, setGroups] = useState<ProjectGroups>({ states: [], standalone: [], flat: [] });
  const [selectedSlug, setSelectedSlug] = useState<string>(getProjectSlug() || '');

  const loadProjects = useCallback(() => {
    listProjects()
      .then(list => {
        const next = groupProjects(list);
        setGroups(next);
        // Land on a sane project: never auto-select a STATE (that would edit
        // state-wide content unknowingly), and never keep a slug whose project
        // was renamed or deleted — that silently empties every content page.
        const stored = getProjectSlug();
        const stillExists = stored && next.flat.some(p => p.slug === stored);
        if (!stillExists) {
          const fallback = defaultProject(next);
          if (fallback) {
            setSelectedSlug(fallback.slug);
            setProjectSlug(fallback.slug);
          }
        } else if (stored !== selectedSlug) {
          setSelectedSlug(stored);
        }
      })
      .catch(() => {});
    // selectedSlug intentionally omitted: this must not refetch on every switch.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    loadProjects();
  }, [loadProjects]);

  useEffect(() => {
    return onProjectChanged(() => {
      setSelectedSlug(getProjectSlug() || '');
      loadProjects();
    });
  }, [loadProjects]);

  const handleSwitchDistrict = (slug: string) => {
    setSelectedSlug(slug);
    setProjectSlug(slug);
  };

  const handleLogout = () => {
    // End the WHOLE session, not just the admin half. This used to remove only
    // the nh_admin* keys, which left nh_token in localStorage and the
    // AuthContext user object populated — so isAuthenticated stayed true after
    // "Log out": the landing page kept offering "Continue your journey",
    // PublicRoute bounced /login away so there was no way back to the login
    // form, and one click dropped you into the learner app still signed in as
    // the account you had just logged out of.
    logout();
    navigate('/login');
  };

  const adminName = localStorage.getItem('nh_admin_name') || t('layout.adminFallback');
  const monitor = getAdminRole() === 'monitor';
  const selectedProject = groups.flat.find(p => p.slug === selectedSlug);
  const parentState = selectedProject?.parent_id
    ? groups.flat.find(p => p.id === selectedProject.parent_id)
    : undefined;

  /** Menu rows: each state, then its districts indented under it, then the
   *  standalone districts. A state row is itself selectable — it is a real
   *  project with its own content. */
  const projectRow = (project: AdminProject, nested: boolean) => ({
    key: project.slug,
    selected: project.slug === selectedSlug,
    onSelect: () => handleSwitchDistrict(project.slug),
    label: (
      <span className={cn('flex w-full items-center justify-between gap-2', nested && 'pl-5')}>
        <span className="flex min-w-0 items-center gap-2">
          {project.level === 'state'
            ? <Building2 className="size-3.5 shrink-0" />
            : <MapPin className="size-3.5 shrink-0" />}
          <span className={cn('truncate', project.level === 'state' && 'font-semibold')}>
            {project.name}
          </span>
          {project.level === 'state' && (
            <span className="shrink-0 rounded bg-surface-sunken px-1.5 py-0.5 text-xs font-semibold text-ink-muted">
              {t('layout.stateBadge')}
            </span>
          )}
          {project.inherits_content && (
            <span className="shrink-0 text-xs text-ink-faint">{t('layout.inheritsBadge')}</span>
          )}
        </span>
        <span className="shrink-0 text-[12px] opacity-60">
          {t('layout.usersCount', { n: project.user_count ?? 0 })}
        </span>
      </span>
    ),
  });

  const projectMenuItems = [
    ...groups.states.flatMap(({ state, children }) => [
      projectRow(state, false),
      ...children.map(child => projectRow(child, true)),
    ]),
    ...groups.standalone.map(project => projectRow(project, false)),
  ];

  return (
    <div className="min-h-screen bg-background">
      {/* Mobile overlay */}
      <div
        onClick={() => setSidebarOpen(false)}
        className={cn(
          'fixed inset-0 z-(--z-sidebar) bg-gray-950/40 transition-opacity lg:hidden print:hidden',
          sidebarOpen ? 'opacity-100' : 'pointer-events-none opacity-0',
        )}
        aria-hidden
      />

      {/* Sidebar — pinned on desktop, a drawer below lg */}
      <aside
        className={cn(
          'fixed inset-y-0 left-0 z-(--z-sidebar) flex w-64 flex-col border-r border-border bg-surface',
          'transition-transform duration-300 lg:translate-x-0 print:hidden',
          sidebarOpen ? 'translate-x-0' : '-translate-x-full',
        )}
      >
        {/* Header */}
        <div className="flex items-center gap-3 border-b border-border px-4 py-3.5">
          <Logo className="flex-1" context={t('layout.panel')} />
          <button
            onClick={toggleDarkMode}
            title={t('layout.toggleTheme')}
            aria-label={t('layout.toggleTheme')}
            className="flex size-8 cursor-pointer items-center justify-center rounded-md text-ink-muted hover:bg-surface-sunken hover:text-ink"
          >
            {darkMode ? <Sun className="size-4.5" /> : <Moon className="size-4.5" />}
          </button>
        </div>

        {/* The page's guide, always in the same place (review of 5 Oct 2026). */}
        <div className="px-3 pt-3 print:hidden">
          <PageGuide variant="sidebar" />
        </div>

        {/* Project switcher — states carry their district projects nested. */}
        <div className="px-3 pt-3">
          <Dropdown
            className="w-full"
            trigger={open => (
              <button
                className="flex w-full cursor-pointer items-center gap-2.5 rounded-md border border-border-control bg-surface px-3 py-2 text-[13px] font-semibold text-ink hover:bg-surface-sunken"
              >
                {selectedProject?.level === 'state'
                  ? <Building2 className="size-4 shrink-0 text-primary-ink" />
                  : <MapPin className="size-4 shrink-0 text-primary-ink" />}
                <span className="min-w-0 flex-1 text-left">
                  {parentState && (
                    <span className="block truncate text-[12px] font-medium text-ink-faint">
                      {parentState.name}
                    </span>
                  )}
                  <span className="block truncate">
                    {selectedProject?.name || t('layout.selectProject')}
                  </span>
                </span>
                <ChevronDown className={cn('size-3.5 shrink-0 opacity-60 transition-transform', open && 'rotate-180')} />
              </button>
            )}
            items={projectMenuItems}
          />
        </div>

        {/* Nav */}
        <nav className="flex flex-1 flex-col overflow-y-auto pb-4 pt-1" aria-label={t('layout.menu')}>
          {navGroups.map(group => ({ ...group, items: group.items.filter(i => !monitor || !MONITOR_HIDDEN.has(i.key)) }))
            .filter(group => group.items.length > 0).map(group => (
            <div key={group.key} className="flex flex-col">
              <div className="px-4 pb-1 pt-4 text-xs font-medium text-ink-faint">{t(`layout.navGroups.${group.key}`)}</div>
              {group.items.map(item => (
                <NavLink
                  key={item.key}
                  to={item.to}
                  end={item.end}
                  onClick={() => setSidebarOpen(false)}
                  className={navLinkClass}
                >
                  <item.icon className="size-4 shrink-0" />
                  <span className="truncate">{t(`layout.nav.${item.key}`)}</span>
                </NavLink>
              ))}
            </div>
          ))}
        </nav>

        {/* Footer */}
        <div className="flex items-center gap-3 border-t border-border p-3">
          <Avatar name={adminName} size="md" />
          <div className="min-w-0 flex-1">
            <div className="truncate text-sm font-semibold text-ink">{adminName}</div>
            <div className="text-xs text-ink-muted">{monitor ? t('team.role.monitor') : t('layout.superAdmin')}</div>
          </div>
          <button
            onClick={handleLogout}
            title={t('layout.logout')}
            aria-label={t('layout.logout')}
            className="flex size-8 cursor-pointer items-center justify-center rounded-md text-ink-muted hover:bg-surface-sunken hover:text-ink"
          >
            <LogOut className="size-4.5" />
          </button>
        </div>
      </aside>

      <main className="min-h-screen lg:pl-64 print:pl-0">
        {/* Mobile top bar: hamburger + brand (the sidebar is a drawer here) */}
        <header className="sticky top-0 z-10 flex items-center gap-3 border-b border-border bg-surface px-4 py-3 lg:hidden print:hidden">
          <button
            onClick={() => setSidebarOpen(true)}
            aria-label={t('layout.openMenu')}
            className="flex size-10 cursor-pointer items-center justify-center rounded-md text-ink-muted hover:bg-surface-sunken hover:text-ink"
          >
            <Menu className="size-5" />
          </button>
          <BrandMark className="size-7" />
          <div className="min-w-0 flex-1">
            <span className="block truncate text-sm font-semibold text-ink">
              {t('layout.panel')}
            </span>
          </div>
          <PageGuide variant="header" />
          <button
            onClick={toggleDarkMode}
            title={t('layout.toggleTheme')}
            aria-label={t('layout.toggleTheme')}
            className="flex size-10 cursor-pointer items-center justify-center rounded-md text-ink-muted hover:bg-surface-sunken hover:text-ink"
          >
            {darkMode ? <Sun className="size-4.5" /> : <Moon className="size-4.5" />}
          </button>
        </header>
        <div className="mx-auto max-w-[96rem] p-4 sm:p-6 lg:px-8">{children}</div>
      </main>
    </div>
  );
};

export default AdminLayout;
