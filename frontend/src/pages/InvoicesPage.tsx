import { useCallback, useEffect, useRef, useState } from 'react';
import { ArrowRightCircle } from 'lucide-react';
import { authFetch } from '../lib/api';
import DataTable, { type Column } from '../components/ui/DataTable';
import Badge from '../components/ui/Badge';
import Button from '../components/ui/Button';
import Input from '../components/ui/Input';
import Select from '../components/ui/Select';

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

interface FailureCategoryOption {
  category: string;
  count: number;
}

const PAGE_SIZE_OPTIONS = [10, 25, 50, 100];
const SEARCH_DEBOUNCE_MS = 300;
const SYNC_RESULT_RESET_MS = 2500;

// Matches dealercenter_agent's invoice status enum and
// backend/dealercenter_agent/web/static/invoices.html lines 144-155.
const STATUS_BADGE: Record<string, string> = {
  RECEIVED: 'sc-badge-muted',
  INGESTING: 'sc-badge-info',
  READY_FOR_PROCESSING: 'sc-badge-success',
  QUEUED: 'sc-badge-info',
  RUNNING: 'sc-badge-warning',
  PROCESSED: 'sc-badge-success',
  PROCESSED_BUT_NEED_TO_VALIDATE: 'sc-badge-warning',
  FAILED: 'sc-badge-destructive',
  FAILED_DATA_STORAGE: 'sc-badge-destructive',
  FAILED_FILE_STORAGE: 'sc-badge-destructive',
};

const NOT_QUEUEABLE_STATUSES = new Set(['QUEUED', 'RUNNING']);

// Only these have a terminal callback result to (re-)send — matches
// dealercenter_result_for_invoice on the backend.
const SYNCABLE_STATUSES = new Set([
  'PROCESSED',
  'PROCESSED_BUT_NEED_TO_VALIDATE',
  'FAILED',
  'FAILED_DATA_STORAGE',
  'FAILED_FILE_STORAGE',
]);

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

function goToLiveRun(invoiceId: number) {
  window.location.href = `/app-relay?invoice_id=${invoiceId}`;
}

