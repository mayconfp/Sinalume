// Worker dos sinais (docs/machine-learning.md). É o único lugar com o MediaPipe e o único script com
// 'wasm-unsafe-eval' no CSP (servido pela API com CSP próprio). Recebe quadros da câmera, tira os pontos
// das mãos e do corpo, recorta a cabeça e tira os blendshapes e os ângulos, recorta o sinal no tempo e
// devolve só o resultado. A imagem, a malha do rosto e a matriz da cabeça nunca saem daqui, a não ser o
// quadro reduzido que vai ao nosso servidor quando o aparelho está lento (abaixo).
//
// Igual ao extrator v4 do treino: quadro reduzido a no máximo ALTURA_MAX de altura, mãos (2) e pose (1)
// no modo VIDEO, rosto no modo IMAGE sobre o recorte da cabeça, os mesmos .task (SHA-256 conferido antes
// de usar). O treino usou a CPU; aqui tenta primeiro a GPU (WebGL no próprio worker), que no celular é
// várias vezes mais rápida, e volta para a CPU se a GPU não estiver disponível (docs/machine-learning.md).
// O tempo de cada modelo vai junto com os pontos, para o painel de diagnóstico.
//
// Classificação no aparelho (docs/machine-learning.md): com os pesos recebidos da página e aceitos pelo
// leitor estrito, cada sinal recortado é classificado aqui, e só o resultado sai do worker. Sem pesos (ou
// com a classificação lenta no aparelho), o tensor volta para a página, que o manda ao servidor. Durante o
// sinal, a cada PALPITE_MS, um palpite provisório, só com o aparelho rápido o bastante.
//
// Balanceamento (docs/balanceamento.md): o balanceador mede o aparelho e, se ele não dá conta e a pessoa não
// desligou o uso do servidor, a extração passa para o servidor: o quadro vai reduzido, em JPEG, pelo
// WebSocket /signs/ao-vivo (mesma origem), e volta só com os números do quadro. O recorte, a normalização e
// a classificação continuam aqui. O servidor processa na memória e não guarda nada.

import { FaceLandmarker, HandLandmarker, PoseLandmarker } from "@mediapipe/tasks-vision";
import wasmLoaderPath from "@mediapipe/tasks-vision/vision_wasm_module_internal.js?url";
import wasmBinaryPath from "@mediapipe/tasks-vision/vision_wasm_module_internal.wasm?url";

import { Fechamento, montarMensagem, tamanhoParaServidor, type Extraido } from "./aoVivo";
import { Balanceador, type Lado } from "./balanceador";
import { Canal } from "./canal";
import { Classificador, lerPesos } from "./classificador";
import { C } from "./constantes";
import { blendshapes, cabeca, montarQuadro, recorteCabeca } from "./extrator";
import { lerParaWorker, type Delegado, type DoWorker } from "./mensagens";
import { N_ATRIBUTOS_TOTAL, normalizar } from "./normalizar";
import { Segmentador } from "./recorte";

interface EscopoWorker {
  postMessage(mensagem: DoWorker, transferir?: Transferable[]): void;
  addEventListener(tipo: "message", ouvinte: (evento: MessageEvent<unknown>) => void): void;
  close(): void;
  location: { protocol: string; host: string };
}

const escopo = self as unknown as EscopoWorker;

interface Detectores {
  maos: HandLandmarker;
  pose: PoseLandmarker;
  rosto: FaceLandmarker;
  delegado: Delegado;
}

let detectores: Detectores | null = null;
let segmentador: Segmentador | null = null;
let tamanho = "";
let ultimoT = -1;
// Modelos já conferidos, para recriar na CPU se a GPU falhar no meio (sem baixar de novo).
let buffers: Buffers | null = null;
let falhasSeguidas = 0;
let trocando = false;
/** Falhas seguidas na GPU antes de voltar para a CPU. */
const MAX_FALHAS_GPU = 3;
let classificador: Classificador | null = null;
const FORMATO = {
  versaoNormalizacao: C.versao_normalizacao,
  versaoRosto: C.versao_rosto,
  nQuadros: C.n_quadros,
  nAtributosMaos: C.n_atributos,
  nAtributos: N_ATRIBUTOS_TOTAL,
};
/** Intervalo entre palpites durante o sinal, o mínimo de quadros por segundo para palpitar (abaixo, o
 * palpite roubaria tempo do MediaPipe) e a probabilidade mínima para mostrar um palpite. */
