import type { ReactNode } from "react";

import { cx } from "./cx";
import styles from "./Layout.module.css";
import { Marca, MaosConversa, SeloSinalume } from "./Marca";

interface LayoutProps {
  children: ReactNode;
  /** Ações no topo, à direita. */
  acoes?: ReactNode;
  /** Coluna estreita (formulários e textos). */
  estreito?: boolean;
  /**
   * `conta`: telas de entrar e criar conta, com o painel da marca ao lado (docs/architecture.md).
   * `texto`: termos, créditos e avisos, numa coluna de leitura.
   */
  variante?: "conta" | "texto";
}

export function Layout({ children, acoes, estreito = false, variante = "texto" }: LayoutProps) {
  if (variante === "conta") {
    return (
      <div className={styles.conta}>
        <a className="pular-para-conteudo" href="#conteudo">
          Pular para o conteúdo
        </a>
        <aside className={styles.painel}>
          <span className={styles.selo}>
            <SeloSinalume tamanho={56} />
            <span className={styles.nome}>Sinalume</span>
          </span>
          <div className={styles.ilustracao}>
            <MaosConversa />
          </div>
          <div className={styles.mensagem}>
            <p className={styles.slogan}>A comunicação não tem barreiras.</p>
            <p className={styles.legenda}>Português e Libras, numa conversa só.</p>
          </div>
        </aside>
        <main id="conteudo" tabIndex={-1} className={styles.formulario}>
          <div className={styles.estreito}>{children}</div>
        </main>
      </div>
    );
  }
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
