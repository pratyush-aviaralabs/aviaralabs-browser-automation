import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import DataTable, { type Column } from './DataTable';

interface Row {
  id: number;
  name: string;
  age: number;
}

const rows: Row[] = [
  { id: 1, name: 'Alice', age: 30 },
  { id: 2, name: 'Bob', age: 25 },
  { id: 3, name: 'Carol', age: 40 },
];

const columns: Column<Row>[] = [
  { key: 'name', header: 'Name', render: (row) => row.name },
  { key: 'age', header: 'Age', render: (row) => row.age },
];

test("renders one row per item using each column's render function", () => {
  render(<DataTable columns={columns} rows={rows} getRowKey={(row) => row.id} />);
  const tbody = screen.getAllByRole('rowgroup')[1];
  const dataRows = tbody.querySelectorAll('tr');
  expect(dataRows).toHaveLength(3);
  expect(screen.getByText('Alice')).toBeInTheDocument();
  expect(screen.getByText('Bob')).toBeInTheDocument();
  expect(screen.getByText('Carol')).toBeInTheDocument();
});

test('renders a loading skeleton instead of rows when loading is true', () => {
  render(<DataTable columns={columns} rows={rows} getRowKey={(row) => row.id} loading />);
  expect(screen.queryByText('Alice')).not.toBeInTheDocument();
  expect(screen.queryByText('Bob')).not.toBeInTheDocument();
  expect(screen.queryByText('Carol')).not.toBeInTheDocument();
  const skeletonMarkers = document.querySelectorAll('[data-skeleton]');
  expect(skeletonMarkers.length).toBeGreaterThan(0);
});

test('clicking a sortable column header calls onSortChange with the flipped direction', async () => {
  const user = userEvent.setup();
  const onSortChange = vi.fn();
  const sortableColumns: Column<Row>[] = [
    { key: 'name', header: 'Name', sortable: true, render: (row) => row.name },
    { key: 'age', header: 'Age', render: (row) => row.age },
  ];
  render(
    <DataTable
      columns={sortableColumns}
      rows={rows}
      getRowKey={(row) => row.id}
      sort={{ sortBy: 'name', sortDir: 'asc', onSortChange }}
    />
  );
  await user.click(screen.getByText(/Name/));
  expect(onSortChange).toHaveBeenCalledWith('name', 'desc');
});

test('onRowClick fires for a plain cell but not for a cell marked data-no-row-click', async () => {
  const user = userEvent.setup();
  const onRowClick = vi.fn();
  const exemptColumns: Column<Row>[] = [
    { key: 'name', header: 'Name', render: (row) => row.name },
    {
      key: 'action',
      header: '',
      render: (row) => (
        <button type="button" data-no-row-click>
          Action for {row.name}
        </button>
      ),
    },
  ];
  render(<DataTable columns={exemptColumns} rows={rows} getRowKey={(row) => row.id} onRowClick={onRowClick} />);

  await user.click(screen.getByText('Alice'));
  expect(onRowClick).toHaveBeenCalledTimes(1);
  expect(onRowClick).toHaveBeenCalledWith(rows[0]);

  await user.click(screen.getByText('Action for Bob'));
  expect(onRowClick).toHaveBeenCalledTimes(1);
});

test('omitting pagination renders no pager controls', () => {
  render(<DataTable columns={columns} rows={rows} getRowKey={(row) => row.id} />);
  expect(screen.queryByText('Prev')).not.toBeInTheDocument();
  expect(screen.queryByText('Next')).not.toBeInTheDocument();
});
