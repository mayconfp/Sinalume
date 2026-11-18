/** Junta classes de CSS Modules, ignorando as ausentes. Nunca recebe dado do usuário. */
export function cx(...names: (string | false | null | undefined)[]): string {
  return names.filter((name): name is string => Boolean(name)).join(" ");
}
