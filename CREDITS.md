# Créditos e licenças

O Sinalume usa projetos abertos de outras pessoas e instituições. Cada um mantém a sua licença.
Esta é a lista completa, com a fonte e a versão fixada de cada material. A licença do próprio
Sinalume ainda não foi definida (ver a seção "Licença" do [README](README.md)).

## Material de terceiros

| Projeto | Uso no Sinalume | Licença | Fonte e versão fixada |
| --- | --- | --- | --- |
| Sinais do avatar do [VLibras](https://www.vlibras.gov.br/) (bundles 2018.3.1, WEBGL/BR), LAViD/UFPB | Animações que o avatar sinaliza, sem modificação | GPL-3.0 | [vlibras-dictionary-sources](https://gitlab.lavid.ufpb.br/vlibras-public/vlibras-dictionary/vlibras-dictionary-sources), commit `f8ddb378` |
| [VLibras Player](https://github.com/spbgovbr-vlibras/vlibras-player-webjs), LAViD/UFPB | Avatar que sinaliza (build Unity, sem modificação) | LGPL-3.0 | commit `5389767f` |
| [vlibras-translator](https://github.com/spbgovbr-vlibras/vlibras-translator-text-core), LAViD/UFPB | Texto em português → glosa | LGPL-3.0 | versão 1.3.3, publicada no TestPyPI |
| Modelo neural do vlibras-translator, LAViD/UFPB | Glosa no modo neural (opcional, desligado por padrão) | A confirmar com o LAViD (não localizada no repositório) | `translator-models`, tag `v1.3.4`, commit `2c6cfa59` |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper), SYSTRAN | Transcrição de voz | MIT | versão 1.2.1 |
| [Whisper](https://github.com/openai/whisper), OpenAI, large-v3-turbo convertido em [faster-whisper-large-v3-turbo](https://huggingface.co/mobiuslabsgmbh/faster-whisper-large-v3-turbo) | Modelo de transcrição | MIT | revisão `0a363e91` |
| [spaCy](https://spacy.io/) e [pt_core_news_md](https://huggingface.co/spacy/pt_core_news_md), Explosion | Análise das frases (tempo verbal) | MIT (spaCy) e CC BY-SA 4.0 (modelo) | spaCy 3.8.18 e pt_core_news_md 3.8.0 |
| [Atkinson Hyperlegible Next](https://www.brailleinstitute.org/freefont/), Braille Institute | Fonte do app | OFL-1.1 | pacote `@fontsource-variable/atkinson-hyperlegible-next` 5.3.0 |
| [Piper](https://github.com/OHF-Voice/piper1-gpl), Open Home Foundation | Voz da frase (síntese no servidor; não é distribuído) | GPL-3.0-or-later | `piper-tts` 1.8.0 |
| Voz [pt_BR-faber-medium](https://huggingface.co/rhasspy/piper-voices/tree/main/pt/pt_BR/faber/medium) do [piper-voices](https://huggingface.co/rhasspy/piper-voices) | Voz em português da frase montada | Dados da voz CC0; ajustada a partir de um modelo treinado com o [Hi-Fi TTS](https://www.openslr.org/109/) (CC BY 4.0); repositório MIT | revisão `0e65c26a`; conferida por SHA-256 em `backend/src/ml/checksums/piper-pt_BR-faber-medium.sha256` |
| [segno](https://github.com/heuer/segno), Lars Heuer | Matriz dos QR codes da verificação em duas etapas e do convite da chamada (gerada no servidor; o app desenha em SVG) | BSD-3-Clause | versão 1.6.6 |
| [MediaPipe](https://github.com/google-ai-edge/mediapipe), Google | Pontos das mãos, do corpo e do rosto, no navegador (`@mediapipe/tasks-vision` e os modelos `hand_landmarker`, `pose_landmarker_lite` e `face_landmarker`) | Apache-2.0 | `@mediapipe/tasks-vision` 1.2.3; modelos conferidos por SHA-256 em `backend/src/ml/checksums/mediapipe-tasks.sha256` |
| [LiveKit](https://github.com/livekit/client-sdk-js) (cliente JavaScript) | Chamada de vídeo | Apache-2.0 | `livekit-client` 2.25.0 |
| [Agno](https://github.com/agno-agi/agno) | Agente do assistente do guia de sinais (ferramentas, guardrails e saída estruturada), só no servidor | Apache-2.0 | `agno` 3.2.1 |
| [OpenAI Python](https://github.com/openai/openai-python) | Cliente do modelo usado pelo Agno no assistente, só no servidor | Apache-2.0 | `openai` 3.59.0 |
| [Llama Prompt Guard 2 86M](https://huggingface.co/meta-llama/Llama-Prompt-Guard-2-86M), Meta. **Built with Llama** | Classificador de prompt injection do assistente, convertido para ONNX e rodando só no servidor (não é distribuído) | Llama 4 Community License, com a [Acceptable Use Policy](https://www.llama.com/llama4/use-policy/). Llama 4 is licensed under the Llama 4 Community License, Copyright © Meta Platforms, Inc. All Rights Reserved. | revisão registrada no `exportacao.json` da exportação; conferido por SHA-256 (manifesto gerado na exportação) |
| [SecLists](https://github.com/danielmiessler/SecLists), Daniel Miessler e colaboradores | Lista de senhas comuns recusadas no cadastro (as 10.000 mais frequentes com 12 ou mais caracteres, derivadas de `xato-net-10-million-passwords-1000000.txt`). Fica só no servidor | MIT | commit `c205c36a` |

## Datasets de treino

Usados só no treino do classificador de sinais (`training/`, fora da API). Os vídeos não entram no
repositório nem no app; usamos os landmarks que extraímos deles (mãos, corpo e os 52 blendshapes do
rosto, sem a malha nem a imagem do rosto), o que é uma alteração do material original.

| Dataset | Autores | Licença | Fonte e versão fixada |
| --- | --- | --- | --- |
| MINDS-Libras (vídeos RGB: 20 sinais, 12 sinalizadores) | Sílvia G. M. Almeida, Tamires M. Rezende, Gabriela T. B. Almeida, Andreia C. R. Toffolo e Frederico G. Guimarães | CC BY 4.0 | [Zenodo 2667329](https://zenodo.org/records/2667329), DOI [10.5281/zenodo.2667329](https://doi.org/10.5281/zenodo.2667329); md5 de cada zip em `training/checksums/minds-rgb.md5` |
| dataset-libras do IFCE Campus Aracati (10 sinais, 3 ângulos; vídeos de 9 sinalizadores publicados, o artigo cita 10) | J. M. de Sousa Castro, A. H. de C. Siebra, P. A. G. de Oliveira e D. S. do Amaral | CC BY 4.0 | [github.com/jmsousa07/dataset-libras](https://github.com/jmsousa07/dataset-libras), commit `9275f10e`, só os vídeos originais; hashes em `training/checksums/ifce-videos.sha1` |
| LIBRAS-EQT-UECE, 4ª versão (vídeos RGB; usados só os 44 sinais isolados, 5 informantes) | J. Moraes, E. Moreira, I. Uchoa, A. Nascimento, I. Ferreira, C. Dias, M. Chagas, I. Santos, M. Cavalcante, P. Maia, I. Santos e T. Araujo | **CC BY-NC 4.0 (uso não comercial)** | [Zenodo 21398895](https://zenodo.org/records/21398895), DOI [10.5281/zenodo.21398895](https://doi.org/10.5281/zenodo.21398895), só o `Libras-EQT-UECE (RGB).zip`; md5 em `training/checksums/eqt-uece-v4.md5` |

Citações:
- ALMEIDA, S. G. M. et al. *MINDS-Libras Dataset*. Zenodo, 2019. DOI 10.5281/zenodo.2667329. A
  versão RGB-D do mesmo dataset ([Zenodo 4322983](https://zenodo.org/records/4322983)) não é usada.
- SOUSA CASTRO, J. M. de; SIEBRA, A. H. de C.; OLIVEIRA, P. A. G. de; AMARAL, D. S. do.
  *Desenvolvimento de um dataset de sinais em Libras para machine learning*. XV CONNEPI, IFCE, 2026.
  Disponível em: https://github.com/jmsousa07/dataset-libras.
- MORAES, J. et al. *LIBRAS-EQT-UECE*. Zenodo, 2026. DOI 10.5281/zenodo.21398895. O LICENSE.txt pede
  a citação da publicação correspondente em trabalho acadêmico, mas o registro não diz qual é; cita-se o
  dataset até ela ser identificada.

**Aviso de uso não comercial (LIBRAS-EQT-UECE).** O EQT entra só no perfil de treino `gratuito`. Os
pesos treinados com ele são material adaptado de uma fonte CC BY-NC 4.0:
- só podem ser usados de forma não comercial;
- levam o aviso no `modelo.json`;
- não são publicados sem a análise da licença.

O perfil `cc-by` (só MINDS-Libras e IFCE) não tem essa restrição. As versões anteriores do EQT eram
CC BY 4.0, mas a usada é a 4ª, com a CC BY-NC 4.0.

A cópia do MINDS-Libras no Hugging Face (`ibmectech/minds-libras-raw`) não declara licença e **não**
é a que usamos. No dataset do IFCE, os rótulos com grafias diferentes (por exemplo `Camarão` e
`Camarao`) são unificados por um mapa versionado em `training/`.

## Referências acadêmicas

| Trabalho | O que aproveitamos |
| --- | --- |
| [Projeto Libras → texto e áudio (Uniube)](https://revistas.uniube.br/index.php/retii/article/download/1971/1755/7307) | Arquitetura completa: Flutter, MediaPipe, OpenCV, TensorFlow e TTS |
| [LibrasCam (Unisanta)](https://periodicosunisanta.ojsbr.com/COB/article/download/3056/2931/9529) | Separação entre app e servidor remoto de inferência |
| [TRALP (PUC-Rio)](https://www.maxwell.vrac.puc-rio.br/27393/27393.PDF) | Tradução bidirecional e silhueta na câmera para enquadrar quem sinaliza |
| [Aprendizado de máquina para sinais em Libras (IFS Lagarto)](https://sol.sbc.org.br/index.php/erbase/article/download/39317/39089) | Comparação de RNN, Random Forest e XGBoost sobre landmarks do MediaPipe |
| [Alfabeto manual com ML leve (SBC)](https://sol.sbc.org.br/index.php/wperformance/article/download/43171/42937/) | Modelo leve com MediaPipe e acurácia acima de 96% |
| [Reconhecimento de sinais com DTW (PUC Minas)](https://sol.sbc.org.br/index.php/webmedia/article/download/30299/30105) | Sinais dinâmicos no MINDS-Libras; código em [libras-sign-recognition](https://github.com/IMScience-PPGINF-PucMinas/libras-sign-recognition) |
| [Protótipo web com CNN (SBC/ENIAC)](https://sol.sbc.org.br/index.php/eniac/article/download/38855/38628) | Integração de modelo treinado com uma página web |
| [Contexto e cenário de aplicação (Leonardo Maioli)](https://leonardomaioli.github.io/computer_vision_2025/etapa1-CA/contexto-cenario-aplicacao.pdf) | Desafios reais (iluminação, fundo, ângulo, velocidade) como checklist de testes |

## Onde isso aparece no app
A tela `/creditos` lista o material que vai para o navegador ou que o app usa em cada conversa, inclusive
a lista de senhas do SecLists e os datasets do modelo de sinais em uso (o perfil `cc-by`: MINDS-Libras e
IFCE). O modelo neural do tradutor não aparece lá porque fica desligado por padrão.
