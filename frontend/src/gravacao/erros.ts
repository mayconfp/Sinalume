import type { ErroGravador } from "./useGravador";

/** O que dizer em cada erro do gravador: o que aconteceu e o que fazer. */
export const ERROS_GRAVADOR: Record<ErroGravador, string> = {
  microfone_bloqueado: "Microfone bloqueado. Libere o microfone no cadeado ao lado do endereço e grave de novo.",
  sem_microfone: "Nenhum microfone encontrado. Conecte um microfone e grave de novo.",
  sem_suporte: "Este navegador não grava áudio. Use um navegador atualizado.",
  interrompida: "A gravação parou porque a aba ficou oculta ou o microfone desligou. Grave de novo.",
  curta: "Gravação curta demais. Toque em Gravar, fale e depois toque em Parar.",
};

/** "0:07": o relógio da gravação (no máximo 0:59). */
export function relogio(segundos: number): string {
  return `0:${String(Math.min(segundos, 59)).padStart(2, "0")}`;
}
