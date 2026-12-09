# Limitações e próximos passos

O que o Sinalume ainda não faz, o que está incompleto e o que falta antes de produção. O projeto roda
hoje só em ambiente de desenvolvimento.

## Reconhecimento de sinais

Reconhecer Libras pela câmera é um problema em aberto. O Sinalume não promete traduzir uma conversa livre
em Libras.

- **Vocabulário:** 30 sinais isolados. Uma conversa usa milhares. A direção português → Libras, pelo
  avatar, cobre muito mais que a direção contrária.
- **Dados:**
  - os conjuntos abertos de Libras têm poucas pessoas e poucos sinais;
  - o modelo atual usa o MINDS-Libras e o dataset do IFCE (CC BY 4.0);
  - pré-treinar com bases grandes de outras línguas de sinais (Slovo, PopSign) foi testado e ainda não
    superou o modelo atual (ver [machine-learning.md](machine-learning.md)).
- **"Nenhum sinal" ao vivo:** acenar, contar nos dedos ou coçar o rosto viram algum dos 30 sinais, quase
  sempre com confiança alta (19 de 20 gestos, medido na webcam). No treino, "nenhum sinal" era só a mão
  fora da imagem.
- **Sinalização contínua:** os sinais precisam vir um de cada vez, com a mão parando entre eles. Numa
  conversa, eles vêm emendados, e cada um muda conforme o de antes e o de depois.
- **Expressão facial:** em Libras, o rosto faz parte da gramática (pergunta, negação, intensidade). O
  modelo usa só dados derivados do rosto e não reconhece essas marcas como gramática.
- **Variação entre pessoas e regiões:** quem sinaliza de outro jeito, ou grava com outra câmera, enquadramento
  e luz, tem mais erros. O teste externo (Synae) indica generalização fraca para fontes novas.
- **Câmera e ambiente:** pouca luz, fundo cheio ou mãos saindo do quadro atrapalham.

## Tradução e voz

- **Frases do LLM:** as frases esperadas do conjunto de avaliação ainda precisam da revisão de alguém
  fluente em Libras, e a avaliação completa com o modelo de produção ainda não foi repetida.
- **Glosa por regras:** a posição do marcador de tempo (`PASSADO`, `FUTURO`) precisa de confirmação de
  alguém fluente; o modo neural do tradutor não foi validado por pessoa fluente.
- **Transcrição:** nomes próprios são o ponto fraco de qualquer reconhecedor de fala; com a CPU ocupada,
  o modelo `large-v3-turbo` fica lento demais para uso.
- **Assistente do guia de sinais:** desligado por padrão, e o conjunto de avaliação
  (`backend/eval/assistente.md`) ainda não rodou com o modelo real. O classificador de injeção (Llama
  Prompt Guard 2) é forte em inglês e nos ataques explícitos em português, mas fraco em paráfrases em
  português; as comuns estão na lista de frases, e as que faltarem ficam para o prompt do sistema e para
  as ferramentas só de leitura ([assistente.md](assistente.md)). Os guardrails de entrada pegam
  ataques e dados pessoais comuns, mas não provam resistência a ataques elaborados: o que limita o dano é
  o assistente só ter ferramentas de leitura e a saída ser conferida no servidor
  ([adr/011](adr/011-assistente-com-agno.md)).
- **Tradução automática não substitui intérprete.** Os Termos do VLibras não autorizam as traduções
  automáticas em aulas, audiências, atos oficiais e vídeos publicados; o app avisa isso onde a tradução
  aparece.

## Desempenho

- **Celular:** num celular Android, o MediaPipe chegou a 1,7 quadro por segundo. O balanceamento manda a
  extração para o servidor nesses casos, mas isso custa servidor (ver [balanceamento.md](balanceamento.md)).
  A medida no celular foi feita só por um túnel de desenvolvimento.
- **Dividir os quadros** entre o aparelho e o servidor ao mesmo tempo não está implementado.
- **Inferência na API:** roda em threads com fila limitada. No timeout, a thread não pode ser interrompida
  e termina em segundo plano; um processo separado é o passo seguinte, se a carga pedir.

## Antes de produção

Itens do roteiro de deploy que ainda não existem. As regras correspondentes estão em
[security.md](security.md), em "Pendências conhecidas".

- **Infraestrutura:**
  - deploy em VPS com nginx e Cloudflare, conforme "Deploy e borda" do [security.md](security.md);
  - imagem Docker da API com `trivy` no CI;
  - alertas de picos de 401/403 e de gasto com LLM;
  - documento de resposta a vazamento de chave.
- **Videochamada:** no desenvolvimento, o vídeo passa pelo LiveKit Cloud, fora do Brasil, só com contas de
  teste. Em produção, é preciso um servidor LiveKit próprio ou citar o LiveKit como operador na política de
  privacidade, com a transferência internacional avaliada (LGPD, art. 33).
- **VLibras:** uso comercial ou publicitário da marca e dos avatares depende de autorização prévia e
  expressa dos responsáveis pelo projeto.
- **Jurídico:** revisão dos Termos de uso e da Política de privacidade.
- **Licença:** depende da análise das licenças do VLibras (ver o README).

## Próximos passos

1. Retreinar com gravações de gestos que não são sinais e calibrar o limite de confiança com webcams de
   pessoas diferentes.
2. Validar com pessoas surdas e com intérpretes, inclusive as frases montadas pelo LLM.
3. Mais sinais por coleta própria:
   - consentimento registrado antes de gravar, inclusive o dos responsáveis por menores;
   - só landmarks;
   - revisão antes do treino;
   - retenção definida.
4. Publicar, com servidor próprio no Brasil e a política de privacidade revisada.
