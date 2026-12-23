import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import Layout from './Layout';
import { authFetch } from '../lib/api';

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

const mockedAuthFetch = vi.mocked(authFetch);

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
  beforeEach(() => {
    mockedAuthFetch.mockReset();
    mockedAuthFetch.mockResolvedValue({ ok: false } as Response);
  });

  it('renders all 8 nav links, with the one matching the current route marked active', () => {
    renderLayout('/app-relay/invoices');

    const invoicesLink = screen.getByRole('link', { name: /invoices/i });
    expect(invoicesLink.className).toBe('sc-sidebar-link active');

    const schedulersLink = screen.getByRole('link', { name: /schedulers/i });
    expect(schedulersLink.className).not.toContain('active');

    // All 8 nav links present (Live Run + 7 React Router links).
    expect(screen.getByRole('link', { name: /live run/i })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Workflows' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /run logs/i })).toBeInTheDocument();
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

  it("shows an admin's fixed organization name, with no switcher", async () => {
    mockedAuthFetch.mockImplementation((url: string) => {
      if (url === '/users/me') {
        return Promise.resolve({
          ok: true,
          json: () =>
            Promise.resolve({
              role: 'admin',
              tenant_name: 'Acme Dealer',
              last_used_tenant_id: null,
              last_used_tenant_name: null,
            }),
        } as Response);
      }
      return Promise.resolve({ ok: false } as Response);
    });
    renderLayout('/app-relay/invoices');

    expect(await screen.findByText('Acme Dealer')).toBeInTheDocument();
    expect(screen.queryByLabelText(/acting as organization/i)).not.toBeInTheDocument();
  });

  it('shows a switcher for a superadmin and reloads the page after switching', async () => {
    const reloadMock = vi.fn();
    const originalLocation = window.location;
    // @ts-expect-error -- replacing window.location for this test only
    delete window.location;
    window.location = { ...originalLocation, reload: reloadMock };

    mockedAuthFetch.mockImplementation((url: string) => {
      if (url === '/users/me') {
        return Promise.resolve({
          ok: true,
          json: () =>
            Promise.resolve({
              role: 'superadmin',
              tenant_name: null,
              last_used_tenant_id: null,
              last_used_tenant_name: null,
            }),
        } as Response);
      }
      if (url === '/organizations') {
        return Promise.resolve({
          ok: true,
          json: () => Promise.resolve([{ id: 7, name: 'Acme Dealer' }]),
        } as Response);
      }
      if (url === '/users/me/switch-organization') {
        return Promise.resolve({ ok: true, json: () => Promise.resolve({}) } as Response);
      }
      return Promise.resolve({ ok: false } as Response);
    });

    const user = userEvent.setup();
    renderLayout('/app-relay/invoices');

    const select = await screen.findByLabelText(/acting as organization/i);
    await user.selectOptions(select, '7');

    await waitFor(() =>
      expect(mockedAuthFetch).toHaveBeenCalledWith(
        '/users/me/switch-organization',
        expect.objectContaining({ method: 'POST' }),
      ),
    );
    const switchCall = mockedAuthFetch.mock.calls.find(([url]) => url === '/users/me/switch-organization')!;
    expect(JSON.parse((switchCall[1] as RequestInit).body as string)).toEqual({ tenant_id: 7 });
    await waitFor(() => expect(reloadMock).toHaveBeenCalled());

    window.location = originalLocation;
  });
});
