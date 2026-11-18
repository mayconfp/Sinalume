/**
 * Configuração pública do app, injetada pelo servidor no index.html (não existe variável VITE_).
 */
export const PLAYER_ORIGIN_META = "sinalume-player-origin";

/** Origem do player do avatar, só se for uma origem http(s) exata; senão, null. */
export function readPlayerOrigin(doc: Document = document): string | null {
  const content = doc.querySelector(`meta[name="${PLAYER_ORIGIN_META}"]`)?.getAttribute("content") ?? "";
  try {
    const url = new URL(content);
    if ((url.protocol === "http:" || url.protocol === "https:") && url.origin === content) {
      return url.origin;
    }
  } catch {
    // conteúdo que não é URL
  }
  return null;
}
