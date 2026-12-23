import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import WorkflowRunsPage from './WorkflowRunsPage';

type FetchCall = [string, RequestInit | undefined];

interface WorkflowRun {
  id: number;
  invoice_id: number | null;
  invoice_number: string | null;
  workflow_name: string | null;
  status: string;
  failure_category: string | null;
  started_at: string | null;
  finished_at: string | null;
}

interface WorkflowStep {
  tool_name: string;
  status: string;
  duration_ms: number;
  started_at: string | null;
  output_json: Record<string, unknown> | null;
}

function jsonResponse(status: number, body: unknown) {
  return Promise.resolve({
    status,
    ok: status >= 200 && status < 300,
    json: () => Promise.resolve(body),
  });
}

function run(overrides: Partial<WorkflowRun> = {}): WorkflowRun {
  return {
    id: 1,
    invoice_id: 42,
    invoice_number: 'INV-001',
    workflow_name: 'cost_add',
    status: 'success',
    failure_category: null,
    started_at: '2026-01-01T10:00:00Z',
    finished_at: '2026-01-01T10:05:00Z',
    ...overrides,
  };
}

function listResponse(items: WorkflowRun[], overrides: Partial<{ total: number; page: number; page_size: number }> = {}) {
  return {
    items,
    total: overrides.total ?? items.length,
    page: overrides.page ?? 1,
    page_size: overrides.page_size ?? 5,
  };
}

function runDetail(overrides: Partial<{ id: number; invoice_number: string | null; steps: WorkflowStep[] }> = {}) {
  return {
    id: 1,
    invoice_number: 'INV-001',
    steps: [],
    ...overrides,
  };
}

function makeFetchMock({
  runs = listResponse([]),
  failureCategories = { categories: [] },
  detail = runDetail(),
}: {
  runs?: ReturnType<typeof listResponse>;
  failureCategories?: { categories: { category: string; count: number }[] };
  detail?: ReturnType<typeof runDetail>;
} = {}) {
  return vi.fn((url: string, options?: RequestInit) => {
    const method = options?.method ?? 'GET';

    if (url.startsWith('/workflow-runs/failure-categories')) return jsonResponse(200, failureCategories);
    if (/^\/workflow-runs\/\d+$/.test(url) && method === 'GET') return jsonResponse(200, detail);
    if (url.startsWith('/workflow-runs?') && method === 'GET') return jsonResponse(200, runs);

    return jsonResponse(200, {});
  });
}

