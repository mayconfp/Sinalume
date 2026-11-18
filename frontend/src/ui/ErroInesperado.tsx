import { Component, type ReactNode } from "react";

import { Icone } from "./icons";
import styles from "./Texto.module.css";

interface Props {
  children: ReactNode;
}

interface State {
  falhou: boolean;
}

/** Erro inesperado na interface: mensagem genérica, sem stack nem dados, e um jeito de recomeçar. */
export class ErroInesperado extends Component<Props, State> {
  override state: State = { falhou: false };

  static getDerivedStateFromError(): State {
    return { falhou: true };
  }

  override render() {
    if (!this.state.falhou) return this.props.children;
    return (
      <main id="conteudo" className={styles.texto}>
        <h1 className={styles.titulo}>Algo deu errado</h1>
        <p className={styles.aviso} role="alert">
          <Icone nome="alerta" />
          <span>A tela parou de funcionar. Recarregue a página para continuar.</span>
        </p>
        <button
          type="button"
          onClick={() => {
            window.location.reload();
          }}
        >
          Recarregar
        </button>
      </main>
    );
  }
}
