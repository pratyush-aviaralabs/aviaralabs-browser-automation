import type { InputHTMLAttributes } from 'react';

interface InputProps extends InputHTMLAttributes<HTMLInputElement> {}

export default function Input({ className, ...rest }: InputProps) {
  const classes = ['sc-input', className].filter(Boolean).join(' ');
  return <input className={classes} {...rest} />;
}
