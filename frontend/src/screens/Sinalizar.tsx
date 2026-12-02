/**
 * Tela Sinalizar: a câmera reconhece sinais de Libras e mostra cada sinal como texto (docs/machine-learning.md).
 * A imagem fica no aparelho; só um tensor de números derivados das mãos, do corpo e da expressão facial
 * vai para o servidor, que não guarda nada. Os sinais ficam só no estado desta tela.
 */
import { useState } from "react";
import { Link } from "react-router";

import { mensagemDeErro } from "../api/mensagens";
import { ROTAS } from "../routes";
import { useSessao } from "../sessao/Sessao";
import { useSinais, type ErroCamera } from "../signs/useSinais";
import { Botao } from "../ui/Botao";
import { Icone } from "../ui/icons";
import { Layout } from "../ui/Layout";
import styles from "./Sinalizar.module.css";

const ERROS: Record<ErroCamera, string> = {
  camera_bloqueada: "Câmera bloqueada. Libere a câmera no cadeado ao lado do endereço e ligue de novo.",
  sem_camera: "Nenhuma câmera encontrada. Conecte uma câmera e ligue de novo.",
  sem_suporte: "Este navegador não reconhece sinais. Use um navegador atualizado.",
  interrompida: "A câmera desligou porque a aba ficou oculta ou a câmera foi desconectada. Ligue de novo.",
  modelo: "Não foi possível carregar o reconhecimento de sinais. Recarregue a página e tente de novo.",
  classificar: mensagemDeErro(null),
};

export function Sinalizar() {
  const { sairDaConta } = useSessao();
  const [mostrarPontos, setMostrarPontos] = useState(true);
  const { video, tela, estado: camera, erro, deteccao, aviso, sinais, ultimo, painel, ligar, desligar, limpar } = useSinais();
  const ligada = camera === "ligada";
  const ativa = camera !== "desligada";

  let estado: { tipo: "info" | "erro" | "ligada"; texto: string };
  if (erro !== null) estado = { tipo: "erro", texto: ERROS[erro] };
  else if (camera === "pedindo") estado = { tipo: "info", texto: "Permita o uso da câmera" };
  else if (camera === "carregando") estado = { tipo: "info", texto: "Carregando o reconhecimento" };
  else if (!ligada) estado = { tipo: "info", texto: "Toque em Ligar câmera e faça um sinal" };
  else if (deteccao !== null && !deteccao.corpo) estado = { tipo: "erro", texto: "Afaste-se um pouco: os ombros precisam aparecer" };
  else if (deteccao !== null && !deteccao.bracos) estado = { tipo: "erro", texto: "Afaste-se: os braços precisam aparecer" };
  else if (aviso === "lenta") estado = { tipo: "erro", texto: "Computador lento agora: reconhecimento pausado" };
  else if (aviso === "qualidade") estado = { tipo: "erro", texto: "Pouca luz ou câmera longe. Tente de novo com mais luz." };
  else if (deteccao !== null && !deteccao.maos) estado = { tipo: "ligada", texto: "Câmera ligada. Faça um sinal" };
  else estado = { tipo: "ligada", texto: "Câmera ligada. Reconhecendo" };

  return (
    <Layout
      acoes={
        <span className={styles.acoes}>
          <Link to={ROTAS.falar}>Falar</Link>
          <Link to={ROTAS.seguranca}>Segurança</Link>
          <Botao secundario icone="sair" onClick={() => void sairDaConta()}>
            Sair
          </Botao>
        </span>
      }
    >
      <h1 className="visualmente-oculto">Sinalizar</h1>
      <div className={styles.sinalizar}>
        <figure className={styles.palco} data-ligada={ativa ? "sim" : "nao"}>
          {/* Só a pessoa se vê; nenhum quadro é gravado. Sem áudio. */}
          <video ref={video} className={styles.video} muted playsInline aria-label="Imagem da sua câmera" />
          {/* Pontos de mãos e corpo (temporário, até produção). Do rosto, nada é desenhado. */}
          <canvas ref={tela} className={styles.pontos} hidden={!mostrarPontos} aria-hidden="true" />
          {!ativa && <p className={styles.semCamera}>A câmera está desligada.</p>}
        </figure>

        <section className={styles.textos} aria-label="Sinais reconhecidos">
          <h2 className={styles.rotulo}>Sinais reconhecidos</h2>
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
          {ultimo !== null && ultimo.sinal === null && <p className={styles.vazio}>O último gesto não foi reconhecido.</p>}
          {/* Diagnóstico (temporário, até produção). Os ângulos só aparecem aqui; nada é guardado nem enviado. */}
          {painel !== null && (
            <dl className={styles.painel} aria-label="Diagnóstico">
              <dt>Quadros por segundo</dt>
              <dd>{painel.quadrosPorSegundo.toFixed(1)}</dd>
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
            <Icone nome={ativa ? "parar" : "gravar"} />
            <span>{ativa ? "Desligar câmera" : "Ligar câmera"}</span>
          </button>
          <Botao secundario onClick={limpar}>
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
          <p className={styles.estado} data-tipo={estado.tipo} role="status" aria-live="polite">
            {ligada ? <span className={styles.ponto} aria-hidden="true" /> : <Icone nome={estado.tipo === "erro" ? "alerta" : "info"} />}
            <span>{estado.texto}</span>
          </p>
        </div>

        <p className={styles.privacidade}>
          A imagem da câmera fica no seu aparelho. Só números das mãos, do corpo e da expressão facial vão para o
          servidor, que não guarda nada. <Link to={ROTAS.termos}>Termos</Link>
        </p>
      </div>
    </Layout>
  );
}
