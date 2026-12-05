import styles from "./Servidor.module.css";

/**
 * Extração no servidor quando o aparelho está lento (docs/balanceamento.md). Sem pedido a cada vez:
 * a pessoa já autorizou a câmera, o aviso fica junto do botão e a escolha vale só nesta tela (memória).
 * Sem selo sobre a câmera: o aviso fixo abaixo dela já diz o que acontece.
 */

export function EscolhaServidor({ usar, mudar }: { usar: boolean; mudar: (usar: boolean) => void }) {
  return (
    <div className={styles.escolha}>
      <label className={styles.chave}>
        <input
          type="checkbox"
          checked={usar}
          onChange={(evento) => {
            mudar(evento.currentTarget.checked);
          }}
        />
        <span>Usar o servidor quando o aparelho estiver lento</span>
      </label>
      <p className={styles.nota}>
        Se o aparelho não der conta, a imagem da câmera é processada no nosso servidor só na memória: nada é gravado,
        e cada quadro é descartado na hora.
      </p>
    </div>
  );
}
