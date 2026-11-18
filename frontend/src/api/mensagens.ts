/**
 * Textos de erro do app, por código. O texto do backend nunca é mostrado cru.
 * Frases curtas: dizem o que houve e o que fazer.
 */
import { ApiError } from "./client";

export type Contexto = "entrar" | "cadastro" | "verificar" | "falar" | "geral";

function minutos(segundos: number): string {
  if (segundos < 90) return `${segundos} s`;
  return `${Math.ceil(segundos / 60)} min`;
}

export function mensagemDeErro(error: unknown, contexto: Contexto = "geral"): string {
  if (!(error instanceof ApiError)) return "Algo deu errado. Tente de novo.";
  switch (error.code) {
    case "rede":
      return "Sem conexão com o servidor. Confira a internet e tente de novo.";
    case "tempo":
      return "O servidor demorou para responder. Tente de novo.";
    case "muitas_tentativas":
      return error.retryAfterSeconds !== null
        ? `Muitas tentativas seguidas. Tente de novo em ${minutos(error.retryAfterSeconds)}.`
        : "Muitas tentativas seguidas. Espere um pouco e tente de novo.";
    case "indisponivel":
      return "O serviço está ocupado agora. Tente de novo em alguns segundos.";
    case "nao_autenticado":
      return contexto === "entrar" ? "E-mail ou senha incorretos." : "Sua sessão terminou. Entre de novo.";
    case "invalido":
      if (contexto === "cadastro") {
        return "Senha não aceita. Use 12 caracteres ou mais, que não seja uma senha comum nem igual ao e-mail.";
      }
      if (contexto === "verificar") return "Este link é inválido ou venceu. Peça um novo cadastro ou entre na sua conta.";
      if (contexto === "entrar") return "E-mail ou senha incorretos.";
      return "Os dados enviados não foram aceitos. Confira e tente de novo.";
    case "proibido":
      return "Ação bloqueada por segurança. Recarregue a página e tente de novo.";
    case "grande_demais":
      return "Gravação grande demais. Grave até 30 s.";
    case "formato":
      return "Formato de áudio não aceito. Grave de novo.";
    case "resposta_invalida":
    case "nao_encontrado":
    case "servidor":
      return "Algo deu errado no servidor. Tente de novo.";
  }
}
