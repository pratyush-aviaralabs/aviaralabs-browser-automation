import { useEffect, useState, type MouseEvent, type ReactNode } from 'react';
import { Link, useLocation } from 'react-router-dom';
import {
  Building2,
  CalendarClock,
  ChevronLeft,
  ChevronRight,
  FileText,
  History,
  LogOut,
  Menu,
  Moon,
  PlayCircle,
  Plug,
  Sun,
  Users,
  Workflow,
  type LucideIcon,
} from 'lucide-react';
import { useAuth } from '../lib/auth';
import { RELAY_LOGO_DARK, RELAY_LOGO_LIGHT, useTheme } from '../lib/theme';
import { authFetch } from '../lib/api';

interface NavLinkDef {
  to: string;
  label: string;
  icon: LucideIcon;
}

// Matches the sidebar nav order in today's static pages (e.g.
// invoices.html lines 30-35). Live Run is intentionally not in this list —
// it stays a plain <a>, handled separately below. Paths have no .html
// suffix (this SPA's own clean URLs); the backend keeps the old .html
// paths registered as aliases for Live Run's own hardcoded sidebar links.
const NAV_LINKS: NavLinkDef[] = [
  { to: '/app-relay/invoices', label: 'Invoices', icon: FileText },
  { to: '/app-relay/workflows', label: 'Workflows', icon: Workflow },
  { to: '/app-relay/workflow-runs', label: 'Run Logs', icon: History },
  { to: '/app-relay/schedulers', label: 'Schedulers', icon: CalendarClock },
  { to: '/app-relay/integrations', label: 'Integrations', icon: Plug },
  { to: '/app-relay/organizations', label: 'Organizations', icon: Building2 },
  { to: '/app-relay/users', label: 'User Management', icon: Users },
];

interface LayoutProps {
  children: ReactNode;
}

interface CurrentUserContext {
  role: 'admin' | 'superadmin';
  tenantName: string | null;
  lastUsedTenantId: number | null;
  lastUsedTenantName: string | null;
}

interface Organization {
  id: number;
  name: string;
}

export default function Layout({ children }: LayoutProps) {
  const location = useLocation();
  const { logout } = useAuth();
  const { theme, toggleTheme } = useTheme();
  const [me, setMe] = useState<CurrentUserContext | null>(null);
  const [organizations, setOrganizations] = useState<Organization[]>([]);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  // Desktop-only collapse (icon-only sidebar) — new, no equivalent in the
  // original static pages. Persisted like the theme preference so it
  // survives reloads; the mobile overlay toggle above is unaffected.
  const [sidebarCollapsed, setSidebarCollapsed] = useState(
    () => localStorage.getItem('sidebar_collapsed') === 'true',
  );

  const logoSrc = theme === 'dark' ? RELAY_LOGO_DARK : RELAY_LOGO_LIGHT;

  // Mirrors theme.js's initOrgContext: fetch the logged-in user's org
  // context for display under the "Relay" wordmark. Never blocks the page.
  // An admin's own organization is fixed (tenantName); a superadmin has no
  // organization of their own, so they see which one they're currently
  // "acting as" (lastUsedTenantName) instead, with a switcher to change it.
  const loadMe = () => {
    authFetch('/users/me')
      .then((resp) => (resp.ok ? resp.json() : null))
      .then((data) => {
        if (!data) return;
        setMe({
          role: data.role,
          tenantName: data.tenant_name ?? null,
          lastUsedTenantId: data.last_used_tenant_id ?? null,
          lastUsedTenantName: data.last_used_tenant_name ?? null,
        });
      })
      .catch(() => {});
  };

  useEffect(() => {
    loadMe();
  }, []);

  useEffect(() => {
    if (me?.role !== 'superadmin') return;
    authFetch('/organizations')
      .then((resp) => (resp.ok ? resp.json() : null))
      .then((data) => {
        if (data) setOrganizations(data);
      })
      .catch(() => {});
  }, [me?.role]);

  const handleSwitchOrganization = (tenantId: string) => {
    authFetch('/users/me/switch-organization', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tenant_id: tenantId ? Number(tenantId) : null }),
    }).then((resp) => {
      // A full reload, not just re-fetching this component's own state —
      // whatever page is currently open (Users, and anything later built
      // on top of "acting as" context) needs to re-fetch its own data
      // under the new organization too, not just update the sidebar.
      if (resp.ok) window.location.reload();
    });
  };

  const closeSidebar = () => setSidebarOpen(false);

  const toggleSidebarCollapsed = () => {
    setSidebarCollapsed((prev) => {
      const next = !prev;
      localStorage.setItem('sidebar_collapsed', String(next));
      return next;
    });
  };

  const handleLogout = (event: MouseEvent<HTMLAnchorElement>) => {
    event.preventDefault();
    logout();
  };

  return (
    <div className="sc-shell h-full">
      <div className="sc-mobile-topbar">
        <button
          className="sc-icon-btn"
          aria-label="Open menu"
          onClick={() => setSidebarOpen(true)}
        >
          <Menu />
        </button>
        <img className="sc-mobile-logo" src={logoSrc} alt="Aviara Relay" />
      </div>
      <div
        className={`sc-sidebar-backdrop${sidebarOpen ? ' open' : ''}`}
        onClick={closeSidebar}
      />
      <aside className={`sc-sidebar${sidebarOpen ? ' open' : ''}${sidebarCollapsed ? ' collapsed' : ''}`}>
        <div className="sc-sidebar-brand-row">
          {/* Logo is the only branding mark — it's a wordmark image, so a
          separate "Relay" text label next to it just repeated the name. */}
          <img className="sc-sidebar-logo" src={logoSrc} alt="Aviara Relay" />
          <button
            className="sc-icon-btn sc-sidebar-collapse-toggle"
            aria-label={sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            onClick={toggleSidebarCollapsed}
          >
            {sidebarCollapsed ? <ChevronRight /> : <ChevronLeft />}
          </button>
        </div>
        <div className="sc-sidebar-org-context">
          {me?.role === 'superadmin' ? (
            <select
              className="sc-select sc-sidebar-org-switcher"
              aria-label="Acting as organization"
              value={me.lastUsedTenantId ?? ''}
              onChange={(event) => handleSwitchOrganization(event.target.value)}
            >
              <option value="">All organizations</option>
              {organizations.map((org) => (
                <option key={org.id} value={org.id}>
                  {org.name}
                </option>
              ))}
            </select>
          ) : (
            <div className="sc-sidebar-org-name">{me?.tenantName ?? ''}</div>
          )}
        </div>
        <a href="/app-relay" className="sc-sidebar-link" onClick={closeSidebar}>
          <PlayCircle /> <span className="sc-sidebar-label">Live Run</span>
        </a>
        {NAV_LINKS.map(({ to, label, icon: Icon }) => (
          <Link
            key={to}
            to={to}
            className={`sc-sidebar-link${location.pathname === to ? ' active' : ''}`}
            onClick={closeSidebar}
          >
            <Icon /> <span className="sc-sidebar-label">{label}</span>
          </Link>
        ))}
        <div className="sc-sidebar-footer">
          <a href="#" onClick={handleLogout} className="sc-sidebar-link">
            <LogOut /> <span className="sc-sidebar-label">Log out</span>
          </a>
          <button
            className="sc-icon-btn"
            aria-label="Toggle theme"
            onClick={toggleTheme}
          >
            {theme === 'dark' ? <Sun /> : <Moon />}
          </button>
        </div>
      </aside>

      <main className="sc-main flex flex-col gap-5 h-full">{children}</main>
    </div>
  );
}