const PALPITE_MS = 250;
const PALPITE_MIN_QPS = 15;
const PALPITE_MIN_PROB = 0.6;
let ultimoPalpite = 0;
// Quanto o último palpite custou: o intervalo cresce para o palpite nunca passar de ~25% do tempo do worker.
let custoPalpite = 0;
let palpiteVisivel = false;
const instantes: number[] = []; // os últimos quadros, para medir os quadros por segundo aqui dentro

// --- balanceamento -----------------------------------------------------------------------------------
const balanceador = new Balanceador();
let canal: Canal | null = null;
let usarServidor = true;
/**
 * Teto de quadros por segundo enviados (o mesmo do servidor) e quantos quadros podem estar em voo ao mesmo
 * tempo. Com só 3 em voo, a vazão fica presa à ida e volta (3 ÷ 0,4 s ≈ 7 quadros por segundo pelo túnel,
 * medido no celular), abaixo do mínimo do reconhecimento: o limite acompanha a ida e volta medida para
 * manter QPS_SERVIDOR, entre MIN_EM_VOO e MAX_EM_VOO.
 */
const QPS_SERVIDOR = 15;
const MIN_EM_VOO = 3;
const MAX_EM_VOO = 8;
/** Tempo de reduzir e codificar o JPEG no aparelho (média móvel, ms), para o painel. */
let preparoMs: number | null = null;

function limiteEmVoo(): number {
  const ida = balanceador.idaEVolta();
  if (ida === null) return MIN_EM_VOO;
  return Math.min(MAX_EM_VOO, Math.max(MIN_EM_VOO, Math.ceil((ida * QPS_SERVIDOR) / 1000) + 1));
}
/** Qualidades do JPEG: a segunda só se a primeira passar do teto da mensagem. */
const QUALIDADES = [0.7, 0.5];
const tamanhosEmVoo = new Map<number, { w: number; h: number }>();
let ultimoEnvio = Number.NEGATIVE_INFINITY;
let livreRetido = false;
let timerLivre: ReturnType<typeof setTimeout> | null = null;
let renovando = false;
let ultimaRenovacao = Number.NEGATIVE_INFINITY;
let reabrirApos = 0;
let conflitos = 0;
let anunciado = "";
let ultimoAnuncio = 0;
const RENOVAR_MS = 30_000;
const MAX_CONFLITOS = 3;

class ErroModelo extends Error {}

function hex(buffer: ArrayBuffer): string {
  return Array.from(new Uint8Array(buffer), (b) => b.toString(16).padStart(2, "0")).join("");
}

async function modelo(nome: keyof typeof C.mediapipe): Promise<Uint8Array> {
  const sha = C.mediapipe[nome];
  const resposta = await fetch(`/assets/mediapipe/${sha}/${nome}`, { credentials: "same-origin", redirect: "error" });
  if (!resposta.ok) throw new ErroModelo();
  const bytes = new Uint8Array(await resposta.arrayBuffer());
  if (hex(await crypto.subtle.digest("SHA-256", bytes)) !== sha) throw new ErroModelo();
  return bytes;
}

type Buffers = [Uint8Array, Uint8Array, Uint8Array];

async function criar(buffers: Buffers, delegado: Delegado): Promise<Detectores> {
  const fileset = { wasmLoaderPath, wasmBinaryPath };
  const [bufMaos, bufPose, bufRosto] = buffers;
  // O MediaPipe pode consumir o buffer: cada tentativa recebe uma cópia.
  const base = (buffer: Uint8Array) => ({ modelAssetBuffer: buffer.slice(), delegate: delegado });
  const criados = await Promise.allSettled([
    HandLandmarker.createFromOptions(fileset, { baseOptions: base(bufMaos), runningMode: "VIDEO", numHands: 2 }),
    PoseLandmarker.createFromOptions(fileset, { baseOptions: base(bufPose), runningMode: "VIDEO", numPoses: 1 }),
    FaceLandmarker.createFromOptions(fileset, {
      baseOptions: base(bufRosto),
      runningMode: "IMAGE",
      numFaces: 1,
      outputFaceBlendshapes: true,
      outputFacialTransformationMatrixes: true,
    }),
  ]);
  const [maos, pose, rosto] = criados;
  if (maos.status === "fulfilled" && pose.status === "fulfilled" && rosto.status === "fulfilled") {
    return { maos: maos.value, pose: pose.value, rosto: rosto.value, delegado };
  }
  // Uma falhou: fecha as que abriram antes de tentar de novo.
  for (const r of criados) if (r.status === "fulfilled") r.value.close();
  throw new Error(`delegado ${delegado}`);
}

