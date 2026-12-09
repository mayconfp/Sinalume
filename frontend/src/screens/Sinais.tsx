/**
 * Tela "Sinais que eu reconheço": a lista dos sinais que a câmera reconhece, o avatar mostrando cada um e o
 * assistente que tira dúvidas sobre os sinais (docs/adr/011-assistente-com-agno.md).
 *
 * A pergunta e a resposta ficam só no estado desta tela (somem ao sair) e são sempre renderizadas como texto.
 * O selo "a câmera reconhece" vem da lista do servidor, nunca do texto do assistente.
 */
import { useEffect, useId, useRef, useState } from "react";

import { MAX_PERGUNTA, perguntarAoAssistente, type RespostaAssistente } from "../api/assistente";
import { mensagemDeErro } from "../api/mensagens";
import { buscarVocabulario, type Vocabulario } from "../api/sinais";
import { Avatar, useOrigemDoPlayer } from "../player/Avatar";
import { usePlayer } from "../player/usePlayer";
import { AppLayout } from "../ui/AppLayout";
import { AvisoTraducao } from "../ui/AvisoTraducao";
import { Botao } from "../ui/Botao";
import { Icone } from "../ui/icons";
import styles from "./Sinais.module.css";

type Lista = { estado: "carregando" } | { estado: "pronta"; sinais: Vocabulario["sinais"] } | { estado: "erro"; texto: string };

