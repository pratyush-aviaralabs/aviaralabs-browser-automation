import type { LabelHTMLAttributes } from 'react';

interface LabelProps extends LabelHTMLAttributes<HTMLLabelElement> {}

export default function Label({ className, children, ...rest }: LabelProps) {
  const classes = ['sc-label', className].filter(Boolean).join(' ');
  return (
    <label className={classes} {...rest}>
      {children}
    </label>
  );
}