/** GPU se o navegador tiver WebGL2 no worker; senão (ou se a GPU falhar), CPU. */
async function iniciar(): Promise<Detectores> {
  buffers = await Promise.all([
    modelo("hand_landmarker.task"),
    modelo("pose_landmarker_lite.task"),
    modelo("face_landmarker.task"),
  ]);
  if (temWebGL2()) {
    try {
      return await criar(buffers, "GPU");
    } catch {
      // Sem GPU utilizável: segue na CPU, como no treino.
    }
  }
  return criar(buffers, "CPU");
}

function temWebGL2(): boolean {
  try {
    return typeof OffscreenCanvas !== "undefined" && new OffscreenCanvas(1, 1).getContext("webgl2") !== null;
  } catch {
    return false;
  }
}

/** O navegador consegue mandar quadros ao servidor (canvas fora da tela com JPEG e WebSocket no worker). */
function podeUsarServidor(): boolean {
  return (
    typeof OffscreenCanvas !== "undefined" &&
    typeof OffscreenCanvas.prototype.convertToBlob === "function" &&
    typeof WebSocket !== "undefined"
  );
}

/** Reduz para no máximo ALTURA_MAX de altura, como o preparar_quadro do treino. */
function reduzir(imagem: ImageBitmap): { fonte: ImageBitmap | OffscreenCanvas; w: number; h: number } {
  const escala = Math.min(1, C.altura_max / imagem.height);
  if (escala === 1) return { fonte: imagem, w: imagem.width, h: imagem.height };
  const w = Math.max(2, Math.floor((imagem.width * escala) / 2) * 2);
  const h = Math.max(2, Math.floor((imagem.height * escala) / 2) * 2);
  const canvas = new OffscreenCanvas(w, h);
  canvas.getContext("2d")?.drawImage(imagem, 0, 0, w, h);
  return { fonte: canvas, w, h };
}

/** A extração no aparelho: os mesmos números que o servidor devolve (aoVivo.ts). */
function detectar(d: Detectores, imagem: ImageBitmap, tMs: number): { extraido: Extraido; w: number; h: number } {
  const { fonte, w, h } = reduzir(imagem);
  const t0 = performance.now();
  const resultadoMaos = d.maos.detectForVideo(fonte, tMs);
  const t1 = performance.now();
  const resultadoPose = d.pose.detectForVideo(fonte, tMs);
  const t2 = performance.now();
  let tempoRosto = Number.NaN;
  const pontos = montarQuadro(resultadoMaos, resultadoPose);
  let rosto: Float64Array = new Float64Array(C.n_blendshapes).fill(Number.NaN);
  let angulos: [number, number, number] = [Number.NaN, Number.NaN, Number.NaN];
  const recorte = recorteCabeca(w, h, pontos);
  if (recorte !== null) {
    // Preto onde o quadrado sai do quadro, como no treino
    const canvas = new OffscreenCanvas(recorte.lado, recorte.lado);
    const ctx = canvas.getContext("2d");
    if (ctx !== null) {
      ctx.fillStyle = "#000";
      ctx.fillRect(0, 0, recorte.lado, recorte.lado);
      ctx.drawImage(fonte, -recorte.x0, -recorte.y0);
      const t3 = performance.now();
      const resultado = d.rosto.detect(canvas);
      tempoRosto = performance.now() - t3;
      rosto = blendshapes(resultado);
      angulos = cabeca(resultado);
    }
  }
  return { extraido: { pontos, rosto, angulos, tempos: Float32Array.of(t1 - t0, t2 - t1, tempoRosto) }, w, h };
}

/** O que vem depois da extração, venha ela do aparelho ou do servidor: desenho, recorte do sinal,
 * classificação e palpite. */
