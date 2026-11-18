import type { ReactNode } from "react";

import { cx } from "./cx";
import styles from "./Layout.module.css";
import { Marca } from "./Marca";

interface LayoutProps {
  children: ReactNode;
  /** Ações no topo, à direita (ex.: Sair). */
  acoes?: ReactNode;
  /** Coluna estreita (formulários e textos). */
  estreito?: boolean;
}

export function Layout({ children, acoes, estreito = false }: LayoutProps) {
  return (
    <div className={styles.pagina}>
      <a className="pular-para-conteudo" href="#conteudo">
        Pular para o conteúdo
      </a>
      <header className={styles.topo}>
        <Marca />
        {acoes}
      </header>
      <main id="conteudo" tabIndex={-1} className={cx(styles.conteudo)}>
        <div className={cx(estreito && styles.estreito)}>{children}</div>
      </main>
    </div>
  );
}
