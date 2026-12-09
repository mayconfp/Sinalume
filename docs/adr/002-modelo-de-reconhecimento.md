# 002. Duas GRU sobre landmarks, com o rosto só derivado e fusão 0,3

**Status:** aceita (2026-11-29).

## Contexto
- Não existe modelo pronto e confiável para Libras → texto. Os datasets abertos usados têm 30 sinais e
  poucas pessoas (MINDS-Libras e IFCE, CC BY 4.0).
- O rosto ajuda a distinguir sinais, mas é dado biométrico, e os blendshapes crus identificam a pessoa: na
  GRU, eles derrubaram a acurácia em 12 a 18 pontos, com o modelo aprendendo quem sinaliza.

## Opções avaliadas (com critério de aceite fixado antes)
- GRU só com mãos e corpo.
- GRU com o rosto relativo à janela do sinal, ModDrop e cabeça adversária de sinalizador.
- Fusão tardia das duas, com pesos de 0,1 a 0,5, e portão aprendido.
- Pré-treino no Slovo.
- Random Forest como linha de base.

## Medidas
- **Validação deixando uma pessoa de fora (17 pessoas):** 78,5% sem rosto; 81,8% com a fusão 0,3; 82,1%
  com a 0,5. A regra fixada antes manda ficar com o peso menor quando a diferença é menor que 0,5 ponto.
- **Teste final, 5 sementes, fusão 0,3:** acurácia 86,8%, F1 85,7% e pior pessoa 83,1%, contra 84,1%,
  82,8% e 80,7% sem rosto.

## Decisão
Fusão tardia 0,3: `0,7 · log p(mãos) + 0,3 · log p(rosto)`. Do rosto, só os 52 blendshapes e os 3 ângulos
da cabeça, relativos à mediana da janela do sinal.

A fusão **falhou em um item do critério**: erros em outra base, 20,0% contra 19,5%. Foi adotada pelo ganho
nos outros itens, com a falha registrada. O critério não foi alterado.

## Consequências
- Dois modelos rodam ao vivo. Com peso 0 no rosto, o resultado volta ao modelo sem rosto, sem retreinar.
- **Riscos registrados:**
  - teste externo (Synae) com 16 de 45 contra 18 de 45 sem rosto;
  - vazamento da pessoa, medido só pelo rosto, de 37,7%.
- Qualquer troca de modelo exige um critério novo, fixado antes de qualquer resultado.

Detalhes: [machine-learning.md](../machine-learning.md).
