# Balanceamento entre o aparelho e o servidor

O reconhecimento de sinais tem duas etapas, e cada uma pode rodar no aparelho ou no servidor:

1. **Extração** (MediaPipe: pontos das mãos, do corpo e do rosto), a cada quadro. É a parte pesada.
2. **Classificação** (as duas GRU e a fusão), uma vez por sinal. É leve no computador e pesada num
   celular fraco.

O recorte do sinal e a normalização ficam sempre no aparelho. A regra é **aparelho primeiro, servidor
quando precisa**: a imagem da câmera só sai do aparelho quando ele não dá conta. A decisão, com as
alternativas, está em [adr/001](adr/001-aparelho-primeiro-servidor-de-reserva.md).

## Por que é preciso

Medida num celular Android com a GPU ligada, comparada com o notebook de desenvolvimento:

| | Celular | Notebook |
| --- | --- | --- |
| Mãos, por quadro | 203 ms | 30 ms |
| Corpo, por quadro | 107 ms | 18 ms |
| Rosto, por quadro | 261 ms | 31 ms |
| Quadros por segundo | 1,7 | 10,3 |
| Classificar um sinal | 279 ms | 36 ms |

Com 1,7 quadro por segundo, nenhum sinal era reconhecido. Muita gente não tem aparelho bom, e até um
computador bom pode estar ocupado.

## No aparelho

- O MediaPipe (`@mediapipe/tasks-vision`) roda num Web Worker dedicado, com os mesmos três `.task` do
  treino, servidos pela própria origem e conferidos por SHA-256.
- O worker tenta a **GPU** (WebGL no próprio worker) e volta para a CPU se a criação falhar ou se a GPU
  falhar 3 vezes seguidas.
  - Paridade medida em 270 quadros de 6 vídeos: mesmas mãos detectadas em 96,3% dos quadros.
  - A diferença GPU × CPU nos pontos (média 0,0047 da imagem nas mãos, 0,0033 no corpo) é menor que o
    movimento natural entre dois quadros vizinhos (0,0074 nas mãos).
  - Blendshapes: média 0,018.
- **Classificação no aparelho:** depois do login, a página baixa os pesos do classificador
  (`GET /signs/pesos`, formato binário `SGW1`, cerca de 1,7 MB), guarda só na memória e os entrega ao
  worker.
  - A GRU em TypeScript (`signs/classificador.ts`) é um porte linha a linha da versão em numpy, com
    paridade testada contra o PyTorch.
  - Medida no notebook: cerca de 24 ms por sinal.
  - Sem pesos (rota desligada, licença fora da lista, erro de rede ou arquivo recusado pelo leitor
    estrito), o worker manda o tensor normalizado para `POST /signs/classificar`.
- **Palpite durante o sinal:** com 15 ou mais quadros por segundo, a cada 250 ms o worker classifica a
  janela até aquele instante e mostra um palpite provisório (probabilidade de 0,6 ou mais). O palpite não
  vai para a outra pessoa na chamada nem entra na frase.

## No servidor: WebSocket `/signs/ao-vivo`

Quando o aparelho fica abaixo de 10 quadros por segundo, a extração passa para o servidor, se a pessoa não
desligou a opção "Usar o servidor quando o aparelho estiver lento".

**O que vai:**
- o quadro reduzido a até 640 px de lado (640 × 480), em JPEG (qualidade 0,7, ou 0,5 se passar do teto),
  pela mesma origem;
- no máximo 15 quadros por segundo, com de 3 a 8 quadros em voo, conforme a ida e volta.

**O que o servidor confere, antes de decodificar:**
- login (o mesmo do resto da API), `Origin` contra a lista do app e uma conexão por pessoa (trava no
  Redis, renovada enquanto a conexão vive);
- sessões por processo (`SIGNS_LIVE_MAX_SESSIONS`), quadros por segundo, tempo ocioso e duração máxima;
- mensagem de até 64 KB (também no `ws_max_size` do uvicorn);
- o JPEG: mágico, marcadores e dimensões declaradas, contra bomba de descompressão;
- tempo do quadro sempre crescente.

Fora disso, a conexão fecha com um código que diz à página o que fazer: renovar a sessão, tentar de novo
ou voltar ao aparelho por um tempo.

**Como processa:**
- o mesmo MediaPipe 1.2.3 do treino, com os mesmos `.task`, numa thread só da sessão;
- mãos e corpo no modo VIDEO, rosto no modo IMAGE sobre o recorte da cabeça;
- o extrator é um porte do extrator do treino (`training/src/treino/landmarks.py`), com teste de
  paridade.

