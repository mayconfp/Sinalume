import type { ButtonHTMLAttributes, ReactNode } from "react";

import { cx } from "./cx";
import styles from "./Formulario.module.css";
import { Icone, type NomeIcone } from "./icons";

interface BotaoProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, "className"> {
  icone?: NomeIcone;
  secundario?: boolean;
  children: ReactNode;
}

/** Botão sempre com texto (e ícone quando houver). */
export function Botao({ icone, secundario = false, children, type = "button", ...props }: BotaoProps) {
  return (
    <button type={type} className={cx(styles.botao, secundario && styles.secundario)} {...props}>
      {icone ? <Icone nome={icone} /> : null}
      <span>{children}</span>
    </button>
  );
}
