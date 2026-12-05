/**
 * Videochamada com convite (docs/architecture.md). Quem cria a chamada gera um link e manda por fora;
 * a outra pessoa abre, entra na conta e cai aqui. Câmera e microfone só ligam pelo toque em "Entrar
 * na sala". Nada é gravado; o link e o token da sala ficam só no estado desta tela.
 */
import { useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";

import {
  convidar,
  criarChamada,
  encerrarChamada,
  isIdChamada,
  lerChamada,
  tokenDaSala,
  type Chamada as DadosChamada,
  type Convite,
} from "../api/chamada";
import { mensagemDeErro } from "../api/mensagens";
import { PainelLegendas } from "../chamada/PainelLegendas";
import { useSala, type ErroSala } from "../chamada/useSala";
import { ROTAS } from "../routes";
import { AppLayout } from "../ui/AppLayout";
import { Botao } from "../ui/Botao";
import { cx } from "../ui/cx";
import { Status } from "../ui/Status";
import styles from "./Chamada.module.css";

const ERROS_SALA: Record<Exclude<ErroSala, null>, string> = {
  permissao: "Câmera ou microfone bloqueados. Libere no cadeado ao lado do endereço e toque em ligar de novo.",
  conexao: "Não foi possível conectar à sala. Confira a internet e tente de novo.",
};

export function Chamada() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const idParam = params.get("c");
  const id = isIdChamada(idParam) ? idParam : null;
  const [dados, setDados] = useState<DadosChamada | null>(null);
  const [erro, setErro] = useState<string | null>(null);
  const [convite, setConvite] = useState<Convite | null>(null);
  const [copiado, setCopiado] = useState(false);
  const [ocupado, setOcupado] = useState(false);
  const {
    estado: estadoSala,
    erro: erroSala,
    camera,
    microfone,
    outroPresente,
    videoDoOutro,
    pausadaPelaAba,
    legendas,
    enviarLegenda,
    trackLocal,
    videoRemoto,
    audioRemoto,
    videoLocal,
    entrar,
    sair,
    alternarCamera,
    alternarMicrofone,
    religar,
  } = useSala();

  // Só a chamada do endereço vale: dados de outra (ou de nenhuma) não aparecem.
  const atual = id !== null && dados?.id === id ? dados : null;
  const carregando = id !== null && atual === null && erro === null;

  useEffect(() => {
    if (id === null) return;
    const controle = new AbortController();
    lerChamada(id, controle.signal).then(
      (lida) => {
        setDados(lida);
        setErro(null);
      },
      (error: unknown) => {
        if (!controle.signal.aborted) setErro(mensagemDeErro(error, "chamada"));
      },
    );
    return () => {
      controle.abort();
    };
  }, [id]);

  async function novaChamada() {
    if (ocupado) return;
    setOcupado(true);
    setErro(null);
    try {
      const criada = await criarChamada();
      sair();
      setConvite(null);
      setDados(criada);
      await navigate(`${ROTAS.chamada}?c=${criada.id}`, { replace: true });
    } catch (error) {
      setErro(mensagemDeErro(error, "chamada"));
    } finally {
      setOcupado(false);
    }
  }

  async function gerarConvite() {
    if (ocupado || atual === null) return;
    setOcupado(true);
    setCopiado(false);
    try {
      setConvite(await convidar(atual.id));
      setErro(null);
    } catch (error) {
      setErro(mensagemDeErro(error, "chamada"));
    } finally {
      setOcupado(false);
    }
  }

  async function copiar() {
    if (convite === null) return;
    try {
      await navigator.clipboard.writeText(convite.url);
      setCopiado(true);
    } catch {
      setCopiado(false);
    }
  }

  async function compartilhar() {
    if (convite === null) return;
    try {
      await navigator.share({ title: "Convite para uma chamada no Sinalume", url: convite.url });
    } catch {
      // Cancelado pela pessoa: nada a fazer.
    }
  }

  async function entrarNaSala() {
    if (ocupado || atual === null) return;
    setOcupado(true);
    try {
      const acesso = await tokenDaSala(atual.id);
      await entrar(acesso);
      setErro(null);
    } catch (error) {
      setErro(mensagemDeErro(error, "chamada"));
    } finally {
      setOcupado(false);
    }
  }

  async function encerrar() {
    if (ocupado || atual === null) return;
    setOcupado(true);
    try {
      setDados(await encerrarChamada(atual.id));
      sair();
      setConvite(null);
    } catch (error) {
      setErro(mensagemDeErro(error, "chamada"));
    } finally {
      setOcupado(false);
    }
  }

  const naSala = estadoSala === "na_sala" || estadoSala === "conectando";
  // Encerrada por quem criou enquanto a pessoa estava na sala: o LiveKit avisa (ROOM_DELETED).
  const encerrada = atual?.ended === true || estadoSala === "encerrada";
  const anfitriao = atual?.role === "host";
  const podeConvidar = anfitriao && !encerrada && !atual.has_guest;
  const podeCompartilhar = typeof navigator.share === "function";

  return (
    <AppLayout titulo="Chamada">
      <div className={styles.chamada}>
        {erro !== null && <Status tipo="erro">{erro}</Status>}

        {carregando && <Status tipo="carregando">Carregando a chamada</Status>}

        {!carregando && atual === null && (
          <section className={styles.inicio} aria-labelledby="titulo-inicio">
            <h2 id="titulo-inicio" className={styles.subtitulo}>
              Converse por vídeo com outra pessoa
            </h2>
            <p className={styles.texto}>
              Comece uma chamada e mande o convite para quem vai conversar com você. A pessoa precisa ter conta
              no Sinalume. Nada da chamada é gravado.
            </p>
            <Botao icone="camera" onClick={() => void novaChamada()} disabled={ocupado}>
              Nova chamada
            </Botao>
          </section>
        )}

        {!carregando && atual !== null && (
          <>
            {encerrada && (
              <section className={styles.inicio} aria-labelledby="titulo-fim">
                <h2 id="titulo-fim" className={styles.subtitulo}>
                  Chamada encerrada
                </h2>
                {estadoSala === "encerrada" && <p className={styles.texto}>Quem criou a chamada encerrou.</p>}
                <Botao icone="camera" onClick={() => void novaChamada()} disabled={ocupado}>
                  Nova chamada
                </Botao>
              </section>
            )}

            {podeConvidar && (
              <section className={styles.convite} aria-labelledby="titulo-convite">
                <h2 id="titulo-convite" className={styles.subtitulo}>
                  Convidar
                </h2>
                {convite === null ? (
                  <>
                    <p className={styles.texto}>
                      O link vale 15 minutos e serve para uma pessoa só. Gerar outro anula o anterior.
                    </p>
                    <Botao icone="link" secundario onClick={() => void gerarConvite()} disabled={ocupado}>
                      Gerar link de convite
                    </Botao>
                  </>
                ) : (
                  <>
                    <label className={styles.rotulo} htmlFor="link-convite">
                      Link do convite
                    </label>
                    <input
                      id="link-convite"
                      className={styles.link}
                      type="text"
                      readOnly
                      value={convite.url}
                      onFocus={(evento) => {
                        evento.currentTarget.select();
                      }}
                    />
                    <div className={styles.acoes}>
                      <Botao icone="link" secundario onClick={() => void copiar()}>
                        {copiado ? "Copiado" : "Copiar link"}
                      </Botao>
                      {podeCompartilhar && (
                        <Botao secundario onClick={() => void compartilhar()}>
                          Compartilhar
                        </Botao>
                      )}
                      <Botao secundario onClick={() => void gerarConvite()} disabled={ocupado}>
                        Gerar outro
                      </Botao>
                    </div>
                  </>
                )}
              </section>
            )}

            {!encerrada && (
              <section className={styles.sala} aria-labelledby="titulo-sala">
                <h2 id="titulo-sala" className={styles.subtitulo}>
                  Sala
                </h2>
                <div className={styles.palco} data-ligada={videoDoOutro ? "sim" : "nao"}>
                  {/* Sem som no vídeo: o áudio da outra pessoa toca no container abaixo. */}
                  <video ref={videoRemoto} className={styles.remoto} autoPlay playsInline muted aria-label="Vídeo da outra pessoa" />
                  <div ref={audioRemoto} hidden />
                  {!videoDoOutro && (
                    <p className={styles.aguardando}>
                      {!naSala
                        ? "Toque em Entrar na sala para começar."
                        : outroPresente
                          ? "A outra pessoa está sem câmera."
                          : "Esperando a outra pessoa entrar."}
                    </p>
                  )}
                  <video
                    ref={videoLocal}
                    className={cx(styles.local, !camera && styles.oculto)}
                    autoPlay
                    playsInline
                    muted
                    aria-label="Seu vídeo"
                  />
                </div>

                {erroSala !== null && <Status tipo="erro">{ERROS_SALA[erroSala]}</Status>}
                {pausadaPelaAba && (
                  <Status tipo="info">Câmera e microfone pararam quando a aba ficou oculta.</Status>
                )}
                {naSala && (
                  <p className={styles.indicador} role="status">
                    <span className={styles.ponto} data-ligado={camera || microfone ? "sim" : "nao"} />
                    {camera || microfone
                      ? `Transmitindo: ${[camera && "câmera", microfone && "microfone"].filter(Boolean).join(" e ")}`
                      : "Câmera e microfone desligados"}
                  </p>
                )}

                <div className={styles.controles}>
                  {!naSala ? (
                    <>
                      <p className={styles.texto}>Ao entrar, sua câmera e seu microfone ligam. Nada é gravado.</p>
                      <Botao icone="camera" onClick={() => void entrarNaSala()} disabled={ocupado}>
                        Entrar na sala
                      </Botao>
                    </>
                  ) : (
                    <div className={styles.acoes}>
                      {pausadaPelaAba ? (
                        <Botao icone="camera" onClick={() => void religar()}>
                          Ligar câmera e microfone de novo
                        </Botao>
                      ) : (
                        <>
                          <Botao icone="camera" secundario aria-pressed={camera} onClick={() => void alternarCamera()}>
                            {camera ? "Desligar câmera" : "Ligar câmera"}
                          </Botao>
                          <Botao icone="gravar" secundario aria-pressed={microfone} onClick={() => void alternarMicrofone()}>
                            {microfone ? "Desligar microfone" : "Ligar microfone"}
                          </Botao>
                        </>
                      )}
                      <Botao icone="sair" secundario onClick={sair}>
                        Sair da sala
                      </Botao>
                      {anfitriao && (
                        <Botao icone="desligar" onClick={() => void encerrar()} disabled={ocupado}>
                          Encerrar para todos
                        </Botao>
                      )}
                    </div>
                  )}
                </div>
              </section>
            )}

            {!encerrada && estadoSala === "na_sala" && (
              <PainelLegendas legendas={legendas} enviarLegenda={enviarLegenda} trackLocal={trackLocal} />
            )}
          </>
        )}
      </div>
    </AppLayout>
  );
}
