import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import InlineEditCell from './InlineEditCell';

describe('InlineEditCell', () => {
  it('clicking the pencil shows a focused input pre-filled with the current value', async () => {
    const user = userEvent.setup();
    const onSave = vi.fn();

    render(<InlineEditCell value="Original Name" onSave={onSave} />);

    // Initially shows text and button
    expect(screen.getByText('Original Name')).toBeInTheDocument();
    const pencilButton = screen.getByRole('button', { name: /pencil|edit/i });
    expect(pencilButton).toBeInTheDocument();

    // Click the pencil button
    await user.click(pencilButton);

    // Input should appear focused and selected with the current value
    const input = screen.getByDisplayValue('Original Name') as HTMLInputElement;
    expect(input).toBeInTheDocument();
    expect(document.activeElement).toBe(input);
    // The text should be selected
    expect(input.selectionStart).toBe(0);
    expect(input.selectionEnd).toBe('Original Name'.length);
  });

  it('pressing Enter with a changed, non-empty value calls onSave and reverts to text', async () => {
    const user = userEvent.setup();
    const onSave = vi.fn(() => Promise.resolve());

    render(<InlineEditCell value="Original" onSave={onSave} />);

    // Click to edit
    await user.click(screen.getByRole('button', { name: /pencil|edit/i }));

    // Clear and type a new value
    const input = screen.getByDisplayValue('Original') as HTMLInputElement;
    await user.clear(input);
    await user.type(input, 'Updated');

    // Press Enter
    await user.keyboard('{Enter}');

    // onSave should be called with the new value
    expect(onSave).toHaveBeenCalledWith('Updated');

    // Should revert to text mode
    await vi.waitFor(() => {
      expect(screen.getByText('Updated')).toBeInTheDocument();
      expect(screen.queryByDisplayValue('Updated')).not.toBeInTheDocument();
    });
  });

  it('pressing Enter with an unchanged value does not call onSave', async () => {
    const user = userEvent.setup();
    const onSave = vi.fn();

    render(<InlineEditCell value="Original" onSave={onSave} />);

    // Click to edit
    await user.click(screen.getByRole('button', { name: /pencil|edit/i }));

    // Don't change the value, just press Enter
    const input = screen.getByDisplayValue('Original');
    await user.click(input);
    await user.keyboard('{Enter}');

    // onSave should not be called
    expect(onSave).not.toHaveBeenCalled();

    // Should revert to text mode
    await vi.waitFor(() => {
      expect(screen.getByText('Original')).toBeInTheDocument();
      expect(screen.queryByDisplayValue('Original')).not.toBeInTheDocument();
    });
  });

  it('pressing Enter with an empty value does not call onSave', async () => {
    const user = userEvent.setup();
    const onSave = vi.fn();

    render(<InlineEditCell value="Original" onSave={onSave} />);

    // Click to edit
    await user.click(screen.getByRole('button', { name: /pencil|edit/i }));

    // Clear the input
    const input = screen.getByDisplayValue('Original') as HTMLInputElement;
    await user.clear(input);
    await user.keyboard('{Enter}');

    // onSave should not be called
    expect(onSave).not.toHaveBeenCalled();

    // Should revert to text mode with original value
    await vi.waitFor(() => {
      expect(screen.getByText('Original')).toBeInTheDocument();
      expect(screen.queryByDisplayValue('Original')).not.toBeInTheDocument();
    });
  });

  it('pressing Escape reverts without calling onSave', async () => {
    const user = userEvent.setup();
    const onSave = vi.fn();

    render(<InlineEditCell value="Original" onSave={onSave} />);

    // Click to edit
    await user.click(screen.getByRole('button', { name: /pencil|edit/i }));

    // Type a new value
    const input = screen.getByDisplayValue('Original') as HTMLInputElement;
    await user.clear(input);
    await user.type(input, 'Changed');

    // Press Escape
    await user.keyboard('{Escape}');

    // onSave should not be called
    expect(onSave).not.toHaveBeenCalled();

    // Should revert to text mode with original value
    await vi.waitFor(() => {
      expect(screen.getByText('Original')).toBeInTheDocument();
      expect(screen.queryByDisplayValue('Changed')).not.toBeInTheDocument();
    });
  });

  it('blur calls onSave if value changed and is not empty', async () => {
    const user = userEvent.setup();
    const onSave = vi.fn(() => Promise.resolve());

    render(
      <div>
        <InlineEditCell value="Original" onSave={onSave} />
        <button>Other Button</button>
      </div>,
    );

    // Click to edit
    await user.click(screen.getByRole('button', { name: /pencil|edit/i }));

    // Type a new value
    const input = screen.getByDisplayValue('Original') as HTMLInputElement;
    await user.clear(input);
    await user.type(input, 'Updated');

    // Click another button to blur
    await user.click(screen.getByRole('button', { name: /other button/i }));

    // onSave should be called
    await vi.waitFor(() => {
      expect(onSave).toHaveBeenCalledWith('Updated');
    });
  });
});