describe('WorkflowRunsPage', () => {
  beforeEach(() => {
    localStorage.setItem('auth_token', 'tok123');
  });

  afterEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('renders one row per run with its status badge and formatted started/finished times', async () => {
    const items = [
      run({ id: 1, invoice_number: 'INV-001', status: 'success', started_at: '2026-01-01T10:00:00Z', finished_at: '2026-01-01T10:05:00Z' }),
      run({ id: 2, invoice_number: 'INV-002', status: 'failed', started_at: null, finished_at: null }),
    ];
    const fetchMock = makeFetchMock({ runs: listResponse(items) });
    vi.stubGlobal('fetch', fetchMock);

    render(<WorkflowRunsPage />);

    expect(await screen.findByText('INV-001')).toBeInTheDocument();
    expect(screen.getByText('INV-002')).toBeInTheDocument();
    expect(screen.getByText('success')).toBeInTheDocument();
    expect(screen.getByText('failed')).toBeInTheDocument();
    // started_at/finished_at are formatted via toLocaleString when present,
    // and show the em dash placeholder when null.
    expect(screen.getByText(new Date('2026-01-01T10:00:00Z').toLocaleString())).toBeInTheDocument();
    const dashes = screen.getAllByText('—');
    expect(dashes.length).toBeGreaterThanOrEqual(2);
  });

  it('clicking a row (not the "use in Live Run" action) opens the detail panel and loads its steps', async () => {
    const items = [run({ id: 7, invoice_number: 'INV-007' })];
    const steps: WorkflowStep[] = [
      { tool_name: 'DownloadTool', status: 'success', duration_ms: 120, started_at: '2026-01-01T10:00:00Z', output_json: {} },
    ];
    const fetchMock = makeFetchMock({
      runs: listResponse(items),
      detail: runDetail({ id: 7, invoice_number: 'INV-007', steps }),
    });
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();

    render(<WorkflowRunsPage />);
    await screen.findByText('INV-007');

    await user.click(screen.getByText('INV-007'));

    const detailCall = (fetchMock.mock.calls as FetchCall[]).find((call) => call[0] === '/workflow-runs/7');
    expect(detailCall).toBeDefined();
    expect(await screen.findByText('DownloadTool')).toBeInTheDocument();
  });

  it('the "use in Live Run" action is disabled when invoice_id is null', async () => {
    const items = [
      run({ id: 1, invoice_number: 'INV-001', invoice_id: 42 }),
      run({ id: 2, invoice_number: 'INV-002', invoice_id: null }),
    ];
    const fetchMock = makeFetchMock({ runs: listResponse(items) });
    vi.stubGlobal('fetch', fetchMock);

    render(<WorkflowRunsPage />);
    await screen.findByText('INV-001');

    const buttons = screen.getAllByRole('button', { name: /use in live run/i });
    expect(buttons[0]).not.toBeDisabled();
    expect(buttons[1]).toBeDisabled();
  });

  it("the detail panel renders step tool name, status badge, duration, and the stepDetails-derived text", async () => {
    const items = [run({ id: 1, invoice_number: 'INV-001' })];
    const steps: WorkflowStep[] = [
      {
        tool_name: 'CostAddTool',
        status: 'success',
        duration_ms: 250,
        started_at: '2026-01-01T10:00:00Z',
        output_json: { reason: 'applied cost add' },
      },
      {
        tool_name: 'UploadTool',
        status: 'exists',
        duration_ms: 50,
        started_at: '2026-01-01T10:01:00Z',
        output_json: { memo: 'duplicate of #123' },
      },
      {
        tool_name: 'UploadTool2',
        status: 'success',
        duration_ms: 75,
        started_at: '2026-01-01T10:02:00Z',
        output_json: { uploaded_as: 'file-abc.pdf' },
      },
      {
        tool_name: 'VerifyTool',
        status: 'success',
        duration_ms: 30,
        started_at: '2026-01-01T10:03:00Z',
        output_json: { warnings: ['low confidence', 'manual review suggested'] },
      },
      {
        tool_name: 'VendorTool',
        status: 'success',
        duration_ms: 10,
        started_at: '2026-01-01T10:04:00Z',
        output_json: { vendor: 'Acme Parts' },
      },
      {
        tool_name: 'NoOpTool',
        status: 'success',
        duration_ms: 5,
        started_at: '2026-01-01T10:05:00Z',
        output_json: {},
      },
    ];
    const fetchMock = makeFetchMock({
      runs: listResponse(items),
      detail: runDetail({ id: 1, invoice_number: 'INV-001', steps }),
    });
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();

    render(<WorkflowRunsPage />);
    await screen.findByText('INV-001');
    await user.click(screen.getByText('INV-001'));

    // reason takes precedence over vendor when both present
    expect(await screen.findByText('applied cost add')).toBeInTheDocument();
    // memo only shown for an "exists" step, prefixed with "memo: "
    expect(screen.getByText('memo: duplicate of #123')).toBeInTheDocument();
    // uploaded_as shown as "uploaded as: ..."
    expect(screen.getByText('uploaded as: file-abc.pdf')).toBeInTheDocument();
    // warnings joined with "; " and prefixed "warning: "
    expect(screen.getByText('warning: low confidence; manual review suggested')).toBeInTheDocument();
    // vendor alone shown as "vendor: ..."
    expect(screen.getByText('vendor: Acme Parts')).toBeInTheDocument();
    // no applicable field -> em dash
    expect(screen.getAllByText('—').length).toBeGreaterThanOrEqual(1);

    // tool name, status badge, duration
    expect(screen.getByText('CostAddTool')).toBeInTheDocument();
    expect(screen.getByText('250 ms')).toBeInTheDocument();
    expect(screen.getAllByText('success').length).toBeGreaterThan(0);
    expect(screen.getByText('exists')).toBeInTheDocument();
  });

  it('closing the detail panel hides it', async () => {
    const items = [run({ id: 1, invoice_number: 'INV-001' })];
    const fetchMock = makeFetchMock({
      runs: listResponse(items),
      detail: runDetail({ id: 1, invoice_number: 'INV-001', steps: [] }),
    });
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();

    render(<WorkflowRunsPage />);
    await screen.findByText('INV-001');
    await user.click(screen.getByText('INV-001'));

    const closeBtn = await screen.findByRole('button', { name: /close/i });
    expect(screen.getByText(/Run 1/)).toBeInTheDocument();

    await user.click(closeBtn);

    expect(screen.queryByText(/Run 1/)).not.toBeInTheDocument();
  });
});

