/**
 * Legendas da chamada (docs/architecture.md): a fala vira texto (Whisper) e os sinais viram glosa e
 * frase (classificador + LLM), mandados ao outro lado pelo canal de dados da sala. A gravação e o
 * reconhecimento usam uma cópia do microfone e da câmera da chamada. Tudo é mostrado como texto e fica
 * só em memória.
 */
import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError } from "../api/client";
import { mensagemDeErro } from "../api/mensagens";
import { montarFrase, tokensParaFrase } from "../api/traducao";
import { transcrever } from "../api/voz";
import { MAX_SEGUNDOS, useGravador, type ErroGravador } from "../gravacao/useGravador";
import { Palpite } from "../signs/Palpite";
import { EscolhaServidor } from "../signs/Servidor";
import { useSinais, type ErroCamera } from "../signs/useSinais";
import { AvisoTraducao } from "../ui/AvisoTraducao";
import { Botao } from "../ui/Botao";
import { Status } from "../ui/Status";
import styles from "./PainelLegendas.module.css";
import type { ItemLegenda } from "./useSala";
import type { Legenda } from "../api/legenda";

const ERROS_FALA: Record<ErroGravador, string> = {
  microfone_bloqueado: "Microfone bloqueado. Libere o microfone e tente de novo.",
  sem_microfone: "Ligue o microfone da chamada para legendar sua fala.",
  sem_suporte: "Este navegador não grava áudio. Use um navegador atualizado.",
  interrompida: "A legenda parou porque a aba ficou oculta ou o microfone desligou.",
  curta: "Fala curta demais. Toque em Legendar minha fala, fale e depois toque em Enviar legenda.",
};

const ERROS_SINAIS: Record<ErroCamera, string> = {
  camera_bloqueada: "Câmera bloqueada. Libere a câmera e tente de novo.",
  sem_camera: "Ligue a câmera da chamada para reconhecer seus sinais.",
  sem_suporte: "Este navegador não reconhece sinais. Use um navegador atualizado.",
  interrompida: "O reconhecimento parou porque a aba ficou oculta ou a câmera desligou.",
  modelo: "Não foi possível carregar o reconhecimento de sinais. Recarregue a página e tente de novo.",
  classificar: mensagemDeErro(null),
};

const ROTULOS: Record<Legenda["tipo"], string> = {
  fala: "Fala",
  sinal: "Sinal",
  frase: "Frase",
  glosa: "Sinais",
};

interface Props {
  legendas: ItemLegenda[];
  enviarLegenda: (tipo: Legenda["tipo"], texto: string) => Promise<boolean>;
  trackLocal: (fonte: "camera" | "microfone") => MediaStreamTrack | undefined;
}

