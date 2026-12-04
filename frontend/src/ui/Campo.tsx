import { useId, useState, type InputHTMLAttributes, type ReactNode } from "react";

import styles from "./Formulario.module.css";
import { Icone } from "./icons";

interface CampoProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "id" | "className"> {
  rotulo: string;
  erro?: string | null;
  dica?: ReactNode;
}

/**
 * Campo com rótulo sempre visível; o erro fica ligado ao campo (aria-describedby).
 * Campo de senha ganha o botão Mostrar senha (aria-pressed), que só troca o tipo do campo: o valor
 * nunca sai do campo nem é guardado.
 */
export function Campo({ rotulo, erro = null, dica, type, ...input }: CampoProps) {
  const id = useId();
  const idErro = `${id}-erro`;
  const idDica = `${id}-dica`;
  const [mostrar, setMostrar] = useState(false);
  const senha = type === "password";
  const descritores = [dica ? idDica : null, erro ? idErro : null].filter(Boolean).join(" ") || undefined;
  const campo = (
    <input
      id={id}
      className={styles.entrada}
      type={senha && mostrar ? "text" : type}
      aria-invalid={erro ? true : undefined}
      aria-describedby={descritores}
      {...input}
    />
  );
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
      {senha ? (
        <div className={styles.comBotao}>
          {campo}
          <button
            type="button"
            className={styles.revelar}
            aria-controls={id}
            aria-pressed={mostrar}
            // O nome contém o texto visível (WCAG 2.5.3): "Mostrar" → "Mostrar senha".
            aria-label={mostrar ? "Ocultar senha" : "Mostrar senha"}
            onClick={() => {
              setMostrar((atual) => !atual);
            }}
          >
            <Icone nome={mostrar ? "olhoFechado" : "olho"} />
            <span>{mostrar ? "Ocultar" : "Mostrar"}</span>
          </button>
        </div>
      ) : (
        campo
      )}
      {erro ? (
        <span id={idErro} className={styles.erro}>
          <Icone nome="alerta" />
          {erro}
        </span>
      ) : null}
    </div>
  );
}
