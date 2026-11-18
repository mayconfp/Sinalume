import { Layout } from "../ui/Layout";
import { LinkExterno } from "../ui/LinkExterno";
import styles from "../ui/Texto.module.css";

const CREDITOS = [
  {
    nome: "Sinais do avatar (VLibras, LAViD/UFPB)",
    licenca: "GPL-3.0",
    fonte: "https://gitlab.lavid.ufpb.br/vlibras-public/vlibras-dictionary/vlibras-dictionary-sources",
    detalhe: "Bundles 2018.3.1, commit f8ddb378. Os sinais são usados sem modificação.",
  },
  {
    nome: "VLibras Player (LAViD/UFPB)",
    licenca: "LGPL-3.0",
    fonte: "https://github.com/spbgovbr-vlibras/vlibras-player-webjs",
    detalhe: "Build do player, commit 5389767f, sem modificação.",
  },
  {
    nome: "vlibras-translator (LAViD/UFPB)",
    licenca: "LGPL-3.0",
    fonte: "https://github.com/spbgovbr-vlibras/vlibras-translator-text-core",
    detalhe: "Tradução do português para glosa.",
  },
  {
    nome: "faster-whisper (SYSTRAN) e Whisper (OpenAI)",
    licenca: "MIT",
    fonte: "https://github.com/SYSTRAN/faster-whisper",
    detalhe: "Transcrição da fala.",
  },
  {
    nome: "spaCy e pt_core_news_md (Explosion)",
    licenca: "MIT e CC BY-SA 4.0",
    fonte: "https://spacy.io/",
    detalhe: "Análise das frases para o tempo verbal.",
  },
  {
    nome: "Atkinson Hyperlegible Next (Braille Institute)",
    licenca: "OFL-1.1",
    fonte: "https://www.brailleinstitute.org/freefont/",
    detalhe: "Fonte do aplicativo.",
  },
] as const;

export function Creditos() {
  return (
    <Layout estreito>
      <h1 className={styles.titulo}>Créditos e licenças</h1>
      <div className={styles.texto}>
        <p>O Sinalume usa estes projetos abertos. Cada um mantém a sua licença.</p>
        <ul>
          {CREDITOS.map((item) => (
            <li key={item.nome}>
              <strong>{item.nome}</strong>. Licença {item.licenca}. {item.detalhe}{" "}
              <LinkExterno href={item.fonte}>Ver a fonte</LinkExterno>
            </li>
          ))}
        </ul>
      </div>
    </Layout>
  );
}
