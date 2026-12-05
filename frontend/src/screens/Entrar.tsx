import { useState } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";

import { entrar, entrarComCodigo, lerSegundoFator } from "../api/auth";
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

type Etapa = "senha" | "codigo";

export function Entrar() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  // Vindo de "Criar senha nova": o estado da navegação diz só que a troca deu certo, nada mais.
  const senhaTrocada = (useLocation().state as { senhaTrocada?: unknown } | null)?.senhaTrocada === true;
  const { recarregar } = useSessao();
  const [etapa, setEtapa] = useState<Etapa>("senha");
  const [email, setEmail] = useState("");
  const [senha, setSenha] = useState("");
  const [codigo, setCodigo] = useState("");
  const [recuperacao, setRecuperacao] = useState(false);
  const [erroEmailCampo, setErroEmailCampo] = useState<string | null>(null);
  const [erroSenha, setErroSenha] = useState<string | null>(null);
  const [erroCodigo, setErroCodigo] = useState<string | null>(null);
  const [erroGeral, setErroGeral] = useState<string | null>(null);
  const [enviando, setEnviando] = useState(false);
  // O destino pedido passa pelo filtro já na leitura; o backend confere de novo.
  const destino = safeNext(params.get("next"));

  async function concluir(next: string) {
    await recarregar();
    await navigate(safeNext(next), { replace: true });
  }

  async function enviarSenha() {
    const erroDoEmail = erroEmail(email);
    const erroDaSenha = senha ? null : "Digite a sua senha.";
    setErroEmailCampo(erroDoEmail);
    setErroSenha(erroDaSenha);
    setErroGeral(null);
    if (erroDoEmail || erroDaSenha) return;
    setEnviando(true);
    try {
      const resultado = await entrar(email.trim(), senha, destino);
      setSenha("");
      if (resultado.precisaCodigo) {
        setEtapa("codigo");
        return;
      }
      await concluir(resultado.next);
    } catch (error) {
      setErroGeral(mensagemDeErro(error, "entrar"));
    } finally {
      setEnviando(false);
    }
  }

  async function enviarCodigo() {
    const fator = lerSegundoFator(codigo);
    const valido = fator !== null && (recuperacao ? "recovery_code" in fator : "code" in fator);
    setErroCodigo(
      valido ? null : recuperacao ? "Digite o código de recuperação (10 letras e números)." : "Digite os 6 números do aplicativo.",
    );
    setErroGeral(null);
    if (!valido) return;
    setEnviando(true);
    try {
      const next = await entrarComCodigo(fator);
      setCodigo("");
      await concluir(next);
    } catch (error) {
      setErroGeral(mensagemDeErro(error, "codigo"));
    } finally {
      setEnviando(false);
    }
  }

  if (etapa === "codigo") {
    return (
      <Layout variante="conta">
        <h1 className={texto.titulo}>Verificação em duas etapas</h1>
        <p>
          {recuperacao
            ? "Digite um dos códigos de recuperação que você guardou. Cada um vale uma vez só."
            : "Abra o aplicativo autenticador e digite o código de 6 números do Sinalume."}
        </p>
        <form
          className={form.formulario}
          method="post"
          noValidate
          onSubmit={(evento) => {
            evento.preventDefault();
            void enviarCodigo();
          }}
        >
          <Campo
            key={recuperacao ? "recuperacao" : "app"}
            rotulo={recuperacao ? "Código de recuperação" : "Código do aplicativo"}
            name={recuperacao ? "recovery-code" : "one-time-code"}
            autoComplete={recuperacao ? "off" : "one-time-code"}
            inputMode={recuperacao ? "text" : "numeric"}
            autoCapitalize={recuperacao ? "characters" : "off"}
            spellCheck={false}
            maxLength={recuperacao ? 12 : 7}
            value={codigo}
            onChange={(evento) => {
              setCodigo(evento.target.value);
            }}
            erro={erroCodigo}
            required
          />
          {erroGeral ? <Status tipo="erro">{erroGeral}</Status> : null}
          <Botao type="submit" icone="feito" disabled={enviando}>
            {enviando ? "Conferindo" : "Confirmar"}
          </Botao>
        </form>
        <p className={form.rodape}>
          <Botao
            secundario
            onClick={() => {
              setRecuperacao(!recuperacao);
              setCodigo("");
              setErroCodigo(null);
              setErroGeral(null);
            }}
          >
            {recuperacao ? "Usar o código do aplicativo" : "Usar um código de recuperação"}
          </Botao>
        </p>
        <p>
          <Link
            to={ROTAS.entrar}
            onClick={() => {
              setEtapa("senha");
              setCodigo("");
            }}
          >
            Voltar e entrar de novo
          </Link>
        </p>
      </Layout>
    );
  }

  return (
    <Layout variante="conta">
      <h1 className={texto.titulo}>Entrar</h1>
      {senhaTrocada ? <Status tipo="sucesso">Senha trocada. Entre com a senha nova.</Status> : null}
      <form className={form.formulario} method="post" noValidate onSubmit={(evento) => {
          evento.preventDefault();
          void enviarSenha();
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
