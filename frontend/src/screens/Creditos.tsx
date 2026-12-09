import { Layout } from "../ui/Layout";
import { LinkExterno } from "../ui/LinkExterno";
import styles from "../ui/Texto.module.css";
import { TERMOS_VLIBRAS } from "./Termos";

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
    nome: "MediaPipe (Google)",
    licenca: "Apache-2.0",
    fonte: "https://github.com/google-ai-edge/mediapipe",
    detalhe: "@mediapipe/tasks-vision 1.2.3 e os modelos de mãos, corpo e rosto: os pontos que a câmera vê, no seu aparelho.",
  },
  {
    nome: "MINDS-Libras (Almeida, Rezende, Almeida, Toffolo e Guimarães)",
    licenca: "CC BY 4.0",
    fonte: "https://doi.org/10.5281/zenodo.2667329",
    detalhe: "Vídeos de sinais usados no treino do reconhecimento. Usamos os pontos extraídos deles, não os vídeos.",
  },
  {
    nome: "dataset-libras do IFCE Campus Aracati (Castro, Siebra, Oliveira e Amaral)",
    licenca: "CC BY 4.0",
    fonte: "https://github.com/jmsousa07/dataset-libras",
    detalhe: "Vídeos de sinais usados no treino do reconhecimento, commit 9275f10e. Usamos os pontos extraídos deles.",
  },
  {
    nome: "LiveKit (cliente JavaScript)",
    licenca: "Apache-2.0",
    fonte: "https://github.com/livekit/client-sdk-js",
    detalhe: "livekit-client 2.25.0: a chamada de vídeo.",
  },
  {
    nome: "Piper (Open Home Foundation)",
    licenca: "GPL-3.0-or-later",
    fonte: "https://github.com/OHF-Voice/piper1-gpl",
    detalhe: "piper-tts 1.8.0: a voz da frase, sintetizada no servidor.",
  },
  {
    nome: "Voz pt_BR-faber-medium (piper-voices)",
    licenca: "CC0 (dados da voz), CC BY 4.0 (Hi-Fi TTS) e MIT (repositório)",
    fonte: "https://huggingface.co/rhasspy/piper-voices",
    detalhe: "A voz em português que lê a frase. Ajustada a partir de um modelo treinado com o Hi-Fi TTS.",
  },
  {
    nome: "Agno",
    licenca: "Apache-2.0",
    fonte: "https://github.com/agno-agi/agno",
    detalhe: "agno 3.2.1: o agente do assistente do guia de sinais, no servidor.",
  },
  {
    nome: "Llama Prompt Guard 2 86M (Meta). Built with Llama",
    licenca: "Llama 4 Community License",
    fonte: "https://huggingface.co/meta-llama/Llama-Prompt-Guard-2-86M",
    detalhe:
      "Detecta tentativas de manipular o assistente, no nosso servidor. Llama 4 is licensed under the Llama 4 Community License, Copyright © Meta Platforms, Inc. All Rights Reserved.",
  },
  {
    nome: "segno (Lars Heuer)",
    licenca: "BSD-3-Clause",
    fonte: "https://github.com/heuer/segno",
    detalhe: "Os QR codes da verificação em duas etapas e do convite da chamada, gerados no servidor.",
  },
  {
    nome: "SecLists (Daniel Miessler e colaboradores)",
    licenca: "MIT",
    fonte: "https://github.com/danielmiessler/SecLists",
    detalhe: "Lista de senhas comuns que o cadastro recusa, commit c205c36a. Fica só no servidor.",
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
        <p>
          O avatar e os sinais do VLibras seguem também os{" "}
          <LinkExterno href={TERMOS_VLIBRAS}>Termos de Uso do VLibras</LinkExterno>, que não autorizam a tradução
          automática em aulas, audiências, atos oficiais e produções audiovisuais.
        </p>
      </div>
    </Layout>
  );
}
