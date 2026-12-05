import { ViewTransition, type ReactNode } from "react";
import { NavLink } from "react-router";

import { ROTAS } from "../routes";
import { useSessao } from "../sessao/Sessao";
import styles from "./AppLayout.module.css";
import { cx } from "./cx";
import { Icone, type NomeIcone } from "./icons";
import { SeloSinalume } from "./Marca";

/**
 * Casca das telas de quem entrou (docs/architecture.md): trilho à esquerda no desktop, abas
 * embaixo no celular. Só aparecem as telas que existem: nada de link para tela que ainda não foi feita.
 */
const ITENS: readonly { rota: string; nome: string; icone: NomeIcone }[] = [
  { rota: ROTAS.falar, nome: "Falar", icone: "gravar" },
  { rota: ROTAS.sinalizar, nome: "Sinalizar", icone: "sinalizando" },
  { rota: ROTAS.chamada, nome: "Chamada", icone: "camera" },
  { rota: ROTAS.seguranca, nome: "Segurança", icone: "escudo" },
  { rota: ROTAS.sobre, nome: "Sobre", icone: "info" },
];

interface AppLayoutProps {
  /** Título da tela, visível no topo do conteúdo. */
  titulo: string;
  children: ReactNode;
}

export function AppLayout({ titulo, children }: AppLayoutProps) {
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
              <li key={item.rota}>
                <NavLink to={item.rota} className={cx(styles.item)}>
                  <Icone nome={item.icone} />
                  <span>{item.nome}</span>
                </NavLink>
              </li>
            ))}
          </ul>
          <button type="button" className={styles.sair} onClick={() => void sairDaConta()}>
            <Icone nome="sair" />
            <span>Sair</span>
          </button>
        </nav>
      </ViewTransition>
      <main id="conteudo" tabIndex={-1} className={styles.conteudo}>
        <ViewTransition enter="entrar-tela" exit="sair-tela" default="none">
          <div>
            <h1 className={styles.titulo}>{titulo}</h1>
            {children}
          </div>
        </ViewTransition>
      </main>
    </div>
  );
}
