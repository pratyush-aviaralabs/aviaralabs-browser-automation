import { useState, useRef, useEffect } from 'react';
import { Pencil } from 'lucide-react';

interface InlineEditCellProps {
  value: string;
  onSave: (newValue: string) => void | Promise<void>;
}

export default function InlineEditCell({ value, onSave }: InlineEditCellProps) {
  const [isEditing, setIsEditing] = useState(false);
  const [inputValue, setInputValue] = useState(value);
  const [displayValue, setDisplayValue] = useState(value);
  const inputRef = useRef<HTMLInputElement>(null);

  // Update inputValue when the prop changes
  useEffect(() => {
    setInputValue(value);
    setDisplayValue(value);
  }, [value]);

  // Focus and select on edit mode
  useEffect(() => {
    if (isEditing && inputRef.current) {
      inputRef.current.focus();
      inputRef.current.select();
    }
  }, [isEditing]);

  const handleSave = async () => {
    const trimmedValue = inputValue.trim();

    // Skip if value is empty or unchanged
    if (!trimmedValue || trimmedValue === displayValue) {
      setIsEditing(false);
      setInputValue(displayValue);
      return;
    }

    // Call onSave and wait for it to complete
    await onSave(trimmedValue);
    // Update the display value to reflect the saved value
    setDisplayValue(trimmedValue);
    setIsEditing(false);
  };

  const handleEscape = () => {
    setInputValue(displayValue);
    setIsEditing(false);
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter') {
      handleSave();
    } else if (e.key === 'Escape') {
      handleEscape();
    }
  };

  if (isEditing) {
    return (
      <input
        ref={inputRef}
        type="text"
        value={inputValue}
        onChange={(e) => setInputValue(e.target.value)}
        onKeyDown={handleKeyDown}
        onBlur={handleSave}
        className="sc-input sc-btn-sm"
        style={{ width: '12rem' }}
      />
    );
  }

  return (
    <div className="inline-flex items-center gap-2">
      <span>{displayValue}</span>
      <button
        type="button"
        onClick={() => setIsEditing(true)}
        className="sc-row-action"
        title="Edit"
        aria-label="Edit"
      >
        <Pencil size={16} />
      </button>
    </div>
  );
}