// Direct port of invoices.html's filter bar + table + pager + inline
// <script> (lines 42-111, 114-397): same endpoints, same filter/sort/page
// behavior, same bulk-run and sync-callback flows.
//
// selectedInvoiceIds (here: selectedIds) is state that lives entirely
// separate from search/status/failure-category/sort/page state — it is
// only ever touched by checkbox clicks, "select all", or a successful
// bulk-run. No filter/sort/pagination handler below touches it. Matches
// the original's own comment at invoices.html lines 117-120 and the
// plan's Review Focus item for this task.
export default function InvoicesPage() {
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(50);
  const [sortBy, setSortBy] = useState('invoice_date');
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('desc');

  const [searchInputValue, setSearchInputValue] = useState('');
  const [searchTerm, setSearchTerm] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [failureCategoryFilter, setFailureCategoryFilter] = useState('');

  const [items, setItems] = useState<Invoice[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);

  const [failureCategoryOptions, setFailureCategoryOptions] = useState<FailureCategoryOption[]>([]);

  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set());
  const [bulkRunResult, setBulkRunResult] = useState<string | null>(null);

  const [syncingIds, setSyncingIds] = useState<Set<number>>(new Set());
  const [syncResults, setSyncResults] = useState<Record<number, { label: string; title: string }>>({});

  const searchDebounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const syncTimersRef = useRef<Record<number, ReturnType<typeof setTimeout>>>({});

  const loadInvoices = useCallback(async () => {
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
    const resp = await authFetch(`/invoices?${params.toString()}`);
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
    loadInvoices();
  }, [loadInvoices]);

  // Populates the failure-category dropdown. Matches
  // loadFailureCategoryOptions in the original.
  useEffect(() => {
    let cancelled = false;
    async function load() {
      const resp = await authFetch('/invoices/failure-categories');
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
      Object.values(syncTimersRef.current).forEach(clearTimeout);
    };
  }, []);

  // Debounced — avoids firing a request on every keystroke. Resets to
  // page 1 since the result set changes; never touches selectedIds, so an
  // in-progress selection survives a search exactly as it already
  // survives pagination today.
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

  const toggleSelected = (invoiceId: number, checked: boolean) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (checked) next.add(invoiceId);
      else next.delete(invoiceId);
      return next;
    });
  };

  const allSelectedOnPage =
    items.length > 0 &&
    items.every((invoice) => NOT_QUEUEABLE_STATUSES.has(invoice.status) || selectedIds.has(invoice.id));

  const handleSelectAll = (checked: boolean) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      for (const invoice of items) {
        if (NOT_QUEUEABLE_STATUSES.has(invoice.status)) continue;
        if (checked) next.add(invoice.id);
        else next.delete(invoice.id);
      }
      return next;
    });
  };

  const handleRunSelected = async () => {
    if (selectedIds.size === 0) return;
    const ids = Array.from(selectedIds);
    const resp = await authFetch('/invoices/bulk-run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ invoice_ids: ids }),
    });
    const body = await resp.json().catch(() => ({}));
    if (resp.ok) {
      const skippedNote = body.skipped?.length
        ? ` (${body.skipped.length} skipped: ${body.skipped
            .map((s: { id: number; reason: string }) => `#${s.id} ${s.reason}`)
            .join(', ')})`
        : '';
      setBulkRunResult(`Queued ${body.queued.length} invoice(s)${skippedNote}`);
    } else {
      setBulkRunResult(`Failed: HTTP ${resp.status} ${body.detail || ''}`);
    }
    setSelectedIds(new Set());
    await loadInvoices();
  };

  const handleSyncCallback = async (invoice: Invoice) => {
    setSyncingIds((prev) => new Set(prev).add(invoice.id));
    setSyncResults((prev) => {
      const next = { ...prev };
      delete next[invoice.id];
      return next;
    });
    try {
      const resp = await authFetch(`/invoices/${invoice.id}/sync-callback`, { method: 'POST' });
      const body = await resp.json().catch(() => ({}));
      setSyncResults((prev) => ({
        ...prev,
        [invoice.id]: resp.ok
          ? { label: 'Synced ✓', title: `Sent status: ${body.status}` }
          : { label: 'Sync failed', title: body.detail || 'Sync failed' },
      }));
    } catch (err) {
      setSyncResults((prev) => ({ ...prev, [invoice.id]: { label: 'Sync failed', title: String(err) } }));
    }
    if (syncTimersRef.current[invoice.id]) clearTimeout(syncTimersRef.current[invoice.id]);
    syncTimersRef.current[invoice.id] = setTimeout(() => {
      setSyncingIds((prev) => {
        const next = new Set(prev);
        next.delete(invoice.id);
        return next;
      });
      setSyncResults((prev) => {
        const next = { ...prev };
        delete next[invoice.id];
        return next;
      });
    }, SYNC_RESULT_RESET_MS);
  };

  const columns: Column<Invoice>[] = [
    {
      key: 'select',
      header: (
        <input
          type="checkbox"
          aria-label="Select all"
          checked={allSelectedOnPage}
          onChange={(event) => handleSelectAll(event.target.checked)}
        />
      ),
      render: (invoice) => {
        const queueable = !NOT_QUEUEABLE_STATUSES.has(invoice.status);
        return (
          <span data-no-row-click>
            <input
              type="checkbox"
              aria-label={`select invoice ${invoice.invoice_number}`}
              checked={selectedIds.has(invoice.id)}
              disabled={!queueable}
              onChange={(event) => toggleSelected(invoice.id, event.target.checked)}
            />
          </span>
        );
      },
    },
    {
      key: 'invoice_number',
      header: 'Invoice #',
      sortable: true,
      render: (invoice) => <span className="font-medium">{invoice.invoice_number}</span>,
    },
    {
      key: 'vendor_name',
      header: 'Vendor',
      sortable: true,
      render: (invoice) => invoice.vendor_name,
    },
    {
      key: 'vin',
      header: 'VIN / Stock',
      render: (invoice) => (
        <span style={{ color: 'hsl(var(--muted-foreground))' }}>{invoice.vin || invoice.stock_number || ''}</span>
      ),
    },
    {
      key: 'category',
      header: 'Category',
      render: (invoice) => invoice.category,
    },
    {
      key: 'grand_total',
      header: 'Cost',
      sortable: true,
      render: (invoice) => `$${invoice.grand_total.toFixed(2)}`,
    },
    {
      key: 'invoice_date',
      header: 'Invoice Date',
      sortable: true,
      render: (invoice) => invoice.invoice_date,
    },
    {
      key: 'status',
      header: 'Status',
      sortable: true,
      render: (invoice) => (
        <>
          <Badge status={invoice.status} map={STATUS_BADGE} />
          {invoice.failure_category && (
            <div className="text-xs" style={{ color: 'hsl(var(--muted-foreground))' }}>
              {prettyFailureCategory(invoice.failure_category)}
            </div>
          )}
        </>
      ),
    },
    {
      key: 'actions',
      header: '',
      render: (invoice) => {
        const syncable = SYNCABLE_STATUSES.has(invoice.status);
        const syncing = syncingIds.has(invoice.id);
        const syncResult = syncResults[invoice.id];
        return (
          <div className="flex items-center gap-2 text-xs" data-no-row-click>
            <button
              type="button"
              className="sc-row-action"
              title="Open in Live Run, pre-filled"
              aria-label="use in Live Run"
              onClick={() => goToLiveRun(invoice.id)}
            >
              <ArrowRightCircle />
            </button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={!syncable || syncing}
              title={
                syncResult?.title ??
                (syncable ? "Resend this invoice's current status to Aviara Connect" : 'No terminal result to sync yet')
              }
              onClick={() => handleSyncCallback(invoice)}
            >
              {syncResult?.label ?? (syncing ? 'Syncing…' : 'Sync Aviara Connect')}
            </Button>
          </div>
        );
      },
    },
  ];

  return (
    <>
      <div>
        <div className="sc-page-title">Invoices</div>
        <div className="sc-page-subtitle">Ingested invoices ready to run through the CostAdd pipeline.</div>
      </div>

      <div className="flex items-center gap-3">
        <Button disabled={selectedIds.size === 0} onClick={handleRunSelected}>
          Run selected ({selectedIds.size})
        </Button>
        {bulkRunResult && (
          <span className="text-xs" style={{ color: 'hsl(var(--muted-foreground))' }}>
            {bulkRunResult}
          </span>
        )}
      </div>

      <div className="flex items-center gap-3">
        <Input
          type="search"
          placeholder="Search invoice #, vendor, VIN, stock #..."
          aria-label="Search invoices"
          className="w-72"
          value={searchInputValue}
          onChange={handleSearchChange}
        />
        <Select aria-label="Status filter" value={statusFilter} onChange={handleStatusFilterChange}>
          <option value="">All statuses</option>
          <option value="RECEIVED">Received</option>
          <option value="INGESTING">Ingesting</option>
          <option value="READY_FOR_PROCESSING">Ready for processing</option>
          <option value="QUEUED">Queued</option>
          <option value="RUNNING">Running</option>
          <option value="PROCESSED">Processed</option>
          <option value="PROCESSED_BUT_NEED_TO_VALIDATE">Needs validation</option>
          <option value="FAILED">Failed</option>
          <option value="FAILED_DATA_STORAGE">Failed (data storage)</option>
          <option value="FAILED_FILE_STORAGE">Failed (file storage)</option>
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
        getRowKey={(invoice) => invoice.id}
        loading={loading}
        onRowClick={(invoice) => goToLiveRun(invoice.id)}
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
    </>
  );
}
