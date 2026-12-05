/**
 * Marca do Sinalume: a mão aberta (um sinal) com três raios de luz (lume), num selo Anil, o mesmo
 * gesto da moldura do palco do avatar. Sem orelha, onda sonora ou balão de fala.
 */
import { cx } from "./cx";
import styles from "./Marca.module.css";

interface MarcaProps {
  grande?: boolean;
}

export function SeloSinalume({ tamanho = 44 }: { tamanho?: number }) {
  return (
    <svg className={styles.selo} viewBox="0 0 48 48" width={tamanho} height={tamanho} aria-hidden="true" focusable="false">
      <rect width="48" height="48" rx="12" fill="var(--anil)" />
      <g stroke="var(--lume)" strokeWidth="2.6" strokeLinecap="round">
        <path d="M15.5 10.5 13 7" />
        <path d="M24 8.5V4.5" />
        <path d="M32.5 10.5 35 7" />
      </g>
      <path
        d={MAO}
        fill="var(--papel)"
        stroke="var(--papel)"
        strokeWidth="1.2"
        strokeLinejoin="round"
      />
    </svg>
  );
}

/** A mão do selo, em 48 x 48. */
const MAO =
  "M17.5 40c-3.2-3.4-4.8-7.4-4.8-11.8v-4.4a2.1 2.1 0 0 1 4.2 0v3.7V16.6a2.1 2.1 0 0 1 4.2 0v8.6V14.1a2.1 2.1 0 0 1 4.2 0v11.1-9a2.1 2.1 0 0 1 4.2 0v13.4c0 5.6-3.6 10.4-9 10.4h-3Z";

/**
 * Ilustração das telas de conta (docs/architecture.md): duas mãos abertas, uma de frente para a
 * outra (as duas línguas), e o lume entre elas. SVG estático e decorativo, desenhado aqui.
 */
export function MaosConversa() {
  return (
    <svg className={styles.maos} viewBox="0 0 160 96" aria-hidden="true" focusable="false">
      <g stroke="var(--lume)" strokeWidth="2.4" strokeLinecap="round">
        <path d="M70 24 66 17" />
        <path d="M80 21V12" />
        <path d="M90 24 94 17" />
      </g>
      <circle cx="80" cy="48" r="12" fill="none" stroke="var(--lume)" strokeWidth="1.6" opacity="0.55" />
      <circle cx="80" cy="48" r="5" fill="var(--lume)" />
      <g transform="translate(6 6) scale(1.75)">
        <path d={MAO} fill="var(--papel)" stroke="var(--papel)" strokeWidth="1.2" strokeLinejoin="round" />
      </g>
      <g transform="translate(154 6) scale(-1.75 1.75)">
        <path d={MAO} fill="var(--turquesa-luz)" stroke="var(--turquesa-luz)" strokeWidth="1.2" strokeLinejoin="round" />
      </g>
    </svg>
  );
}

export function Marca({ grande = false }: MarcaProps) {
  return (
    <span className={cx(styles.marca, grande && styles.grande)}>
      <SeloSinalume tamanho={grande ? 64 : 44} />
      <span className={styles.nome}>Sinalume</span>
    </span>
  );
}
