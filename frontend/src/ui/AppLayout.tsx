import { ViewTransition, type ReactNode } from "react";
import { NavLink } from "react-router";

import { ROTAS } from "../routes";
import { useSessao } from "../sessao/Sessao";
import styles from "./AppLayout.module.css";
import { cx } from "./cx";
import { Icone, type NomeIcone } from "./icons";
import { SeloSinalume } from "./Marca";

/**
 * Casca das telas de quem entrou (docs/architecture.md): abas embaixo no celular em pé, trilho
 * fino só com ícones no tablet e no celular deitado, trilho com nomes no computador. Só aparecem as telas que existem: nada de link para tela que ainda não foi feita.
 */
const ITENS: readonly { rota: string; nome: string; icone: NomeIcone; soComEspaco?: boolean }[] = [
  { rota: ROTAS.conversa, nome: "Conversa", icone: "traduzindo" },
  { rota: ROTAS.falar, nome: "Falar", icone: "gravar" },
  { rota: ROTAS.sinalizar, nome: "Sinalizar", icone: "sinalizando" },
  { rota: ROTAS.chamada, nome: "Chamada", icone: "camera" },
  { rota: ROTAS.conta, nome: "Conta", icone: "escudo" },
  // No celular em pé não cabe: Sobre fica na tela Conta.
  { rota: ROTAS.sobre, nome: "Sobre", icone: "info", soComEspaco: true },
];

interface AppLayoutProps {
  /** Título da tela, visível no topo do conteúdo. */
  titulo: string;
  /** Só para o leitor de tela (na sala da chamada, a altura vai para o vídeo). */
  tituloOculto?: boolean;
  children: ReactNode;
}

export function AppLayout({ titulo, tituloOculto = false, children }: AppLayoutProps) {
  const { sairDaConta } = useSessao();
  return (
    <div className={styles.app}>
      <a className="pular-para-conteudo" href="#conteudo">
        Pular para o conteúdo
      </a>
      {/* Mesmo nome nas duas telas: na troca, o menu fica parado e só o conteúdo anima. */}
      <ViewTransition name="trilho">
        <nav className={styles.trilho} aria-label="Principal">
          <span className={styles.marca}>
            <SeloSinalume tamanho={36} />
            <span className={styles.nome}>Sinalume</span>
          </span>
          <ul className={styles.itens}>
            {ITENS.map((item) => (
              <li key={item.rota} className={cx(item.soComEspaco && styles.comEspaco)}>
                <NavLink to={item.rota} className={cx(styles.item)}>
                  <Icone nome={item.icone} />
                  <span className={styles.rotulo}>{item.nome}</span>
                </NavLink>
              </li>
            ))}
          </ul>
          {/* No celular em pé, Sair fica na tela Conta (as abas só cabem com cinco itens). */}
          <button type="button" className={cx(styles.sair, styles.comEspaco)} onClick={() => void sairDaConta()}>
            <Icone nome="sair" />
            <span className={styles.rotulo}>Sair</span>
          </button>
        </nav>
      </ViewTransition>
      <main id="conteudo" tabIndex={-1} className={styles.conteudo}>
        <ViewTransition enter="entrar-tela" exit="sair-tela" default="none">
          <div>
            <h1 className={cx(styles.titulo, tituloOculto && "visualmente-oculto")}>{titulo}</h1>
            {children}
          </div>
        </ViewTransition>
      </main>
    </div>
  );
}