export function PainelLegendas({ legendas, enviarLegenda, trackLocal }: Props) {
  const [aviso, setAviso] = useState<string | null>(null);
  const [transcrevendo, setTranscrevendo] = useState(false);
  const [montando, setMontando] = useState(false);
  const envioFala = useRef<AbortController | null>(null);

  const avisarSeFalhou = useCallback((ok: boolean) => {
    if (!ok) setAviso("Não foi possível enviar a legenda. Confira a conexão.");
  }, []);

  const aoTerminarFala = useCallback(
    (audio: Blob) => {
      envioFala.current?.abort();
      const controle = new AbortController();
      envioFala.current = controle;
      setTranscrevendo(true);
      setAviso(null);
      transcrever(audio, controle.signal).then(
        (resultado) => {
          setTranscrevendo(false);
          if (resultado.texto.trim() === "") setAviso("Não deu para entender a fala. Tente de novo.");
          else void enviarLegenda("fala", resultado.texto).then(avisarSeFalhou);
        },
        (error: unknown) => {
          if (controle.signal.aborted) return;
          setTranscrevendo(false);
          setAviso(mensagemDeErro(error, "falar"));
        },
      );
    },
    [avisarSeFalhou, enviarLegenda],
  );

  const gravador = useGravador(aoTerminarFala);
  const {
    video: videoSinais,
    tela: telaSinais,
    estado: estadoSinais,
    erro: erroSinais,
    aviso: avisoSinais,
    ignorado,
    palpite,
    ultimo,
    sinais: reconhecidos,
    usarServidor,
    setUsarServidor,
    limpar,
    ligar: ligarSinais,
    desligar: desligarSinais,
  } = useSinais();

  // Cada sinal reconhecido vai na hora para o outro lado.
  useEffect(() => {
    const sinal = ultimo?.sinal;
    if (sinal) void enviarLegenda("sinal", sinal).then(avisarSeFalhou);
  }, [ultimo, enviarLegenda, avisarSeFalhou]);

  useEffect(
    () => () => {
      envioFala.current?.abort();
    },
    [],
  );

  const tokens = tokensParaFrase(reconhecidos);

  async function montar() {
    if (montando || tokens.length === 0) return;
    setMontando(true);
    setAviso(null);
    try {
      const resposta = await montarFrase(tokens);
      avisarSeFalhou(await enviarLegenda("frase", resposta.frase));
    } catch (error) {
      // Se o LLM falhar, vai a glosa: nunca uma frase inventada.
      const limite = error instanceof ApiError && error.code === "muitas_tentativas";
      setAviso(limite ? "Limite de frases atingido por agora. Foram enviados os sinais." : "Não deu para montar a frase. Foram enviados os sinais.");
      avisarSeFalhou(await enviarLegenda("glosa", tokens.join(" ")));
    } finally {
      setMontando(false);
      limpar();
    }
  }

  const gravando = gravador.estado === "gravando";
  const reconhecendo = estadoSinais !== "desligada";

  return (
    <section className={styles.painel} aria-labelledby="titulo-legendas">
      {/* Recebe o foco pelo atalho Legendas da barra (no celular, o painel fica embaixo do palco). */}
      <h2 id="titulo-legendas" className={styles.titulo} tabIndex={-1}>
        Legendas
      </h2>

      <ol className={styles.lista} aria-live="polite" aria-label="Legendas da conversa">
        {legendas.length === 0 && <li className={styles.vazio}>As legendas dos dois lados aparecem aqui.</li>}
        {legendas.map((item) => (
          <li key={item.id} className={styles.item} data-de={item.de} data-tipo={item.tipo}>
            <span className={styles.quem}>
              {item.de === "voce" ? "Você" : "Outra pessoa"} · {ROTULOS[item.tipo]}
            </span>
            <span className={styles.texto}>{item.texto}</span>
          </li>
        ))}
      </ol>
      <AvisoTraducao curto />

      {aviso !== null && <Status tipo="info">{aviso}</Status>}
      {gravador.erro !== null && <Status tipo="erro">{ERROS_FALA[gravador.erro]}</Status>}
      {erroSinais !== null && <Status tipo="erro">{ERROS_SINAIS[erroSinais]}</Status>}
      {/* Só aqui: o palpite nunca vai para a outra pessoa (só o sinal final vira legenda). */}
      {reconhecendo && <Palpite sinal={palpite} />}
      {reconhecendo && avisoSinais === "lenta" && (
        <Status tipo="erro">
          {ignorado
            ? "Sinal ignorado: o aparelho está lento para reconhecer."
            : "Aparelho lento agora: reconhecimento pausado."}
        </Status>
      )}
      {gravando && (
        <p className={styles.gravando} role="status">
          Legendando sua fala: {gravador.segundos} s de {MAX_SEGUNDOS} s
        </p>
      )}
      {transcrevendo && <Status tipo="carregando">Transcrevendo</Status>}

      <div className={styles.acoes}>
        <Botao
          icone={gravando ? "parar" : "gravar"}
          secundario={!gravando}
          disabled={transcrevendo || gravador.estado === "pedindo"}
          onClick={() => {
            if (gravando) gravador.parar();
            else void gravador.iniciar(trackLocal("microfone") ?? trackAusente());
          }}
        >
          {gravando ? "Enviar legenda" : "Legendar minha fala"}
        </Botao>
        <Botao
          icone="sinalizando"
          secundario
          aria-pressed={reconhecendo}
          onClick={() => {
            if (reconhecendo) desligarSinais();
            else void ligarSinais(trackLocal("camera") ?? trackAusente());
          }}
        >
          {reconhecendo ? "Parar de reconhecer" : "Reconhecer meus sinais"}
        </Botao>
        {reconhecendo && (
          <Botao icone="traduzindo" onClick={() => void montar()} disabled={montando || tokens.length === 0}>
            Montar frase
          </Botao>
        )}
      </div>

      {/* O reconhecimento roda sobre a cópia da câmera da chamada; a prévia mostra o que ele vê. */}
      <div className={styles.previa} hidden={!reconhecendo}>
        <video ref={videoSinais} className={styles.video} muted playsInline aria-label="Imagem usada no reconhecimento" />
        <canvas ref={telaSinais} className={styles.pontos} aria-hidden="true" />
        {estadoSinais === "carregando" && <p className={styles.carregando}>Carregando o reconhecimento</p>}
      </div>
      <EscolhaServidor usar={usarServidor} mudar={setUsarServidor} />
    </section>
  );
}

/**
 * Sem a câmera ou o microfone da chamada (desligados), nada de pedir outro: uma track "encerrada"
 * faz o hook avisar para ligar o da chamada.
 */
function trackAusente(): MediaStreamTrack {
  return { kind: "", readyState: "ended" } as unknown as MediaStreamTrack;
}
