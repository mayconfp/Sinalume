# Machine learning: reconhecimento de sinais

Como o Sinalume reconhece sinais isolados de Libras pela câmera: dados, extração, normalização, modelo,
medidas, o que foi testado e não funcionou, e como o modelo roda ao vivo. O treino fica em `training/`,
fora da API (comandos em [training/README.md](../training/README.md)). A decisão sobre o modelo está em
[adr/002](adr/002-modelo-de-reconhecimento.md).

## Resumo

- **Vocabulário:** 30 sinais isolados, mais "nenhum sinal".
- **Entrada:** pontos das mãos e do corpo (MediaPipe) e, do rosto, só dados derivados: 52 blendshapes e 3
  ângulos da cabeça.
- **Modelo:** duas GRU pequenas, uma sem rosto e uma com rosto, combinadas por fusão tardia (peso 0,3 no
  rosto).
- **Medidas:**
  - 81,8% de acurácia média por pessoa nunca vista (validação deixando uma pessoa de fora, 17 pessoas);
  - 86,8% nos vídeos de teste separados antes do treino (média de 5 sementes).
- **Ao vivo:** ainda confunde gestos comuns com sinais (ver "Limites").

## Dados

Cada fonte tem a licença registrada em `training/src/treino/fontes.py`, e os arquivos baixados são
conferidos pelos hashes em `training/checksums/` antes do uso. Atribuições completas em
[CREDITS.md](../CREDITS.md).

| Fonte | Licença | Conteúdo | Uso |
| --- | --- | --- | --- |
| MINDS-Libras | CC BY 4.0 | 1.158 vídeos, 20 sinais, 12 pessoas | Treino do modelo adotado |
| IFCE Campus Aracati (dataset-libras) | CC BY 4.0 | 260 vídeos, 10 sinais, 9 pessoas, 3 ângulos | Treino do modelo adotado |
| LIBRAS-EQT-UECE | CC BY-NC 4.0 | 1.355 vídeos, 5 pessoas | Só no perfil de pesquisa `gratuito`, fora do modelo adotado |
| Synae (Sinais da Trilha) | CC BY 4.0 | um vídeo por sinal | Só teste externo |
| Slovo (língua de sinais russa) | licença própria derivada da CC BY-SA 4.0 | 20 mil vídeos, 194 pessoas | Pré-treino em pesquisa, não adotado |
| PopSign ASL v1.0 | CC BY 4.0 | ~200 mil vídeos, 250 sinais, 47 pessoas | Pré-treino em pesquisa (extração em andamento) |
| Gravações próprias de webcam | consentimento registrado | só pontos, sem vídeo | Avaliação e "nenhum sinal" |

- A divisão em treino, validação e teste é **por pessoa** (`training/divisao.json`): ninguém aparece em
  dois conjuntos.
- As gravações de webcam guardam só landmarks; o vídeo fica na memória e é descartado. O consentimento é
  pedido na primeira gravação e fica registrado junto dos dados. Os sinais gravados na webcam servem só
  para avaliação, nunca para treino.
- Os perfis de treino (`cc-by`, `gratuito`) definem quais fontes entram. Cada modelo registra no
  `modelo.json` as fontes e as licenças usadas. Pesos treinados com fonte NC levam aviso de uso não
  comercial e não são publicados.

## Extração

- MediaPipe Tasks 1.2.3: `HandLandmarker` e `PoseLandmarker` no modo VIDEO e `FaceLandmarker` no modo IMAGE,
  sobre um recorte quadrado da cabeça.
  - O recorte é centrado no nariz da pose, com lado de 2,5 × a distância entre os ombros.
  - Sem pose, o quadro fica sem rosto.
- Quadro reduzido a no máximo 720 px de altura.
- **Do rosto, só os 52 blendshapes e os 3 ângulos da cabeça** (guinada, arfagem e rolagem), calculados da
  matriz de transformação. A matriz, a translação e a malha de 478 pontos são descartadas na extração:
  rosto é dado biométrico (LGPD).
- O extrator é versionado (versão 4 hoje). O mesmo extrator roda no treino, no servidor (com teste de
  paridade) e, em TypeScript, no navegador. Os `.npz` gerados entram num manifesto SHA-256, conferido antes
  do treino.

## Normalização (versão 3)

- **Recorte do sinal** no vídeo: do primeiro ao último quadro com mão fora do repouso. O repouso é
  detectado pela altura do pulso e pela velocidade.
