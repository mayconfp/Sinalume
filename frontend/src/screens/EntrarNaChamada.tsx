/**
 * Abre o link do convite (`/chamada/entrar#convite=<token>`). O token sai do endereço na hora e fica só
 * em memória (chamada/convitePendente.ts). Sem sessão, vai para Entrar e volta aqui depois do login;
 * com sessão, aceita o convite e leva para a chamada.
 */
import { useEffect, useRef, useState } from "react";
import { Navigate, useNavigate } from "react-router";

import { aceitarConvite } from "../api/chamada";
import { mensagemDeErro } from "../api/mensagens";
import { lerConviteDoEndereco, pegarConvite, temConvite } from "../chamada/convitePendente";
import { ROTAS } from "../routes";
import { useSessao } from "../sessao/Sessao";
import { Layout } from "../ui/Layout";
import { Status } from "../ui/Status";
import texto from "../ui/Texto.module.css";

const SEM_CONVITE = "Este link de convite não está completo. Abra de novo o link que você recebeu.";

export function EntrarNaChamada() {
  const { estado } = useSessao();
  const navigate = useNavigate();
  // Lido no primeiro render, antes de qualquer redirecionamento (o fragmento some do endereço).
  const [chegouConvite] = useState(() => {
    lerConviteDoEndereco();
    return temConvite();
  });
  // Um aceite só, mesmo com o efeito rodando duas vezes (StrictMode): o convite é de uso único.
  const aceite = useRef<Promise<string> | null>(null);
  const [erro, setErro] = useState<string | null>(null);

  useEffect(() => {
    if (estado !== "logado" || !chegouConvite) return;
    if (aceite.current === null) {
      const token = pegarConvite();
      if (token === null) return;
      aceite.current = aceitarConvite(token);
    }
    let ativo = true;
    aceite.current
      .then((id) => {
        if (ativo) void navigate(`${ROTAS.chamada}?c=${id}`, { replace: true });
      })
      .catch((error: unknown) => {
        if (ativo) setErro(mensagemDeErro(error, "chamada"));
      });
    return () => {
      ativo = false;
    };
  }, [estado, chegouConvite, navigate]);

  if (!chegouConvite) {
    return (
      <Layout estreito>
        <h1 className={texto.titulo}>Entrar na chamada</h1>
        <Status tipo="erro">{SEM_CONVITE}</Status>
      </Layout>
    );
  }

  if (estado === "anonimo") {
    return <Navigate to={`${ROTAS.entrar}?next=${encodeURIComponent(ROTAS.entrarNaChamada)}`} replace />;
  }

  return (
    <Layout estreito>
      <h1 className={texto.titulo}>Entrar na chamada</h1>
      {erro === null ? <Status tipo="carregando">Entrando na chamada</Status> : <Status tipo="erro">{erro}</Status>}
    </Layout>
  );
}
