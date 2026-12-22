import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import IntegrationsPage from './IntegrationsPage';

type FetchCall = [string, RequestInit | undefined];

const GMAIL_STATUS = '/integrations/gmail/status';
const DC_STATUS = '/integrations/dealercenter-credentials/status';
const DC_CREDS = '/integrations/dealercenter-credentials';
const WEBHOOK_KEYS = '/webhook-api-keys';

interface MockOptions {
  gmail?: unknown;
  dc?: unknown;
  keys?: unknown[];
}

function jsonResponse(status: number, body: unknown) {
  return Promise.resolve({
    status,
    ok: status >= 200 && status < 300,
    json: () => Promise.resolve(body),
  });
}

// Routes every call this page can make to a sensible default response,
// overridable per test. Mirrors OrganizationsPage.test.tsx's approach of a
// single routing fetch mock shared by RequireSuperadmin's check and the
// page's own data loads.
function makeFetchMock({
  gmail = { connected: false },
  dc = { configured: false },
  keys = [],
}: MockOptions = {}) {
  return vi.fn((url: string, options?: RequestInit) => {
    const method = options?.method ?? 'GET';

    if (url === GMAIL_STATUS && method === 'GET') return jsonResponse(200, gmail);
    if (url === DC_STATUS && method === 'GET') return jsonResponse(200, dc);
    if (url === WEBHOOK_KEYS && method === 'GET') return jsonResponse(200, keys);
    if (url === DC_CREDS && method === 'POST') return jsonResponse(200, { configured: true });

    return jsonResponse(200, {});
  });
}

