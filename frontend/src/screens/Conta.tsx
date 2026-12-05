/**
 * Conta (docs/architecture.md): o e-mail, a verificação em duas etapas, a senha, os aparelhos
 * conectados, baixar os próprios dados (LGPD, art. 18), apagar a conta e sair.
 * As senhas ficam só nos campos e são limpas depois de cada envio. Os dados baixados são conferidos
 * (Zod) e viram um arquivo só pelo toque, sem passar por nenhum armazenamento do navegador.
 * Baixar os dados, trocar a senha e apagar a conta pedem a senha e, com a verificação em duas etapas
 * ativa, também um código (docs/architecture.md).
 */
import { useEffect, useState } from "react";
import { Link } from "react-router";

import { lerSegundoFator, type SegundoFator } from "../api/auth";
import {
  apagarConta,
  encerrarSessao,
  exportarDados,
  listarSessoes,
  sairDeTodos,
  trocarSenha,
  type Sessao,
} from "../api/conta";
import { mensagemDeErro } from "../api/mensagens";
import { ROTAS } from "../routes";
import { useSessao } from "../sessao/Sessao";
import { AppLayout } from "../ui/AppLayout";
import { Botao } from "../ui/Botao";
import { Campo } from "../ui/Campo";
import form from "../ui/Formulario.module.css";
import { Status } from "../ui/Status";
import texto from "../ui/Texto.module.css";
import styles from "./Conta.module.css";
import { erroSenhaNova, SENHA_MINIMA } from "./validacao";

const DATA = new Intl.DateTimeFormat("pt-BR", { dateStyle: "short", timeStyle: "short" });

function quando(valor: string | null): string {
  if (valor === null) return "não usado ainda";
  const data = new Date(valor);
  return Number.isNaN(data.getTime()) ? "data desconhecida" : DATA.format(data);
}

const ERRO_CODIGO = "Digite os 6 números do aplicativo ou um código de recuperação.";

/** Sem o MFA, null (não vai código); com ele, o fator digitado, ou undefined se não serve. */
function fatorDigitado(mfa: boolean, codigo: string): SegundoFator | null | undefined {
  if (!mfa) return null;
  return lerSegundoFator(codigo) ?? undefined;
}

function CampoCodigo({ valor, aoMudar }: { valor: string; aoMudar: (valor: string) => void }) {
  return (
    <Campo
      rotulo="Código do aplicativo ou de recuperação"
      name="one-time-code"
      autoComplete="one-time-code"
      spellCheck={false}
      maxLength={12}
      value={valor}
      onChange={(evento) => {
        aoMudar(evento.target.value);
      }}
      required
    />
  );
}

