import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router";

import { ROTAS } from "../routes";
import { Status } from "../ui/Status";
import { useSessao } from "./Sessao";

/** Só mostra a tela com sessão ativa; senão, vai para Entrar com o destino de volta. */
export function RotaProtegida({ children }: { children: ReactNode }) {
  const { estado } = useSessao();
  const location = useLocation();
  if (estado === "carregando") {
    return <Status tipo="carregando">Carregando</Status>;
  }
  if (estado === "anonimo") {
    return <Navigate to={`${ROTAS.entrar}?next=${encodeURIComponent(location.pathname)}`} replace />;
  }
  return children;
}
