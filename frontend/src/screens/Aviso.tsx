import { Link } from "react-router";

import { ROTAS } from "../routes";
import { Icone } from "../ui/icons";
import { Layout } from "../ui/Layout";
import styles from "../ui/Texto.module.css";

interface AvisoProps {
  titulo: string;
  mensagem: string;
}

/** Telas que ainda não existem (esqueci a senha, redefinir senha) e a página não encontrada. */
export function Aviso({ titulo, mensagem }: AvisoProps) {
  return (
    <Layout estreito>
      <h1 className={styles.titulo}>{titulo}</h1>
      <p className={styles.aviso}>
        <Icone nome="info" />
        <span>{mensagem}</span>
      </p>
      <p>
        <Link to={ROTAS.entrar}>Ir para Entrar</Link>
      </p>
    </Layout>
  );
}
