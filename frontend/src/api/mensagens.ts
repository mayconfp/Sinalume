/**
 * Textos de erro do app, por código. O texto do backend nunca é mostrado cru.
 * Frases curtas: dizem o que houve e o que fazer.
 */
import { ApiError } from "./client";

export type Contexto =
  | "entrar"
  | "codigo"
  | "seguranca"
  | "cadastro"
  | "verificar"
  | "redefinir"
  | "falar"
  | "chamada"
  | "trocar_senha"
  | "apagar_conta"
  | "exportar"
  | "assistente"
  | "geral";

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
      if (contexto === "chamada") return "A chamada está indisponível agora. Tente de novo mais tarde.";
      if (contexto === "assistente") return "O assistente não conseguiu responder agora. Tente de novo em instantes.";
      return "O serviço está ocupado agora. Tente de novo em alguns segundos.";
    case "nao_autenticado":
      if (contexto === "entrar") return "E-mail ou senha incorretos.";
      if (contexto === "codigo") {
        return "Código não aceito. Confira o aplicativo e tente de novo. Se passaram 5 minutos, entre de novo com e-mail e senha.";
      }
      return "Sua sessão terminou. Entre de novo.";
    case "invalido":
      if (contexto === "cadastro") {
        return "Senha não aceita. Use 12 caracteres ou mais, que não seja uma senha comum nem igual ao e-mail.";
      }
      if (contexto === "verificar") return "Este link é inválido ou venceu. Peça um novo cadastro ou entre na sua conta.";
      if (contexto === "redefinir") {
        // O backend usa o mesmo código para link vencido e senha recusada.
        return "Não deu para trocar a senha. Use 12 caracteres ou mais, que não seja uma senha comum. Se continuar, o link pode ter vencido: peça outro.";
      }
      if (contexto === "entrar") return "E-mail ou senha incorretos.";
      if (contexto === "codigo") return "Digite os 6 números do aplicativo ou um código de recuperação.";
      if (contexto === "seguranca") return "Senha ou código não aceitos. Confira e tente de novo.";
      if (contexto === "chamada") return "Convite inválido ou vencido. Peça um link novo a quem convidou.";
      if (contexto === "assistente") {
        return "Pergunta não aceita. Não envie dados pessoais (CPF, telefone, e-mail) e use até 500 caracteres.";
      }
      if (contexto === "trocar_senha") {
        return "Senha não trocada. Confira a senha atual e o código, se pedido. A nova precisa ter 12 caracteres ou mais e não pode ser comum nem igual ao e-mail.";
      }
      if (contexto === "apagar_conta") return "Senha ou código não aceitos. A conta não foi apagada.";
      if (contexto === "exportar") return "Senha ou código não aceitos. Os dados não foram baixados.";
      return "Os dados enviados não foram aceitos. Confira e tente de novo.";
    case "proibido":
      return "Ação bloqueada por segurança. Recarregue a página e tente de novo.";
    case "grande_demais":
      return "Gravação grande demais. Grave até 30 s.";
    case "formato":
      return "Formato de áudio não aceito. Grave de novo.";
    case "nao_encontrado":
      if (contexto === "chamada") return "Chamada não encontrada. Comece uma nova ou peça outro convite.";
      return "Algo deu errado no servidor. Tente de novo.";
    case "resposta_invalida":
    case "servidor":
      return "Algo deu errado no servidor. Tente de novo.";
  }
}
