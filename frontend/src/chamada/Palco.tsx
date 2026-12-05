/**
 * O palco da sala (docs/architecture.md): o vídeo da outra pessoa inteiro, nunca cortado;
 * o próprio vídeo num canto (um toque leva para o canto seguinte); as 2 últimas legendas por cima; o lume
 * em quem tem a vez; estados com texto; e a barra de controles, sempre visível.
 */
import { useState, type RefObject } from "react";

import { cx } from "../ui/cx";
import { Icone, type NomeIcone } from "../ui/icons";
import styles from "./Palco.module.css";
import type { ItemLegenda, Vez } from "./useSala";

/** Cantos no sentido horário, começando no de cima à direita (embaixo ficam as legendas e a barra). */
const CANTOS = ["superior-direito", "inferior-direito", "inferior-esquerdo", "superior-esquerdo"] as const;
const NOMES_CANTOS: Record<(typeof CANTOS)[number], string> = {
  "superior-direito": "em cima, à direita",
  "inferior-direito": "embaixo, à direita",
  "inferior-esquerdo": "embaixo, à esquerda",
  "superior-esquerdo": "em cima, à esquerda",
};

interface PalcoProps {
  videoRemoto: RefObject<HTMLVideoElement | null>;
  audioRemoto: RefObject<HTMLDivElement | null>;
  videoLocal: RefObject<HTMLVideoElement | null>;
  conectando: boolean;
  outroPresente: boolean;
  videoDoOutro: boolean;
  camera: boolean;
  microfone: boolean;
  vez: Vez;
  conexaoFraca: boolean;
  reconectando: boolean;
  legendas: readonly ItemLegenda[];
  ocupado: boolean;
  onCamera: () => void;
  onMicrofone: () => void;
  onLegendas: () => void;
  onSair: () => void;
  /** Só quem criou a chamada encerra para todos. */
  onEncerrar?: (() => void) | undefined;
}

export function Palco({
  videoRemoto,
  audioRemoto,
  videoLocal,
  conectando,
  outroPresente,
  videoDoOutro,
  camera,
  microfone,
  vez,
  conexaoFraca,
  reconectando,
  legendas,
  ocupado,
  onCamera,
  onMicrofone,
  onLegendas,
  onSair,
  onEncerrar,
}: PalcoProps) {
  const [canto, setCanto] = useState(0);
  const cantoAtual = CANTOS[canto % CANTOS.length] ?? "superior-direito";
  const ultimas = legendas.slice(-2);
  const transmitindo = [camera && "câmera", microfone && "microfone"].filter(Boolean).join(" e ");

  let aguardando = "Esperando a outra pessoa entrar.";
  if (conectando) aguardando = "Conectando à sala.";
  else if (outroPresente) aguardando = "A outra pessoa está sem câmera.";

  return (
    <div className={styles.palco} data-vez={vez === "outro" ? "sim" : "nao"}>
      {/* Sem som no vídeo: o áudio da outra pessoa toca no container abaixo. */}
      <video
        ref={videoRemoto}
        className={styles.remoto}
        data-ligada={videoDoOutro ? "sim" : "nao"}
        autoPlay
        playsInline
        muted
        aria-label="Vídeo da outra pessoa"
      />
      <div ref={audioRemoto} hidden />
      {!videoDoOutro && <p className={styles.aguardando}>{aguardando}</p>}

      <div className={styles.avisos}>
        <p className={styles.aviso} role="status">
          <span className={styles.ponto} data-ligado={transmitindo ? "sim" : "nao"} />
          {transmitindo ? `Transmitindo: ${transmitindo}` : "Câmera e microfone desligados"}
        </p>
        {reconectando && (
          <p className={styles.aviso} role="status" data-tipo="atencao">
            Reconectando
          </p>
        )}
        {conexaoFraca && !reconectando && (
          <p className={styles.aviso} role="status" data-tipo="atencao">
            Conexão fraca: o vídeo pode travar
          </p>
        )}
      </div>

      <button
        type="button"
        className={styles.local}
        data-canto={cantoAtual}
        data-vez={vez === "voce" ? "sim" : "nao"}
        hidden={!camera}
        aria-label={`Seu vídeo, ${NOMES_CANTOS[cantoAtual]}. Toque para mudar de canto`}
        onClick={() => {
          setCanto((atual) => (atual + 1) % CANTOS.length);
        }}
      >
        <video ref={videoLocal} className={styles.localVideo} autoPlay playsInline muted aria-hidden="true" />
      </button>

      {/* As 2 últimas legendas, para quem está olhando o vídeo. A lista do painel é a que o leitor de
          tela anuncia (aria-live); aqui fica fora da árvore de acessibilidade para não ler duas vezes. */}
      {ultimas.length > 0 && (
        <ol className={styles.legendas} aria-hidden="true">
          {ultimas.map((item) => (
            <li key={item.id} className={styles.legenda} data-de={item.de}>
              <span className={styles.quem}>{item.de === "voce" ? "Você" : "Outra pessoa"}</span>
              <span className={styles.texto}>{item.texto}</span>
            </li>
          ))}
        </ol>
      )}

      <div className={styles.barra}>
        <Controle icone="camera" rotulo="Câmera" ligado={camera} onClick={onCamera} />
        <Controle icone="gravar" rotulo="Microfone" ligado={microfone} onClick={onMicrofone} />
        <button type="button" className={cx(styles.controle, styles.soEmPe)} onClick={onLegendas}>
          <Icone nome="traduzindo" />
          <span>Legendas</span>
        </button>
        <button type="button" className={styles.controle} aria-label="Sair da sala" onClick={onSair}>
          <Icone nome="sair" />
          <span>Sair</span>
        </button>
        {onEncerrar && (
          <button
            type="button"
            className={styles.controle}
            data-tipo="encerrar"
            aria-label="Encerrar para todos"
            disabled={ocupado}
            onClick={onEncerrar}
          >
            <Icone nome="desligar" />
            <span>Encerrar</span>
          </button>
        )}
      </div>
    </div>
  );
}

function Controle({ icone, rotulo, ligado, onClick }: { icone: NomeIcone; rotulo: string; ligado: boolean; onClick: () => void }) {
  return (
    <button type="button" className={styles.controle} aria-pressed={ligado} data-ligado={ligado ? "sim" : "nao"} onClick={onClick}>
      <Icone nome={icone} />
      <span>{rotulo}</span>
    </button>
  );
}
