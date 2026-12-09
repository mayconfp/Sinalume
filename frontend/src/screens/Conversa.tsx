/**
 * Tela Conversa (docs/architecture.md): uma conversa presencial num aparelho só.
 * - Quem fala português toca em Gravar: a fala vira texto e o avatar sinaliza.
 * - Quem sinaliza liga a câmera: os sinais viram glosa e, com "Montar frase", uma frase em português.
 * Só uma captura por vez: ligar a câmera descarta a gravação, e gravar desliga a câmera (cada uma libera
 * as próprias tracks). A frase vinda dos sinais é lida em voz alta ("Voz da frase", ligada por padrão),
 * e a voz para ao gravar, para o microfone não ouvir o próprio aparelho. A conversa fica só no estado desta tela: nada vai para armazenamento nenhum, e ela
 * some ao sair. Tudo é renderizado como texto.
 */
import { useCallback, useRef, useState } from "react";

import { mensagemDeErro } from "../api/mensagens";
import { tokensParaFrase } from "../api/traducao";
import { vozParaGlosa } from "../api/voz";
import { ERROS_GRAVADOR, relogio } from "../gravacao/erros";
import { MAX_SEGUNDOS, useGravador } from "../gravacao/useGravador";
import { Avatar, useOrigemDoPlayer } from "../player/Avatar";
import { usePlayer } from "../player/usePlayer";
import { ERROS_CAMERA } from "../signs/erros";
import { useFrase, type ResultadoFrase } from "../signs/useFrase";
import { Palpite } from "../signs/Palpite";
import { EscolhaServidor } from "../signs/Servidor";
import { useSinais } from "../signs/useSinais";
import { useVozDaFrase } from "../signs/useVozDaFrase";
import { ChaveVoz, OuvirDeNovo } from "../signs/VozDaFrase";
import { Botao } from "../ui/Botao";
import { Icone } from "../ui/icons";
import { AppLayout } from "../ui/AppLayout";
import { AvisoTraducao } from "../ui/AvisoTraducao";
import { LinkSinais } from "../ui/LinkSinais";
import styles from "./Conversa.module.css";

/** As falas mais antigas saem da tela (e da memória) depois disso. */
export const MAX_FALAS = 50;

type FalaNova = { de: "portugues"; texto: string; glosa: string } | { de: "libras"; resultado: ResultadoFrase };
type Fala = FalaNova & { id: number };

type Estado = { tipo: "info" | "erro" | "ligada"; texto: string };

