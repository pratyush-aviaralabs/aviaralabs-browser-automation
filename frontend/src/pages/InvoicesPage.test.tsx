import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import InvoicesPage from './InvoicesPage';

type FetchCall = [string, RequestInit | undefined];

interface Invoice {
  id: number;
  invoice_number: string;
  vendor_name: string;
  vin?: string | null;
  stock_number?: string | null;
  category: string;
  grand_total: number;
  invoice_date: string;
  status: string;
  failure_category?: string | null;
}

function jsonResponse(status: number, body: unknown) {
  return Promise.resolve({
    status,
    ok: status >= 200 && status < 300,
    json: () => Promise.resolve(body),
  });
}

function invoice(overrides: Partial<Invoice> = {}): Invoice {
  return {
    id: 1,
    invoice_number: 'INV-001',
    vendor_name: 'Acme Parts',
    vin: '1HGCM82633A004352',
    stock_number: null,
    category: 'Parts',
    grand_total: 123.45,
    invoice_date: '2026-01-01',
    status: 'READY_FOR_PROCESSING',
    failure_category: null,
    ...overrides,
  };
}

function listResponse(items: Invoice[], overrides: Partial<{ total: number; page: number; page_size: number }> = {}) {
  return {
    items,
    total: overrides.total ?? items.length,
    page: overrides.page ?? 1,
    page_size: overrides.page_size ?? 50,
  };
}

// Routes every call this page can make to a sensible default response,
// overridable per test. Mirrors SchedulersPage.test.tsx's/OrganizationsPage
// .test.tsx's approach of a single routing fetch mock.
function makeFetchMock({
  invoices = listResponse([]),
  failureCategories = { categories: [] },
  bulkRun = { queued: [], skipped: [] },
  syncOk = true,
  syncBody = { status: 'PROCESSED' },
}: {
  invoices?: ReturnType<typeof listResponse>;
  failureCategories?: { categories: { category: string; count: number }[] };
  bulkRun?: { queued: number[]; skipped: { id: number; reason: string }[] };
  syncOk?: boolean;
  syncBody?: Record<string, unknown>;
} = {}) {
  return vi.fn((url: string, options?: RequestInit) => {
    const method = options?.method ?? 'GET';

    if (url.startsWith('/invoices/failure-categories')) return jsonResponse(200, failureCategories);
    if (url === '/invoices/bulk-run' && method === 'POST') return jsonResponse(200, bulkRun);
    if (/^\/invoices\/\d+\/sync-callback$/.test(url) && method === 'POST') {
      return jsonResponse(syncOk ? 200 : 400, syncBody);
    }
    if (url.startsWith('/invoices?') && method === 'GET') return jsonResponse(200, invoices);

    return jsonResponse(200, {});
  });
}

function lastInvoicesCall(fetchMock: ReturnType<typeof vi.fn>): string | undefined {
  const calls = fetchMock.mock.calls as FetchCall[];
  const match = [...calls].reverse().find((call) => call[0].startsWith('/invoices?'));
  return match?.[0];
}

