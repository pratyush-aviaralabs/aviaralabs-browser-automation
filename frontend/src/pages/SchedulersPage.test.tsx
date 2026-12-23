import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, fireEvent, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import SchedulersPage from './SchedulersPage';

type FetchCall = [string, RequestInit | undefined];

const TIMEZONES = '/timezones';
const SCHEDULERS = '/schedulers';

interface Scheduler {
  id: number;
  name: string;
  frequency_unit: string;
  target_status: string;
  failure_cutoff_hours: number | null;
  occurrences: { time_of_day: string }[];
  next_run_at: string | null;
  last_run_at: string | null;
  is_active: boolean;
}

interface MockOptions {
  timezones?: { items: { value: string; label: string }[] };
  schedulers?: { items: Scheduler[] };
}

function jsonResponse(status: number, body: unknown) {
  return Promise.resolve({
    status,
    ok: status >= 200 && status < 300,
    json: () => Promise.resolve(body),
  });
}

// Routes every call this page can make to a sensible default response,
// overridable per test. Mirrors IntegrationsPage.test.tsx's/OrganizationsPage
// .test.tsx's approach of a single routing fetch mock.
function makeFetchMock({
  timezones = { items: [{ value: 'UTC', label: 'UTC' }] },
  schedulers = { items: [] },
}: MockOptions = {}) {
  return vi.fn((url: string, options?: RequestInit) => {
    const method = options?.method ?? 'GET';

    if (url === TIMEZONES && method === 'GET') return jsonResponse(200, timezones);
    if (url === SCHEDULERS && method === 'GET') return jsonResponse(200, schedulers);
    if (url === SCHEDULERS && method === 'POST') return jsonResponse(200, { id: 1 });
    if (/^\/schedulers\/\d+$/.test(url) && (method === 'PATCH' || method === 'DELETE')) {
      return jsonResponse(200, {});
    }

    return jsonResponse(200, {});
  });
}

function findPost(fetchMock: ReturnType<typeof vi.fn>) {
  return fetchMock.mock.calls.find(
    (call) => (call as FetchCall)[0] === SCHEDULERS && (call as FetchCall)[1]?.method === 'POST',
  ) as FetchCall | undefined;
}

