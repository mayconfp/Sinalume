import { useState } from "react";
import { Link } from "react-router";

import { cadastrar } from "../api/auth";
import { mensagemDeErro } from "../api/mensagens";
import { ROTAS } from "../routes";
import { Botao } from "../ui/Botao";
import { Campo } from "../ui/Campo";
import form from "../ui/Formulario.module.css";
import { Layout } from "../ui/Layout";
import { Status } from "../ui/Status";
import texto from "../ui/Texto.module.css";
import { erroEmail, erroSenhaNova, SENHA_MINIMA } from "./validacao";

interface Erros {
  email: string | null;
  senha: string | null;
  termos: string | null;
  maioridade: string | null;
}

const SEM_ERROS: Erros = { email: null, senha: null, termos: null, maioridade: null };

export function Cadastro() {
  const [email, setEmail] = useState("");
  const [senha, setSenha] = useState("");
  const [termos, setTermos] = useState(false);
  const [maioridade, setMaioridade] = useState(false);
  const [erros, setErros] = useState<Erros>(SEM_ERROS);
  const [erroGeral, setErroGeral] = useState<string | null>(null);
  const [enviando, setEnviando] = useState(false);
  const [enviado, setEnviado] = useState(false);

  async function enviar() {
    const novos: Erros = {
      email: erroEmail(email),
      senha: erroSenhaNova(senha),
      termos: termos ? null : "Aceite os termos de uso para criar a conta.",
      maioridade: maioridade ? null : "Por enquanto, a conta é só para maiores de 18 anos.",
    };
    setErros(novos);
    setErroGeral(null);
    if (Object.values(novos).some(Boolean)) return;
    setEnviando(true);
    try {
      await cadastrar(email.trim(), senha);
      setSenha("");
      setEnviado(true);
    } catch (error) {
      setErroGeral(mensagemDeErro(error, "cadastro"));
    } finally {
      setEnviando(false);
    }
  }

  if (enviado) {
    return (
      <Layout variante="conta">
        <h1 className={texto.titulo}>Confirme o seu e-mail</h1>
        <Status tipo="sucesso">Enviamos um link para o seu e-mail. Abra o link para confirmar a conta.</Status>
        <p className={form.rodape}>
          Já confirmou? <Link to={ROTAS.entrar}>Entrar</Link>
        </p>
      </Layout>
    );
  }

  return (
    <Layout variante="conta">
      <h1 className={texto.titulo}>Criar conta</h1>
      <form className={form.formulario} method="post" noValidate onSubmit={(evento) => {
          evento.preventDefault();
          void enviar();
        }}>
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
          erro={erros.email}
          required
        />
        <Campo
          rotulo="Senha"
          type="password"
          name="password"
          autoComplete="new-password"
          dica={`${SENHA_MINIMA} caracteres ou mais. Frases longas são boas senhas.`}
          value={senha}
          onChange={(evento) => {
            setSenha(evento.target.value);
          }}
          erro={erros.senha}
          required
        />
        <div className={form.campo}>
          <label className={form.caixa}>
            <input
              type="checkbox"
              name="accept_terms"
              checked={termos}
              aria-invalid={erros.termos ? true : undefined}
              onChange={(evento) => {
                setTermos(evento.target.checked);
              }}
            />
            <span>
              Li e aceito os <Link to={ROTAS.termos}>termos de uso</Link> e a{" "}
              <Link to={ROTAS.privacidade}>política de privacidade</Link>.
            </span>
          </label>
          {erros.termos ? <Status tipo="erro">{erros.termos}</Status> : null}
        </div>
        <div className={form.campo}>
          <label className={form.caixa}>
            <input
              type="checkbox"
              name="adult_declaration"
              checked={maioridade}
              aria-invalid={erros.maioridade ? true : undefined}
              onChange={(evento) => {
                setMaioridade(evento.target.checked);
              }}
            />
            <span>Tenho 18 anos ou mais.</span>
          </label>
          {erros.maioridade ? <Status tipo="erro">{erros.maioridade}</Status> : null}
        </div>
        {erroGeral ? <Status tipo="erro">{erroGeral}</Status> : null}
        <Botao type="submit" icone="feito" disabled={enviando}>
          {enviando ? "Criando conta" : "Criar conta"}
        </Botao>
      </form>
      <p className={form.rodape}>
        Já tem conta? <Link to={ROTAS.entrar}>Entrar</Link>
      </p>
    </Layout>
  );
}