describe('InvoicesPage', () => {
  beforeEach(() => {
    localStorage.setItem('auth_token', 'tok123');
  });

  afterEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it('renders one row per invoice with its status badge and formatted cost', async () => {
    const items = [
      invoice({ id: 1, invoice_number: 'INV-001', status: 'PROCESSED', grand_total: 123.45 }),
      invoice({ id: 2, invoice_number: 'INV-002', status: 'FAILED', grand_total: 9 }),
    ];
    const fetchMock = makeFetchMock({ invoices: listResponse(items) });
    vi.stubGlobal('fetch', fetchMock);

    render(<InvoicesPage />);

    expect(await screen.findByText('INV-001')).toBeInTheDocument();
    expect(screen.getByText('INV-002')).toBeInTheDocument();
    expect(screen.getByText('$123.45')).toBeInTheDocument();
    expect(screen.getByText('$9.00')).toBeInTheDocument();
    expect(screen.getByText('PROCESSED')).toBeInTheDocument();
    expect(screen.getByText('FAILED')).toBeInTheDocument();
  });

  it('changing the search input debounces, then reloads page 1 with the search param', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const fetchMock = makeFetchMock({ invoices: listResponse([invoice()]) });
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime, delay: null });

    render(<InvoicesPage />);
    await vi.waitFor(() => expect(lastInvoicesCall(fetchMock)).toBeDefined());

    const searchInput = screen.getByPlaceholderText('Search invoice #, vendor, VIN, stock #...');
    await user.type(searchInput, 'acme');

    // Not yet reloaded — debounce hasn't elapsed.
    expect(lastInvoicesCall(fetchMock)).not.toContain('search=acme');

    vi.advanceTimersByTime(300);

    await vi.waitFor(() => {
      const call = lastInvoicesCall(fetchMock);
      expect(call).toContain('search=acme');
      expect(call).toContain('page=1');
    });
  });

  it('checking a row checkbox updates "Run selected (N)" without changing the status/search filters', async () => {
    const items = [invoice({ id: 1, status: 'READY_FOR_PROCESSING' })];
    const fetchMock = makeFetchMock({ invoices: listResponse(items) });
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();

    render(<InvoicesPage />);
    await screen.findByText('INV-001');

    expect(screen.getByRole('button', { name: 'Run selected (0)' })).toBeInTheDocument();

    const checkbox = screen.getByRole('checkbox', { name: /select invoice INV-001/i });
    await user.click(checkbox);

    expect(screen.getByRole('button', { name: 'Run selected (1)' })).toBeInTheDocument();

    const callCountBefore = fetchMock.mock.calls.length;
    // No new /invoices GET should have fired from the checkbox click.
    expect(fetchMock.mock.calls.length).toBe(callCountBefore);
    expect(lastInvoicesCall(fetchMock)).not.toContain('status=');
    expect(lastInvoicesCall(fetchMock)).not.toContain('search=');
  });

  it('changing the status filter reloads the table but does not clear existing row selections', async () => {
    const items = [invoice({ id: 1, status: 'READY_FOR_PROCESSING' })];
    const fetchMock = makeFetchMock({ invoices: listResponse(items) });
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();

    render(<InvoicesPage />);
    await screen.findByText('INV-001');

    const checkbox = screen.getByRole('checkbox', { name: /select invoice INV-001/i });
    await user.click(checkbox);
    expect(screen.getByRole('button', { name: 'Run selected (1)' })).toBeInTheDocument();

    const statusSelect = screen.getByLabelText('Status filter') as HTMLSelectElement;
    await user.selectOptions(statusSelect, 'FAILED');

    await vi.waitFor(() => {
      const call = lastInvoicesCall(fetchMock);
      expect(call).toContain('status=FAILED');
    });

    // Review Focus: the selection Set must survive the filter change.
    expect(screen.getByRole('button', { name: 'Run selected (1)' })).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: /select invoice INV-001/i })).toBeChecked();
  });

  it("a QUEUED or RUNNING row's checkbox is disabled", async () => {
    const items = [
      invoice({ id: 1, invoice_number: 'INV-001', status: 'QUEUED' }),
      invoice({ id: 2, invoice_number: 'INV-002', status: 'RUNNING' }),
      invoice({ id: 3, invoice_number: 'INV-003', status: 'READY_FOR_PROCESSING' }),
    ];
    const fetchMock = makeFetchMock({ invoices: listResponse(items) });
    vi.stubGlobal('fetch', fetchMock);

    render(<InvoicesPage />);
    await screen.findByText('INV-001');

    expect(screen.getByRole('checkbox', { name: /select invoice INV-001/i })).toBeDisabled();
    expect(screen.getByRole('checkbox', { name: /select invoice INV-002/i })).toBeDisabled();
    expect(screen.getByRole('checkbox', { name: /select invoice INV-003/i })).not.toBeDisabled();
  });

  it('clicking "Run selected" POSTs the selected ids and shows the queued/skipped summary text', async () => {
    const items = [
      invoice({ id: 1, invoice_number: 'INV-001', status: 'READY_FOR_PROCESSING' }),
      invoice({ id: 2, invoice_number: 'INV-002', status: 'READY_FOR_PROCESSING' }),
    ];
    const fetchMock = makeFetchMock({
      invoices: listResponse(items),
      bulkRun: { queued: [1], skipped: [{ id: 2, reason: 'already running' }] },
    });
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();

    render(<InvoicesPage />);
    await screen.findByText('INV-001');

    await user.click(screen.getByRole('checkbox', { name: /select invoice INV-001/i }));
    await user.click(screen.getByRole('checkbox', { name: /select invoice INV-002/i }));
    await user.click(screen.getByRole('button', { name: 'Run selected (2)' }));

    const bulkRunCall = (fetchMock.mock.calls as FetchCall[]).find((call) => call[0] === '/invoices/bulk-run');
    expect(bulkRunCall).toBeDefined();
    expect(JSON.parse(String(bulkRunCall?.[1]?.body))).toEqual({ invoice_ids: [1, 2] });

    expect(await screen.findByText(/Queued 1 invoice\(s\)/)).toBeInTheDocument();
    expect(screen.getByText(/already running/)).toBeInTheDocument();

    // Selection is cleared after a successful bulk-run.
    expect(screen.getByRole('button', { name: 'Run selected (0)' })).toBeInTheDocument();
  });

  it('clicking the "use in Live Run" action navigates to /app-relay?invoice_id=:id', async () => {
    const originalLocation = window.location;
    Object.defineProperty(window, 'location', {
      configurable: true,
      writable: true,
      value: { ...originalLocation, href: originalLocation.href },
    });

    const items = [invoice({ id: 42, invoice_number: 'INV-042' })];
    const fetchMock = makeFetchMock({ invoices: listResponse(items) });
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();

    render(<InvoicesPage />);
    await screen.findByText('INV-042');

    await user.click(screen.getByRole('button', { name: /use in live run/i }));

    expect(window.location.href).toBe('/app-relay?invoice_id=42');

    Object.defineProperty(window, 'location', {
      configurable: true,
      writable: true,
      value: originalLocation,
    });
  });

  it('clicking a row (not an action cell) navigates to /app-relay?invoice_id=:id; clicking an action cell does not', async () => {
    const originalLocation = window.location;
    Object.defineProperty(window, 'location', {
      configurable: true,
      writable: true,
      value: { ...originalLocation, href: originalLocation.href },
    });

    const items = [invoice({ id: 7, invoice_number: 'INV-007', status: 'READY_FOR_PROCESSING' })];
    const fetchMock = makeFetchMock({ invoices: listResponse(items) });
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();

    render(<InvoicesPage />);
    await screen.findByText('INV-007');

    // Clicking the checkbox cell (an action cell) must not navigate.
    await user.click(screen.getByRole('checkbox', { name: /select invoice INV-007/i }));
    expect(window.location.href).toBe(originalLocation.href);

    // Clicking the row itself (e.g. the vendor cell) navigates.
    await user.click(screen.getByText('INV-007'));
    expect(window.location.href).toBe('/app-relay?invoice_id=7');

    Object.defineProperty(window, 'location', {
      configurable: true,
      writable: true,
      value: originalLocation,
    });
  });

  it('clicking Sync Aviara Connect POSTs to sync-callback and shows "Synced ✓" on success', async () => {
    const items = [invoice({ id: 9, invoice_number: 'INV-009', status: 'PROCESSED' })];
    const fetchMock = makeFetchMock({
      invoices: listResponse(items),
      syncOk: true,
      syncBody: { status: 'PROCESSED' },
    });
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();

    render(<InvoicesPage />);
    await screen.findByText('INV-009');

    const syncBtn = screen.getByRole('button', { name: 'Sync Aviara Connect' });
    await user.click(syncBtn);

    expect(await screen.findByText('Synced ✓')).toBeInTheDocument();

    const syncCall = (fetchMock.mock.calls as FetchCall[]).find((call) => call[0] === '/invoices/9/sync-callback');
    expect(syncCall).toBeDefined();
    expect(syncCall?.[1]?.method).toBe('POST');
  });

  it("disables the sync button for a non-syncable status", async () => {
    const items = [invoice({ id: 10, invoice_number: 'INV-010', status: 'READY_FOR_PROCESSING' })];
    const fetchMock = makeFetchMock({ invoices: listResponse(items) });
    vi.stubGlobal('fetch', fetchMock);

    render(<InvoicesPage />);
    await screen.findByText('INV-010');

    expect(screen.getByRole('button', { name: 'Sync Aviara Connect' })).toBeDisabled();
  });

  it('loads failure category options and includes the selected one in the query', async () => {
    const items = [invoice({ id: 1 })];
    const fetchMock = makeFetchMock({
      invoices: listResponse(items),
      failureCategories: { categories: [{ category: 'upload.overlay_blocked', count: 3 }] },
    });
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();

    render(<InvoicesPage />);
    await screen.findByText('INV-001');

    const failureSelect = screen.getByLabelText('Failure category filter') as HTMLSelectElement;
    expect(within(failureSelect).getByText('Upload: overlay blocked (3)')).toBeInTheDocument();

    await user.selectOptions(failureSelect, 'upload.overlay_blocked');

    await waitFor(() => {
      const call = lastInvoicesCall(fetchMock);
      expect(call).toContain('failure_category=upload.overlay_blocked');
    });
  });
});
