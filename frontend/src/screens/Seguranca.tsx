/**
 * Verificação em duas etapas (MFA). Ver docs/architecture.md.
 * O segredo, o QR e os códigos de recuperação ficam só no estado desta tela: nada vai para
 * localStorage, sessionStorage ou console, e somem ao sair da tela.
 */
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router";

import {
  ativarMfa,
  desativarMfa,
  estadoMfa,
  iniciarMfa,
  lerSegundoFator,
  novosCodigos,
  type CadastroMfa,
  type EstadoMfa,
} from "../api/auth";
import { mensagemDeErro } from "../api/mensagens";
import { ROTAS } from "../routes";
import { useSessao } from "../sessao/Sessao";
import { Botao } from "../ui/Botao";
import { Campo } from "../ui/Campo";
import form from "../ui/Formulario.module.css";
import { AppLayout } from "../ui/AppLayout";
import { QrCode } from "../ui/QrCode";
import { Status } from "../ui/Status";
import texto from "../ui/Texto.module.css";

type Passo =
  | { tipo: "carregando" }
  | { tipo: "inativo" }
  | { tipo: "senha" }
  | { tipo: "qr"; cadastro: CadastroMfa }
  | { tipo: "codigos"; codigos: string[] }
  | { tipo: "ativo"; estado: EstadoMfa }
  | { tipo: "erro" };

/** Chave em grupos de 4, só para leitura (o espaço não faz parte dela). */
function agrupar(segredo: string): string {
  return segredo.replace(/(.{4})(?=.)/g, "$1 ");
}