export function Conversa() {
  const playerOrigin = useOrigemDoPlayer();
  const iframe = useRef<HTMLIFrameElement | null>(null);
  const player = usePlayer(iframe, playerOrigin);
  const [falas, setFalas] = useState<Fala[]>([]);
  const proximoId = useRef(1);
  const [traduzindo, setTraduzindo] = useState(false);
  const [erroFala, setErroFala] = useState<string | null>(null);
  const [mostrarPontos, setMostrarPontos] = useState(false);
  const envio = useRef<AbortController | null>(null);
  const {
    video,
    tela,
    estado: camera,
    erro: erroCamera,
    deteccao,
    aviso,
    ignorado,
    palpite,
    sinais,
    usarServidor,
    setUsarServidor,
    ligar,
    desligar,
    limpar,
  } = useSinais();
  const { montando, montar } = useFrase();
  const voz = useVozDaFrase();
  const tokens = tokensParaFrase(sinais);

  const acrescentar = useCallback((fala: FalaNova) => {
    const id = proximoId.current++;
    setFalas((atuais) => [...atuais, { ...fala, id }].slice(-MAX_FALAS));
  }, []);

  const aoTerminar = useCallback(
    (audio: Blob) => {
      envio.current?.abort();
      const controle = new AbortController();
      envio.current = controle;
      setTraduzindo(true);
      setErroFala(null);
      vozParaGlosa(audio, controle.signal).then(
        (dados) => {
          setTraduzindo(false);
          if (dados.texto === "") {
            setErroFala("Não ouvimos fala. Fale mais perto do microfone e grave de novo.");
            return;
          }
          acrescentar({ de: "portugues", texto: dados.texto, glosa: dados.tokens.join(" ") });
          if (dados.tokens.length > 0 && !player.sinalizar(dados.tokens)) {
            setErroFala("O avatar não está disponível agora. A tradução aparece só como texto.");
          }
        },
        (error: unknown) => {
          if (controle.signal.aborted) return;
          setTraduzindo(false);
          setErroFala(mensagemDeErro(error, "falar"));
        },
      );
    },
    [acrescentar, player],
  );

  const gravador = useGravador(aoTerminar);
  const gravando = gravador.estado === "gravando";
  const cameraAtiva = camera !== "desligada";
  const cameraLigada = camera === "ligada";
  const avatarCarregando = playerOrigin !== null && !player.pronto && player.erro === null;
  const gravarBloqueado = traduzindo || gravador.estado === "pedindo" || avatarCarregando;

  function alternarGravacao() {
    if (gravando) {
      gravador.parar();
      return;
    }
    if (gravarBloqueado) return;
    if (cameraAtiva) desligar();
    voz.parar();
    void gravador.iniciar();
  }

  function alternarCamera() {
    if (cameraAtiva) {
      desligar();
      return;
    }
    gravador.descartar();
    void ligar();
  }

  async function montarFrase() {
    // No próprio toque: o navegador só libera o som depois de um gesto.
    if (voz.ligada) voz.preparar();
    const resultado = await montar(tokens);
    if (resultado === null) return;
    acrescentar({ de: "libras", resultado });
    limpar();
    if (voz.ligada && resultado.tipo === "frase") void voz.falar(resultado.texto);
  }

  let estadoFala: Estado;
  if (gravando) estadoFala = { tipo: "ligada", texto: `Gravando ${relogio(gravador.segundos)} de ${relogio(MAX_SEGUNDOS)}` };
  else if (gravador.estado === "pedindo") estadoFala = { tipo: "info", texto: "Permita o uso do microfone" };
  else if (traduzindo) estadoFala = { tipo: "info", texto: "Traduzindo" };
  else if (gravador.erro !== null) estadoFala = { tipo: "erro", texto: ERROS_GRAVADOR[gravador.erro] };
  else if (erroFala !== null) estadoFala = { tipo: "erro", texto: erroFala };
  else if (avatarCarregando) estadoFala = { tipo: "info", texto: "Carregando o avatar" };
  else if (player.tocando) estadoFala = { tipo: "info", texto: "O avatar está sinalizando" };
  else estadoFala = { tipo: "info", texto: "Toque em Gravar e fale" };

  let estadoCamera: Estado;
  if (erroCamera !== null) estadoCamera = { tipo: "erro", texto: ERROS_CAMERA[erroCamera] };
  else if (camera === "pedindo") estadoCamera = { tipo: "info", texto: "Permita o uso da câmera" };
  else if (camera === "carregando") estadoCamera = { tipo: "info", texto: "Carregando o reconhecimento" };
  else if (!cameraLigada) estadoCamera = { tipo: "info", texto: "Toque em Ligar câmera e sinalize" };
  else if (deteccao !== null && !deteccao.corpo) estadoCamera = { tipo: "erro", texto: "Afaste-se um pouco: os ombros precisam aparecer" };
  else if (deteccao !== null && !deteccao.bracos) estadoCamera = { tipo: "erro", texto: "Afaste-se: os braços precisam aparecer" };
  else if (aviso === "lenta") estadoCamera = { tipo: "erro", texto: "Aparelho lento agora: reconhecimento pausado" };
  else if (aviso === "qualidade") estadoCamera = { tipo: "erro", texto: "Pouca luz ou câmera longe. Tente de novo com mais luz." };
  else estadoCamera = { tipo: "ligada", texto: "Câmera ligada. Reconhecendo" };

  const ultimaDeLibras = falas.findLast((fala) => fala.de === "libras");
  const librasAtiva = player.tocando || (cameraLigada && deteccao?.maos === true);
  const portuguesAtivo = gravando || traduzindo;

  return (
    <AppLayout titulo="Conversa">
      <div className={styles.conversa}>
        <section className={styles.margem} data-ativa={librasAtiva ? "sim" : "nao"} aria-labelledby="lado-libras">
          <h2 id="lado-libras" className={styles.lado}>
            Libras
          </h2>
          <figure className={styles.palco}>
            {playerOrigin !== null ? (
              <Avatar iframe={iframe} origem={playerOrigin} className={styles.avatar} />
            ) : (
              <div className={styles.semAvatar}>
                <p>O avatar não está disponível agora. A tradução aparece só como texto.</p>
              </div>
            )}
            {/* Só a pessoa se vê; nenhum quadro é gravado. Do rosto, nada é desenhado. */}
            <div className={styles.camera} data-ligada={cameraAtiva ? "sim" : "nao"}>
              <video ref={video} className={styles.video} muted playsInline aria-label="Imagem da sua câmera" />
              <canvas ref={tela} className={styles.pontos} hidden={!mostrarPontos} aria-hidden="true" />
            </div>
          </figure>
          <AvisoTraducao />
          <LinkSinais />

          <div className={styles.acoes}>
            <button
              type="button"
              className={styles.captura}
              data-estado={cameraAtiva ? "ligada" : "desligada"}
              aria-disabled={camera === "pedindo" ? true : undefined}
              onClick={alternarCamera}
            >
              <Icone nome={cameraAtiva ? "parar" : "camera"} />
              <span>{cameraAtiva ? "Desligar câmera" : "Ligar câmera"}</span>
            </button>
            <EstadoCaptura estado={estadoCamera} />
          </div>
          <EscolhaServidor usar={usarServidor} mudar={setUsarServidor} />

          <h3 className={styles.rotulo}>Sinais desta frase</h3>
          {sinais.length > 0 ? (
            <ol className={styles.sinais}>
              {sinais.map((sinal, indice) => (
                // A posição faz parte da identidade: o mesmo sinal pode se repetir.
                <li key={`${String(indice)}-${sinal}`}>{sinal}</li>
              ))}
            </ol>
          ) : (
            <p className={styles.vazio}>Os sinais aparecem aqui.</p>
          )}
          <Palpite sinal={palpite} />
          {ignorado && <p className={styles.vazio}>Sinal ignorado: o aparelho está lento para reconhecer.</p>}
          <div className={styles.acoes}>
            <Botao icone="sinalizando" onClick={() => void montarFrase()} disabled={tokens.length === 0} aria-busy={montando}>
              {montando ? "Montando a frase" : "Montar frase"}
            </Botao>
            <Botao secundario onClick={limpar} disabled={sinais.length === 0}>
              Limpar sinais
            </Botao>
            <label className={styles.opcao}>
              <input
                type="checkbox"
                checked={mostrarPontos}
                onChange={(evento) => {
                  setMostrarPontos(evento.target.checked);
                }}
              />
              Mostrar pontos
            </label>
            <ChaveVoz voz={voz} className={styles.opcao} />
          </div>
        </section>

        <section className={styles.margem} data-ativa={portuguesAtivo ? "sim" : "nao"} aria-labelledby="lado-portugues">
          <h2 id="lado-portugues" className={styles.lado}>
            Português
          </h2>
          <div className={styles.acoes}>
            <button
              type="button"
              className={styles.captura}
              data-estado={gravando ? "ligada" : "desligada"}
              // aria-disabled em vez de disabled: o botão mantém o foco de quem usa teclado.
              aria-disabled={gravarBloqueado && !gravando ? true : undefined}
              onClick={alternarGravacao}
            >
              <Icone nome={gravando ? "parar" : "gravar"} />
              <span>{gravando ? "Parar" : "Gravar"}</span>
            </button>
            <EstadoCaptura estado={estadoFala} />
          </div>

          <h3 className={styles.rotulo}>A pessoa sinalizou</h3>
          {/* Sempre texto, nunca HTML (saída do LLM). */}
          <div aria-live="polite">
            {ultimaDeLibras === undefined ? (
              <p className={styles.vazio}>A frase em português aparece aqui.</p>
            ) : (
              <>
                <p className={styles.frase} data-tipo={ultimaDeLibras.resultado.tipo}>
                  {ultimaDeLibras.resultado.texto}
                </p>
                {ultimaDeLibras.resultado.tipo === "frase" && (
                  <OuvirDeNovo voz={voz} frase={ultimaDeLibras.resultado.texto} className={styles.ouvir} />
                )}
              </>
            )}
          </div>
        </section>

        <section className={`${styles.margem} ${styles.historico}`} aria-labelledby="titulo-historico">
          <h2 id="titulo-historico" className={styles.lado}>
            A conversa
          </h2>
          {falas.length === 0 ? (
            <p className={styles.vazio}>Cada fala aparece aqui, com quem disse. Nada fica guardado.</p>
          ) : (
            <>
              <ol className={styles.falas} aria-label="Falas da conversa">
                {falas.map((fala) => (
                  <li key={fala.id} className={styles.fala} data-de={fala.de}>
                    <span className={styles.quem}>{fala.de === "portugues" ? "Em português" : "Em Libras"}</span>
                    {fala.de === "portugues" ? (
                      <>
                        <span className={styles.texto}>{fala.texto}</span>
                        {fala.glosa !== "" && <span className={styles.glosa}>Sinais: {fala.glosa}</span>}
                      </>
                    ) : fala.resultado.tipo === "frase" ? (
                      <span className={styles.texto}>{fala.resultado.texto}</span>
                    ) : (
                      <>
                        <span className={styles.glosa}>{fala.resultado.aviso}</span>
                        <span className={styles.texto}>{fala.resultado.texto}</span>
                      </>
                    )}
                  </li>
                ))}
              </ol>
              <div className={styles.acoes}>
                <Botao
                  secundario
                  onClick={() => {
                    setFalas([]);
                    voz.parar();
                  }}
                >
                  Limpar conversa
                </Botao>
              </div>
            </>
          )}
        </section>
      </div>
    </AppLayout>
  );
}

function EstadoCaptura({ estado }: { estado: Estado }) {
  return (
    <p className={styles.estado} data-tipo={estado.tipo} role="status" aria-live="polite">
      {estado.tipo === "ligada" ? (
        <span className={styles.ponto} aria-hidden="true" />
      ) : (
        <Icone nome={estado.tipo === "erro" ? "alerta" : "info"} />
      )}
      <span>{estado.texto}</span>
    </p>
  );
}