function aplicar({ pontos, rosto, angulos, tempos }: Extraido, w: number, h: number, tMs: number): void {
  const recorte = recorteCabeca(w, h, pontos);
  const tamanhoAtual = `${w}x${h}`;
  if (segmentador === null || tamanho !== tamanhoAtual) {
    segmentador = new Segmentador(w, h);
    tamanho = tamanhoAtual;
  }
  const temMao = (inicio: number) => !Number.isNaN(pontos[2 * inicio] ?? Number.NaN);
  // Os pontos de mãos e corpo voltam só para desenhar na tela (nada do rosto)
  const paraDesenhar = Float32Array.from(pontos);
  const temPonto = (k: number) => !Number.isNaN(pontos[2 * k] ?? Number.NaN);
  const quadrado =
    recorte === null
      ? Float32Array.of(Number.NaN, Number.NaN, Number.NaN, Number.NaN)
      : Float32Array.of(recorte.x0 / w, recorte.y0 / h, recorte.lado / w, recorte.lado / h);
  const ang = Float32Array.from(angulos);
  const tempoModelos = Float32Array.from(tempos);
  escopo.postMessage(
    {
      tipo: "processado",
      maos: temMao(C.mao_esq[0]) || temMao(C.mao_dir[0]),
      corpo: temPonto(C.ombro_esq) && temPonto(C.ombro_dir),
      bracos: temPonto(3) || temPonto(4), // cotovelos
      rosto: !Number.isNaN(rosto[0] ?? Number.NaN),
      pontos: paraDesenhar,
      cabeca: ang,
      recorte: quadrado,
      tempos: tempoModelos,
    },
    [paraDesenhar.buffer, ang.buffer, quadrado.buffer, tempoModelos.buffer],
  );
  const evento = segmentador.adicionar({ tMs, pontos, rosto, cabeca: Float64Array.from(angulos) });
  instantes.push(tMs);
  if (instantes.length > 30) instantes.shift();
  if (evento?.tipo === "janela") {
    palpiteVisivel = false;
    const tensor = normalizar(evento.janela);
    const t = evento.janela.tempoMs;
    const quadros = t.length;
    const duracaoMs = (t.at(-1) ?? 0) - (t[0] ?? 0);
    const agora = performance.now();
    if (classificador !== null && balanceador.classificarNoAparelho(agora)) {
      const { sinal, candidatos } = classificador.prever(tensor);
      const ms = performance.now() - agora;
      balanceador.classificou(performance.now(), ms);
      escopo.postMessage({ tipo: "classificado", sinal, candidatos, quadros, duracaoMs, ms });
    } else {
      escopo.postMessage({ tipo: "sinal", tensor, quadros, duracaoMs }, [tensor.buffer]);
    }
  } else if (evento?.tipo === "descartada") {
    palpiteVisivel = false;
    escopo.postMessage({ tipo: "descartado", motivo: evento.motivo });
  } else {
    palpitar(segmentador, tMs);
  }
}

function quadrosPorSegundo(): number {
  const primeiro = instantes[0];
  const ultimo = instantes.at(-1);
  if (primeiro === undefined || ultimo === undefined || ultimo <= primeiro) return 0;
  return ((instantes.length - 1) * 1000) / (ultimo - primeiro);
}

/** Palpite provisório do sinal em andamento. Nunca vira o resultado: o final vem quando as mãos param. */
function palpitar(seg: Segmentador, tMs: number): void {
  if (classificador === null || balanceador.ladoClassificacao !== "aparelho") return;
  if (tMs - ultimoPalpite < Math.max(PALPITE_MS, 4 * custoPalpite)) return;
  const parcial = seg.parcial();
  if (parcial === null) {
    if (palpiteVisivel) escopo.postMessage({ tipo: "palpite", sinal: null });
    palpiteVisivel = false;
    return;
  }
  if (quadrosPorSegundo() < PALPITE_MIN_QPS) return;
  ultimoPalpite = tMs;
  let sinal: string | null = null;
  const inicio = performance.now();
  try {
    const melhor = classificador.prever(normalizar(parcial), 1).candidatos[0];
    if (melhor !== undefined && melhor.probabilidade >= PALPITE_MIN_PROB) sinal = melhor.sinal;
  } catch {
    sinal = null; // janela parcial que a normalização não aceita: sem palpite
  }
  custoPalpite = performance.now() - inicio;
  if (sinal !== null || palpiteVisivel) escopo.postMessage({ tipo: "palpite", sinal });
  palpiteVisivel = sinal !== null;
}

