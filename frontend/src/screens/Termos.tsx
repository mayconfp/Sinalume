import { Link } from "react-router";

import { ROTAS } from "../routes";
import { Icone } from "../ui/icons";
import { Layout } from "../ui/Layout";
import styles from "../ui/Texto.module.css";

/** Rascunho dos termos de uso. Pendente de revisão jurídica (decisão 1 do docs/architecture.md). */
export function Termos() {
  return (
    <Layout estreito>
      <h1 className={styles.titulo}>Termos de uso</h1>
      <p className={styles.aviso} role="note">
        <Icone nome="info" />
        <span>Rascunho, pendente de revisão jurídica. Este texto ainda vai mudar.</span>
      </p>
      <div className={styles.texto}>
        <h2 className={styles.subtitulo}>O que o Sinalume faz</h2>
        <p>
          O Sinalume ajuda pessoas ouvintes e pessoas surdas a conversar. Você fala, o Sinalume transcreve a sua
          fala e um avatar mostra a frase em Libras.
        </p>
        <h2 className={styles.subtitulo}>Sua voz</h2>
        <ul>
          <li>O áudio é enviado ao nosso servidor só quando você toca em Gravar.</li>
          <li>O áudio é transcrito só em memória. Ele não é gravado em disco, em banco de dados nem em registros.</li>
          <li>O texto transcrito e a glosa voltam só para a sua tela e não ficam guardados.</li>
          <li>Nada da conversa fica guardado no seu navegador.</li>
        </ul>
        <h2 className={styles.subtitulo}>Sua conta</h2>
        <ul>
          <li>Guardamos o seu e-mail e a sua senha protegida, para você entrar.</li>
          <li>Você pode apagar a sua conta quando quiser.</li>
          <li>Neste momento, a conta é só para maiores de 18 anos.</li>
        </ul>
        <h2 className={styles.subtitulo}>O reconhecimento de sinais</h2>
        <ul>
          <li>Para reconhecer os sinais no seu aparelho, o app recebe o modelo de reconhecimento.</li>
          <li>O modelo é para uso dentro do Sinalume. Não é permitido extrair, copiar ou redistribuir o modelo.</li>
          <li>
            Se o seu aparelho estiver lento, a imagem da câmera pode ser processada no nosso servidor, só na memória e
            sem gravação. Você pode desligar isso na tela; o reconhecimento fica então só no aparelho.
          </li>
        </ul>
      </div>
      <p>
        <Link to={ROTAS.cadastro}>Voltar para o cadastro</Link>
      </p>
    </Layout>
  );
}
