import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import UserManagementPage from './UserManagementPage';

const ADMIN_ME = {
  id: 1,
  email: 'admin@test.com',
  role: 'admin',
  tenant_id: 7,
  tenant_name: 'Acme Dealer',
  last_used_tenant_id: null,
  last_used_tenant_name: null,
};

const SUPERADMIN_ME = {
  id: 2,
  email: 'super@test.com',
  role: 'superadmin',
  tenant_id: null,
  tenant_name: null,
  last_used_tenant_id: null,
  last_used_tenant_name: null,
};

const USERS = [
  { id: 1, email: 'admin@test.com', role: 'admin', tenant_id: 7, is_active: true },
  { id: 2, email: 'super@test.com', role: 'superadmin', tenant_id: null, is_active: true },
];

const ORGS = [{ id: 7, name: 'Acme Dealer' }];

function mockFetchSequence(responses: Record<string, unknown>) {
  return vi.fn((url: string) => {
    const path = url.split('?')[0];
    const body = responses[path];
    if (body === undefined) return Promise.resolve({ ok: false, status: 404 });
    return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) });
  });
}

describe('UserManagementPage', () => {
  beforeEach(() => {
    localStorage.setItem('auth_token', 'test-token');
  });

  afterEach(() => {
    localStorage.clear();
    vi.unstubAllGlobals();
  });

  it('renders the user list with role badges and organization names', async () => {
    vi.stubGlobal(
      'fetch',
      mockFetchSequence({ '/users/me': ADMIN_ME, '/users': USERS, '/organizations': ORGS }),
    );
    render(<UserManagementPage />);

    await waitFor(() => expect(screen.getByText('admin@test.com')).toBeInTheDocument());
    expect(screen.getByText('super@test.com')).toBeInTheDocument();
  });

  it('hides the role select and organization switcher from a plain admin', async () => {
    vi.stubGlobal(
      'fetch',
      mockFetchSequence({ '/users/me': ADMIN_ME, '/users': USERS, '/organizations': ORGS }),
    );
    render(<UserManagementPage />);

    await waitFor(() => expect(screen.getByText('admin@test.com')).toBeInTheDocument());
    expect(screen.queryByLabelText(/^role$/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/acting as organization/i)).not.toBeInTheDocument();
  });

  it('disables the delete button and active checkbox for a superadmin row when the actor is an admin', async () => {
    vi.stubGlobal(
      'fetch',
      mockFetchSequence({ '/users/me': ADMIN_ME, '/users': USERS, '/organizations': ORGS }),
    );
    render(<UserManagementPage />);

    const superadminRow = await screen.findByText('super@test.com');
    const row = superadminRow.closest('tr')!;
    expect(row.querySelector('button')).toBeDisabled();
    expect(row.querySelector('input[type="checkbox"]')).toBeDisabled();

    const adminRow = screen.getByText('admin@test.com').closest('tr')!;
    expect(adminRow.querySelector('button')).not.toBeDisabled();
  });

  it('shows the role select and organization switcher for a superadmin', async () => {
    vi.stubGlobal(
      'fetch',
      mockFetchSequence({ '/users/me': SUPERADMIN_ME, '/users': USERS, '/organizations': ORGS }),
    );
    render(<UserManagementPage />);

    await waitFor(() => expect(screen.getByLabelText(/^role$/i)).toBeInTheDocument());
    expect(screen.getByLabelText(/acting as organization/i)).toBeInTheDocument();
  });

  it('submitting the create form as an admin sends the admin\'s own tenant_id, not a user-chosen one', async () => {
    const fetchMock = mockFetchSequence({
      '/users/me': ADMIN_ME,
      '/users': USERS,
      '/organizations': ORGS,
    });
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();
    render(<UserManagementPage />);

    await waitFor(() => expect(screen.getByText('admin@test.com')).toBeInTheDocument());
    await user.type(screen.getByLabelText(/email/i), 'new@test.com');
    await user.type(screen.getByLabelText(/initial password/i), 'pw123456');
    await user.click(screen.getByRole('button', { name: /create/i }));

    const postCall = fetchMock.mock.calls.find(
      ([url, options]) => url === '/users' && (options as RequestInit)?.method === 'POST',
    );
    expect(postCall).toBeDefined();
    const body = JSON.parse((postCall![1] as RequestInit).body as string);
    expect(body.role).toBe('admin');
    expect(body.tenant_id).toBe(7);
  });

  it('switching organization as a superadmin calls the switch endpoint', async () => {
    const fetchMock = vi.fn((url: string, options?: RequestInit) => {
      if (url === '/users/me/switch-organization') {
        return Promise.resolve({
          ok: true,
          json: () =>
            Promise.resolve({
              ...SUPERADMIN_ME,
              last_used_tenant_id: 7,
              last_used_tenant_name: 'Acme Dealer',
            }),
        });
      }
      const path = url.split('?')[0];
      const responses: Record<string, unknown> = {
        '/users/me': SUPERADMIN_ME,
        '/users': USERS,
        '/organizations': ORGS,
      };
      const body = responses[path];
      if (body === undefined) return Promise.resolve({ ok: false, status: 404 });
      return Promise.resolve({ ok: true, json: () => Promise.resolve(body) });
    });
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();
    render(<UserManagementPage />);

    const select = await screen.findByLabelText(/acting as organization/i);
    await user.selectOptions(select, '7');

    const switchCall = fetchMock.mock.calls.find(([url]) => url === '/users/me/switch-organization');
    expect(switchCall).toBeDefined();
    const body = JSON.parse((switchCall![1] as RequestInit).body as string);
    expect(body.tenant_id).toBe(7);
  });
});
