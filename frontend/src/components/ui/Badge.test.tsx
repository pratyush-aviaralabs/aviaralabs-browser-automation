import { render, screen } from '@testing-library/react';
import Badge from './Badge';

test('renders the status text with the mapped class', () => {
  render(<Badge status="FAILED" map={{ FAILED: 'sc-badge-destructive' }} />);
  const element = screen.getByText('FAILED');
  expect(element).toHaveClass('sc-badge-destructive');
});

test('falls back to sc-badge-muted for an unmapped status', () => {
  render(<Badge status="WEIRD" map={{}} />);
  const element = screen.getByText('WEIRD');
  expect(element).toHaveClass('sc-badge-muted');
});
