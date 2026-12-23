import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import Layout from './Layout';

const logoutMock = vi.fn();

vi.mock('../lib/auth', () => ({
  useAuth: () => ({ isAuthenticated: true, logout: logoutMock }),
}));

vi.mock('../lib/theme', () => ({
  useTheme: () => ({ theme: 'light', toggleTheme: vi.fn() }),
  RELAY_LOGO_LIGHT: '/aviara-relay-logo.avif',
  RELAY_LOGO_DARK: '/aviara-relay-light-logo.avif',
}));

vi.mock('../lib/api', () => ({
  authFetch: vi.fn(() => Promise.resolve({ ok: false })),
}));

function renderLayout(initialPath: string) {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <Layout>
        <div>page content</div>
      </Layout>
    </MemoryRouter>,
  );
}

describe('Layout', () => {
  it('renders all 7 nav links, with the one matching the current route marked active', () => {
    renderLayout('/app-relay/invoices');

    const invoicesLink = screen.getByRole('link', { name: /invoices/i });
    expect(invoicesLink.className).toBe('sc-sidebar-link active');

    const schedulersLink = screen.getByRole('link', { name: /schedulers/i });
    expect(schedulersLink.className).not.toContain('active');

    // All 7 nav links present (Live Run + 6 React Router links).
    expect(screen.getByRole('link', { name: /live run/i })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /workflow runs/i })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /integrations/i })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /organizations/i })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /user management/i })).toBeInTheDocument();
  });

  it('logout link calls useAuth().logout()', async () => {
    const user = userEvent.setup();
    renderLayout('/app-relay/invoices');

    await user.click(screen.getByRole('link', { name: /log out/i }));
    expect(logoutMock).toHaveBeenCalled();
  });

  it('collapses and expands the sidebar via the toggle button, persisting the choice', async () => {
    const user = userEvent.setup();
    localStorage.removeItem('sidebar_collapsed');
    renderLayout('/app-relay/invoices');

    const sidebar = document.querySelector('.sc-sidebar')!;
    expect(sidebar.className).not.toContain('collapsed');

    await user.click(screen.getByRole('button', { name: /collapse sidebar/i }));
    expect(sidebar.className).toContain('collapsed');
    expect(localStorage.getItem('sidebar_collapsed')).toBe('true');

    await user.click(screen.getByRole('button', { name: /expand sidebar/i }));
    expect(sidebar.className).not.toContain('collapsed');
    expect(localStorage.getItem('sidebar_collapsed')).toBe('false');
  });

  it('starts collapsed when sidebar_collapsed=true is already in localStorage', () => {
    localStorage.setItem('sidebar_collapsed', 'true');
    renderLayout('/app-relay/invoices');

    expect(document.querySelector('.sc-sidebar')!.className).toContain('collapsed');
    localStorage.removeItem('sidebar_collapsed');
  });
});
