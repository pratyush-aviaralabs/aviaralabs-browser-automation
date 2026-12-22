import type { ReactNode } from 'react';

export interface Column<T> {
  key: string;
  header: ReactNode;
  sortable?: boolean;
  render?: (row: T) => ReactNode;
}

export interface PaginationConfig {
  page: number;
  pageSize: number;
  total: number;
  pageSizeOptions: number[];
  onPageChange(page: number): void;
  onPageSizeChange(size: number): void;
}

export interface SortConfig {
  sortBy: string;
  sortDir: 'asc' | 'desc';
  onSortChange(sortBy: string, sortDir: 'asc' | 'desc'): void;
}

export interface DataTableProps<T> {
  columns: Column<T>[];
  rows: T[];
  getRowKey: (row: T) => string | number;
  loading?: boolean;
  pagination?: PaginationConfig;
  sort?: SortConfig;
  onRowClick?: (row: T) => void;
}

const SKELETON_ROW_COUNT = 5;

function headerLabel<T>(column: Column<T>, sort: SortConfig | undefined): ReactNode {
  if (typeof column.header !== 'string') return column.header;
  if (!sort || sort.sortBy !== column.key) return column.header;
  return `${column.header} ${sort.sortDir === 'asc' ? '▲' : '▼'}`;
}

export default function DataTable<T>({
  columns,
  rows,
  getRowKey,
  loading = false,
  pagination,
  sort,
  onRowClick,
}: DataTableProps<T>) {
  const handleHeaderClick = (column: Column<T>) => {
    if (!sort || !column.sortable) return;
    const nextDir: 'asc' | 'desc' =
      sort.sortBy === column.key && sort.sortDir === 'asc' ? 'desc' : 'asc';
    sort.onSortChange(column.key, sort.sortBy === column.key ? nextDir : 'asc');
  };

  const handleRowClick = (row: T, event: React.MouseEvent<HTMLTableRowElement>) => {
    if (!onRowClick) return;
    const target = event.target as HTMLElement;
    if (target.closest('[data-no-row-click]')) return;
    onRowClick(row);
  };

  const totalPages = pagination ? Math.max(Math.ceil(pagination.total / pagination.pageSize), 1) : 1;

  return (
    <div className="sc-card sc-table-wrap">
      <table>
        <thead>
          <tr>
            {columns.map((column) => (
              <th
                key={column.key}
                data-sort-by={sort && column.sortable ? column.key : undefined}
                style={sort && column.sortable ? { cursor: 'pointer' } : undefined}
                onClick={sort && column.sortable ? () => handleHeaderClick(column) : undefined}
              >
                {headerLabel(column, sort)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {loading
            ? Array.from({ length: SKELETON_ROW_COUNT }).map((_, rowIndex) => (
                <tr key={`skeleton-${rowIndex}`} data-skeleton>
                  {columns.map((_column, colIndex) => (
                    <td key={`skeleton-${rowIndex}-${colIndex}`}>
                      <div className="sc-skeleton" data-skeleton />
                    </td>
                  ))}
                </tr>
              ))
            : rows.map((row) => (
                <tr
                  key={getRowKey(row)}
                  className={onRowClick ? 'clickable' : undefined}
                  onClick={onRowClick ? (event) => handleRowClick(row, event) : undefined}
                >
                  {columns.map((column) => (
                    <td key={column.key}>{column.render ? column.render(row) : String((row as Record<string, unknown>)[column.key] ?? '')}</td>
                  ))}
                </tr>
              ))}
        </tbody>
      </table>

      {pagination && (
        <div className="flex items-center justify-between text-sm">
          <span style={{ color: 'hsl(var(--muted-foreground))' }}>
            Page {pagination.page} of {totalPages} — {pagination.total} items
          </span>
          <div className="flex items-center gap-3">
            <div className="flex items-center gap-2">
              <label htmlFor="page-size-select" className="text-xs" style={{ color: 'hsl(var(--muted-foreground))' }}>
                Rows per page
              </label>
              <select
                id="page-size-select"
                className="sc-select"
                value={pagination.pageSize}
                onChange={(event) => pagination.onPageSizeChange(parseInt(event.target.value, 10) || pagination.pageSize)}
              >
                {pagination.pageSizeOptions.map((size) => (
                  <option key={size} value={size}>
                    {size}
                  </option>
                ))}
              </select>
            </div>
            <div className="flex gap-2">
              <button
                type="button"
                className="sc-btn sc-btn-secondary sc-btn-sm"
                disabled={pagination.page <= 1}
                onClick={() => pagination.onPageChange(pagination.page - 1)}
              >
                Prev
              </button>
              <button
                type="button"
                className="sc-btn sc-btn-secondary sc-btn-sm"
                disabled={pagination.page >= totalPages}
                onClick={() => pagination.onPageChange(pagination.page + 1)}
              >
                Next
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
