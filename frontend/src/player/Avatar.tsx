/**
 * O iframe do player do avatar (docs/adr/004-avatar-vlibras-em-origem-isolada.md). O sandbox com allow-scripts e allow-same-origin
 * só é seguro porque o player está em OUTRA origem: se a configuração apontar para a origem do próprio
 * app, `useOrigemDoPlayer` devolve null e o iframe não é criado.
 */
import { useMemo, type RefObject } from "react";

import { readPlayerOrigin } from "../config";

export function useOrigemDoPlayer(): string | null {
  return useMemo(() => {
    const origem = readPlayerOrigin();
    return origem !== null && origem !== window.location.origin ? origem : null;
  }, []);
}

interface AvatarProps {
  iframe: RefObject<HTMLIFrameElement | null>;
  origem: string;
  className?: string | undefined;
}

export function Avatar({ iframe, origem, className }: AvatarProps) {
  return (
    // eslint-disable-next-line react/iframe-missing-sandbox -- player em outra origem (127.0.0.1 x localhost; subdomínio próprio em produção), conferida em useOrigemDoPlayer; precisa de IndexedDB e blob: (ver docs/adr/004-avatar-vlibras-em-origem-isolada.md)
    <iframe
      ref={iframe}
      className={className}
      src={`${origem}/`}
      title="Avatar sinalizando em Libras"
      sandbox="allow-scripts allow-same-origin"
      allow=""
      referrerPolicy="no-referrer"
    />
  );
}
