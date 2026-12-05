/**
 * Camarim: antes de entrar na sala (docs/architecture.md). A pessoa escolhe com o que
 * entra e, se quiser, vê a própria câmera antes. A prévia só liga pelo toque e nunca pede o microfone.
 */
import { Botao } from "../ui/Botao";
import type { RefObject } from "react";

import { Icone, type NomeIcone } from "../ui/icons";
import { Status } from "../ui/Status";
import styles from "./Camarim.module.css";
import type { ErroPrevia } from "./usePrevia";

const ERROS_PREVIA = {
  permissao: "Câmera bloqueada. Libere no cadeado ao lado do endereço e toque em Ver minha câmera de novo.",
  sem_suporte: "Este navegador não mostra a câmera. Use um navegador atualizado.",
} as const;

interface CamarimProps {
  videoPrevia: RefObject<HTMLVideoElement | null>;
  previaLigada: boolean;
  erroPrevia: ErroPrevia;
  onLigarPrevia: () => void;
  onDesligarPrevia: () => void;
  comCamera: boolean;
  comMicrofone: boolean;
  ocupado: boolean;
  onCamera: () => void;
  onMicrofone: () => void;
  onEntrar: () => void;
}

export function Camarim({
  videoPrevia,
  previaLigada,
  erroPrevia,
  onLigarPrevia,
  onDesligarPrevia,
  comCamera,
  comMicrofone,
  ocupado,
  onCamera,
  onMicrofone,
  onEntrar,
}: CamarimProps) {
  return (
    <section className={styles.camarim} aria-labelledby="titulo-camarim">
      <div className={styles.previa}>
        <video
          ref={videoPrevia}
          className={styles.video}
          hidden={!previaLigada}
          autoPlay
          playsInline
          muted
          aria-label="Prévia da sua câmera"
        />
        {previaLigada ? (
          <>
            <p className={styles.aviso} role="status">
              <span className={styles.ponto} />
              Prévia da câmera ligada
            </p>
            <button type="button" className={styles.desligarPrevia} onClick={onDesligarPrevia}>
              Desligar prévia
            </button>
          </>
        ) : (
          <div className={styles.vazia}>
            <Icone nome="camera" />
            <p>{comCamera ? "Veja como você aparece antes de entrar." : "Você vai entrar com a câmera desligada."}</p>
            {comCamera && (
              <Botao icone="olho" secundario onClick={onLigarPrevia}>
                Ver minha câmera
              </Botao>
            )}
          </div>
        )}
      </div>

      <div className={styles.lado}>
        <h2 id="titulo-camarim" className={styles.titulo}>
          Pronto para entrar?
        </h2>
        <p className={styles.texto}>Escolha com o que você entra. Nada da chamada é gravado.</p>
        {erroPrevia !== null && <Status tipo="erro">{ERROS_PREVIA[erroPrevia]}</Status>}
        <div className={styles.escolhas}>
          <Escolha icone="camera" rotulo="Entrar com câmera" ligada={comCamera} estados={["Ligada", "Desligada"]} onClick={onCamera} />
          <Escolha
            icone="gravar"
            rotulo="Entrar com microfone"
            ligada={comMicrofone}
            estados={["Ligado", "Desligado"]}
            onClick={onMicrofone}
          />
        </div>
        <Botao icone="camera" onClick={onEntrar} disabled={ocupado}>
          Entrar na sala
        </Botao>
      </div>
    </section>
  );
}

interface EscolhaProps {
  icone: NomeIcone;
  rotulo: string;
  ligada: boolean;
  /** O texto do estado, concordando com o nome: ["Ligada", "Desligada"] ou ["Ligado", "Desligado"]. */
  estados: readonly [string, string];
  onClick: () => void;
}

function Escolha({ icone, rotulo, ligada, estados, onClick }: EscolhaProps) {
  return (
    <button type="button" className={styles.escolha} aria-pressed={ligada} onClick={onClick}>
      <Icone nome={icone} />
      <span className={styles.rotulo}>{rotulo}</span>
      {/* O estado já vem do aria-pressed; o texto é para quem vê. */}
      <span className={styles.estado} aria-hidden="true">
        {ligada ? estados[0] : estados[1]}
      </span>
    </button>
  );
}
