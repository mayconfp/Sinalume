import { useState } from "react";
import { Link } from "react-router";

import { pedirNovaSenha } from "../api/auth";
import { mensagemDeErro } from "../api/mensagens";
import { ROTAS } from "../routes";
import { Botao } from "../ui/Botao";
import { Campo } from "../ui/Campo";
import form from "../ui/Formulario.module.css";
import { Layout } from "../ui/Layout";
import { Status } from "../ui/Status";
import texto from "../ui/Texto.module.css";
import { erroEmail } from "./validacao";

/**
 * Pede o link de troca de senha. A resposta é sempre a mesma, exista ou não a conta: a tela nunca
 * diz se o e-mail está cadastrado.
 */
export function EsqueciSenha() {
  const [email, setEmail] = useState("");
  const [erro, setErro] = useState<string | null>(null);
  const [erroGeral, setErroGeral] = useState<string | null>(null);
  const [enviando, setEnviando] = useState(false);
  const [enviado, setEnviado] = useState(false);

  async function enviar() {
    const problema = erroEmail(email);
    setErro(problema);
    setErroGeral(null);
    if (problema) return;
    setEnviando(true);
    try {
      await pedirNovaSenha(email.trim());
      setEnviado(true);
    } catch (error) {
      setErroGeral(mensagemDeErro(error));
    } finally {
      setEnviando(false);
    }
  }

  if (enviado) {
    return (
      <Layout variante="conta">
        <h1 className={texto.titulo}>Confira o seu e-mail</h1>
        <Status tipo="sucesso">
          Se houver uma conta com este e-mail, mandamos um link para criar uma senha nova. O link vale por pouco tempo e
          só uma vez.
        </Status>
        <p className={form.rodape}>
          Lembrou a senha? <Link to={ROTAS.entrar}>Entrar</Link>
        </p>
      </Layout>
    );
  }

  return (
    <Layout variante="conta">
      <h1 className={texto.titulo}>Esqueci a senha</h1>
      <div className={texto.texto}>
        <p>Digite o e-mail da conta. Mandamos um link para você criar uma senha nova.</p>
      </div>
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
          rotulo="E-mail"
          type="email"
          name="email"
          autoComplete="email"
          inputMode="email"
          spellCheck={false}
          value={email}
          onChange={(evento) => {
            setEmail(evento.target.value);
          }}
          erro={erro}
          required
        />
        {erroGeral ? <Status tipo="erro">{erroGeral}</Status> : null}
        <Botao type="submit" icone="feito" disabled={enviando}>
          {enviando ? "Enviando link" : "Enviar link"}
        </Botao>
      </form>
      <p className={form.rodape}>
        Lembrou a senha? <Link to={ROTAS.entrar}>Entrar</Link>
      </p>
    </Layout>
  );
}
