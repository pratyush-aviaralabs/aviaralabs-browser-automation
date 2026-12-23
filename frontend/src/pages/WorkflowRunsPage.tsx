import { useCallback, useEffect, useRef, useState } from 'react';
import { ArrowRightCircle } from 'lucide-react';
import { authFetch } from '../lib/api';
import DataTable, { type Column } from '../components/ui/DataTable';
import Badge from '../components/ui/Badge';
import Button from '../components/ui/Button';
import Input from '../components/ui/Input';
import Select from '../components/ui/Select';

interface FlowhubRun {
  id: number;
  status: string;
  started_at: string | null;
  finished_at: string | null;
  failure_reason: string | null;
  webhook_delivered: boolean;
  workflow_key: string | null;
  display_name: string | null;
}

interface FlowhubRunStep {
  step_order: number;
  tool_name: string;
  status: string;
  output_json: Record<string, unknown>;
  duration_ms: number | null;
  started_at: string;
  finished_at: string | null;
}

interface FlowhubRunDetail {
  id: number;
  workflow_key: string | null;
  display_name: string | null;
  status: string;
  steps: FlowhubRunStep[];
}

interface WorkflowRun {
  id: number;
  invoice_id: number | null;
  invoice_number: string | null;
  workflow_name: string | null;
  status: string;
  failure_category?: string | null;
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

interface WorkflowRunDetail {
  id: number;
  invoice_number: string | null;
  steps: WorkflowStep[];
}

interface FailureCategoryOption {
  category: string;
  count: number;
}

const PAGE_SIZE_OPTIONS = [5, 10, 25, 50];
const SEARCH_DEBOUNCE_MS = 300;

// Matches workflow_runs.html lines 148-153.
const STATUS_BADGE: Record<string, string> = {
  success: 'sc-badge-success',
  failed: 'sc-badge-destructive',
  running: 'sc-badge-warning',
  pending: 'sc-badge-muted',
};

function fmtTime(iso: string | null): string {
  return iso ? new Date(iso).toLocaleString() : '—';
}

// "upload.overlay_blocked" -> "Upload: overlay blocked" — readable without
// needing a hardcoded label per category, so a brand new failure shape
// (classify_failure's own "<Tool>.other" fallback) still shows up as
// something sensible instead of needing a code change just to be
// filterable.
function prettyFailureCategory(category: string): string {
  const [group, ...rest] = category.split('.');
  const detail = rest.join('.').replace(/_/g, ' ');
  const capitalizedGroup = group.charAt(0).toUpperCase() + group.slice(1);
  return detail ? `${capitalizedGroup}: ${detail}` : capitalizedGroup;
}

// Surfaces whatever a tool step actually reported — the failure/verify
// reason (_RunTracker always writes this onto output_json.reason when
// present), plus a few other fields worth showing when there's no reason
// at all (e.g. CostAddTool's own vendor/category on success, the duplicate
// memo on an EXISTS, any non-fatal warnings). Direct port of
// workflow_runs.html's stepDetails() (lines 169-178): exact field order and
// precedence (reason, then memo only for an "exists" step, then
// uploaded_as, then warnings, then vendor), joined with " — ", defaulting
// to "—" if nothing applies.
function stepDetails(step: WorkflowStep): string {
  const output = step.output_json || {};
  const parts: string[] = [];
  if (output.reason) parts.push(String(output.reason));
  if (step.status === 'exists' && output.memo) parts.push(`memo: ${output.memo}`);
  if (output.uploaded_as) parts.push(`uploaded as: ${output.uploaded_as}`);
  if (Array.isArray(output.warnings) && output.warnings.length) {
    parts.push(`warning: ${(output.warnings as string[]).join('; ')}`);
  }
  if (output.vendor) parts.push(`vendor: ${output.vendor}`);
  return parts.length ? parts.join(' — ') : '—';
}

function goToLiveRun(invoiceId: number) {
  window.location.href = `/app-relay?invoice_id=${invoiceId}`;
}

// Direct port of workflow_runs.html's filter bar + table + pager + detail
// panel + inline <script> (lines 42-122, 124-353): same endpoints, same
// filter/sort/page behavior, same detail-panel load-on-row-click flow.
export default function WorkflowRunsPage() {
  const [mode, setMode] = useState<'dealercenter' | 'flowhub'>('dealercenter');

  const [flowhubRuns, setFlowhubRuns] = useState<FlowhubRun[]>([]);
  const [flowhubLoading, setFlowhubLoading] = useState(true);
  const [flowhubDetailOpen, setFlowhubDetailOpen] = useState(false);
  const [flowhubDetail, setFlowhubDetail] = useState<FlowhubRunDetail | null>(null);

  const loadFlowhubRuns = useCallback(async () => {
    setFlowhubLoading(true);
    const response = await authFetch('/integrations/flowhub/runs');
    if (response.ok) setFlowhubRuns(await response.json());
    setFlowhubLoading(false);
  }, []);

  useEffect(() => {
    if (mode === 'flowhub') loadFlowhubRuns();
  }, [mode, loadFlowhubRuns]);

  const loadFlowhubDetail = async (runId: number) => {
    setFlowhubDetailOpen(true);
    const response = await authFetch(`/integrations/flowhub/runs/${runId}`);
    if (response.ok) setFlowhubDetail(await response.json());
  };

  const flowhubColumns: Column<FlowhubRun>[] = [
    { key: 'id', header: 'Run #', render: (r) => <span className="font-medium">{r.id}</span> },
    {
      key: 'workflow',
      header: 'Workflow',
      render: (r) => r.display_name ?? 'Connectivity Check',
    },
    { key: 'status', header: 'Status', render: (r) => <Badge status={r.status} map={STATUS_BADGE} /> },
    { key: 'started_at', header: 'Started', render: (r) => fmtTime(r.started_at) },
    { key: 'finished_at', header: 'Finished', render: (r) => fmtTime(r.finished_at) },
  ];

  const flowhubStepColumns: Column<{ step: FlowhubRunStep; index: number }>[] = [
    { key: 'index', header: 'Step', render: ({ index }) => index },
    { key: 'tool_name', header: 'Tool', render: ({ step }) => <span className="font-medium">{step.tool_name}</span> },
    { key: 'status', header: 'Status', render: ({ step }) => <Badge status={step.status} map={STATUS_BADGE} /> },
    { key: 'duration_ms', header: 'Duration', render: ({ step }) => (step.duration_ms != null ? `${step.duration_ms} ms` : '—') },
    { key: 'started_at', header: 'Started', render: ({ step }) => fmtTime(step.started_at) },
    {
      key: 'details',
      header: 'Details',
      render: ({ step }) => Object.entries(step.output_json).map(([k, v]) => `${k}: ${v}`).join(', ') || '—',
    },
  ];

  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(5);
  const [sortBy, setSortBy] = useState('started_at');
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('desc');

  const [searchInputValue, setSearchInputValue] = useState('');
  const [searchTerm, setSearchTerm] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [failureCategoryFilter, setFailureCategoryFilter] = useState('');

  const [items, setItems] = useState<WorkflowRun[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);

  const [failureCategoryOptions, setFailureCategoryOptions] = useState<FailureCategoryOption[]>([]);

  const [detailOpen, setDetailOpen] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailRun, setDetailRun] = useState<WorkflowRunDetail | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);

  const searchDebounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const loadRuns = useCallback(async () => {
    setLoading(true);
    const params = new URLSearchParams({
      page: String(page),
      page_size: String(pageSize),
      sort_by: sortBy,
      sort_dir: sortDir,
    });
    if (searchTerm) params.set('search', searchTerm);
    if (statusFilter) params.set('status', statusFilter);
    if (failureCategoryFilter) params.set('failure_category', failureCategoryFilter);
    const resp = await authFetch(`/workflow-runs?${params.toString()}`);
    if (!resp.ok) {
      setLoading(false);
      return;
    }
    const data = await resp.json();
    setItems(data.items ?? []);
    setTotal(data.total ?? 0);
    setLoading(false);
  }, [page, pageSize, sortBy, sortDir, searchTerm, statusFilter, failureCategoryFilter]);

  useEffect(() => {
    loadRuns();
  }, [loadRuns]);

  // Populates the failure-category dropdown. Matches
  // loadFailureCategoryOptions in the original.
  useEffect(() => {
    let cancelled = false;
    async function load() {
      const resp = await authFetch('/workflow-runs/failure-categories');
      if (!resp.ok || cancelled) return;
      const data = await resp.json();
      if (cancelled) return;
      setFailureCategoryOptions(data.categories ?? []);
    }
    load();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    return () => {
      if (searchDebounceRef.current) clearTimeout(searchDebounceRef.current);
    };
  }, []);

  const handleSearchChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    const value = event.target.value;
    setSearchInputValue(value);
    if (searchDebounceRef.current) clearTimeout(searchDebounceRef.current);
    searchDebounceRef.current = setTimeout(() => {
      setSearchTerm(value.trim());
      setPage(1);
    }, SEARCH_DEBOUNCE_MS);
  };

  const handleStatusFilterChange = (event: React.ChangeEvent<HTMLSelectElement>) => {
    setStatusFilter(event.target.value);
    setPage(1);
  };

  const handleFailureCategoryFilterChange = (event: React.ChangeEvent<HTMLSelectElement>) => {
    setFailureCategoryFilter(event.target.value);
    setPage(1);
  };

  const handleSortChange = (newSortBy: string, newSortDir: 'asc' | 'desc') => {
    setSortBy(newSortBy);
    setSortDir(newSortDir);
    setPage(1);
  };

  const handlePageSizeChange = (size: number) => {
    setPageSize(size);
    setPage(1);
  };

  const loadDetail = async (runId: number) => {
    setDetailOpen(true);
    setDetailLoading(true);
    setDetailError(null);
    const resp = await authFetch(`/workflow-runs/${runId}`);
    if (!resp.ok) {
      setDetailLoading(false);
      setDetailError("Could not load this run's steps.");
      return;
    }
    const data = await resp.json();
    setDetailLoading(false);
    setDetailRun(data);
  };

  const closeDetail = () => {
    setDetailOpen(false);
  };

  const columns: Column<WorkflowRun>[] = [
    {
      key: 'invoice_number',
      header: 'Invoice #',
      render: (run) => <span className="font-medium">{run.invoice_number || '—'}</span>,
    },
    {
      key: 'workflow_name',
      header: 'Workflow',
      render: (run) => run.workflow_name || '—',
    },
    {
      key: 'status',
      header: 'Status',
      sortable: true,
      render: (run) => (
        <>
          <Badge status={run.status} map={STATUS_BADGE} />
          {run.failure_category && (
            <div className="text-xs" style={{ color: 'hsl(var(--muted-foreground))' }}>
              {prettyFailureCategory(run.failure_category)}
            </div>
          )}
        </>
      ),
    },
    {
      key: 'started_at',
      header: 'Started',
      sortable: true,
      render: (run) => <span style={{ color: 'hsl(var(--muted-foreground))' }}>{fmtTime(run.started_at)}</span>,
    },
    {
      key: 'finished_at',
      header: 'Finished',
      sortable: true,
      render: (run) => <span style={{ color: 'hsl(var(--muted-foreground))' }}>{fmtTime(run.finished_at)}</span>,
    },
    {
      key: 'actions',
      header: '',
      render: (run) => (
        <div className="flex items-center gap-2 text-xs" data-no-row-click>
          <button
            type="button"
            className="sc-row-action"
            title="Open in Live Run, pre-filled"
            aria-label="use in Live Run"
            disabled={!run.invoice_id}
            onClick={() => run.invoice_id && goToLiveRun(run.invoice_id)}
          >
            <ArrowRightCircle />
          </button>
          <span style={{ color: 'hsl(var(--info))' }}>Show detail →</span>
        </div>
      ),
    },
  ];

  // DataTable's Column.render only receives the row, not the index, so we
  // build indexed rows up front and reference a derived field instead of
  // relying on a second render argument.
  const indexedSteps = (detailRun?.steps ?? []).map((step, i) => ({ step, index: i + 1 }));

  const detailStepColumns: Column<{ step: WorkflowStep; index: number }>[] = [
    {
      key: 'index',
      header: 'Step',
      render: ({ index }) => <span style={{ color: 'hsl(var(--muted-foreground))' }}>{index}</span>,
    },
    {
      key: 'tool_name',
      header: 'Tool',
      render: ({ step }) => <span className="font-medium">{step.tool_name}</span>,
    },
    {
      key: 'status',
      header: 'Status',
      render: ({ step }) => <Badge status={step.status} map={STATUS_BADGE} />,
    },
    {
      key: 'duration_ms',
      header: 'Duration',
      render: ({ step }) => (
        <span style={{ color: 'hsl(var(--muted-foreground))' }}>{step.duration_ms} ms</span>
      ),
    },
    {
      key: 'started_at',
      header: 'Started',
      render: ({ step }) => <span style={{ color: 'hsl(var(--muted-foreground))' }}>{fmtTime(step.started_at)}</span>,
    },
    {
      key: 'details',
      header: 'Details',
      render: ({ step }) => (
        <span className="text-xs" style={{ color: 'hsl(var(--muted-foreground))' }}>
          {stepDetails(step)}
        </span>
      ),
    },
  ];

  return (
    <>
      <div>
        <div className="sc-page-title">Run Logs</div>
        <div className="sc-page-subtitle">History of automation runs and their step-by-step traces.</div>
      </div>

      <div className="flex items-center gap-2">
        <Button variant={mode === 'dealercenter' ? 'primary' : 'outline'} size="sm" onClick={() => setMode('dealercenter')}>
          DealerCenter
        </Button>
        <Button variant={mode === 'flowhub' ? 'primary' : 'outline'} size="sm" onClick={() => setMode('flowhub')}>
          Flowhub
        </Button>
      </div>

      {mode === 'flowhub' && (
        <>
          <DataTable
            columns={flowhubColumns}
            rows={flowhubRuns}
            getRowKey={(r) => r.id}
            loading={flowhubLoading}
            onRowClick={(r) => loadFlowhubDetail(r.id)}
          />
          {flowhubDetailOpen && (
            <div className="sc-card p-4">
              <div className="flex items-center justify-between mb-3">
                <div className="font-medium text-sm">
                  Run {flowhubDetail?.id ?? ''} — {flowhubDetail?.display_name ?? 'Connectivity Check'}
                </div>
                <button type="button" className="sc-btn sc-btn-secondary sc-btn-sm" onClick={() => setFlowhubDetailOpen(false)}>
                  Close ✕
                </button>
              </div>
              <DataTable
                columns={flowhubStepColumns}
                rows={(flowhubDetail?.steps ?? []).map((step, i) => ({ step, index: i + 1 }))}
                getRowKey={({ index }) => index}
                loading={false}
              />
            </div>
          )}
        </>
      )}

      {mode === 'dealercenter' && (
      <>
      <div className="flex items-center gap-3">
        <Input
          type="search"
          placeholder="Search invoice #..."
          aria-label="Search runs"
          className="w-72"
          value={searchInputValue}
          onChange={handleSearchChange}
        />
        <Select aria-label="Status filter" value={statusFilter} onChange={handleStatusFilterChange}>
          <option value="">All statuses</option>
          <option value="pending">Pending</option>
          <option value="running">Running</option>
          <option value="success">Success</option>
          <option value="failed">Failed</option>
        </Select>
        <Select
          aria-label="Failure category filter"
          value={failureCategoryFilter}
          onChange={handleFailureCategoryFilterChange}
        >
          <option value="">All failure reasons</option>
          {failureCategoryOptions.map(({ category, count }) => (
            <option key={category} value={category}>
              {prettyFailureCategory(category)} ({count})
            </option>
          ))}
        </Select>
      </div>

      <DataTable
        columns={columns}
        rows={items}
        getRowKey={(run) => run.id}
        loading={loading}
        onRowClick={(run) => loadDetail(run.id)}
        sort={{ sortBy, sortDir, onSortChange: handleSortChange }}
        pagination={{
          page,
          pageSize,
          total,
          pageSizeOptions: PAGE_SIZE_OPTIONS,
          onPageChange: setPage,
          onPageSizeChange: handlePageSizeChange,
        }}
      />

      {detailOpen && (
        <div className="sc-card p-4">
          <div className="flex items-center justify-between mb-3">
            <div className="font-medium text-sm">
              Run {detailRun?.id ?? ''} — invoice {detailRun?.invoice_number || '—'}
            </div>
            <button type="button" className="sc-btn sc-btn-secondary sc-btn-sm" onClick={closeDetail}>
              Close ✕
            </button>
          </div>
          {detailError ? (
            <div className="text-xs" style={{ color: 'hsl(var(--muted-foreground))' }}>
              {detailError}
            </div>
          ) : (
            <DataTable
              columns={detailStepColumns}
              rows={indexedSteps}
              getRowKey={({ index }) => index}
              loading={detailLoading}
            />
          )}
        </div>
      )}
      </>
      )}
    </>
  );
}
