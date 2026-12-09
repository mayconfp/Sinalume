/**
 * Tela Sinalizar: a câmera reconhece sinais de Libras e mostra cada sinal como texto (docs/machine-learning.md).
 * A imagem fica no aparelho; só um tensor de números derivados das mãos, do corpo e da expressão facial
 * vai para o servidor, que não guarda nada. Os sinais ficam só no estado desta tela.
 * "Montar frase" manda só os sinais (glosa) para o servidor, que monta a frase em português com o LLM
 * (docs/ai-and-translation.md). Se falhar, a tela mostra a glosa, nunca uma frase inventada.
 * A frase é lida em voz alta ("Voz da frase", ligada por padrão; a glosa não vira voz).
 */
import { useState } from "react";

import { tokensParaFrase } from "../api/traducao";
import { ERROS_CAMERA } from "../signs/erros";
import { useFrase, type ResultadoFrase } from "../signs/useFrase";
import { Palpite } from "../signs/Palpite";
import { EscolhaServidor } from "../signs/Servidor";
import { useSinais } from "../signs/useSinais";
import { useVozDaFrase } from "../signs/useVozDaFrase";
import { ChaveVoz, OuvirDeNovo } from "../signs/VozDaFrase";
import { Botao } from "../ui/Botao";
import { Icone } from "../ui/icons";
import { AppLayout } from "../ui/AppLayout";
import { AvisoTraducao } from "../ui/AvisoTraducao";
import { LinkSinais } from "../ui/LinkSinais";
import styles from "./Sinalizar.module.css";

/** " (ida e volta 380 ms, JPEG 20 ms)": o que já foi medido da extração no servidor. */
function medidasServidor({ idaEVoltaMs, preparoMs }: { idaEVoltaMs: number | null; preparoMs: number | null }): string {
  const partes = [
    idaEVoltaMs === null ? null : `ida e volta ${String(idaEVoltaMs)} ms`,
    preparoMs === null ? null : `JPEG ${String(preparoMs)} ms`,
  ].filter((p) => p !== null);
  return partes.length > 0 ? ` (${partes.join(", ")})` : "";
}

