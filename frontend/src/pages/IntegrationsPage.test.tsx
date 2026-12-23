import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import IntegrationsPage from './IntegrationsPage';

type FetchCall = [string, RequestInit | undefined];

const GMAIL_STATUS = '/integrations/gmail/status';
const DC_STATUS = '/integrations/dealercenter-credentials/status';
const DC_CREDS = '/integrations/dealercenter-credentials';
const WEBHOOK_KEYS = '/webhook-api-keys';
const FLOWHUB_STATUS = '/integrations/flowhub/status';
const FLOWHUB_WORKFLOWS = '/integrations/flowhub/workflows';

interface MockOptions {
  gmail?: unknown;
  dc?: unknown;
  keys?: unknown[];
  flowhub?: unknown;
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
// single routing fetch mock shared by the page's own data loads (the
// isSuperadmin check now reuses the same gmail/status 403 the page's own
// Gmail load already makes, rather than a separate RequireSuperadmin check).
function makeFetchMock({
  gmail = { connected: false },
  dc = { configured: false },
  keys = [],
  flowhub = { configured: false, webhook_configured: false },
}: MockOptions = {}) {
  return vi.fn((url: string, options?: RequestInit) => {
    const method = options?.method ?? 'GET';

    if (url === GMAIL_STATUS && method === 'GET') return jsonResponse(200, gmail);
    if (url === DC_STATUS && method === 'GET') return jsonResponse(200, dc);
    if (url === WEBHOOK_KEYS && method === 'GET') return jsonResponse(200, keys);
    if (url === DC_CREDS && method === 'POST') return jsonResponse(200, { configured: true });
    if (url === FLOWHUB_STATUS && method === 'GET') return jsonResponse(200, flowhub);

    return jsonResponse(200, {});
  });
}

// Tiles are collapsed by default — each tile's own "Manage" button must be
// found and clicked before its controls (Connect/Disconnect/the DC form)
// render at all. "Gmail"/"DealerCenter"/"Flowhub" each appear exactly once
// as a tile heading (all three are now real IntegrationTile instances, same
// DOM depth), so finding the heading's enclosing tile and scoping the click
// to it is unambiguous even once other elements on the page share the
// same text (e.g. a webhook key also labeled "DealerCenter").
async function openTile(name: string) {
  const user = userEvent.setup();
  const heading = await screen.findByText(name, { selector: '.font-medium' });
  // heading -> name/status wrapper -> icon+text row -> header row -> tile root
  let tile: HTMLElement = heading;
  for (let i = 0; i < 4; i += 1) tile = tile.parentElement as HTMLElement;
  await user.click(within(tile).getByRole('button', { name: /manage/i }));
  return { user, tile };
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

  it('a plain admin (not superadmin) sees the Flowhub tile even when the Gmail/DealerCenter section 403s', async () => {
    const fetchMock = vi.fn((url: string) => {
      if (url === GMAIL_STATUS) return jsonResponse(403, {});
      if (url === FLOWHUB_STATUS) return jsonResponse(200, { configured: false, webhook_configured: false });
      return jsonResponse(200, {});
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<IntegrationsPage />);

    await screen.findByText('Flowhub');
    expect(screen.queryByText('Gmail')).not.toBeInTheDocument();
    expect(screen.queryByText('DealerCenter')).not.toBeInTheDocument();
  });

  it('shows connected tile status lines and the connected count', async () => {
    const fetchMock = makeFetchMock({
      gmail: { connected: true, email: 'relay@example.com', connected_at: '2026-01-01T00:00:00Z' },
      dc: { configured: false },
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<IntegrationsPage />);

    expect(await screen.findByText(/Connected • /)).toBeInTheDocument();
    expect(screen.getByText('Not configured')).toBeInTheDocument();
    expect(screen.getByText('1 of 3 connected')).toBeInTheDocument();
  });

  it('shows the Flowhub tile as connectable (not "Coming soon") and counts it toward "of 3 connected"', async () => {
    const fetchMock = makeFetchMock({ flowhub: { configured: false, webhook_configured: false } });
    vi.stubGlobal('fetch', fetchMock);

    render(<IntegrationsPage />);

    await screen.findByText('Flowhub');
    expect(screen.queryByText('Coming soon')).not.toBeInTheDocument();
    expect(await screen.findByText(/of 3 connected/)).toBeInTheDocument();
  });

  it('submitting the Flowhub credentials form POSTs username/password and shows "Saved."', async () => {
    const fetchMock = makeFetchMock({ flowhub: { configured: false, webhook_configured: false } });
    vi.stubGlobal('fetch', fetchMock);

    render(<IntegrationsPage />);
    const { user } = await openTile('Flowhub');

    await user.type(screen.getByLabelText('Flowhub Username'), 'org@acme.com');
    await user.type(screen.getByLabelText('Flowhub Password'), 'secret');
    await user.click(screen.getAllByRole('button', { name: 'Save' })[0]);

    await screen.findByText('Saved.');
  });

  it('Gmail controls are hidden until its tile is expanded via Manage', async () => {
    const fetchMock = makeFetchMock({
      gmail: { connected: true, email: 'relay@example.com', connected_at: '2026-01-01T00:00:00Z' },
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<IntegrationsPage />);
    await screen.findByText(/Connected • /);

    expect(screen.queryByRole('button', { name: 'Disconnect' })).not.toBeInTheDocument();
    await openTile('Gmail');
    expect(screen.getByRole('button', { name: 'Disconnect' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Test Connection' })).toBeInTheDocument();
  });

  it('shows "Not connected" with only a Connect button once Gmail\'s tile is expanded', async () => {
    const fetchMock = makeFetchMock({ gmail: { connected: false } });
    vi.stubGlobal('fetch', fetchMock);

    render(<IntegrationsPage />);
    const { tile } = await openTile('Gmail');

    // Appears twice once expanded: the tile's own compact status line, and
    // the expanded content's status text.
    expect(screen.getAllByText('Not connected').length).toBeGreaterThan(0);
    // Scoped to this tile — Flowhub also has a (disabled) "Connect" button.
    expect(within(tile).getByRole('button', { name: 'Connect' })).toBeInTheDocument();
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

    render(<IntegrationsPage />);
    const { user, tile } = await openTile('Gmail');
    const connectBtn = within(tile).getByRole('button', { name: 'Connect' });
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

    render(<IntegrationsPage />);
    const { user } = await openTile('DealerCenter');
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
                  label: 'Analytics Webhook',
                  created_at: '2026-01-01T00:00:00Z',
                  last_used_at: null,
                  revoked_at: null,
                  expires_at: null,
                },
              ];
        return jsonResponse(200, keys);
      }
      if (url === WEBHOOK_KEYS && method === 'POST') {
        return jsonResponse(200, { id: 1, label: 'Analytics Webhook', raw_key: 'raw-secret-key' });
      }
      return jsonResponse(200, {});
    });
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    render(<IntegrationsPage />);

    await screen.findByText('Not configured');

    await user.type(screen.getByPlaceholderText('Label, e.g. DealerCenter'), 'Analytics Webhook');
    await user.click(screen.getByRole('button', { name: 'Create key' }));

    expect(await screen.findByText('raw-secret-key')).toBeInTheDocument();
    expect(await screen.findByText('Analytics Webhook')).toBeInTheDocument();
  });

  it('does not render any visible "New key label" text next to the create-key input', async () => {
    const fetchMock = makeFetchMock();
    vi.stubGlobal('fetch', fetchMock);

    render(<IntegrationsPage />);

    await screen.findByText('Not configured');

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
            label: 'Analytics Webhook',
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

    await screen.findByText('Analytics Webhook');
    const revokeBtn = screen.getByRole('button', { name: 'Revoke' });
    expect(revokeBtn).not.toBeDisabled();
    expect(revokeBtn).toHaveStyle({ opacity: '1' });

    await user.click(revokeBtn);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Revoke' })).toBeDisabled();
    });
  });