describe('IntegrationsPage', () => {
  beforeEach(() => {
    localStorage.setItem('auth_token', 'tok123');
  });

  afterEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('renders the Superadmin fallback for the whole page when the first call 403s', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ status: 403, ok: false });
    vi.stubGlobal('fetch', fetchMock);

    render(<IntegrationsPage />);

    expect(await screen.findByText('Superadmin access required.')).toBeInTheDocument();
    expect(screen.queryByText(/Gmail connection/i)).not.toBeInTheDocument();
  });

  it('shows "Connected as ..." with a Disconnect/Test Connection pair when Gmail is connected', async () => {
    const fetchMock = makeFetchMock({
      gmail: {
        connected: true,
        email: 'relay@example.com',
        connected_at: '2026-01-01T00:00:00Z',
      },
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<IntegrationsPage />);

    expect(await screen.findByText(/Connected as relay@example\.com/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Disconnect' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Test Connection' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reconnect' })).toBeInTheDocument();
  });

  it('shows "Not connected" with only a Connect button when Gmail is not connected', async () => {
    const fetchMock = makeFetchMock({ gmail: { connected: false } });
    vi.stubGlobal('fetch', fetchMock);

    render(<IntegrationsPage />);

    expect(await screen.findByText('Not connected')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Connect' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Disconnect' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Test Connection' })).not.toBeInTheDocument();
  });

  it('clicking Connect navigates to /integrations/gmail/connect with the stored token as a query param', async () => {
    const originalLocation = window.location;
    Object.defineProperty(window, 'location', {
      configurable: true,
      writable: true,
      value: { ...originalLocation, href: originalLocation.href },
    });

    const fetchMock = makeFetchMock({ gmail: { connected: false } });
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    render(<IntegrationsPage />);

    const connectBtn = await screen.findByRole('button', { name: 'Connect' });
    await user.click(connectBtn);

    expect(window.location.href).toBe('/integrations/gmail/connect?token=tok123');

    Object.defineProperty(window, 'location', {
      configurable: true,
      writable: true,
      value: originalLocation,
    });
  });

  it('submitting the DealerCenter credentials form POSTs username/password and shows "Saved."', async () => {
    const fetchMock = makeFetchMock({ dc: { configured: false } });
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    render(<IntegrationsPage />);

    await screen.findByText('Using .env fallback — nothing saved here yet');

    await user.type(screen.getByLabelText('Username'), 'dealer-user');
    await user.type(screen.getByLabelText('Password'), 'dealer-pass');
    await user.click(screen.getByRole('button', { name: 'Save' }));

    await screen.findByText('Saved.');

    const postCall = fetchMock.mock.calls.find(
      (call) => (call as FetchCall)[0] === DC_CREDS && (call as FetchCall)[1]?.method === 'POST',
    ) as FetchCall | undefined;
    expect(postCall).toBeTruthy();
    expect(JSON.parse(postCall![1]!.body as string)).toEqual({
      username: 'dealer-user',
      password: 'dealer-pass',
    });
  });

  it('the webhook URL field shows {origin}/webhooks/invoices and Copy copies it', async () => {
    const fetchMock = makeFetchMock();
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();

    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(window.navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    });

    render(<IntegrationsPage />);

    const expectedUrl = `${window.location.origin}/webhooks/invoices`;
    const input = (await screen.findByDisplayValue(expectedUrl)) as HTMLInputElement;
    expect(input).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Copy' }));

    expect(writeText).toHaveBeenCalledWith(expectedUrl);
  });

  it('creating a webhook API key shows the raw key once and reloads the key list', async () => {
    let keysLoaded = 0;
    const fetchMock = vi.fn((url: string, options?: RequestInit) => {
      const method = options?.method ?? 'GET';
      if (url === GMAIL_STATUS && method === 'GET') return jsonResponse(200, { connected: false });
      if (url === DC_STATUS && method === 'GET') return jsonResponse(200, { configured: false });
      if (url === WEBHOOK_KEYS && method === 'GET') {
        keysLoaded += 1;
        const keys =
          keysLoaded <= 1
            ? []
            : [
                {
                  id: 1,
                  label: 'DealerCenter',
                  created_at: '2026-01-01T00:00:00Z',
                  last_used_at: null,
                  revoked_at: null,
                  expires_at: null,
                },
              ];
        return jsonResponse(200, keys);
      }
      if (url === WEBHOOK_KEYS && method === 'POST') {
        return jsonResponse(200, { id: 1, label: 'DealerCenter', raw_key: 'raw-secret-key' });
      }
      return jsonResponse(200, {});
    });
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    render(<IntegrationsPage />);

    await screen.findByText('Not connected');

    await user.type(screen.getByPlaceholderText('Label, e.g. DealerCenter'), 'DealerCenter');
    await user.click(screen.getByRole('button', { name: 'Create key' }));

    expect(await screen.findByText('raw-secret-key')).toBeInTheDocument();
    expect(await screen.findByText('DealerCenter')).toBeInTheDocument();
  });

  it('does not render any visible "New key label" text next to the create-key input', async () => {
    const fetchMock = makeFetchMock();
    vi.stubGlobal('fetch', fetchMock);

    render(<IntegrationsPage />);

    await screen.findByText('Not connected');

    expect(screen.queryByText('New key label')).not.toBeInTheDocument();
    expect(screen.getByPlaceholderText('Label, e.g. DealerCenter')).toHaveAccessibleName(
      'New key label',
    );
  });

  it("revoking a key disables its revoke button after reload", async () => {
    let keysLoaded = 0;
    const fetchMock = vi.fn((url: string, options?: RequestInit) => {
      const method = options?.method ?? 'GET';
      if (url === GMAIL_STATUS && method === 'GET') return jsonResponse(200, { connected: false });
      if (url === DC_STATUS && method === 'GET') return jsonResponse(200, { configured: false });
      if (url === WEBHOOK_KEYS && method === 'GET') {
        keysLoaded += 1;
        const revoked = keysLoaded > 1;
        return jsonResponse(200, [
          {
            id: 1,
            label: 'DealerCenter',
            created_at: '2026-01-01T00:00:00Z',
            last_used_at: null,
            revoked_at: revoked ? '2026-01-02T00:00:00Z' : null,
            expires_at: null,
          },
        ]);
      }
      if (url === `${WEBHOOK_KEYS}/1/revoke` && method === 'POST') {
        return jsonResponse(200, {});
      }
      return jsonResponse(200, {});
    });
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    render(<IntegrationsPage />);

    await screen.findByText('DealerCenter');
    const revokeBtn = screen.getByRole('button', { name: 'Revoke' });
    expect(revokeBtn).not.toBeDisabled();
    expect(revokeBtn).toHaveStyle({ opacity: '1' });

    await user.click(revokeBtn);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Revoke' })).toBeDisabled();
    });
  });
});
