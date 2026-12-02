/**
 * Tela Falar: gravar, ver a transcrição e o avatar sinalizar a glosa.
 * Transcrição e glosa ficam só no estado desta tela (somem ao sair ou no logout) e são sempre
 * renderizadas como texto. Todo estado é visual (ícone + texto), nada por som.
 */
import { useCallback, useMemo, useRef, useState } from "react";
import { Link } from "react-router";

import { mensagemDeErro } from "../api/mensagens";
import { vozParaGlosa, type ResultadoVoz } from "../api/voz";
import { readPlayerOrigin } from "../config";
import { MAX_SEGUNDOS, useGravador, type ErroGravador } from "../gravacao/useGravador";
import { usePlayer } from "../player/usePlayer";
import { ROTAS } from "../routes";
import { useSessao } from "../sessao/Sessao";
import { Botao } from "../ui/Botao";
import { Icone } from "../ui/icons";
import { Layout } from "../ui/Layout";
import styles from "./Falar.module.css";

const ERROS_GRAVADOR: Record<ErroGravador, string> = {
  microfone_bloqueado: "Microfone bloqueado. Libere o microfone no cadeado ao lado do endereço e grave de novo.",
  sem_microfone: "Nenhum microfone encontrado. Conecte um microfone e grave de novo.",
  sem_suporte: "Este navegador não grava áudio. Use um navegador atualizado.",
  interrompida: "A gravação parou porque a aba ficou oculta ou o microfone desligou. Grave de novo.",
  curta: "Gravação curta demais. Toque em Gravar, fale e depois toque em Parar.",
};

function relogio(segundos: number): string {
  return `0:${String(Math.min(segundos, 59)).padStart(2, "0")}`;
}

type Fase = "ocioso" | "traduzindo";