// --- o próximo quadro ----------------------------------------------------------------------------------

/** A página manda o próximo quadro só depois deste aviso: exatamente um por quadro recebido. */
function liberar(): void {
  escopo.postMessage({ tipo: "livre" });
}

/** Com o servidor, no ritmo de QPS_SERVIDOR (a página não precisa capturar quadros que seriam jogados fora). */
function liberarNoRitmo(): void {
  const espera = Math.max(0, ultimoEnvio + 1000 / QPS_SERVIDOR - performance.now());
  if (timerLivre !== null) clearTimeout(timerLivre);
  timerLivre = setTimeout(() => {
    timerLivre = null;
    liberar();
  }, espera);
}

function soltarRetido(): void {
  if (!livreRetido) return;
  livreRetido = false;
  liberarNoRitmo();
}

// --- canal com o servidor ------------------------------------------------------------------------------

function ladoExtracao(): Lado {
  return canal?.estado === "aberto" ? "servidor" : "aparelho";
}

/** Avisa a página onde cada etapa roda (quando muda, e a ida e volta no máximo uma vez por segundo). */
function anunciar(): void {
  const extracao = ladoExtracao();
  const classificacao: Lado = classificador !== null ? balanceador.ladoClassificacao : "servidor";
  const ida = extracao === "servidor" ? balanceador.idaEVolta() : null;
  const idaEVoltaMs = ida === null ? null : Math.round(Math.min(ida, 60_000));
  const preparo = extracao === "servidor" && preparoMs !== null ? Math.round(Math.min(preparoMs, 60_000)) : null;
  const chave = `${extracao}/${classificacao}`;
  const agora = performance.now();
  if (chave === anunciado && (extracao === "aparelho" || agora - ultimoAnuncio < 1000)) return;
  anunciado = chave;
  ultimoAnuncio = agora;
  escopo.postMessage({ tipo: "modo", extracao, classificacao, idaEVoltaMs, preparoMs: preparo });
}

/** Troca de lado: o sinal em andamento não mistura quadros dos dois lados. */
function trocouDeLado(): void {
  segmentador?.reiniciar();
  palpiteVisivel = false;
}

/** Abre ou fecha o canal conforme o balanceador e a permissão da pessoa. */
function sincronizarCanal(agora: number): void {
  const quer = usarServidor && balanceador.extracao === "servidor";
  if (quer && canal === null && !renovando && agora >= reabrirApos) {
    const esquema = escopo.location.protocol === "https:" ? "wss:" : "ws:";
    canal = new Canal(`${esquema}//${escopo.location.host}/signs/ao-vivo`, eventosCanal);
    canal.abrir();
  } else if (!quer && canal !== null) {
    const estava = canal.estado;
    canal.fechar();
    canal = null;
    tamanhosEmVoo.clear();
    soltarRetido();
    if (estava === "aberto") trocouDeLado();
  }
  anunciar();
}

const eventosCanal = {
  aberto(): void {
    conflitos = 0;
    balanceador.canalAberto();
    trocouDeLado();
    anunciar();
  },
  resposta(extraido: Extraido, tMs: number, idaEVoltaMs: number): void {
    const agora = performance.now();
    const dims = tamanhosEmVoo.get(tMs);
    tamanhosEmVoo.delete(tMs);
    balanceador.quadroNoServidor(agora, idaEVoltaMs);
    if (dims !== undefined && balanceador.extracao === "servidor") aplicar(extraido, dims.w, dims.h, tMs);
    if (canal === null || cabeOutro(canal)) soltarRetido();
    sincronizarCanal(agora);
  },
  fechado(codigo: number): void {
    const agora = performance.now();
    canal = null;
    tamanhosEmVoo.clear();
    soltarRetido();
    trocouDeLado();
    if (codigo === Fechamento.SEM_SESSAO && agora - ultimaRenovacao >= RENOVAR_MS) {
      renovando = true; // a página renova a sessão e responde com "renovado"
      ultimaRenovacao = agora;
      escopo.postMessage({ tipo: "renovar" });
    } else if (codigo === Fechamento.EXPIROU || codigo === Fechamento.OCIOSO) {
      // Fim normal da sessão do canal: abre outra no próximo quadro, se ainda for preciso.
    } else if (codigo === Fechamento.JA_CONECTADO && ++conflitos <= MAX_CONFLITOS) {
      reabrirApos = agora + 2000; // a conexão anterior (outra aba ou recarga) ainda está fechando
    } else {
      const cheio = codigo === Fechamento.INDISPONIVEL || codigo === Fechamento.LIMITE;
      balanceador.servidorFalhou(agora, cheio ? "cheio" : "fora");
    }
    anunciar();
  },
};

