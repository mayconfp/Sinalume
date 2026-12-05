import { Link } from "react-router";

import { ROTAS } from "../routes";
import styles from "./AvisoTraducao.module.css";
import { Icone } from "./icons";

/** Âncora da seção dos Termos que explica os limites da tradução automática. */
export const ANCORA_TRADUCAO = "traducao-automatica";

/**
 * Aviso fixo onde a tradução aparece (Falar, Sinalizar, Conversa e legendas da Chamada). Os Termos do VLibras
 * (docs/referencias/vlibras-termos-2026-12-05.txt) não autorizam as traduções automáticas em atividades
 * educacionais, audiências, atos oficiais e produções audiovisuais, e orientam contratar intérpretes de Libras.
 * Sem botão de fechar: precisa estar sempre visível. Texto fixo, nada vindo do usuário.
 */
export function AvisoTraducao({ curto = false }: { curto?: boolean }) {
  return (
    <p className={styles.aviso} role="note">
      <Icone nome="info" className={styles.icone} />
      <span>
        Tradução automática: pode errar e não substitui intérprete de Libras.
        {!curto && " Em aulas, audiências, atos oficiais e vídeos publicados, use um intérprete."}{" "}
        <Link to={`${ROTAS.termos}#${ANCORA_TRADUCAO}`}>Saiba mais</Link>
      </span>
    </p>
  );
}
