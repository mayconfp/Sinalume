import { Link } from "react-router";

import { ROTAS } from "../routes";
import styles from "./LinkSinais.module.css";
import { Icone } from "./icons";

/** Atalho para o guia "Sinais que eu reconheço", nas telas que usam a câmera. Texto fixo. */
export function LinkSinais() {
  return (
    <p className={styles.atalho}>
      <Icone nome="sinalizando" />
      <Link to={ROTAS.sinais}>Quais sinais posso fazer?</Link>
    </p>
  );
}
