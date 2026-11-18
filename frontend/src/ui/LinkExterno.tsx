import type { ReactNode } from "react";

import { safeExternalUrl } from "../security/urls";

interface LinkExternoProps {
  href: string;
  children: ReactNode;
}

/** Link para fora do app: só http(s), nova aba, sem opener e sem referrer. */
export function LinkExterno({ href, children }: LinkExternoProps) {
  const url = safeExternalUrl(href);
  if (url === null) return <span>{children}</span>;
  return (
    <a href={url} target="_blank" rel="noopener noreferrer">
      {children}
      <span className="visualmente-oculto"> (abre em nova aba)</span>
    </a>
  );
}
