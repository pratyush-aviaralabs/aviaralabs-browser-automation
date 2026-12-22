import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import RequireSuperadmin from './RequireSuperadmin';

describe('RequireSuperadmin', () => {
  it('renders children when check() resolves true', async () => {
    const checkMock = vi.fn(() => Promise.resolve(true));

    render(
      <RequireSuperadmin check={checkMock}>
        <div>Superadmin Content</div>
      </RequireSuperadmin>,
    );

    // Initially nothing while pending
    expect(screen.queryByText('Superadmin Content')).not.toBeInTheDocument();
    expect(screen.queryByText('Superadmin access required.')).not.toBeInTheDocument();

    // After resolving, children should be rendered
    await vi.waitFor(() => {
      expect(screen.getByText('Superadmin Content')).toBeInTheDocument();
    });

    expect(checkMock).toHaveBeenCalledTimes(1);
  });

  it('renders the fallback message when check() resolves false, and does not render children', async () => {
    const checkMock = vi.fn(() => Promise.resolve(false));

    render(
      <RequireSuperadmin check={checkMock}>
        <div>Superadmin Content</div>
      </RequireSuperadmin>,
    );

    // Initially nothing while pending
    expect(screen.queryByText('Superadmin access required.')).not.toBeInTheDocument();
    expect(screen.queryByText('Superadmin Content')).not.toBeInTheDocument();

    // After resolving, fallback should be rendered
    await vi.waitFor(() => {
      expect(screen.getByText('Superadmin access required.')).toBeInTheDocument();
    });

    // Children should not be rendered
    expect(screen.queryByText('Superadmin Content')).not.toBeInTheDocument();

    expect(checkMock).toHaveBeenCalledTimes(1);
  });

  it('calls check() on mount', async () => {
    const checkMock = vi.fn(() => Promise.resolve(true));

    render(
      <RequireSuperadmin check={checkMock}>
        <div>Content</div>
      </RequireSuperadmin>,
    );

    expect(checkMock).toHaveBeenCalledTimes(1);

    // Wait for content to appear
    await vi.waitFor(() => {
      expect(screen.getByText('Content')).toBeInTheDocument();
    });
  });

  it('renders fallback with correct className', async () => {
    const checkMock = vi.fn(() => Promise.resolve(false));

    render(
      <RequireSuperadmin check={checkMock}>
        <div>Content</div>
      </RequireSuperadmin>,
    );

    // Wait for fallback to appear
    await vi.waitFor(() => {
      expect(screen.getByText('Superadmin access required.')).toBeInTheDocument();
    });

    // Check the wrapper div has the correct classNames
    const wrapper = screen.getByText('Superadmin access required.').closest('div');
    expect(wrapper).toHaveClass('sc-card');
    expect(wrapper).toHaveClass('p-4');
  });
});
