import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";

import { redefinirSenha } from "../api/auth";
import { mensagemDeErro } from "../api/mensagens";
import { ROTAS } from "../routes";
import { Botao } from "../ui/Botao";
import { Campo } from "../ui/Campo";
import form from "../ui/Formulario.module.css";
import { Layout } from "../ui/Layout";
import { Status } from "../ui/Status";
import texto from "../ui/Texto.module.css";
import { erroSenhaNova, SENHA_MINIMA } from "./validacao";
import { tomarToken } from "./VerificarEmail";

interface Erros {
  senha: string | null;
  confirmacao: string | null;
}

const SEM_ERROS: Erros = { senha: null, confirmacao: null };

/**
 * Senha nova pelo link do e-mail. O token vem no fragmento (#token=), é lido uma vez e sai do
 * endereço na hora; fica só na memória desta tela.
 */
export function RedefinirSenha() {
  const navegar = useNavigate();
  // Lido uma vez só: o StrictMode roda os efeitos duas vezes no dev, e o fragmento já teria sumido.
  const token = useRef<string | null | undefined>(undefined);
  const [semToken, setSemToken] = useState(false);
  const [senha, setSenha] = useState("");
  const [confirmacao, setConfirmacao] = useState("");
  const [erros, setErros] = useState<Erros>(SEM_ERROS);
  const [erroGeral, setErroGeral] = useState<string | null>(null);
  const [enviando, setEnviando] = useState(false);

  useEffect(() => {
    token.current ??= tomarToken();
    if (token.current === null) setSemToken(true);
  }, []);

  async function enviar() {
    const atual = token.current;
    if (atual == null) return;
    const novos: Erros = {
      senha: erroSenhaNova(senha),
      confirmacao: confirmacao === senha ? null : "As duas senhas precisam ser iguais.",
    };
    setErros(novos);
    setErroGeral(null);
    if (novos.senha ?? novos.confirmacao) return;
    setEnviando(true);
    try {
      await redefinirSenha(atual, senha);
      token.current = null;
      setSenha("");
      setConfirmacao("");
      void navegar(ROTAS.entrar, { replace: true, state: { senhaTrocada: true } });
    } catch (error) {
      setErroGeral(mensagemDeErro(error, "redefinir"));
    } finally {
      setEnviando(false);
    }
  }

  if (semToken) {
    return (
      <Layout variante="conta">
        <h1 className={texto.titulo}>Criar senha nova</h1>
        <Status tipo="erro">Este link está incompleto. Abra de novo o link do e-mail ou peça outro.</Status>
        <p className={form.rodape}>
          <Link to={ROTAS.esqueciSenha}>Pedir outro link</Link>
        </p>
      </Layout>
    );
  }

  return (
    <Layout variante="conta">
      <h1 className={texto.titulo}>Criar senha nova</h1>
      <form
        className={form.formulario}
        method="post"
        noValidate
        onSubmit={(evento) => {
          evento.preventDefault();
          void enviar();
        }}
      >
        <Campo
          rotulo="Senha nova"
          type="password"
          name="new-password"
          autoComplete="new-password"
          dica={`${SENHA_MINIMA} caracteres ou mais. Frases longas são boas senhas.`}
          value={senha}
          onChange={(evento) => {
            setSenha(evento.target.value);
          }}
          erro={erros.senha}
          required
        />
        <Campo
          rotulo="Repita a senha nova"
          type="password"
          name="confirm-password"
          autoComplete="new-password"
          value={confirmacao}
          onChange={(evento) => {
            setConfirmacao(evento.target.value);
          }}
          erro={erros.confirmacao}
          required
        />
        {erroGeral ? (
          <>
            <Status tipo="erro">{erroGeral}</Status>
            <p className={form.rodape}>
              <Link to={ROTAS.esqueciSenha}>Pedir outro link</Link>
            </p>
          </>
        ) : null}
        <Botao type="submit" icone="feito" disabled={enviando}>
          {enviando ? "Salvando senha" : "Salvar senha nova"}
        </Botao>
      </form>
    </Layout>
  );
}
