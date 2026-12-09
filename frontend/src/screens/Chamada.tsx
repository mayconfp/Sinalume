/**
 * Videochamada com convite (docs/architecture.md). Quem cria a
 * chamada gera um link (com QR) e manda por fora; a outra pessoa abre, entra na conta e cai aqui.
 * - Camarim: a pessoa escolhe com o que entra e pode ver a própria câmera antes (só pelo toque).
 * - Sala: o palco escuro com o vídeo da outra pessoa inteiro, as legendas e a barra de controles.
 * Câmera e microfone da sala só ligam pelo toque em "Entrar na sala". Nada é gravado; o link e o token
 * da sala ficam só no estado desta tela.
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
import { Camarim } from "../chamada/Camarim";
import { PainelLegendas } from "../chamada/PainelLegendas";
import { Palco } from "../chamada/Palco";
import { usePrevia } from "../chamada/usePrevia";
import { useSala, type ErroSala } from "../chamada/useSala";
import { ROTAS } from "../routes";
import { AppLayout } from "../ui/AppLayout";
import { Botao } from "../ui/Botao";
import { LinkSinais } from "../ui/LinkSinais";
import { QrCode } from "../ui/QrCode";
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
  const [comCamera, setComCamera] = useState(true);
  const [comMicrofone, setComMicrofone] = useState(true);
  const previa = usePrevia();
  const sala = useSala();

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
      sala.sair();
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
    // A prévia para antes: a sala pede a própria câmera.
    previa.desligar();
    try {
      const acesso = await tokenDaSala(atual.id);
      await sala.entrar(acesso, { camera: comCamera, microfone: comMicrofone });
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
      sala.sair();
      setConvite(null);
    } catch (error) {
      setErro(mensagemDeErro(error, "chamada"));
    } finally {
      setOcupado(false);
    }
  }

  function alternarComCamera() {
    if (comCamera) previa.desligar();
    setComCamera(!comCamera);
  }

  /** No celular o painel fica embaixo do palco: o atalho leva o foco (e a rolagem) até ele. */
  function irParaLegendas() {
    document.getElementById("titulo-legendas")?.focus();
  }

  const naSala = sala.estado === "na_sala" || sala.estado === "conectando";
  // Encerrada por quem criou enquanto a pessoa estava na sala: o LiveKit avisa (ROOM_DELETED).
  const encerrada = atual?.ended === true || sala.estado === "encerrada";
  const anfitriao = atual?.role === "host";
  const podeConvidar = anfitriao && !encerrada && !atual.has_guest && !sala.outroPresente;
  const podeCompartilhar = typeof navigator.share === "function";

  return (
    <AppLayout titulo="Chamada" tituloOculto={naSala}>
      <div className={styles.chamada} data-modo={naSala ? "sala" : "fora"}>
        {erro !== null && <Status tipo="erro">{erro}</Status>}
        {sala.erro !== null && <Status tipo="erro">{ERROS_SALA[sala.erro]}</Status>}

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
            <LinkSinais />
          </section>
        )}

        {!carregando && atual !== null && encerrada && (
          <section className={styles.inicio} aria-labelledby="titulo-fim">
            <h2 id="titulo-fim" className={styles.subtitulo}>
              Chamada encerrada
            </h2>
            {sala.estado === "encerrada" && <p className={styles.texto}>Quem criou a chamada encerrou.</p>}
            <Botao icone="camera" onClick={() => void novaChamada()} disabled={ocupado}>
              Nova chamada
            </Botao>
          </section>
        )}

        {!carregando && atual !== null && !encerrada && !naSala && (
          <Camarim
            videoPrevia={previa.video}
            previaLigada={previa.ligada}
            erroPrevia={previa.erro}
            onLigarPrevia={() => void previa.ligar()}
            onDesligarPrevia={previa.desligar}
            comCamera={comCamera}
            comMicrofone={comMicrofone}
            ocupado={ocupado}
            onCamera={alternarComCamera}
            onMicrofone={() => {
              setComMicrofone(!comMicrofone);
            }}
            onEntrar={() => void entrarNaSala()}
          />
        )}

        {!carregando && atual !== null && !encerrada && naSala && (
          <section className={styles.sala} aria-labelledby="titulo-sala">
            <h2 id="titulo-sala" className="visualmente-oculto">
              Sala
            </h2>
            <div className={styles.areaPalco}>
              <Palco
                videoRemoto={sala.videoRemoto}
                audioRemoto={sala.audioRemoto}
                videoLocal={sala.videoLocal}
                conectando={sala.estado === "conectando"}
                outroPresente={sala.outroPresente}
                videoDoOutro={sala.videoDoOutro}
                camera={sala.camera}
                microfone={sala.microfone}
                vez={sala.vez}
                conexaoFraca={sala.conexaoFraca}
                reconectando={sala.reconectando}
                legendas={sala.legendas}
                ocupado={ocupado}
                onCamera={() => void sala.alternarCamera()}
                onMicrofone={() => void sala.alternarMicrofone()}
                onLegendas={irParaLegendas}
                onSair={sala.sair}
                onEncerrar={anfitriao ? () => void encerrar() : undefined}
              />
            </div>
            {sala.pausadaPelaAba && (
              <div className={styles.religar}>
                <Status tipo="info">Câmera e microfone pararam quando a aba ficou oculta.</Status>
                <Botao icone="camera" onClick={() => void sala.religar()}>
                  Ligar câmera e microfone de novo
                </Botao>
              </div>
            )}
          </section>
        )}

        {(podeConvidar || (naSala && !encerrada)) && (
          <div className={styles.lateral}>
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
                  <div className={styles.conviteCorpo}>
                    <div className={styles.qr}>
                      <QrCode matriz={convite.qr} rotulo="QR code com o link do convite" />
                    </div>
                    <div className={styles.conviteLink}>
                      <p className={styles.texto}>
                        A pessoa aponta a câmera do celular para o QR, ou você manda o link. Vale 15 minutos e
                        serve para uma pessoa só.
                      </p>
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
                    </div>
                  </div>
                )}
              </section>
            )}

            {sala.estado === "na_sala" && (
              <PainelLegendas legendas={sala.legendas} enviarLegenda={sala.enviarLegenda} trackLocal={sala.trackLocal} />
            )}
          </div>
        )}
      </div>
    </AppLayout>
  );
}