  it('lets an admin configure the accounting_rec workflow webhook and schedule', async () => {
    let workflows: unknown[] = [];
    const fetchMock = vi.fn((url: string, options?: RequestInit) => {
      const method = options?.method ?? 'GET';
      if (url === GMAIL_STATUS && method === 'GET') return jsonResponse(403, {});
      if (url === FLOWHUB_STATUS && method === 'GET') return jsonResponse(200, { configured: true, webhook_configured: false, username: 'a@acme.com' });
      if (url === FLOWHUB_WORKFLOWS && method === 'GET') return jsonResponse(200, workflows);
      if (url === `${FLOWHUB_WORKFLOWS}/accounting_rec` && method === 'PUT') {
        workflows = [
          {
            workflow_key: 'accounting_rec',
            display_name: 'Accounting (Rec)',
            report_type: 'REC',
            store_name: 'Strawberry Fields - DTC',
            webhook_url: 'https://hook.example.com/a',
            is_active: true,
          },
        ];
        return jsonResponse(200, { workflow_key: 'accounting_rec' });
      }
      if (url === `${FLOWHUB_WORKFLOWS}/accounting_rec/schedule` && method === 'PUT') {
        return jsonResponse(200, { next_run_at: '2026-12-24T06:00:00' });
      }
      return jsonResponse(200, {});
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<IntegrationsPage />);
    const { user } = await openTile('Flowhub');

    await user.type(screen.getByLabelText('Rec Store Name'), 'Strawberry Fields - DTC');
    await user.type(screen.getByLabelText('Rec Webhook URL'), 'https://hook.example.com/a');
    await user.click(screen.getByRole('button', { name: 'Save Rec Workflow' }));
    await screen.findByText('Rec workflow saved.');

    await user.type(screen.getByLabelText('Rec Time of Day'), '06:00');
    await user.type(screen.getByLabelText('Rec Timezone'), 'America/Denver');
    await user.click(screen.getByRole('button', { name: 'Save Rec Schedule' }));

    await screen.findByText(/Next run:/);

    const putCall = fetchMock.mock.calls.find(
      (call) => (call as FetchCall)[0] === `${FLOWHUB_WORKFLOWS}/accounting_rec` && (call as FetchCall)[1]?.method === 'PUT',
    ) as FetchCall | undefined;
    expect(putCall).toBeTruthy();
    expect(JSON.parse(putCall![1]!.body as string)).toEqual({
      store_name: 'Strawberry Fields - DTC',
      webhook_url: 'https://hook.example.com/a',
      signing_secret: undefined,
    });

    const schedulePutCall = fetchMock.mock.calls.find(
      (call) => (call as FetchCall)[0] === `${FLOWHUB_WORKFLOWS}/accounting_rec/schedule` && (call as FetchCall)[1]?.method === 'PUT',
    ) as FetchCall | undefined;
    expect(schedulePutCall).toBeTruthy();
    expect(JSON.parse(schedulePutCall![1]!.body as string)).toEqual({
      frequency_unit: 'DAY',
      time_of_day: '06:00',
      timezone: 'America/Denver',
    });

    // Both Rec and Med sections render, using only the two known
    // workflow_key values — never a client-constructible arbitrary key.
    expect(screen.getByLabelText('Med Store Name')).toBeInTheDocument();
  });

  it('shows an already-configured schedule on load instead of blank Time of Day/Timezone fields', async () => {
    // Confirmed live (2026-12-24): a schedule set directly on the backend
    // (outside this form) rendered as blank "--:--"/empty fields on page
    // load, even though the scheduler was honoring it — the list
    // endpoint's response just never got read into form state.
    const fetchMock = vi.fn((url: string, options?: RequestInit) => {
      const method = options?.method ?? 'GET';
      if (url === GMAIL_STATUS && method === 'GET') return jsonResponse(403, {});
      if (url === FLOWHUB_STATUS && method === 'GET') return jsonResponse(200, { configured: true, webhook_configured: false, username: 'a@acme.com' });
      if (url === FLOWHUB_WORKFLOWS && method === 'GET') {
        return jsonResponse(200, [
          {
            workflow_key: 'accounting_rec',
            display_name: 'Accounting (Rec)',
            report_type: 'REC',
            store_name: 'Strawberry Fields - DTC',
            webhook_url: 'https://hook.example.com/a',
            is_active: true,
            schedule: { frequency_unit: 'DAY', time_of_day: '09:45', timezone: 'Asia/Kolkata', next_run_at: '2026-12-24T04:15:00', is_active: true },
          },
          {
            workflow_key: 'accounting_med',
            display_name: 'Accounting (Med)',
            report_type: 'MED',
            store_name: 'Strawberry Fields - DTC',
            webhook_url: 'https://hook.example.com/b',
            is_active: true,
            schedule: { frequency_unit: 'DAY', time_of_day: '09:50', timezone: 'Asia/Kolkata', next_run_at: '2026-12-24T04:20:00', is_active: true },
          },
        ]);
      }
      return jsonResponse(200, {});
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<IntegrationsPage />);
    await openTile('Flowhub');

    expect(await screen.findByLabelText('Rec Time of Day')).toHaveValue('09:45');
    expect(screen.getByLabelText('Rec Timezone')).toHaveValue('Asia/Kolkata');
    expect(screen.getByLabelText('Med Time of Day')).toHaveValue('09:50');
    expect(screen.getByLabelText('Med Timezone')).toHaveValue('Asia/Kolkata');
  });
});
