/**
 * Alfabeto dos nomes de sinais do VLibras (levantado dos 23.397 bundles). O mesmo de
 * backend/src/module/gloss/normalize.py e de backend/src/player_server/static/player.js:
 * um teste do backend confere os três.
 */
export const GLOSS_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_&()+-[]$%{}ÀÁÂÃÇÈÉÊÍÑÓÔÕÚÜ";
export const MAX_TOKEN_CHARS = 105;
export const MAX_GLOSS_TOKENS = 400;

const ALPHABET = new Set(GLOSS_ALPHABET);

/** Token em NFC só com o alfabeto e no tamanho permitido. */
export function isGlossToken(token: string): boolean {
  const nfc = token.normalize("NFC");
  if (nfc.length === 0 || nfc.length > MAX_TOKEN_CHARS) return false;
  for (const char of nfc) {
    if (!ALPHABET.has(char)) return false;
  }
  return true;
}
