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
  info: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 11v5.5M12 7.5v.5" />
    </>
  ),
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