/** Baixa o JSON como arquivo, pelo toque. O link temporário é desfeito logo depois. */
function baixar(nome: string, conteudo: string) {
  const url = URL.createObjectURL(new Blob([conteudo], { type: "application/json" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = nome;
  link.click();
  URL.revokeObjectURL(url);
}

export function Conta() {
  const { usuario, sairDaConta } = useSessao();
  return (
    <AppLayout titulo="Conta">
      <div className={texto.coluna}>
        <section aria-labelledby="titulo-voce">
          <h2 id="titulo-voce" className={texto.subtitulo}>
            Você
          </h2>
          <p className={styles.email}>{usuario?.email}</p>
          <p className={styles.linha}>
            Verificação em duas etapas: <strong>{usuario?.mfa_enabled ? "ativa" : "desligada"}</strong>.{" "}
            <Link to={ROTAS.seguranca}>{usuario?.mfa_enabled ? "Gerenciar" : "Ativar"}</Link>
          </p>
        </section>
        <TrocarSenha />
        <Aparelhos aoSairDeTodos={sairDaConta} />
        <MeusDados />
        <ApagarConta aoApagar={sairDaConta} />
        <section aria-labelledby="titulo-mais">
          <h2 id="titulo-mais" className={texto.subtitulo}>
            Mais
          </h2>
          <ul className={styles.links}>
            <li>
              <Link to={ROTAS.sobre}>Sobre o Sinalume</Link>
            </li>
            <li>
              <Link to={ROTAS.privacidade}>Política de privacidade</Link>
            </li>
            <li>
              <Link to={ROTAS.termos}>Termos de uso</Link>
            </li>
            <li>
              <Link to={ROTAS.creditos}>Créditos</Link>
            </li>
          </ul>
          <Botao icone="sair" secundario onClick={() => void sairDaConta()}>
            Sair desta conta
          </Botao>
        </section>
      </div>
    </AppLayout>
  );
}

function TrocarSenha() {
  const mfa = useSessao().usuario?.mfa_enabled === true;
  const [atual, setAtual] = useState("");
  const [nova, setNova] = useState("");
  const [codigo, setCodigo] = useState("");
  const [erroNova, setErroNova] = useState<string | null>(null);
  const [erro, setErro] = useState<string | null>(null);
  const [feito, setFeito] = useState(false);
  const [enviando, setEnviando] = useState(false);

  async function enviar() {
    const problema = erroSenhaNova(nova);
    setErroNova(problema);
    setErro(null);
    setFeito(false);
    const fator = fatorDigitado(mfa, codigo);
    if (problema !== null || atual === "" || fator === undefined) {
      if (atual === "") setErro("Digite a senha atual.");
      else if (fator === undefined) setErro(ERRO_CODIGO);
      return;
    }
    setEnviando(true);
    try {
      await trocarSenha(atual, nova, fator);
      setFeito(true);
    } catch (error) {
      setErro(mensagemDeErro(error, "trocar_senha"));
    } finally {
      setAtual("");
      setNova("");
      setCodigo("");
      setEnviando(false);
    }
  }

  return (
    <section aria-labelledby="titulo-senha">
      <h2 id="titulo-senha" className={texto.subtitulo}>
        Trocar a senha
      </h2>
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
          rotulo="Senha atual"
          type="password"
          name="current-password"
          autoComplete="current-password"
          value={atual}
          onChange={(evento) => {
            setAtual(evento.target.value);
          }}
          required
        />
        <Campo
          rotulo="Senha nova"
          type="password"
          name="new-password"
          autoComplete="new-password"
          dica={`${SENHA_MINIMA} caracteres ou mais. Os outros aparelhos saem da conta.`}
          value={nova}
          onChange={(evento) => {
            setNova(evento.target.value);
          }}
          erro={erroNova}
          required
        />
        {mfa && <CampoCodigo valor={codigo} aoMudar={setCodigo} />}
        {erro !== null && <Status tipo="erro">{erro}</Status>}
        {feito && <Status tipo="sucesso">Senha trocada. Os outros aparelhos saíram da conta.</Status>}
        <Botao type="submit" icone="feito" disabled={enviando}>
          {enviando ? "Trocando a senha" : "Trocar a senha"}
        </Botao>
      </form>
    </section>
  );
}

function Aparelhos({ aoSairDeTodos }: { aoSairDeTodos: () => Promise<void> }) {
  const [sessoes, setSessoes] = useState<Sessao[] | null>(null);
  const [erro, setErro] = useState<string | null>(null);
  const [ocupado, setOcupado] = useState(false);

  useEffect(() => {
    const controle = new AbortController();
    listarSessoes(controle.signal).then(setSessoes, (error: unknown) => {
      if (!controle.signal.aborted) setErro(mensagemDeErro(error));
    });
    return () => {
      controle.abort();
    };
  }, []);

  async function encerrar(id: string) {
    setOcupado(true);
    try {
      await encerrarSessao(id);
      setSessoes((atuais) => atuais?.filter((sessao) => sessao.id !== id) ?? null);
      setErro(null);
    } catch (error) {
      setErro(mensagemDeErro(error));
    } finally {
      setOcupado(false);
    }
  }

  async function sairDeTodosOsAparelhos() {
    setOcupado(true);
    try {
      await sairDeTodos();
    } catch {
      // Mesmo sem resposta, este aparelho sai.
    }
    await aoSairDeTodos();
  }

  return (
    <section aria-labelledby="titulo-aparelhos">
      <h2 id="titulo-aparelhos" className={texto.subtitulo}>
        Aparelhos conectados
      </h2>
      {erro !== null && <Status tipo="erro">{erro}</Status>}
      {sessoes === null && erro === null && <Status tipo="carregando">Carregando os aparelhos</Status>}
      {sessoes !== null && (
        <ul className={styles.aparelhos} aria-label="Aparelhos conectados">
          {sessoes.map((sessao) => (
            <li key={sessao.id} className={styles.aparelho}>
              <span className={styles.nome}>
                {sessao.device_label ?? "Navegador"}
                {sessao.current && <strong> (este aparelho)</strong>}
              </span>
              <span className={styles.detalhe}>
                Entrou em {quando(sessao.created_at)}; último uso: {quando(sessao.last_used_at)}
              </span>
              {!sessao.current && (
                <Botao secundario disabled={ocupado} onClick={() => void encerrar(sessao.id)}>
                  Tirar este aparelho
                </Botao>
              )}
            </li>
          ))}
        </ul>
      )}
      <Botao icone="sair" secundario disabled={ocupado} onClick={() => void sairDeTodosOsAparelhos()}>
        Sair de todos os aparelhos
      </Botao>
    </section>
  );
}

function MeusDados() {
  const mfa = useSessao().usuario?.mfa_enabled === true;
  const [aberto, setAberto] = useState(false);
  const [senha, setSenha] = useState("");
  const [codigo, setCodigo] = useState("");
  const [erro, setErro] = useState<string | null>(null);
  const [feito, setFeito] = useState(false);
  const [baixando, setBaixando] = useState(false);

  function fechar() {
    setAberto(false);
    setSenha("");
    setCodigo("");
    setErro(null);
  }

  async function baixarDados() {
    setErro(null);
    setFeito(false);
    const fator = fatorDigitado(mfa, codigo);
    if (senha === "" || fator === undefined) {
      setErro(senha === "" ? "Digite a senha para baixar os dados." : ERRO_CODIGO);
      return;
    }
    setBaixando(true);
    try {
      const dados = await exportarDados(senha, fator);
      baixar("sinalume-meus-dados.json", JSON.stringify(dados, null, 2));
      fechar();
      setFeito(true);
    } catch (error) {
      setErro(mensagemDeErro(error, "exportar"));
    } finally {
      setSenha("");
      setCodigo("");
      setBaixando(false);
    }
  }

  return (
    <section aria-labelledby="titulo-dados">
      <h2 id="titulo-dados" className={texto.subtitulo}>
        Seus dados
      </h2>
      <p className={styles.linha}>
        Baixe tudo o que o Sinalume guarda sobre você: a conta, os aparelhos, as chamadas e o registro de acessos.
        Áudio, vídeo, transcrições e sinais não aparecem porque nunca são guardados. Por segurança, pedimos a senha
        e avisamos por e-mail a cada download.
      </p>
      {feito && <Status tipo="sucesso">Arquivo baixado. Enviamos um aviso para o seu e-mail.</Status>}
      {!aberto ? (
        <Botao
          secundario
          onClick={() => {
            setAberto(true);
            setFeito(false);
          }}
        >
          Baixar meus dados
        </Botao>
      ) : (
        <form
          className={form.formulario}
          method="post"
          noValidate
          onSubmit={(evento) => {
            evento.preventDefault();
            void baixarDados();
          }}
        >
          <Campo
            rotulo="Senha"
            type="password"
            name="current-password"
            autoComplete="current-password"
            value={senha}
            onChange={(evento) => {
              setSenha(evento.target.value);
            }}
            required
          />
          {mfa && <CampoCodigo valor={codigo} aoMudar={setCodigo} />}
          {erro !== null && <Status tipo="erro">{erro}</Status>}
          <div className={styles.acoes}>
            <Botao type="submit" icone="feito" disabled={baixando}>
              {baixando ? "Preparando o arquivo" : "Baixar o arquivo"}
            </Botao>
            <Botao secundario onClick={fechar}>
              Cancelar
            </Botao>
          </div>
        </form>
      )}
    </section>
  );
}

function ApagarConta({ aoApagar }: { aoApagar: () => Promise<void> }) {
  const mfa = useSessao().usuario?.mfa_enabled === true;
  const [aberto, setAberto] = useState(false);
  const [senha, setSenha] = useState("");
  const [codigo, setCodigo] = useState("");
  const [entendi, setEntendi] = useState(false);
  const [erro, setErro] = useState<string | null>(null);
  const [enviando, setEnviando] = useState(false);

  async function apagar() {
    setErro(null);
    if (!entendi || senha === "") {
      setErro("Marque que você entendeu e digite a senha.");
      return;
    }
    const fator = fatorDigitado(mfa, codigo);
    if (fator === undefined) {
      setErro(ERRO_CODIGO);
      return;
    }
    setEnviando(true);
    try {
      await apagarConta(senha, fator);
      await aoApagar();
    } catch (error) {
      setErro(mensagemDeErro(error, "apagar_conta"));
    } finally {
      setSenha("");
      setCodigo("");
      setEnviando(false);
    }
  }

  return (
    <section aria-labelledby="titulo-apagar">
      <h2 id="titulo-apagar" className={texto.subtitulo}>
        Apagar a conta
      </h2>
      <p className={styles.linha}>
        Você sai na hora, de todos os aparelhos, e a conta deixa de funcionar. Os dados são apagados de vez em até 30
        dias.
      </p>
      {!aberto ? (
        <Botao
          secundario
          onClick={() => {
            setAberto(true);
          }}
        >
          Quero apagar a conta
        </Botao>
      ) : (
        <form
          className={form.formulario}
          method="post"
          noValidate
          onSubmit={(evento) => {
            evento.preventDefault();
            void apagar();
          }}
        >
          <label className={form.caixa}>
            <input
              type="checkbox"
              checked={entendi}
              onChange={(evento) => {
                setEntendi(evento.target.checked);
              }}
            />
            Entendi que a conta não volta depois de apagada.
          </label>
          <Campo
            rotulo="Senha"
            type="password"
            name="current-password"
            autoComplete="current-password"
            value={senha}
            onChange={(evento) => {
              setSenha(evento.target.value);
            }}
            required
          />
          {mfa && <CampoCodigo valor={codigo} aoMudar={setCodigo} />}
          {erro !== null && <Status tipo="erro">{erro}</Status>}
          <div className={styles.acoes}>
            <Botao type="submit" disabled={enviando}>
              {enviando ? "Apagando a conta" : "Apagar a conta"}
            </Botao>
            <Botao
              secundario
              onClick={() => {
                setAberto(false);
                setSenha("");
                setCodigo("");
                setEntendi(false);
                setErro(null);
              }}
            >
              Cancelar
            </Botao>
          </div>
        </form>
      )}
    </section>
  );
}