**O que volta:** só os números do quadro (mãos e corpo, 52 blendshapes, 3 ângulos da cabeça e os
indicadores), conferidos pelo worker antes de usar. A página segue com o recorte, a normalização e a
classificação.

**Nada guardado:** o quadro existe só na memória da thread da sessão e nunca vai para disco, banco ou log.
O log registra só abrir e fechar a sessão, os quadros por segundo, o tempo médio por quadro e as recusas.

**JPEG × quadro cru:** 2.385 quadros de 12 vídeos do IFCE.
- JPEG com mediana de 14,8 KB e máximo de 18,1 KB.
- Mesmas mãos detectadas em 93,9% dos quadros.
- Diferença média por ponto: 0,0021 nas mãos e 0,0009 no corpo; 0,015 nos blendshapes; 0,43° nos
  ângulos da cabeça.
- Tudo abaixo da diferença GPU × CPU já aceita.

## Como decide

O balanceador (`frontend/src/signs/balanceador.ts`, puro e testado com tempos simulados) mede numa janela
de 2 s:
- o tempo de extração por quadro no aparelho e os quadros por segundo;
- o tempo de classificar;
- com o servidor em uso, a ida e volta de cada quadro e as recusas.

| Situação medida | Extração | Classificação |
| --- | --- | --- |
| 15+ quadros por segundo | aparelho | aparelho (servidor se passar de 150 ms) |
| 10 a 15 | aparelho, sem o palpite | servidor se passar de 150 ms |
| abaixo de 10 por 2 s seguidos | servidor (se a opção estiver ligada) | servidor se passar de 150 ms |
| servidor cheio ou fora do ar | aparelho, com o aviso de aparelho lento | aparelho |

- **Histerese:** a decisão não troca a cada oscilação.
- **Volta ao aparelho** quando o servidor fica lento (ida e volta acima de 400 ms) ou cheio.
- **Aquecimento:** as 5 primeiras respostas de cada conexão não contam, porque o servidor ainda está
  criando os modelos (cerca de 0,5 s).
- **Sonda:** a cada 30 s, o aparelho extrai um quadro de teste.
  - Duas sondas seguidas abaixo de 66 ms, ou 25% mais rápidas que o servidor, trazem a extração de volta.
  - O intervalo dobra a cada volta que não se sustenta, até 5 min, porque cada troca descarta o sinal em
    andamento.

O lado de cada etapa, a ida e volta, o tempo do JPEG e os quadros por segundo aparecem no painel de
diagnóstico da tela Sinalizar.

## Privacidade

- A opção "Usar o servidor quando o aparelho estiver lento" fica junto do botão da câmera, ligada por
  padrão e guardada só na memória da tela.
- O aviso fixo diz que a imagem pode ser processada no servidor só na memória, sem gravação. Desligada a
  opção, tudo fica no aparelho.
- A política de privacidade e os termos descrevem esse caminho. Em produção, o servidor precisa ficar no
  Brasil; senão, é transferência internacional (LGPD, art. 33).

## Testes

- **Balanceador:** decisões, histerese, volta ao aparelho e nunca usar o servidor com a opção desligada.
- **WebSocket:**
  - sem login, origem errada e segunda conexão;
  - mensagem grande, não-JPEG, JPEG gigante declarado e dimensões acima do limite;
  - tempo que não cresce, taxa acima do limite e servidor cheio;
  - nada do quadro no log.
- **Paridade** do extrator do backend com o do treino (fixture gerado no `training/`).
- **Ponta a ponta:** `npm run test:e2e:servidor` simula o aparelho lento e confere que o reconhecimento
  continua pelo servidor.

## Limites conhecidos

- **Fase 2 não implementada:** dividir os quadros entre o aparelho e o servidor ao mesmo tempo. O modo
  VIDEO do MediaPipe acompanha a mão de um quadro para o outro, e quadros alternados podem piorar a
  detecção; só entra com a paridade medida.
- **Medida no celular feita só por túnel de desenvolvimento.** Pelo servidor, o celular chegou a 13,6 a
  15,5 quadros por segundo.
- **Linux:** o MediaPipe 1.2.3 carrega `libEGL` e `libGLES` do sistema mesmo em CPU (`libegl1` e
  `libgles2` no CI e na futura imagem Docker).
