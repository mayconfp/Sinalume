import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";

import { entrar } from "../api/auth";
import { mensagemDeErro } from "../api/mensagens";
import { ROTAS } from "../routes";
import { safeNext } from "../security/next";
import { useSessao } from "../sessao/Sessao";
import { Botao } from "../ui/Botao";
import { Campo } from "../ui/Campo";
import form from "../ui/Formulario.module.css";
import { Layout } from "../ui/Layout";
import { Status } from "../ui/Status";
import texto from "../ui/Texto.module.css";
import { erroEmail } from "./validacao";

export function Entrar() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const { recarregar } = useSessao();
  const [email, setEmail] = useState("");
  const [senha, setSenha] = useState("");
  const [erroEmailCampo, setErroEmailCampo] = useState<string | null>(null);
  const [erroSenha, setErroSenha] = useState<string | null>(null);
  const [erroGeral, setErroGeral] = useState<string | null>(null);
  const [enviando, setEnviando] = useState(false);
  // O destino pedido passa pelo filtro já na leitura; o backend confere de novo.
  const destino = safeNext(params.get("next"));

  async function enviar() {
    const erroDoEmail = erroEmail(email);
    const erroDaSenha = senha ? null : "Digite a sua senha.";
    setErroEmailCampo(erroDoEmail);
    setErroSenha(erroDaSenha);
    setErroGeral(null);
    if (erroDoEmail || erroDaSenha) return;
    setEnviando(true);
    try {
      const next = await entrar(email.trim(), senha, destino);
      setSenha("");
      await recarregar();
      await navigate(safeNext(next), { replace: true });
    } catch (error) {
      setErroGeral(mensagemDeErro(error, "entrar"));
    } finally {
      setEnviando(false);
    }
  }

  return (
    <Layout estreito>
      <h1 className={texto.titulo}>Entrar</h1>
      <form className={form.formulario} method="post" noValidate onSubmit={(evento) => {
          evento.preventDefault();
          void enviar();
        }}>
        <Campo
          rotulo="E-mail"
          type="email"
          name="email"
          autoComplete="username"
          inputMode="email"
          spellCheck={false}
          value={email}
          onChange={(evento) => {
            setEmail(evento.target.value);
          }}
          erro={erroEmailCampo}
          required
        />
        <Campo
          rotulo="Senha"
          type="password"
          name="password"
          autoComplete="current-password"
          value={senha}
          onChange={(evento) => {
            setSenha(evento.target.value);
          }}
          erro={erroSenha}
          required
        />
        {erroGeral ? <Status tipo="erro">{erroGeral}</Status> : null}
        <Botao type="submit" icone="feito" disabled={enviando}>
          {enviando ? "Entrando" : "Entrar"}
        </Botao>
      </form>
      <p className={form.rodape}>
        Não tem conta? <Link to={ROTAS.cadastro}>Criar conta</Link>
      </p>
      <p>
        <Link to={ROTAS.esqueciSenha}>Esqueci a senha</Link>
      </p>
    </Layout>
  );
}
