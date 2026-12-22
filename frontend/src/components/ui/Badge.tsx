interface BadgeProps {
  status: string;
  map: Record<string, string>;
}

export default function Badge({ status, map }: BadgeProps) {
  const badgeClass = map[status] ?? 'sc-badge-muted';
  return <span className={`sc-badge ${badgeClass}`}>{status}</span>;
}
