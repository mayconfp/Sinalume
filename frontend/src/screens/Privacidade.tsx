import { Link } from "react-router";

import { ROTAS } from "../routes";
import { Icone } from "../ui/icons";
import { Layout } from "../ui/Layout";
import styles from "../ui/Texto.module.css";

/**
 * Rascunho da política de privacidade (docs/architecture.md). Pendente de revisão jurídica.
 * Descreve o que o código faz hoje; quando o código mudar, este texto muda junto.
 */
export function Privacidade() {
  return (
    <Layout estreito>
      <h1 className={styles.titulo}>Política de privacidade</h1>
      <p className={styles.aviso} role="note">
        <Icone nome="info" />
        <span>Rascunho, pendente de revisão jurídica. Este texto ainda vai mudar.</span>
      </p>
      <div className={styles.texto}>
        <h2 className={styles.subtitulo}>O que guardamos</h2>
        <ul>
          <li>O seu e-mail, cifrado, e a sua senha, só como hash (Argon2id). Ninguém consegue ler a senha.</li>
          <li>Os aparelhos em que você entrou: quando entrou e quando usou por último.</li>
          <li>As chamadas de vídeo: quando aconteceram e quem participou. Nunca o vídeo, o áudio ou as legendas.</li>
          <li>Um registro de acessos (entrada, troca de senha, exportação), com o endereço IP só em forma de hash.</li>
          <li>A data em que você aceitou os termos e declarou ser maior de 18 anos.</li>
        </ul>

        <h2 className={styles.subtitulo}>O que nunca guardamos</h2>
        <ul>
          <li>Áudio, vídeo e imagem da câmera.</li>
          <li>O que você falou ou sinalizou: transcrições, sinais, glosas e frases ficam só na sua tela.</li>
          <li>Nada da conversa fica no seu navegador (nem em armazenamento local nem em cache).</li>
        </ul>

        <h2 className={styles.subtitulo}>Como cada recurso trata os dados</h2>
        <ul>
          <li>
            <strong>Falar:</strong> o áudio vai ao nosso servidor só quando você toca em Gravar, é transcrito na memória
            e descartado.
          </li>
          <li>
            <strong>Sinalizar:</strong> o sinal é reconhecido no seu aparelho. Se o aparelho estiver lento demais para
            reconhecer, a imagem da câmera pode ser processada no nosso servidor, quadro a quadro e só na memória: nada é
            gravado, e cada quadro é descartado na hora. O aviso fica junto da câmera, e você pode desligar essa
            opção a qualquer momento ("Usar o servidor quando o aparelho estiver lento"). Se o
            aparelho não conseguir classificar o sinal, vão ao servidor só números derivados das mãos, do corpo e da
            expressão do rosto, usados para reconhecer o sinal e descartados.
          </li>
          <li>
            <strong>Montar frase:</strong> só os sinais reconhecidos (a glosa) vão a um provedor de inteligência
            artificial, que monta a frase em português. Nunca o seu e-mail ou outro dado da conta.
          </li>
          <li>
            <strong>Assistente do guia de sinais:</strong> a pergunta que você escreve vai ao mesmo provedor de
            inteligência artificial, sozinha, sem a conversa, sem histórico e sem dado da conta, primeiro para
            conferir se o conteúdo é seguro e depois para ser respondida. Não escreva dados pessoais nela: perguntas
            com CPF, telefone ou e-mail são recusadas antes de sair do nosso servidor. A pergunta e a resposta não
            são guardadas.
          </li>
          <li>
            <strong>Voz da frase:</strong> a frase montada é transformada em voz no nosso próprio servidor, na memória,
            e descartada. Dá para desligar a voz na tela.
          </li>
          <li>
            <strong>Chamada:</strong> o vídeo e o áudio passam pelo servidor de chamadas para chegar à outra pessoa, sem
            gravação. As legendas passam pela sala para chegar à outra pessoa e também não são guardadas.
          </li>
        </ul>

        <h2 className={styles.subtitulo}>Com quem os dados passam</h2>
        <ul>
          <li>
            Provedor de inteligência artificial (OpenAI), só a glosa do "Montar frase" e a pergunta feita ao assistente
            do guia de sinais.
          </li>
          <li>Servidor de chamadas (LiveKit), o vídeo e o áudio das chamadas.</li>
          <li>Hospedagem do servidor e a rede de entrega (Cloudflare), que protegem e levam o tráfego.</li>
          <li>Provedor de e-mail, para os e-mails da conta (confirmação e senha).</li>
        </ul>
        <p>
          Alguns desses serviços ficam fora do Brasil. Isso é transferência internacional de dados (LGPD, art. 33), e a
          retenção de cada provedor é conferida antes do uso em produção.
        </p>

        <h2 className={styles.subtitulo}>Por quanto tempo</h2>
        <ul>
          <li>Aparelhos, links de e-mail e chamadas vencidos são apagados depois de 30 dias.</li>
          <li>Ao apagar a conta, você sai na hora, e os dados são apagados de vez em até 30 dias.</li>
          <li>O registro de acessos fica sem o vínculo com você depois que a conta é apagada.</li>
        </ul>

        <h2 className={styles.subtitulo}>Seus direitos</h2>
        <ul>
          <li>
            Ver e baixar os seus dados, e apagar a conta, a qualquer momento, na tela <Link to={ROTAS.conta}>Conta</Link>.
            Por segurança, as duas ações pedem a sua senha, e cada download dos dados é avisado por e-mail.
          </li>
          <li>Pedir a correção de um dado pelo contato do projeto, no README do repositório.</li>
        </ul>

        <h2 className={styles.subtitulo}>Cookies</h2>
        <p>
          Só os cookies necessários para manter você na conta e proteger os formulários. Sem cookies de propaganda, sem
          analytics e sem scripts de terceiros.
        </p>
      </div>
      <p>
        <Link to={ROTAS.entrar}>Voltar</Link>
      </p>
    </Layout>
  );
}
