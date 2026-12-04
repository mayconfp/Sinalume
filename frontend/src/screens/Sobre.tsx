import type { ReactNode } from "react";
import { Link } from "react-router";

import { ROTAS } from "../routes";
import { useSessao } from "../sessao/Sessao";
import { AppLayout } from "../ui/AppLayout";
import { Layout } from "../ui/Layout";
import styles from "./Sobre.module.css";

/**
 * Sobre: a ideia do Sinalume, o que já funciona, a privacidade em poucas linhas e os links para os
 * termos e os créditos (que saíram das telas Falar e Sinalizar para elas rolarem menos no celular).
 */
export function Sobre() {
  const { estado } = useSessao();
  const conteudo = <ConteudoSobre />;
  if (estado === "logado") return <AppLayout titulo="Sobre o Sinalume">{conteudo}</AppLayout>;
  return (
    <Layout estreito>
      <h1 className={styles.titulo}>Sobre o Sinalume</h1>
      {conteudo}
    </Layout>
  );
}

function Bloco({ titulo, children }: { titulo: string; children: ReactNode }) {
  return (
    <section className={styles.bloco}>
      <h2 className={styles.subtitulo}>{titulo}</h2>
      {children}
    </section>
  );
}

function ConteudoSobre() {
  return (
    <div className={styles.sobre}>
      <p className={styles.abertura}>
        O Sinalume ajuda pessoas surdas e pessoas ouvintes a conversar, cada uma na sua língua: a Libras e o
        português.
      </p>

      <Bloco titulo="O que já dá para fazer">
        <dl className={styles.lista}>
          <dt>Falar</dt>
          <dd>Você fala em português, o Sinalume transcreve e um avatar mostra a frase em Libras.</dd>
          <dt>Sinalizar</dt>
          <dd>A câmera acompanha os seus sinais em Libras e mostra cada sinal reconhecido como texto.</dd>
        </dl>
      </Bloco>

      <Bloco titulo="O que vem a seguir">
        <dl className={styles.lista}>
          <dt>Tradução em frases</dt>
          <dd>Os sinais reconhecidos viram uma frase em português, para quem não sabe Libras.</dd>
          <dt>Conversa</dt>
          <dd>As duas pessoas no mesmo aparelho, cada uma do seu lado da tela.</dd>
          <dt>Chamada de vídeo</dt>
          <dd>A mesma conversa, com as duas pessoas em lugares diferentes.</dd>
        </dl>
      </Bloco>

      <Bloco titulo="Sua privacidade">
        <ul className={styles.pontos}>
          <li>O áudio é transcrito e descartado. Nada da conversa fica gravado.</li>
          <li>A imagem da câmera fica no seu aparelho. Só números das mãos, do corpo e da expressão facial vão ao servidor, que não guarda nada.</li>
          <li>Nada da conversa fica no seu navegador.</li>
        </ul>
      </Bloco>

      <nav className={styles.links} aria-label="Documentos">
        <Link to={ROTAS.termos}>Termos de uso</Link>
        <Link to={ROTAS.creditos}>Créditos e licenças</Link>
      </nav>
      <p className={styles.credito}>Sinais do VLibras (LAViD/UFPB), licença GPL-3.0.</p>
    </div>
  );
}