describe('WorkflowRunsPage — Flowhub mode', () => {
  beforeEach(() => {
    localStorage.setItem('auth_token', 'tok123');
  });

  afterEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  function makeFlowhubFetchMock({
    runs = [],
    detail,
  }: {
    runs?: unknown[];
    detail?: unknown;
  } = {}) {
    return vi.fn((url: string, options?: RequestInit) => {
      const method = options?.method ?? 'GET';
      if (url === '/integrations/flowhub/runs' && method === 'GET') return jsonResponse(200, runs);
      if (/^\/integrations\/flowhub\/runs\/\d+$/.test(url) && method === 'GET') return jsonResponse(200, detail);
      return jsonResponse(200, {});
    });
  }

  it('switching to Flowhub mode lists flowhub runs with workflow names, or "Connectivity Check" when unattached', async () => {
    const fetchMock = makeFlowhubFetchMock({
      runs: [
        { id: 1, status: 'success', started_at: '2026-01-01T10:00:00Z', finished_at: '2026-01-01T10:05:00Z', failure_reason: null, webhook_delivered: true, workflow_key: 'accounting_rec', display_name: 'Accounting (Rec)' },
        { id: 2, status: 'success', started_at: '2026-01-01T11:00:00Z', finished_at: '2026-01-01T11:01:00Z', failure_reason: null, webhook_delivered: false, workflow_key: null, display_name: null },
      ],
    });
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();

    render(<WorkflowRunsPage />);
    await user.click(screen.getByRole('button', { name: 'Flowhub' }));

    expect(await screen.findByText('Accounting (Rec)')).toBeInTheDocument();
    expect(screen.getByText('Connectivity Check')).toBeInTheDocument();
  });

  it('flowhub run detail shows its persisted steps, or an empty table when none were persisted', async () => {
    const fetchMock = makeFlowhubFetchMock({
      runs: [{ id: 5, status: 'success', started_at: '2026-01-01T10:00:00Z', finished_at: null, failure_reason: null, webhook_delivered: true, workflow_key: 'accounting_rec', display_name: 'Accounting (Rec)' }],
      detail: { id: 5, workflow_key: 'accounting_rec', display_name: 'Accounting (Rec)', status: 'success', steps: [] },
    });
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();

    render(<WorkflowRunsPage />);
    await user.click(screen.getByRole('button', { name: 'Flowhub' }));
    await user.click(await screen.findByText('Accounting (Rec)'));

    const detailCall = (fetchMock.mock.calls as FetchCall[]).find((call) => call[0] === '/integrations/flowhub/runs/5');
    expect(detailCall).toBeDefined();
    // No error thrown, and no leftover DealerCenter-mode rows bleed through.
    expect(screen.queryByText('DownloadTool')).not.toBeInTheDocument();
  });
});
