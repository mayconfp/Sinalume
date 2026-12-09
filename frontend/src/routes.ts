/**
 * Rotas do app. A API serve o index.html só nestas (backend/src/web/frontend.py, APP_ROUTES);
 * um teste do backend confere que as duas listas são iguais.
 */
export const ROTAS = {
  inicio: "/",
  entrar: "/entrar",
  cadastro: "/cadastro",
  verificarEmail: "/verificar-email",
  conversa: "/conversa",
  falar: "/falar",
  sinalizar: "/sinalizar",
  sinais: "/sinais",
  termos: "/termos",
  privacidade: "/privacidade",
  creditos: "/creditos",
  sobre: "/sobre",
  esqueciSenha: "/esqueci-a-senha",
  redefinirSenha: "/redefinir-senha",
  conta: "/conta",
  seguranca: "/conta/seguranca",
  chamada: "/chamada",
  entrarNaChamada: "/chamada/entrar",
} as const;

export type Rota = (typeof ROTAS)[keyof typeof ROTAS];

export const TODAS_AS_ROTAS: readonly string[] = Object.values(ROTAS);
