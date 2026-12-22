import type { ButtonHTMLAttributes } from 'react';

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: 'primary' | 'secondary' | 'outline' | 'destructive';
  size?: 'sm';
}

export default function Button({ variant = 'primary', size, className, ...rest }: ButtonProps) {
  const classes = [
    'sc-btn',
    `sc-btn-${variant}`,
    size === 'sm' ? 'sc-btn-sm' : '',
    className,
  ]
    .filter(Boolean)
    .join(' ');

  return <button className={classes} {...rest} />;
}
