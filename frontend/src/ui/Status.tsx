import type { ReactNode } from "react";

import { cx } from "./cx";
import { Icone, type NomeIcone } from "./icons";
import styles from "./Status.module.css";

type Tipo = "info" | "carregando" | "erro" | "sucesso";

const ICONES: Record<Tipo, NomeIcone> = {
  info: "info",
  carregando: "carregando",
  erro: "alerta",
  sucesso: "feito",
};

/** Estado sempre com ícone e texto (nunca só cor, nunca só som). Erros viram alerta. */
export function Status({ tipo, children }: { tipo: Tipo; children: ReactNode }) {
  return (
    <p
      className={cx(styles.status, tipo === "erro" && styles.erro, tipo === "sucesso" && styles.sucesso, tipo === "carregando" && styles.carregando)}
      role={tipo === "erro" ? "alert" : "status"}
    >
      <Icone nome={ICONES[tipo]} />
      <span>{children}</span>
    </p>
  );
}