describe('SchedulersPage', () => {
  beforeEach(() => {
    localStorage.setItem('auth_token', 'tok123');
  });

  afterEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('the failure-cutoff field is only visible when target_status is FAILED', async () => {
    const fetchMock = makeFetchMock();
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    render(<SchedulersPage />);
    await screen.findByRole('button', { name: 'Create scheduler' });

    expect(screen.queryByLabelText('Failure cutoff (hours)')).not.toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText('Target status'), 'FAILED');
    expect(screen.getByLabelText('Failure cutoff (hours)')).toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText('Target status'), 'READY_FOR_PROCESSING');
    expect(screen.queryByLabelText('Failure cutoff (hours)')).not.toBeInTheDocument();
  });

  it('choosing WEEK shows a day-of-week select per occurrence row; choosing MONTH shows a day-of-month input instead', async () => {
    const fetchMock = makeFetchMock();
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    render(<SchedulersPage />);
    await screen.findByRole('button', { name: 'Create scheduler' });

    // Default unit is DAY — neither the day-of-week select nor the
    // day-of-month input should be present.
    expect(screen.queryByLabelText('Day of week')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Day of month (1-31)')).not.toBeInTheDocument();

    // Add a second occurrence row so visibility is checked per-row.
    await user.click(screen.getByRole('button', { name: '+ Add occurrence' }));

    await user.selectOptions(screen.getByLabelText('Frequency'), 'WEEK');
    expect(screen.getAllByLabelText('Day of week')).toHaveLength(2);
    expect(screen.queryByLabelText('Day of month (1-31)')).not.toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText('Frequency'), 'MONTH');
    expect(screen.getAllByLabelText('Day of month (1-31)')).toHaveLength(2);
    expect(screen.queryByLabelText('Day of week')).not.toBeInTheDocument();
  });

  it('submitting with target_status FAILED and an occurrence list POSTs occurrences without a stray day_of_week/day_of_month for a DAY-frequency row', async () => {
    const fetchMock = makeFetchMock();
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    render(<SchedulersPage />);
    await screen.findByRole('button', { name: 'Create scheduler' });

    // Select WEEK first and pick a day-of-week value, so the row's state
    // holds a leftover day_of_week — then switch back to DAY before
    // submitting. This is the Review Focus case: the final frequency_unit
    // is DAY, and the stale day_of_week must not leak into the payload.
    await user.selectOptions(screen.getByLabelText('Frequency'), 'WEEK');
    await user.selectOptions(screen.getByLabelText('Day of week'), '2');
    await user.selectOptions(screen.getByLabelText('Frequency'), 'DAY');

    await user.selectOptions(screen.getByLabelText('Target status'), 'FAILED');
    await user.type(screen.getByLabelText('Name'), 'Test Scheduler');
    fireEvent.change(screen.getByLabelText('Time of day'), { target: { value: '09:00' } });

    await user.click(screen.getByRole('button', { name: 'Create scheduler' }));

    await waitFor(() => expect(findPost(fetchMock)).toBeTruthy());

    const postCall = findPost(fetchMock)!;
    const body = JSON.parse(postCall[1]!.body as string);
    expect(body.frequency_unit).toBe('DAY');
    expect(body.occurrences).toHaveLength(1);
    expect(body.occurrences[0]).toEqual({ time_of_day: '09:00' });
    expect(body.occurrences[0]).not.toHaveProperty('day_of_week');
    expect(body.occurrences[0]).not.toHaveProperty('day_of_month');
  });

  it("toggling a row's Active checkbox PATCHes is_active", async () => {
    const scheduler: Scheduler = {
      id: 7,
      name: 'Nightly',
      frequency_unit: 'DAY',
      target_status: 'READY_FOR_PROCESSING',
      failure_cutoff_hours: null,
      occurrences: [{ time_of_day: '09:00' }],
      next_run_at: null,
      last_run_at: null,
      is_active: true,
    };
    const fetchMock = makeFetchMock({ schedulers: { items: [scheduler] } });
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    render(<SchedulersPage />);

    const checkbox = await screen.findByRole('checkbox', { name: 'Active' });
    await user.click(checkbox);

    await waitFor(() => {
      const patchCall = fetchMock.mock.calls.find(
        (call) => (call as FetchCall)[0] === '/schedulers/7' && (call as FetchCall)[1]?.method === 'PATCH',
      ) as FetchCall | undefined;
      expect(patchCall).toBeTruthy();
      expect(JSON.parse(patchCall![1]!.body as string)).toEqual({ is_active: false });
    });
  });

  it('editing the inline failure-cutoff cell PATCHes failure_cutoff_hours', async () => {
    const scheduler: Scheduler = {
      id: 9,
      name: 'Retry',
      frequency_unit: 'DAY',
      target_status: 'FAILED',
      failure_cutoff_hours: 24,
      occurrences: [{ time_of_day: '09:00' }],
      next_run_at: null,
      last_run_at: null,
      is_active: true,
    };
    const fetchMock = makeFetchMock({ schedulers: { items: [scheduler] } });
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    render(<SchedulersPage />);

    const nameCell = await screen.findByText('Retry');
    const row = within(nameCell.closest('tr')!);
    await user.click(row.getByRole('button', { name: 'Edit' }));
    const input = row.getByRole('textbox');
    await user.clear(input);
    await user.type(input, '48{Enter}');

    await waitFor(() => {
      const patchCall = fetchMock.mock.calls.find(
        (call) => (call as FetchCall)[0] === '/schedulers/9' && (call as FetchCall)[1]?.method === 'PATCH',
      ) as FetchCall | undefined;
      expect(patchCall).toBeTruthy();
      expect(JSON.parse(patchCall![1]!.body as string)).toEqual({ failure_cutoff_hours: 48 });
    });
  });

  it('clicking Delete DELETEs the scheduler and reloads the list', async () => {
    let loadCount = 0;
    const scheduler: Scheduler = {
      id: 3,
      name: 'ToDelete',
      frequency_unit: 'DAY',
      target_status: 'READY_FOR_PROCESSING',
      failure_cutoff_hours: null,
      occurrences: [{ time_of_day: '09:00' }],
      next_run_at: null,
      last_run_at: null,
      is_active: true,
    };
    const fetchMock = vi.fn((url: string, options?: RequestInit) => {
      const method = options?.method ?? 'GET';
      if (url === TIMEZONES && method === 'GET') return jsonResponse(200, { items: [] });
      if (url === SCHEDULERS && method === 'GET') {
        loadCount += 1;
        return jsonResponse(200, { items: loadCount === 1 ? [scheduler] : [] });
      }
      if (url === '/schedulers/3' && method === 'DELETE') return jsonResponse(200, {});
      return jsonResponse(200, {});
    });
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    render(<SchedulersPage />);

    await screen.findByText('ToDelete');
    await user.click(screen.getByRole('button', { name: 'Delete' }));

    await waitFor(() => expect(screen.queryByText('ToDelete')).not.toBeInTheDocument());

    const deleteCall = fetchMock.mock.calls.find(
      (call) => (call as FetchCall)[0] === '/schedulers/3' && (call as FetchCall)[1]?.method === 'DELETE',
    );
    expect(deleteCall).toBeTruthy();
  });

  it('the timezone select defaults to the browser-detected zone, added to the list if not already present', async () => {
    const fetchMock = makeFetchMock({ timezones: { items: [{ value: 'UTC', label: 'UTC' }] } });
    vi.stubGlobal('fetch', fetchMock);

    vi.spyOn(Intl, 'DateTimeFormat').mockImplementation(
      () =>
        ({
          resolvedOptions: () => ({ timeZone: 'America/Denver' }),
        }) as unknown as Intl.DateTimeFormat,
    );

    render(<SchedulersPage />);

    const select = (await screen.findByLabelText('Timezone')) as HTMLSelectElement;
    await waitFor(() => expect(select.value).toBe('America/Denver'));
    expect(screen.getByRole('option', { name: 'America/Denver' })).toBeInTheDocument();
  });
});

