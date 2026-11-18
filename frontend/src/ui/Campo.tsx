import { useId, type InputHTMLAttributes, type ReactNode } from "react";

import styles from "./Formulario.module.css";
import { Icone } from "./icons";

interface CampoProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "id" | "className"> {
  rotulo: string;
  erro?: string | null;
  dica?: ReactNode;
}

/** Campo com rótulo sempre visível; o erro fica ligado ao campo (aria-describedby). */
export function Campo({ rotulo, erro = null, dica, ...input }: CampoProps) {
  const id = useId();
  const idErro = `${id}-erro`;
  const idDica = `${id}-dica`;
  const descritores = [dica ? idDica : null, erro ? idErro : null].filter(Boolean).join(" ") || undefined;
  return (
    <div className={styles.campo}>
      <label className={styles.rotulo} htmlFor={id}>
        {rotulo}
      </label>
      {dica ? (
        <span id={idDica} className={styles.dica}>
          {dica}
        </span>
      ) : null}
      <input id={id} className={styles.entrada} aria-invalid={erro ? true : undefined} aria-describedby={descritores} {...input} />
      {erro ? (
        <span id={idErro} className={styles.erro}>
          <Icone nome="alerta" />
          {erro}
        </span>
      ) : null}
    </div>
  );
}