export function Falar() {
  const { sairDaConta } = useSessao();
  // O sandbox com allow-scripts + allow-same-origin só é seguro porque o player está em OUTRA origem:
  // se a configuração apontar para a origem do próprio app, o iframe não é criado.
  const playerOrigin = useMemo(() => {
    const origem = readPlayerOrigin();
    return origem !== null && origem !== window.location.origin ? origem : null;
  }, []);
  const iframe = useRef<HTMLIFrameElement | null>(null);
  const player = usePlayer(iframe, playerOrigin);
  const [fase, setFase] = useState<Fase>("ocioso");
  const [resultado, setResultado] = useState<ResultadoVoz | null>(null);
  const [erro, setErro] = useState<string | null>(null);
  const envio = useRef<AbortController | null>(null);

  const aoTerminar = useCallback(
    (audio: Blob) => {
      envio.current?.abort();
      const controle = new AbortController();
      envio.current = controle;
      setFase("traduzindo");
      setErro(null);
      vozParaGlosa(audio, controle.signal).then(
        (dados) => {
          setResultado(dados);
          setFase("ocioso");
          if (dados.tokens.length > 0 && !player.sinalizar(dados.tokens)) {
            setErro("O avatar não está disponível agora. A tradução aparece só como texto.");
          }
        },
        (error: unknown) => {
          if (controle.signal.aborted) return;
          setFase("ocioso");
          setErro(mensagemDeErro(error, "falar"));
        },
      );
    },
    [player],
  );

  const gravador = useGravador(aoTerminar);
  const gravando = gravador.estado === "gravando";
  const avatarCarregando = playerOrigin !== null && !player.pronto && player.erro === null;
  const bloqueado = fase === "traduzindo" || gravador.estado === "pedindo" || avatarCarregando;

  let estado: { tipo: "info" | "erro" | "gravando"; icone: "info" | "carregando" | "traduzindo" | "sinalizando" | "alerta" | "gravar"; texto: string };
  if (gravando) {
    estado = { tipo: "gravando", icone: "gravar", texto: `Gravando ${relogio(gravador.segundos)} de ${relogio(MAX_SEGUNDOS)}` };
  } else if (gravador.estado === "pedindo") {
    estado = { tipo: "info", icone: "gravar", texto: "Permita o uso do microfone" };
  } else if (fase === "traduzindo") {
    estado = { tipo: "info", icone: "traduzindo", texto: "Traduzindo" };
  } else if (gravador.erro !== null) {
    estado = { tipo: "erro", icone: "alerta", texto: ERROS_GRAVADOR[gravador.erro] };
  } else if (erro !== null) {
    estado = { tipo: "erro", icone: "alerta", texto: erro };
  } else if (avatarCarregando) {
    estado = { tipo: "info", icone: "carregando", texto: "Carregando o avatar" };
  } else if (player.tocando) {
    const progresso = player.progresso && player.progresso.total > 0 ? ` (sinal ${player.progresso.atual} de ${player.progresso.total})` : "";
    estado = { tipo: "info", icone: "sinalizando", texto: `Sinalizando${progresso}` };
  } else if (resultado !== null && resultado.texto === "") {
    estado = { tipo: "erro", icone: "alerta", texto: "Não ouvimos fala. Fale mais perto do microfone e grave de novo." };
  } else {
    estado = { tipo: "info", icone: "info", texto: "Toque em Gravar e fale" };
  }

  const atual = player.tocando && player.progresso ? player.progresso.atual - 1 : -1;

  return (
    <Layout
      acoes={
        <span className={styles.acoes}>
          <Link to={ROTAS.sinalizar}>Sinalizar</Link>
          <Link to={ROTAS.seguranca}>Segurança</Link>
          <Botao secundario icone="sair" onClick={() => void sairDaConta()}>
            Sair
          </Botao>
        </span>
      }
    >
      <h1 className="visualmente-oculto">Falar</h1>
      <div className={styles.falar}>
        <figure className={styles.palco}>
          {playerOrigin !== null ? (
            // eslint-disable-next-line react/iframe-missing-sandbox -- player em outra origem (127.0.0.1 x localhost; subdomínio próprio em produção), conferida acima; precisa de IndexedDB e blob: (ver docs/adr/004-avatar-vlibras-em-origem-isolada.md)
            <iframe
              ref={iframe}
              className={styles.avatar}
              src={`${playerOrigin}/`}
              title="Avatar sinalizando em Libras"
              sandbox="allow-scripts allow-same-origin"
              allow=""
              referrerPolicy="no-referrer"
            />
          ) : (
            <div className={styles.semAvatar}>
              <p>O avatar não está disponível agora. A tradução aparece só como texto.</p>
            </div>
          )}
        </figure>

        <section className={styles.textos} aria-label="Conversa">
          <div>
            <h2 className={styles.rotulo}>Você disse</h2>
            {resultado?.texto ? <p className={styles.fala}>{resultado.texto}</p> : <p className={styles.vazio}>A sua fala aparece aqui.</p>}
          </div>
          <div>
            <h2 className={styles.rotulo}>Em Libras</h2>
            {resultado && resultado.tokens.length > 0 ? (
              <ol className={styles.glosa}>
                {resultado.tokens.map((token, indice) => (
                  // A posição faz parte da identidade: a glosa pode repetir sinais.
                  <li key={`${String(indice)}-${token}`} aria-current={indice === atual ? "true" : undefined}>
                    {token}
                  </li>
                ))}
              </ol>
            ) : (
              <p className={styles.vazio}>Os sinais aparecem aqui.</p>
            )}
          </div>
        </section>

        <div className={styles.controles}>
          <button
            type="button"
            className={styles.gravar}
            data-estado={gravando ? "gravando" : "parado"}
            // aria-disabled em vez de disabled: o botão continua com o foco de quem usa teclado
            // enquanto o microfone é pedido ou a fala é traduzida (um botão disabled perde o foco).
            aria-disabled={bloqueado && !gravando ? true : undefined}
            onClick={() => {
              if (gravando) gravador.parar();
              else if (!bloqueado) void gravador.iniciar();
            }}
          >
            <Icone nome={gravando ? "parar" : "gravar"} />
            <span>{gravando ? "Parar" : "Gravar"}</span>
          </button>
          <p className={styles.estado} data-tipo={estado.tipo} role="status" aria-live="polite">
            {estado.tipo === "gravando" ? <span className={styles.ponto} aria-hidden="true" /> : <Icone nome={estado.icone} />}
            <span>{estado.texto}</span>
          </p>
        </div>

        <p className={styles.privacidade}>
          O áudio é transcrito e descartado. Nada fica gravado. <Link to={ROTAS.termos}>Termos</Link>
        </p>

        <p className={styles.creditos}>
          Sinais do VLibras (LAViD/UFPB), licença GPL-3.0. <Link to={ROTAS.creditos}>Créditos e licenças</Link>
        </p>
      </div>
    </Layout>
  );
}
