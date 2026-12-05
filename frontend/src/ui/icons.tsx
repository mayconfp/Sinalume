/**
 * Ícones próprios (sem biblioteca). Sempre decorativos: o texto ao lado é o rótulo.
 * Traço de 2 px, cor do texto (currentColor).
 */
import type { SVGProps } from "react";

const PATHS = {
  gravar: (
    <>
      <rect x="9" y="3" width="6" height="11" rx="3" />
      <path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21M8.5 21h7" />
    </>
  ),
  parar: <rect x="6" y="6" width="12" height="12" rx="2" />,
  sinalizando: (
    <path d="M8 20c-2-2.4-3-5-3-8V9.5a1.5 1.5 0 0 1 3 0V12M8 12V5.5a1.5 1.5 0 0 1 3 0V11M11 11V4.5a1.5 1.5 0 0 1 3 0V11M14 11V6a1.5 1.5 0 0 1 3 0v8c0 3.5-2.3 6-5.5 6H10" />
  ),
  carregando: <path d="M7 3h10M7 21h10M8 3c0 4 8 5 8 9s-8 5-8 9M16 3c0 4-8 5-8 9s8 5 8 9" />,
  traduzindo: <path d="M20 12a8 8 0 0 1-14.3 4.9M4 12a8 8 0 0 1 14.3-4.9M18.5 3v4.2h-4.2M5.5 21v-4.2h4.2" />,
  alerta: <path d="M12 4 2.8 19.5h18.4L12 4ZM12 10v4.5M12 17v.5" />,
  sair: <path d="M14 4h4a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-4M10 16l-4-4 4-4M6 12h10" />,
  feito: <path d="m5 12.5 4.5 4.5L19 7.5" />,
  camera: (
    <>
      <rect x="3" y="6.5" width="13" height="11" rx="2" />
      <path d="m16 10.5 5-3v9l-5-3" />
    </>
  ),
  olho: (
    <>
      <path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12Z" />
      <circle cx="12" cy="12" r="3" />
    </>
  ),
  olhoFechado: <path d="M3 3l18 18M10.6 6.1A9.8 9.8 0 0 1 12 6c6 0 9.5 6 9.5 6a17 17 0 0 1-3 3.6M6.6 7.4C4 9.1 2.5 12 2.5 12S6 18 12 18c1.6 0 3-.4 4.2-1M9.9 9.9a3 3 0 0 0 4.2 4.2" />,
  link: <path d="M10 14a4.5 4.5 0 0 0 6.4 0l3-3a4.5 4.5 0 0 0-6.4-6.4l-1 1M14 10a4.5 4.5 0 0 0-6.4 0l-3 3a4.5 4.5 0 0 0 6.4 6.4l1-1" />,
  desligar: (
    <path d="M3.5 14.5c4.7-4.2 12.3-4.2 17 0l-1.8 2.6-3.6-1.4V13a10.5 10.5 0 0 0-6.2 0v2.7l-3.6 1.4-1.8-2.6Z" />
  ),
  escudo: <path d="M12 3 5 6v5.5c0 4.3 2.9 7.9 7 9.5 4.1-1.6 7-5.2 7-9.5V6l-7-3ZM9 12l2 2 4-4" />,
  info: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 11v5.5M12 7.5v.5" />
    </>
  ),
  som: <path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4v-5ZM15.5 9.5a3.5 3.5 0 0 1 0 5M18 7a7 7 0 0 1 0 10" />,
} as const;

export type NomeIcone = keyof typeof PATHS;

interface IconeProps extends Omit<SVGProps<SVGSVGElement>, "children"> {
  nome: NomeIcone;
}

export function Icone({ nome, ...props }: IconeProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      width="1.25em"
      height="1.25em"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      {...props}
    >
      {PATHS[nome]}
    </svg>
  );
}
