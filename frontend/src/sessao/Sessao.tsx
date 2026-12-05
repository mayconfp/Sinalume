/**
 * Sessão do usuário: só o necessário para as telas (estado e e-mail), em memória.
 * Nada vai para o armazenamento do navegador; os tokens ficam em cookies HttpOnly.
 */
import { createContext, use, useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { useNavigate } from "react-router";

import { sair, usuarioAtual, type Usuario } from "../api/auth";
import { readCsrfToken, setSessionExpiredListener } from "../api/client";
import { esquecerPesos } from "../api/sinais";
import { ROTAS } from "../routes";

type Estado = "carregando" | "anonimo" | "logado";

interface Sessao {
  estado: Estado;
  usuario: Usuario | null;
  /** Depois de um login bem-sucedido. */
  recarregar: () => Promise<void>;
  /** Sai: avisa o backend, limpa a memória e volta para Entrar. */
  sairDaConta: () => Promise<void>;
}

const SessaoContexto = createContext<Sessao | null>(null);

export function SessaoProvider({ children }: { children: ReactNode }) {
  const navigate = useNavigate();
  // Sem o cookie de CSRF não existe sessão: começa anônimo, sem chamar a API.
  const [estado, setEstado] = useState<Estado>(() => (readCsrfToken() === null ? "anonimo" : "carregando"));
  const [usuario, setUsuario] = useState<Usuario | null>(null);

  const recarregar = useCallback(async () => {
    try {
      setUsuario(await usuarioAtual());
      setEstado("logado");
    } catch {
      setUsuario(null);
      setEstado("anonimo");
    }
  }, []);

  // Carga inicial: o estado só muda no retorno da promessa (e nunca depois de desmontar).
  const precisaCarregar = estado === "carregando";
  useEffect(() => {
    if (!precisaCarregar) return undefined;
    let ativo = true;
    usuarioAtual().then(
      (dados) => {
        if (!ativo) return;
        setUsuario(dados);
        setEstado("logado");
      },
      () => {
        if (!ativo) return;
        setUsuario(null);
        setEstado("anonimo");
      },
    );
    return () => {
      ativo = false;
    };
  }, [precisaCarregar]);

  // Sem sessão, os pesos do classificador saem da memória da página (seção 14.1 de docs/machine-learning.md).
  useEffect(() => {
    if (estado === "anonimo") esquecerPesos();
  }, [estado]);

  useEffect(() => {
    setSessionExpiredListener(() => {
      setUsuario(null);
      setEstado("anonimo");
    });
  }, []);

  const sairDaConta = useCallback(async () => {
    try {
      await sair();
    } catch {
      // Mesmo sem resposta do servidor, a sessão local acaba.
    }
    setUsuario(null);
    setEstado("anonimo");
    await navigate(ROTAS.entrar, { replace: true });
  }, [navigate]);

  const valor = useMemo(() => ({ estado, usuario, recarregar, sairDaConta }), [estado, usuario, recarregar, sairDaConta]);
  return <SessaoContexto value={valor}>{children}</SessaoContexto>;
}

export function useSessao(): Sessao {
  const sessao = use(SessaoContexto);
  if (sessao === null) throw new Error("useSessao fora do SessaoProvider");
  return sessao;
}