- **Origem e escala** pelos ombros: a posição e a distância da pessoa à câmera não importam.
- **Reamostragem** para 32 quadros, com indicadores de presença de cada mão.
- **Resultado:** tensor de 32 × 101 (mãos e corpo) ou 32 × 178 (com o rosto). As 101 primeiras colunas são
  as mesmas nos dois.
- **Rosto relativo à pessoa:** blendshapes e ângulos menos a mediana dos quadros com rosto da própria
  janela do sinal, para o modelo não aprender o rosto em repouso de cada um.
- **Aumento de dados** com a mão parada, para o modelo não confundir uma mão parada com um sinal.
- **Paridade:** a normalização em TypeScript bate exatamente com o `normalizar.py`. O fixture sintético é
  gerado pelo Python, e um teste impede que ele fique desatualizado.

## Modelos

- **Linha de base:** Random Forest (300 árvores).
- **GRU:** 2 camadas de 128 unidades, 32 passos; usa o último estado mais a média no tempo.
  - Treino com AdamW e parada depois de 25 épocas sem melhora.
  - O limite de confiança é escolhido na validação.
- **Modelo adotado: fusão tardia de duas GRU.**
  - Uma sem rosto (101 atributos).
  - Uma com rosto (178 atributos), treinada com ModDrop e uma cabeça adversária que tenta reconhecer a
    pessoa; a inversão de gradiente desencoraja o modelo de aprender quem sinaliza.
  - Combinação pela log-probabilidade: `0,7 · mãos + 0,3 · rosto`. Com peso 0 no rosto, o resultado volta
    a ser o do modelo sem rosto, sem retreinar.
- Checkpoints em `safetensors`. A exportação (`python -m treino.exportar_signs`) grava os pesos em `.npz`,
  só arrays, e um `signs.json` com classes, peso da fusão, limite, versões, hashes dos `.task` e licenças.

## Medidas

### Critério fixado antes dos resultados

Cada etapa de treino registrou o critério de aceite **antes** de rodar, comparado com o modelo anterior:
- acurácia;
- F1 macro;
- erros que caem num sinal de outra base (sinal de atalho pelo estilo do vídeo);
- pior pessoa;
- diferença entre treino e validação;
- vazamento da identidade da pessoa.

Nenhum limite foi mudado depois de ver o resultado.

### Validação deixando uma pessoa de fora (17 pessoas, semente 0)

| Configuração | Média por pessoa |
| --- | --- |
| Só mãos e corpo | 78,5% |
| Fusão 0,1 / 0,2 / **0,3** / 0,5 | 79,6 / 80,8 / **81,8** / 82,1% |
| Portão aprendido 0,5 / 0,7 / 0,9 | 78,5 / 80,5 / 80,6% |

A 0,3 foi escolhida porque a 0,5 fica a menos de 0,5 ponto dela, e a regra fixada antes manda ficar com
o peso menor.

### Teste final (vídeos separados antes do treino, 5 sementes)

| Modelo | Acurácia | F1 macro | Erros em outra base | Pior pessoa | Treino − validação | Synae |
| --- | --- | --- | --- | --- | --- | --- |
| Sem rosto | 84,1% | 82,8% | 19,5% | 80,7% | 11,7 | 18 de 45 |
| Fusão 0,3 (adotado) | 86,8% | 85,7% | 20,0% | 83,1% | 11,0 | 16 de 45 |

- A fusão **não passou em um item** do critério: erros em outra base, 20,0% contra 19,5%. Ela foi adotada
  pelo ganho em acurácia, F1 e pior pessoa, e a falha fica registrada.
- O vazamento medido só pelo rosto, no modelo com rosto, é de 37,7%.
- No Synae (teste externo, 9 vídeos × 5 sementes), a generalização para uma fonte nova é fraca em todas as
  configurações. Com um vídeo por sinal, isso é indicação, não medida.
- **Ruído de semente:** o desvio entre sementes, de 1 a 2,5 pontos, é do tamanho de várias diferenças
  medidas. Por isso as comparações usam 5 sementes.

### Quadros por segundo mínimo

O modelo adotado, no teste, com os vídeos reamostrados:

| Quadros por segundo | Acurácia | Média por pessoa | Pior pessoa |
| --- | --- | --- | --- |
| 30,3 | 88,6% | 89,9% | 84,5% |
| 15,2 | 87,5% | 89,6% | 80,0% |
| 10,1 | 87,1% | 88,1% | 80,0% |
| 7,6 | 86,3% | 88,1% | 80,0% |
| 6,1 | 87,8% | 89,1% | 80,0% |

