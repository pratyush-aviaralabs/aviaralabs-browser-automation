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
  { to: '/app-relay/workflow-runs', label: 'Workflow Runs', icon: History },
  { to: '/app-relay/schedulers', label: 'Schedulers', icon: CalendarClock },
  { to: '/app-relay/integrations', label: 'Integrations', icon: Plug },
  { to: '/app-relay/organizations', label: 'Organizations', icon: Building2 },
  { to: '/app-relay/users', label: 'User Management', icon: Users },
];

interface LayoutProps {
  children: ReactNode;
}

export default function Layout({ children }: LayoutProps) {
  const location = useLocation();
  const { logout } = useAuth();
  const { theme, toggleTheme } = useTheme();
  const [orgName, setOrgName] = useState('');
  const [sidebarOpen, setSidebarOpen] = useState(false);
  // Desktop-only collapse (icon-only sidebar) — new, no equivalent in the
  // original static pages. Persisted like the theme preference so it
  // survives reloads; the mobile overlay toggle above is unaffected.
  const [sidebarCollapsed, setSidebarCollapsed] = useState(
    () => localStorage.getItem('sidebar_collapsed') === 'true',
  );

  const logoSrc = theme === 'dark' ? RELAY_LOGO_DARK : RELAY_LOGO_LIGHT;

  // Mirrors theme.js's initOrgContext: fetch the logged-in user's org name
  // for display under the "Relay" wordmark. Never blocks the page.
  useEffect(() => {
    authFetch('/users/me')
      .then((resp) => (resp.ok ? resp.json() : null))
      .then((data) => {
        if (data && data.tenant_name) {
          setOrgName(data.tenant_name);
        }
      })
      .catch(() => {});
  }, []);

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
          <img className="sc-sidebar-logo" src={logoSrc} alt="Aviara Relay" />
          <div>
            <span className="sc-sidebar-brand-text">Relay</span>
            <div className="sc-sidebar-org-name">{orgName}</div>
          </div>
          <button
            className="sc-icon-btn sc-sidebar-collapse-toggle"
            aria-label={sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            onClick={toggleSidebarCollapsed}
          >
            {sidebarCollapsed ? <ChevronRight /> : <ChevronLeft />}
          </button>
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