export function Seguranca() {
  const { recarregar } = useSessao();
  const [passo, setPasso] = useState<Passo>({ tipo: "carregando" });
  const [senha, setSenha] = useState("");
  const [codigo, setCodigo] = useState("");
  const [guardei, setGuardei] = useState(false);
  const [erro, setErro] = useState<string | null>(null);
  const [aviso, setAviso] = useState<string | null>(null);
  const [enviando, setEnviando] = useState(false);
  const [acao, setAcao] = useState<"desativar" | "regerar" | null>(null);

  const carregar = useCallback(async () => {
    try {
      const estado = await estadoMfa();
      setPasso(estado.enabled ? { tipo: "ativo", estado } : { tipo: "inativo" });
    } catch {
      setPasso({ tipo: "erro" });
    }
  }, []);

  // Carga inicial: o estado só muda no retorno da promessa (e nunca depois de desmontar).
  useEffect(() => {
    let ativo = true;
    estadoMfa().then(
      (estado) => {
        if (ativo) setPasso(estado.enabled ? { tipo: "ativo", estado } : { tipo: "inativo" });
      },
      () => {
        if (ativo) setPasso({ tipo: "erro" });
      },
    );
    return () => {
      ativo = false;
    };
  }, []);

  function limpar() {
    setSenha("");
    setCodigo("");
    setErro(null);
  }

  async function executar(tarefa: () => Promise<void>) {
    setErro(null);
    setAviso(null);
    setEnviando(true);
    try {
      await tarefa();
    } catch (error) {
      setErro(mensagemDeErro(error, "seguranca"));
    } finally {
      setEnviando(false);
    }
  }

  const iniciar = () =>
    executar(async () => {
      if (!senha) {
        setErro("Digite a sua senha.");
        return;
      }
      const cadastro = await iniciarMfa(senha);
      limpar();
      setPasso({ tipo: "qr", cadastro });
    });

  const ativar = () =>
    executar(async () => {
      const fator = lerSegundoFator(codigo);
      if (fator === null || !("code" in fator)) {
        setErro("Digite os 6 números que aparecem no aplicativo.");
        return;
      }
      const codigos = await ativarMfa(fator.code);
      limpar();
      setGuardei(false);
      setPasso({ tipo: "codigos", codigos });
      await recarregar(); // a API trocou a sessão deste aparelho
    });

  const confirmarAcao = () =>
    executar(async () => {
      const fator = lerSegundoFator(codigo);
      if (!senha || fator === null) {
        setErro("Digite a senha e um código do aplicativo ou de recuperação.");
        return;
      }
      if (acao === "desativar") {
        await desativarMfa(senha, fator);
        limpar();
        setAcao(null);
        setAviso("Verificação em duas etapas desativada.");
        await recarregar();
        await carregar();
      } else {
        const codigos = await novosCodigos(senha, fator);
        limpar();
        setAcao(null);
        setGuardei(false);
        setPasso({ tipo: "codigos", codigos });
      }
    });

  const campoSenha = (
    <Campo
      rotulo="Senha"
      type="password"
      name="password"
      autoComplete="current-password"
      value={senha}
      onChange={(evento) => {
        setSenha(evento.target.value);
      }}
      required
    />
  );

  let conteudo;
  switch (passo.tipo) {
    case "carregando":
      conteudo = <Status tipo="carregando">Carregando</Status>;
      break;
    case "erro":
      conteudo = <Status tipo="erro">Não conseguimos carregar. Recarregue a página.</Status>;
      break;
    case "inativo":
      conteudo = (
        <>
          <p>
            Com a verificação em duas etapas, além da senha, o login pede um código de um aplicativo autenticador
            no seu celular.
          </p>
          <Botao
            icone="feito"
            onClick={() => {
              limpar();
              setPasso({ tipo: "senha" });
            }}
          >
            Ativar
          </Botao>
        </>
      );
      break;
    case "senha":
      conteudo = (
        <form
          className={form.formulario}
          method="post"
          noValidate
          onSubmit={(evento) => {
            evento.preventDefault();
            void iniciar();
          }}
        >
          <p>Confirme a sua senha para começar.</p>
          {campoSenha}
          <Botao type="submit" icone="feito" disabled={enviando}>
            Continuar
          </Botao>
        </form>
      );
      break;
    case "qr":
      conteudo = (
        <form
          className={form.formulario}
          method="post"
          noValidate
          onSubmit={(evento) => {
            evento.preventDefault();
            void ativar();
          }}
        >
          <p>Leia o QR code com o aplicativo autenticador (por exemplo, Aegis, FreeOTP ou Google Authenticator).</p>
          <QrCode matriz={passo.cadastro.qr} rotulo="QR code para cadastrar o Sinalume no aplicativo autenticador" />
          <p>
            Não consegue ler o QR? Digite esta chave no aplicativo:{" "}
            <code data-testid="chave">{agrupar(passo.cadastro.secret)}</code>
          </p>
          <Campo
            rotulo="Código do aplicativo"
            name="one-time-code"
            autoComplete="one-time-code"
            inputMode="numeric"
            maxLength={7}
            value={codigo}
            onChange={(evento) => {
              setCodigo(evento.target.value);
            }}
            dica="Os 6 números que aparecem no aplicativo."
            required
          />
          <Botao type="submit" icone="feito" disabled={enviando}>
            Ativar
          </Botao>
        </form>
      );
      break;
    case "codigos":
      conteudo = (
        <>
          <Status tipo="sucesso">Pronto. Guarde estes códigos de recuperação agora.</Status>
          <p>
            Cada código vale uma vez e serve para entrar se você perder o celular. Eles não aparecem de novo:
            anote em papel ou guarde num gerenciador de senhas.
          </p>
          <ol aria-label="Códigos de recuperação">
            {passo.codigos.map((c) => (
              <li key={c}>
                <code>{c}</code>
              </li>
            ))}
          </ol>
          <label>
            <input
              type="checkbox"
              checked={guardei}
              onChange={(evento) => {
                setGuardei(evento.target.checked);
              }}
            />{" "}
            Guardei os códigos em um lugar seguro
          </label>
          <Botao icone="feito" disabled={!guardei} onClick={() => void carregar()}>
            Concluir
          </Botao>
        </>
      );
      break;
    case "ativo":
      conteudo = (
        <>
          <Status tipo="sucesso">A verificação em duas etapas está ativa.</Status>
          <p>Códigos de recuperação restantes: {passo.estado.recovery_codes_left}.</p>
          {acao === null ? (
            <p className={form.rodape}>
              <Botao
                secundario
                onClick={() => {
                  limpar();
                  setAcao("regerar");
                }}
              >
                Gerar novos códigos de recuperação
              </Botao>{" "}
              <Botao
                secundario
                onClick={() => {
                  limpar();
                  setAcao("desativar");
                }}
              >
                Desativar
              </Botao>
            </p>
          ) : (
            <form
              className={form.formulario}
              method="post"
              noValidate
              onSubmit={(evento) => {
                evento.preventDefault();
                void confirmarAcao();
              }}
            >
              <h2 className={texto.subtitulo}>
                {acao === "desativar" ? "Desativar a verificação em duas etapas" : "Gerar novos códigos"}
              </h2>
              {campoSenha}
              <Campo
                rotulo="Código do aplicativo ou de recuperação"
                name="one-time-code"
                autoComplete="one-time-code"
                spellCheck={false}
                maxLength={12}
                value={codigo}
                onChange={(evento) => {
                  setCodigo(evento.target.value);
                }}
                required
              />
              <Botao type="submit" icone="feito" disabled={enviando}>
                Confirmar
              </Botao>
              <Botao
                secundario
                onClick={() => {
                  limpar();
                  setAcao(null);
                }}
              >
                Cancelar
              </Botao>
            </form>
          )}
        </>
      );
      break;
  }

  return (
    <AppLayout titulo="Verificação em duas etapas">
      <div className={texto.coluna}>
        {aviso ? <Status tipo="sucesso">{aviso}</Status> : null}
        {conteudo}
        {erro ? <Status tipo="erro">{erro}</Status> : null}
        <p>
          <Link to={ROTAS.conta}>Voltar para Conta</Link>
        </p>
      </div>
    </AppLayout>
  );
}
