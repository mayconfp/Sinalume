import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";

import { confirmarEmail } from "../api/auth";
import { mensagemDeErro } from "../api/mensagens";
import { ROTAS } from "../routes";
import { Layout } from "../ui/Layout";
import { Status } from "../ui/Status";
import texto from "../ui/Texto.module.css";

const TOKEN = /^[A-Za-z0-9_-]{16,128}$/;

/** Lê o token do # e tira da URL na hora (não fica no histórico nem vai em Referer). */
export function tomarToken(): string | null {
  const hash = window.location.hash;
  if (hash) window.history.replaceState(null, "", window.location.pathname);
  const valor = new URLSearchParams(hash.slice(1)).get("token");
  return valor !== null && TOKEN.test(valor) ? valor : null;
}

type Estado = { tipo: "confirmando" } | { tipo: "confirmado" } | { tipo: "erro"; mensagem: string };

export function VerificarEmail() {
  // O token é lido uma vez só: o StrictMode roda os efeitos duas vezes no dev, e um segundo POST
  // de um token de uso único mostraria um erro falso.
  const token = useRef<string | null | undefined>(undefined);
  const enviado = useRef(false);
  const [estado, setEstado] = useState<Estado>({ tipo: "confirmando" });

  useEffect(() => {
    token.current ??= tomarToken();
    if (enviado.current) return;
    enviado.current = true;
    if (token.current === null) {
      setEstado({ tipo: "erro", mensagem: "Este link está incompleto. Abra de novo o link do e-mail." });
      return;
    }
    confirmarEmail(token.current).then(
      () => {
        setEstado({ tipo: "confirmado" });
      },
      (error: unknown) => {
        setEstado({ tipo: "erro", mensagem: mensagemDeErro(error, "verificar") });
      },
    );
  }, []);

  return (
    <Layout variante="conta">
      <h1 className={texto.titulo}>Confirmar e-mail</h1>
      {estado.tipo === "confirmando" ? <Status tipo="carregando">Confirmando o seu e-mail</Status> : null}
      {estado.tipo === "confirmado" ? (
        <>
          <Status tipo="sucesso">E-mail confirmado.</Status>
          <p>
            <Link to={ROTAS.entrar}>Entrar</Link>
          </p>
        </>
      ) : null}
      {estado.tipo === "erro" ? (
        <>
          <Status tipo="erro">{estado.mensagem}</Status>
          <p>
            <Link to={ROTAS.entrar}>Ir para Entrar</Link>
          </p>
        </>
      ) : null}
    </Layout>
  );
}