async function jpeg(canvas: OffscreenCanvas, tMs: number): Promise<ArrayBuffer | null> {
  for (const quality of QUALIDADES) {
    const blob = await canvas.convertToBlob({ type: "image/jpeg", quality });
    if (blob.type !== "image/jpeg") return null;
    const mensagem = montarMensagem(tMs, await blob.arrayBuffer());
    if (mensagem !== null) return mensagem;
  }
  return null;
}

/**
 * Envio em ordem com codificação sobreposta: o quadro é desenhado no canvas e a página já pode capturar o
 * próximo enquanto este vira JPEG (medido no celular: capturar e codificar em série dava ~9 quadros por
 * segundo, abaixo do mínimo do reconhecimento). Até MAX_CODIFICANDO quadros codificam ao mesmo tempo, e a
 * fila `filaEnvio` garante que saem na ordem em que chegaram (o servidor exige tempo crescente).
 */
const MAX_CODIFICANDO = 2;
let codificando = 0;
let filaEnvio: Promise<void> = Promise.resolve();

/** Cabe mais um quadro (codificando ou em voo)? */
function cabeOutro(c: Canal): boolean {
  return codificando < MAX_CODIFICANDO && c.emVoo + codificando < limiteEmVoo();
}

/** O quadro vai ao servidor reduzido em JPEG. A imagem é fechada antes de esperar a codificação. */
async function viaServidor(c: Canal, imagem: ImageBitmap, tMs: number): Promise<void> {
  const inicioPreparo = performance.now();
  const { w, h } = tamanhoParaServidor(imagem.width, imagem.height);
  let canvas: OffscreenCanvas;
  try {
    canvas = new OffscreenCanvas(w, h);
    canvas.getContext("2d")?.drawImage(imagem, 0, 0, w, h);
  } catch {
    imagem.close();
    liberar(); // falhou antes de liberar a página: libera aqui, uma vez
    return;
  }
  const desenho = performance.now() - inicioPreparo;
  // Sonda: de tempos em tempos, o mesmo quadro também no aparelho, para saber se ele já aguenta sozinho.
  const agora = performance.now();
  if (detectores !== null && tMs > ultimoT && balanceador.deveSondar(agora)) {
    ultimoT = tMs;
    try {
      detectar(detectores, imagem, tMs);
      balanceador.sondou(performance.now(), performance.now() - agora);
    } catch {
      balanceador.sondou(performance.now(), Number.POSITIVE_INFINITY);
    }
  }
  imagem.close();
  const antesJpeg = performance.now();
  codificando++;
  const pronto = jpeg(canvas, tMs);
  // A página captura o próximo quadro enquanto este codifica (ou espera, se já não couber outro)
  if (cabeOutro(c)) liberarNoRitmo();
  else livreRetido = true;
  const anterior = filaEnvio;
  let vez: () => void = () => undefined;
  filaEnvio = new Promise<void>((resolver) => {
    vez = resolver;
  });
  try {
    let mensagem: ArrayBuffer | null = null;
    try {
      mensagem = await pronto;
    } finally {
      const custo = desenho + performance.now() - antesJpeg; // sem o tempo da sonda, que é do aparelho
      preparoMs = preparoMs === null ? custo : 0.8 * preparoMs + 0.2 * custo;
      await anterior; // em ordem: o quadro anterior sai primeiro
      codificando--;
    }
    if (mensagem === null) {
      balanceador.semServidor(performance.now()); // sem JPEG neste navegador: só o aparelho
      sincronizarCanal(performance.now());
      return;
    }
    if (canal !== c || !c.enviar(tMs, mensagem)) return; // o canal fechou enquanto codificava
    tamanhosEmVoo.set(tMs, { w, h });
    ultimoEnvio = performance.now();
  } finally {
    vez();
    // O retido sai quando volta a caber (ou o canal já mudou e o próximo quadro decide o lado)
    if (canal !== c || cabeOutro(c)) soltarRetido();
  }
}

