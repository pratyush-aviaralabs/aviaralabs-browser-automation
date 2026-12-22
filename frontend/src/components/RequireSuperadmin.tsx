import { useEffect, useState, type ReactNode } from 'react';

interface RequireSuperadminProps {
  check: () => Promise<boolean>;
  children: ReactNode;
}

export default function RequireSuperadmin({ check, children }: RequireSuperadminProps) {
  const [isAllowed, setIsAllowed] = useState<boolean | null>(null);

  useEffect(() => {
    const verifyAccess = async () => {
      const result = await check();
      setIsAllowed(result);
    };

    verifyAccess();
  }, [check]);

  // While pending, render nothing
  if (isAllowed === null) {
    return null;
  }

  // If access is allowed, render children
  if (isAllowed) {
    return <>{children}</>;
  }

  // If access is not allowed, render fallback message
  return (
    <div className="sc-card p-4">
      Superadmin access required.
    </div>
  );
}