export function Sinalizar() {
  const [mostrarPontos, setMostrarPontos] = useState(true);
  const [frase, setFrase] = useState<ResultadoFrase | null>(null);
  const { montando, montar: montarFrase } = useFrase();
  const voz = useVozDaFrase();
  const {
    video,
    tela,
    estado: camera,
    erro,
    deteccao,
    aviso,
    ignorado,
    palpite,
    sinais,
    ultimo,
    painel,
    usarServidor,
    setUsarServidor,
    ligar,
    desligar,
    limpar,
  } = useSinais();
  const tokens = tokensParaFrase(sinais);

  async function montar() {
    // No próprio toque: o navegador só libera o som depois de um gesto.
    if (voz.ligada) voz.preparar();
    const resultado = await montarFrase(tokens);
    if (resultado === null) return;
    setFrase(resultado);
    if (voz.ligada && resultado.tipo === "frase") void voz.falar(resultado.texto);
  }
  const ligada = camera === "ligada";
  const ativa = camera !== "desligada";

  let estado: { tipo: "info" | "erro" | "ligada"; texto: string };
  if (erro !== null) estado = { tipo: "erro", texto: ERROS_CAMERA[erro] };
  else if (camera === "pedindo") estado = { tipo: "info", texto: "Permita o uso da câmera" };
  else if (camera === "carregando") estado = { tipo: "info", texto: "Carregando o reconhecimento" };
  else if (!ligada) estado = { tipo: "info", texto: "Toque em Ligar câmera e faça um sinal" };
  else if (deteccao !== null && !deteccao.corpo) estado = { tipo: "erro", texto: "Afaste-se um pouco: os ombros precisam aparecer" };
  else if (deteccao !== null && !deteccao.bracos) estado = { tipo: "erro", texto: "Afaste-se: os braços precisam aparecer" };
  else if (aviso === "lenta") estado = { tipo: "erro", texto: "Aparelho lento agora: reconhecimento pausado" };
  else if (aviso === "qualidade") estado = { tipo: "erro", texto: "Pouca luz ou câmera longe. Tente de novo com mais luz." };
  else if (deteccao !== null && !deteccao.maos) estado = { tipo: "ligada", texto: "Câmera ligada. Faça um sinal" };
  else estado = { tipo: "ligada", texto: "Câmera ligada. Reconhecendo" };

  // O lume (docs/architecture.md): acende na margem Libras enquanto há mãos sinalizando.
  const sinalizando = ligada && deteccao !== null && deteccao.maos;

  return (
    <AppLayout titulo="Sinalizar">
      <div className={styles.sinalizar}>
        <section className={styles.margem} data-ativa={sinalizando ? "sim" : "nao"} aria-labelledby="lado-libras">
          <h2 id="lado-libras" className={styles.lado}>
            Libras
          </h2>
          <figure className={styles.palco} data-ligada={ativa ? "sim" : "nao"}>
            {/* Só a pessoa se vê; nenhum quadro é gravado. Sem áudio. */}
            <video ref={video} className={styles.video} muted playsInline aria-label="Imagem da sua câmera" />
            {/* Pontos de mãos e corpo (temporário, até produção). Do rosto, nada é desenhado. */}
            <canvas ref={tela} className={styles.pontos} hidden={!mostrarPontos} aria-hidden="true" />
            {!ativa && <p className={styles.semCamera}>A câmera está desligada.</p>}
          </figure>

          <div className={styles.controles}>
            <button
              type="button"
              className={styles.ligar}
              data-estado={ativa ? "ligada" : "desligada"}
              aria-disabled={camera === "pedindo" ? true : undefined}
              onClick={() => {
                if (ativa) desligar();
                else void ligar();
              }}
            >
              <Icone nome={ativa ? "parar" : "camera"} />
              <span>{ativa ? "Desligar câmera" : "Ligar câmera"}</span>
            </button>
            <p className={styles.estado} data-tipo={estado.tipo} role="status" aria-live="polite">
              {ligada ? <span className={styles.ponto} aria-hidden="true" /> : <Icone nome={estado.tipo === "erro" ? "alerta" : "info"} />}
              <span>{estado.texto}</span>
            </p>
          </div>
          <EscolhaServidor usar={usarServidor} mudar={setUsarServidor} />
          <LinkSinais />
        </section>

        <section className={styles.margem} aria-labelledby="lado-sinais">
          <h2 id="lado-sinais" className={styles.lado}>
            Sinais reconhecidos
          </h2>
          {sinais.length > 0 ? (
            <ol className={styles.sinais}>
              {sinais.map((sinal, indice) => (
                // A posição faz parte da identidade: o mesmo sinal pode se repetir.
                <li key={`${String(indice)}-${sinal}`}>{sinal}</li>
              ))}
            </ol>
          ) : (
            <p className={styles.vazio}>Os sinais aparecem aqui.</p>
          )}
          <Palpite sinal={palpite} />
          {ultimo !== null && ultimo.sinal === null && <p className={styles.vazio}>O último gesto não foi reconhecido.</p>}
          {ignorado && <p className={styles.vazio}>Sinal ignorado: o aparelho está lento para reconhecer.</p>}

          {/* Sempre texto, nunca HTML (saída do LLM). */}
          <div className={styles.frase} aria-live="polite">
            {frase !== null && (
              <>
                <h3 className={styles.rotuloFrase}>{frase.tipo === "frase" ? "Frase" : frase.aviso}</h3>
                <p className={styles.textoFrase} data-tipo={frase.tipo}>
                  {frase.texto}
                </p>
                {frase.tipo === "frase" && <OuvirDeNovo voz={voz} frase={frase.texto} className={styles.ouvir} />}
              </>
            )}
          </div>
          <AvisoTraducao />

          <div className={styles.opcoes}>
            <Botao icone="sinalizando" onClick={() => void montar()} disabled={tokens.length === 0} aria-busy={montando}>
              {montando ? "Montando a frase" : "Montar frase"}
            </Botao>
            <Botao
              secundario
              onClick={() => {
                limpar();
                setFrase(null);
                voz.parar();
              }}
            >
              Limpar
            </Botao>
            <label className={styles.opcao}>
              <input
                type="checkbox"
                checked={mostrarPontos}
                onChange={(evento) => {
                  setMostrarPontos(evento.target.checked);
                }}
              />
              Mostrar pontos
            </label>
            <ChaveVoz voz={voz} className={styles.opcao} />
          </div>

          {/* Diagnóstico (temporário, até produção). Os ângulos só aparecem aqui; nada é guardado nem enviado. */}
          {painel !== null && (
            <dl className={styles.painel} aria-label="Diagnóstico">
              <dt>Quadros por segundo</dt>
              <dd>{painel.quadrosPorSegundo.toFixed(1)}</dd>
              <dt>Câmera</dt>
              <dd>{painel.cameraPorSegundo.toFixed(1)} quadros por segundo</dd>
              <dt>Tempo por quadro</dt>
              <dd>
                {painel.tempos === null
                  ? "medindo"
                  : `mãos ${painel.tempos.maos.toFixed(0)} ms, corpo ${painel.tempos.corpo.toFixed(0)} ms, rosto ${
                      painel.tempos.rosto === null ? "—" : `${painel.tempos.rosto.toFixed(0)} ms`
                    }`}
              </dd>
              <dt>Extração</dt>
              <dd>
                {painel.extracao === "servidor" ? `no servidor${medidasServidor(painel)}` : "no aparelho"}
              </dd>
              <dt>Processamento no aparelho</dt>
              <dd>{painel.delegado ?? "carregando"}</dd>
              <dt>Classificação</dt>
              <dd>
                {painel.classificacao === "aparelho"
                  ? `no aparelho${painel.msClassificar === null ? "" : ` (${painel.msClassificar.toFixed(0)} ms)`}`
                  : "no servidor"}
              </dd>
              <dt>Último sinal</dt>
              <dd>
                {painel.ultimaJanela === null
                  ? "nenhum ainda"
                  : `${String(painel.ultimaJanela.quadros)} quadros em ${(painel.ultimaJanela.duracaoMs / 1000).toFixed(1)} s`}
              </dd>
              <dt>Rosto</dt>
              <dd>
                {painel.angulos === null
                  ? "não detectado"
                  : `detectado (virar ${painel.angulos[0].toFixed(0)}°, acenar ${painel.angulos[1].toFixed(0)}°, inclinar ${painel.angulos[2].toFixed(0)}°)`}
              </dd>
            </dl>
          )}
        </section>

      </div>
    </AppLayout>
  );
}