function noAparelho(imagem: ImageBitmap, tMs: number): void {
  try {
    // O modo VIDEO exige tempo estritamente crescente
    if (detectores !== null && tMs > ultimoT) {
      ultimoT = tMs;
      const { extraido, w, h } = detectar(detectores, imagem, tMs);
      aplicar(extraido, w, h, tMs);
      falhasSeguidas = 0;
      balanceador.quadroNoAparelho(performance.now());
    }
  } catch {
    segmentador?.reiniciar();
    falhasSeguidas++;
    if (detectores?.delegado === "GPU" && falhasSeguidas >= MAX_FALHAS_GPU) {
      falhasSeguidas = 0;
      voltarParaCpu();
    }
  } finally {
    imagem.close();
    liberar();
  }
}

function aoQuadro(imagem: ImageBitmap, tMs: number): void {
  sincronizarCanal(performance.now());
  const c = canal;
  if (c?.estado === "aberto") {
    viaServidor(c, imagem, tMs).catch(() => {
      imagem.close();
      soltarRetido(); // o "livre" deste quadro já saiu ou ficou retido: nunca dois
    });
  } else {
    noAparelho(imagem, tMs);
    sincronizarCanal(performance.now()); // o balanceador pode ter decidido ir para o servidor
  }
}

/** A GPU abriu mas falha ao processar: fecha tudo e recria na CPU. */
function voltarParaCpu(): void {
  if (detectores === null || buffers === null || trocando) return;
  trocando = true;
  fechar(detectores);
  detectores = null;
  segmentador = null;
  ultimoT = -1;
  criar(buffers, "CPU")
    .then((d) => {
      detectores = d;
      escopo.postMessage({ tipo: "pronto", delegado: d.delegado });
    })
    .catch(() => {
      escopo.postMessage({ tipo: "erro", motivo: "carregar" });
    })
    .finally(() => {
      trocando = false;
    });
}

function fechar(d: Detectores): void {
  d.maos.close();
  d.pose.close();
  d.rosto.close();
}

function encerrar(): void {
  canal?.fechar();
  canal = null;
  tamanhosEmVoo.clear();
  if (timerLivre !== null) clearTimeout(timerLivre);
  if (detectores !== null) fechar(detectores);
  detectores = null;
  buffers = null;
  segmentador = null;
  classificador = null;
  escopo.close();
}

escopo.addEventListener("message", (evento) => {
  const mensagem = lerParaWorker(evento.data);
  if (mensagem === null) return; // formato desconhecido: ignorado
  switch (mensagem.tipo) {
    case "parar":
      encerrar();
      return;
    case "pesos":
      try {
        classificador = lerPesos(mensagem.dados, FORMATO);
        escopo.postMessage({ tipo: "classificador", pronto: true });
      } catch {
        classificador = null; // arquivo recusado: os sinais seguem para o servidor
        escopo.postMessage({ tipo: "classificador", pronto: false });
      }
      anunciar();
      return;
    case "servidor":
      usarServidor = mensagem.usar;
      balanceador.permitir(mensagem.usar, performance.now());
      sincronizarCanal(performance.now());
      return;
    case "renovado":
      renovando = false;
      if (!mensagem.ok) balanceador.servidorFalhou(performance.now(), "fora");
      sincronizarCanal(performance.now());
      return;
    case "iniciar":
      if (detectores !== null) return;
      if (!podeUsarServidor()) balanceador.semServidor(performance.now());
      iniciar()
        .then((d) => {
          detectores = d;
          escopo.postMessage({ tipo: "pronto", delegado: d.delegado });
          anunciar();
        })
        .catch((erro: unknown) => {
          escopo.postMessage({ tipo: "erro", motivo: erro instanceof ErroModelo ? "modelo" : "carregar" });
        });
      return;
    case "quadro":
      aoQuadro(mensagem.imagem, mensagem.tMs);
      return;
  }
});
