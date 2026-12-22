import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import OrganizationsPage from './OrganizationsPage';

type FetchCall = [string, RequestInit | undefined];

describe('OrganizationsPage', () => {
  beforeEach(() => {
    localStorage.setItem('auth_token', 'tok');
  });

  afterEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('renders the Superadmin fallback when GET /organizations 403s', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ status: 403, ok: false });
    vi.stubGlobal('fetch', fetchMock);

    render(<OrganizationsPage />);

    expect(await screen.findByText('Superadmin access required.')).toBeInTheDocument();
  });

  it('renders a row per organization when GET /organizations succeeds', async () => {
    const orgs = [
      { id: 1, name: 'Acme Motors' },
      { id: 2, name: 'Beta Auto' },
    ];
    const fetchMock = vi.fn().mockResolvedValue({
      status: 200,
      ok: true,
      json: () => Promise.resolve(orgs),
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<OrganizationsPage />);

    expect(await screen.findByText('Acme Motors')).toBeInTheDocument();
    expect(screen.getByText('Beta Auto')).toBeInTheDocument();
    expect(screen.getByText('1')).toBeInTheDocument();
    expect(screen.getByText('2')).toBeInTheDocument();
  });

  it('submitting the create form POSTs the name and reloads the list', async () => {
    const user = userEvent.setup();
    const initialOrgs = [{ id: 1, name: 'Acme Motors' }];
    const afterCreateOrgs = [
      { id: 1, name: 'Acme Motors' },
      { id: 2, name: 'New Org' },
    ];

    let getCallCount = 0;
    const fetchMock = vi.fn((_url: string, options?: RequestInit) => {
      if (options?.method === 'POST') {
        return Promise.resolve({
          status: 200,
          ok: true,
          json: () => Promise.resolve({ id: 2, name: 'New Org' }),
        });
      }
      // GET /organizations — the first two calls (check + initial load) see
      // the original list; every call after creating sees the updated list.
      getCallCount += 1;
      const orgs = getCallCount <= 2 ? initialOrgs : afterCreateOrgs;
      return Promise.resolve({ status: 200, ok: true, json: () => Promise.resolve(orgs) });
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<OrganizationsPage />);

    await screen.findByText('Acme Motors');

    await user.type(screen.getByLabelText('Name'), 'New Org');
    await user.click(screen.getByRole('button', { name: 'Create' }));

    expect(await screen.findByText('New Org')).toBeInTheDocument();

    const postCall = fetchMock.mock.calls.find(
      (call) => (call as FetchCall)[1]?.method === 'POST',
    ) as FetchCall | undefined;
    expect(postCall).toBeTruthy();
    expect(postCall![0]).toBe('/organizations');
    expect(JSON.parse(postCall![1]!.body as string)).toEqual({ name: 'New Org' });
  });

  it('saving an inline rename PATCHes the new name', async () => {
    const user = userEvent.setup();
    const org = { id: 1, name: 'Acme Motors' };
    const fetchMock = vi.fn((_url: string, options?: RequestInit) => {
      if (options?.method === 'PATCH') {
        return Promise.resolve({
          status: 200,
          ok: true,
          json: () => Promise.resolve({ ...org, name: 'Acme Renamed' }),
        });
      }
      return Promise.resolve({ status: 200, ok: true, json: () => Promise.resolve([org]) });
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<OrganizationsPage />);

    await screen.findByText('Acme Motors');

    await user.click(screen.getByRole('button', { name: /pencil|edit/i }));
    const input = screen.getByDisplayValue('Acme Motors');
    await user.clear(input);
    await user.type(input, 'Acme Renamed');
    await user.keyboard('{Enter}');

    await screen.findByText('Acme Renamed');

    const patchCall = fetchMock.mock.calls.find(
      (call) => (call as FetchCall)[1]?.method === 'PATCH',
    ) as FetchCall | undefined;
    expect(patchCall).toBeTruthy();
    expect(patchCall![0]).toBe('/organizations/1');
    expect(JSON.parse(patchCall![1]!.body as string)).toEqual({ name: 'Acme Renamed' });
  });
});
