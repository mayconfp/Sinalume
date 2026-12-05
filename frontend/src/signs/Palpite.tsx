import styles from "./Palpite.module.css";

/**
 * Palpite durante o sinal (docs/machine-learning.md): provisório, trocado pelo resultado quando as mãos
 * param. Fica só nesta tela: não entra na frase nem vai para a outra pessoa na chamada. Sempre texto.
 */
export function Palpite({ sinal }: { sinal: string | null }) {
  if (sinal === null) return null;
  return (
    <p className={styles.palpite}>
      <span className={styles.pilula}>{sinal}?</span>
      <span>palpite enquanto você sinaliza</span>
    </p>
  );
}