O reconhecimento ao vivo aceita a partir de 6 quadros por segundo, o menor valor medido.

## O que foi testado e não foi adotado

- **Rosto cru na GRU:** com os blendshapes sem tirar a mediana da pessoa, a acurácia caiu 12 a 18 pontos.
  A diferença entre treino e validação subiu de 11,2 para 32,2 pontos: o modelo aprendia a pessoa, não o
  sinal. A versão relativa à janela e a cabeça adversária corrigiram isso.
- **Mais sinais com o LIBRAS-EQT-UECE (perfil `gratuito`, 74 classes):**
  - ganhou 0,7 ponto de acurácia e 2,0 de F1;
  - os erros em outra base subiram de 19,1% para 25,4%, e nos sinais do EQT a acurácia em pessoa nova
    ficou entre 45% e 49% (só 3 pessoas no treino);
  - não passou, e a licença não comercial também pesa.
- **Pré-treino no Slovo:** diminuiu o vazamento da pessoa e melhorou o teste externo (Synae 26 de 45), mas
  não passou no critério (83,4% ± 3,2) e ficou instável entre sementes.
- **Pré-treino no PopSign ASL:**
  - o primeiro piloto não passou no limite de detecção de mãos fixado antes (48,6% dos quadros contra
    80%);
  - o diagnóstico mostrou que as mãos ficam fora do quadro antes e depois do sinal, mas que, na janela
    usada no treino, há mão em 84% dos quadros, no nível do MINDS e do IFCE;
  - um segundo piloto, com critério fixado antes e medido nessa janela, levou à extração completa, que é
    retomável pacote a pacote e está em andamento;
  - a variante com esse pré-treino só substitui o modelo atual se passar no mesmo critério.
- **Normalização v3 contra v2:** não atingiu dois itens do critério (uma pessoa do MINDS e a GRU no
  teste, com semente única). Foi mantida porque, com 5 sementes, a diferença geral cabe no ruído, e os
  erros em sinais da outra base caíram pela metade (37,9% → 19,0%).

## Ao vivo

- **Recorte do sinal na câmera:**
  - o sinal começa quando uma mão sai do repouso (mesma regra do treino);
  - termina quando as mãos voltam ao repouso ou saem do quadro por 0,4 s, ou quando passa de 4 s;
  - começo e fim levam 0,3 s de folga, como nos vídeos do treino.
- O rosto entra pela mediana da janela do sinal, como no `normalizar.py`.
- A classificação roda no aparelho, com a GRU em TypeScript, ou no servidor, com a GRU em numpy. Os dois
  portes são testados contra o PyTorch. Onde cada etapa roda: [balanceamento.md](balanceamento.md).
- **Pesos no navegador:**
  - só de modelo sem dado de usuário e com todas as licenças numa lista fechada
    (`LICENCAS_REDISTRIBUIVEIS`: CC-BY-4.0 e CC0-1.0, em `backend/src/module/signs/pesos_web.py`);
  - entregues só com login, com rate limit próprio e sem cache;
  - lidos no worker por um leitor estrito: formato, versões, dimensões com teto, tamanho exato e valores
    finitos;
  - fora disso, a rota responde 404 e a classificação fica no servidor.
- **Privacidade:** blendshapes e ângulos da cabeça são usados e descartados no aparelho; nunca vão para
  logs nem para o LLM.

## Limites

- **"Nenhum sinal" ao vivo:**
  - no treino, "nenhum sinal" é só trecho sem mãos;
  - na webcam, 19 de 20 gestos comuns (acenar, contar nos dedos, mão aberta) viraram algum dos 30 sinais,
    10 deles com confiança acima de 0,9;
  - um limite de confiança não resolve sozinho;
  - a correção planejada é treinar com gravações desses gestos (só pontos) e medir em sessões de webcam
    separadas.
- **Vocabulário:** 30 sinais isolados; sinalização contínua não é reconhecida.
- **Pessoas:** poucas por sinal nos datasets abertos; o desempenho cai com quem grava de outro jeito.
- **Expressão facial gramatical** (pergunta, negação, intensidade) não é reconhecida como tal; o rosto só
  ajuda a distinguir sinais.
- **Revisão por pessoa fluente:** alguns mapeamentos de rótulos (BANCO e CINCO no Synae, pastas
  `a_conferir` do EQT) ainda dependem dela.