export function Sinais() {
  const playerOrigin = useOrigemDoPlayer();
  const iframe = useRef<HTMLIFrameElement | null>(null);
  const player = usePlayer(iframe, playerOrigin);
  const [lista, setLista] = useState<Lista>({ estado: "carregando" });
  const [mostrando, setMostrando] = useState<string | null>(null);

  useEffect(() => {
    const controle = new AbortController();
    buscarVocabulario(controle.signal).then(
      (dados) => {
        setLista({ estado: "pronta", sinais: dados.sinais });
      },
      (error: unknown) => {
        if (!controle.signal.aborted) setLista({ estado: "erro", texto: mensagemDeErro(error) });
      },
    );
    return () => {
      controle.abort();
    };
  }, []);

  const avatarCarregando = playerOrigin !== null && !player.pronto && player.erro === null;
  const avatarIndisponivel = playerOrigin === null || player.erro !== null;

  function mostrar(nome: string, glosa: readonly string[]) {
    if (player.sinalizar(glosa)) setMostrando(nome);
  }

  let estado: string;
  if (avatarIndisponivel) estado = "O avatar não está disponível agora.";
  else if (avatarCarregando) estado = "Carregando o avatar";
  else if (player.tocando && mostrando !== null) estado = `Mostrando ${mostrando}`;
  else estado = "Toque num sinal para ver no avatar";

  return (
    <AppLayout titulo="Sinais que eu reconheço">
      <div className={styles.sinais}>
        <section className={styles.margem} aria-labelledby="titulo-lista">
          <h2 id="titulo-lista" className={styles.lado}>
            A câmera reconhece
          </h2>
          {lista.estado === "carregando" && <p className={styles.vazio}>Carregando os sinais</p>}
          {lista.estado === "erro" && (
            <p className={styles.erro} role="alert">
              {lista.texto}
            </p>
          )}
          {lista.estado === "pronta" && (
            <ul className={styles.pilulas}>
              {lista.sinais.map((sinal) => (
                <li key={sinal.nome}>
                  {sinal.avatar !== null ? (
                    <button
                      type="button"
                      className={styles.pilula}
                      aria-current={player.tocando && mostrando === sinal.nome ? "true" : undefined}
                      aria-disabled={avatarIndisponivel || avatarCarregando ? true : undefined}
                      onClick={() => {
                        if (!avatarIndisponivel && !avatarCarregando && sinal.avatar) mostrar(sinal.nome, sinal.avatar);
                      }}
                    >
                      {sinal.nome}
                    </button>
                  ) : (
                    <span className={styles.pilulaSemAvatar}>
                      {sinal.nome}
                      <span className={styles.motivo}>sem animação no avatar</span>
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}

          <h3 className={styles.rotulo}>Como fazer</h3>
          <ul className={styles.dicas}>
            <li>Apareça da cintura para cima, com as duas mãos e o rosto na imagem.</li>
            <li>Um sinal por vez: comece e termine com as mãos abaixadas.</li>
            <li>Prefira luz de frente e um fundo liso.</li>
          </ul>
          <p className={styles.nota}>
            O avatar mostra a forma do VLibras. Nos vídeos usados no treino, o sinal pode variar um pouco (região,
            mão dominante).
          </p>
        </section>

        <section className={styles.margem} aria-labelledby="titulo-avatar">
          <h2 id="titulo-avatar" className={styles.lado}>
            Avatar
          </h2>
          <figure className={styles.palco}>
            {playerOrigin !== null ? (
              <Avatar iframe={iframe} origem={playerOrigin} className={styles.avatar} />
            ) : (
              <div className={styles.semAvatar}>
                <p>O avatar não está disponível agora.</p>
              </div>
            )}
          </figure>
          <p className={styles.estado} role="status" aria-live="polite">
            <Icone nome={player.tocando ? "sinalizando" : avatarCarregando ? "carregando" : "info"} />
            <span>{estado}</span>
          </p>

          <Assistente
            mostrar={mostrar}
            podeMostrar={!avatarIndisponivel && !avatarCarregando}
            mostrando={player.tocando ? mostrando : null}
          />
        </section>
      </div>
    </AppLayout>
  );
}

interface AssistenteProps {
  mostrar: (nome: string, glosa: readonly string[]) => void;
  podeMostrar: boolean;
  mostrando: string | null;
}

/** O painel do assistente: uma pergunta por vez, sem histórico. */
function Assistente({ mostrar, podeMostrar, mostrando }: AssistenteProps) {
  const id = useId();
  const [pergunta, setPergunta] = useState("");
  const [enviando, setEnviando] = useState(false);
  const [resposta, setResposta] = useState<RespostaAssistente | null>(null);
  const [erro, setErro] = useState<string | null>(null);
  const envio = useRef<AbortController | null>(null);

  useEffect(
    () => () => {
      envio.current?.abort();
    },
    [],
  );

  const texto = pergunta.trim();
  const podeEnviar = texto.length > 0 && texto.length <= MAX_PERGUNTA && !enviando;

  function enviar() {
    if (!podeEnviar) return;
    envio.current?.abort();
    const controle = new AbortController();
    envio.current = controle;
    setEnviando(true);
    setErro(null);
    setResposta(null);
    perguntarAoAssistente(texto, controle.signal).then(
      (dados) => {
        setEnviando(false);
        setResposta(dados);
      },
      (error: unknown) => {
        if (controle.signal.aborted) return;
        setEnviando(false);
        setErro(mensagemDeErro(error, "assistente"));
      },
    );
  }

  return (
    <div className={styles.assistente}>
      <h3 className={styles.rotulo}>Pergunte sobre os sinais</h3>
      <form
        className={styles.formulario}
        onSubmit={(evento) => {
          evento.preventDefault();
          enviar();
        }}
      >
        <label className="visualmente-oculto" htmlFor={`${id}-pergunta`}>
          Sua pergunta
        </label>
        <textarea
          id={`${id}-pergunta`}
          className={styles.pergunta}
          value={pergunta}
          maxLength={MAX_PERGUNTA}
          rows={2}
          autoComplete="off"
          spellCheck
          placeholder="Ex.: como faço o sinal de amor?"
          aria-describedby={`${id}-aviso ${id}-contador`}
          onChange={(evento) => {
            setPergunta(evento.target.value);
          }}
          onKeyDown={(evento) => {
            if (evento.key === "Enter" && !evento.shiftKey) {
              evento.preventDefault();
              enviar();
            }
          }}
        />
        <div className={styles.linhaEnvio}>
          <span id={`${id}-contador`} className={styles.contador}>
            {pergunta.length} de {MAX_PERGUNTA}
          </span>
          <Botao type="submit" icone="traduzindo" aria-disabled={!podeEnviar ? true : undefined} aria-busy={enviando}>
            {enviando ? "Perguntando" : "Perguntar"}
          </Botao>
        </div>
        <p id={`${id}-aviso`} className={styles.nota}>
          Não envie dados pessoais. A pergunta vai a um provedor de inteligência artificial e não fica guardada no
          Sinalume.
        </p>
      </form>

      <div aria-live="polite">
        {erro !== null && (
          <p className={styles.erro} role="alert">
            {erro}
          </p>
        )}
        {resposta !== null && (
          <div className={styles.resposta}>
            {/* Sempre texto, nunca HTML (saída do LLM). */}
            <p className={styles.textoResposta}>{resposta.resposta}</p>
            {resposta.sinais.length > 0 && (
              <ul className={styles.sinaisResposta}>
                {resposta.sinais.map((sinal) => (
                  <li key={sinal.nome}>
                    <button
                      type="button"
                      className={styles.pilula}
                      aria-current={mostrando === sinal.nome ? "true" : undefined}
                      aria-disabled={!podeMostrar ? true : undefined}
                      onClick={() => {
                        if (podeMostrar) mostrar(sinal.nome, sinal.avatar);
                      }}
                    >
                      Ver {sinal.nome}
                    </button>
                    <span className={styles.selo} data-reconhecido={sinal.reconhecido ? "sim" : "nao"}>
                      {sinal.reconhecido ? "a câmera reconhece" : "só no avatar"}
                    </span>
                  </li>
                ))}
              </ul>
            )}
            <AvisoTraducao curto />
          </div>
        )}
      </div>
    </div>
  );
}
