/** Só URLs http(s) absolutas viram link externo; qualquer outro esquema (javascript:, data:...) é recusado. */
export function safeExternalUrl(value: string): string | null {
  try {
    const url = new URL(value);
    return url.protocol === "https:" || url.protocol === "http:" ? url.href : null;
  } catch {
    return null;
  }
}
