// Worker dos sinais (docs/machine-learning.md). É o único lugar com o MediaPipe e o único script com
// 'wasm-unsafe-eval' no CSP (servido pela API com CSP próprio). Recebe quadros da câmera, tira os pontos
// das mãos e do corpo, recorta a cabeça e tira os blendshapes e os ângulos, recorta o sinal no tempo e
// devolve só o tensor normalizado. A imagem, a malha do rosto e a matriz da cabeça nunca saem daqui.
//
// Igual ao extrator v4 do treino: quadro reduzido a no máximo ALTURA_MAX de altura, mãos (2) e pose (1)
// no modo VIDEO, rosto no modo IMAGE sobre o recorte da cabeça, delegado CPU, os mesmos .task (SHA-256
// conferido antes de usar).

import { FaceLandmarker, HandLandmarker, PoseLandmarker } from "@mediapipe/tasks-vision";
import wasmLoaderPath from "@mediapipe/tasks-vision/vision_wasm_module_internal.js?url";
import wasmBinaryPath from "@mediapipe/tasks-vision/vision_wasm_module_internal.wasm?url";

import { C } from "./constantes";
import { blendshapes, cabeca, montarQuadro, recorteCabeca } from "./extrator";
import { lerParaWorker, type DoWorker } from "./mensagens";
import { normalizar } from "./normalizar";
import { Segmentador } from "./recorte";

interface EscopoWorker {
  postMessage(mensagem: DoWorker, transferir?: Transferable[]): void;
  addEventListener(tipo: "message", ouvinte: (evento: MessageEvent<unknown>) => void): void;
  close(): void;
}

const escopo = self as unknown as EscopoWorker;

interface Detectores {
  maos: HandLandmarker;
  pose: PoseLandmarker;
  rosto: FaceLandmarker;
}

let detectores: Detectores | null = null;
let segmentador: Segmentador | null = null;
let tamanho = "";
let ultimoT = -1;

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

async function iniciar(): Promise<Detectores> {
  const fileset = { wasmLoaderPath, wasmBinaryPath };
  const [bufMaos, bufPose, bufRosto] = await Promise.all([
    modelo("hand_landmarker.task"),
    modelo("pose_landmarker_lite.task"),
    modelo("face_landmarker.task"),
  ]);
  const base = (modelAssetBuffer: Uint8Array) => ({ modelAssetBuffer, delegate: "CPU" as const });
  const [maos, pose, rosto] = await Promise.all([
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
  return { maos, pose, rosto };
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

function processar(d: Detectores, imagem: ImageBitmap, tMs: number): void {
  const { fonte, w, h } = reduzir(imagem);
  const pontos = montarQuadro(d.maos.detectForVideo(fonte, tMs), d.pose.detectForVideo(fonte, tMs));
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
      const resultado = d.rosto.detect(canvas);
      rosto = blendshapes(resultado);
      angulos = cabeca(resultado);
    }
  }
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
    },
    [paraDesenhar.buffer, ang.buffer, quadrado.buffer],
  );
  const evento = segmentador.adicionar({ tMs, pontos, rosto, cabeca: Float64Array.from(angulos) });
  if (evento?.tipo === "janela") {
    const tensor = normalizar(evento.janela);
    const t = evento.janela.tempoMs;
    escopo.postMessage(
      { tipo: "sinal", tensor, quadros: t.length, duracaoMs: (t.at(-1) ?? 0) - (t[0] ?? 0) },
      [tensor.buffer],
    );
  } else if (evento?.tipo === "descartada") {
    escopo.postMessage({ tipo: "descartado", motivo: evento.motivo });
  }
}

function encerrar(): void {
  if (detectores !== null) {
    detectores.maos.close();
    detectores.pose.close();
    detectores.rosto.close();
  }
  detectores = null;
  segmentador = null;
  escopo.close();
}

escopo.addEventListener("message", (evento) => {
  const mensagem = lerParaWorker(evento.data);
  if (mensagem === null) return; // formato desconhecido: ignorado
  if (mensagem.tipo === "parar") {
    encerrar();
    return;
  }
  if (mensagem.tipo === "iniciar") {
    if (detectores !== null) return;
    iniciar()
      .then((d) => {
        detectores = d;
        escopo.postMessage({ tipo: "pronto" });
      })
      .catch((erro: unknown) => {
        escopo.postMessage({ tipo: "erro", motivo: erro instanceof ErroModelo ? "modelo" : "carregar" });
      });
    return;
  }
  const { imagem, tMs } = mensagem;
  try {
    // O modo VIDEO exige tempo estritamente crescente
    if (detectores !== null && tMs > ultimoT) {
      ultimoT = tMs;
      processar(detectores, imagem, tMs);
    } else {
      escopo.postMessage({ tipo: "erro", motivo: "quadro" }); // pulado: a página manda o próximo
    }
  } catch {
    segmentador?.reiniciar();
    escopo.postMessage({ tipo: "erro", motivo: "quadro" });
  } finally {
    imagem.close();
  }
});