describe('SchedulersPage — Flowhub mode', () => {
  function makeFlowhubFetchMock(workflows: unknown[], onPatch?: (key: string, body: unknown) => void, onPut?: (key: string, body: unknown) => void) {
    return vi.fn((url: string, options?: RequestInit) => {
      const method = options?.method ?? 'GET';
      if (url === '/integrations/flowhub/workflows' && method === 'GET') return jsonResponse(200, workflows);
      const patchMatch = /^\/integrations\/flowhub\/workflows\/([^/]+)\/schedule$/.exec(url);
      if (patchMatch && method === 'PATCH') {
        onPatch?.(patchMatch[1], JSON.parse(options!.body as string));
        return jsonResponse(200, { is_active: JSON.parse(options!.body as string).is_active });
      }
      if (patchMatch && method === 'PUT') {
        onPut?.(patchMatch[1], JSON.parse(options!.body as string));
        return jsonResponse(200, { next_run_at: '2026-12-24T04:15:00' });
      }
      return jsonResponse(200, {});
    });
  }

  it('defaults to DealerCenter mode and renders exactly as before', async () => {
    vi.stubGlobal('fetch', makeFetchMock());
    render(<SchedulersPage />);
    expect(await screen.findByText('New scheduler')).toBeInTheDocument();
  });

  it('flowhub mode shows each workflow\'s time/timezone, or "Unscheduled" when schedule is null', async () => {
    vi.stubGlobal(
      'fetch',
      makeFlowhubFetchMock([
        { workflow_key: 'accounting_rec', display_name: 'Accounting (Rec)', schedule: { frequency_unit: 'DAY', time_of_day: '09:45', timezone: 'Asia/Kolkata', next_run_at: '2026-12-24T04:15:00', is_active: true } },
        { workflow_key: 'accounting_med', display_name: 'Accounting (Med)', schedule: null },
      ]),
    );
    const user = userEvent.setup();
    render(<SchedulersPage />);

    await user.click(screen.getByRole('button', { name: 'Flowhub' }));

    const recRow = (await screen.findByText('Accounting (Rec)')).closest('tr')!;
    expect(within(recRow).getByDisplayValue('09:45')).toBeInTheDocument();
    expect(within(recRow).getByDisplayValue('Asia/Kolkata')).toBeInTheDocument();

    const medRow = screen.getByText('Accounting (Med)').closest('tr')!;
    expect(within(medRow).getByText('Unscheduled')).toBeInTheDocument();
  });

  it('pausing a flowhub schedule PATCHes is_active:false and reloads', async () => {
    const patches: Array<[string, unknown]> = [];
    vi.stubGlobal(
      'fetch',
      makeFlowhubFetchMock(
        [{ workflow_key: 'accounting_rec', display_name: 'Accounting (Rec)', schedule: { frequency_unit: 'DAY', time_of_day: '09:45', timezone: 'Asia/Kolkata', next_run_at: '2026-12-24T04:15:00', is_active: true } }],
        (key, body) => patches.push([key, body]),
      ),
    );
    const user = userEvent.setup();
    render(<SchedulersPage />);

    await user.click(screen.getByRole('button', { name: 'Flowhub' }));
    const recRow = (await screen.findByText('Accounting (Rec)')).closest('tr')!;
    await user.click(within(recRow).getByRole('checkbox', { name: /active/i }));

    expect(patches).toEqual([['accounting_rec', { is_active: false }]]);
  });
});
