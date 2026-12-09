# Ajuda do Sinalume

Texto fixo que a ferramenta `consultar_ajuda` devolve ao assistente, por tema. Cada seção começa com
`## ` e o nome do tema. Trocar este texto exige rodar de novo a avaliação (`scripts/eval_assistant.py`).

## enquadramento

Para a câmera reconhecer o sinal, apareça da cintura para cima, com as duas mãos e o rosto dentro da
imagem. Fique a um ou dois passos da câmera e evite cortar as mãos na borda.

## luz

Pouca luz, luz forte atrás de você (contraluz) ou um fundo cheio de coisas atrapalham o reconhecimento.
Prefira a luz vindo da frente e um fundo liso.

## um_sinal_por_vez

O Sinalume reconhece um sinal de cada vez. Comece com as mãos abaixadas, faça o sinal e abaixe as mãos
de novo antes do próximo. Sinais emendados, como numa conversa corrida, ainda não são reconhecidos.

## vocabulario

A câmera reconhece hoje 30 sinais isolados. O avatar conhece muito mais: cerca de 23 mil sinais do
VLibras. Um sinal que o avatar mostra pode não estar entre os que a câmera reconhece. Gestos que não são
sinais, como acenar ou coçar o rosto, às vezes viram um dos 30 sinais.

## privacidade

A imagem da câmera não é gravada. O reconhecimento roda no próprio aparelho sempre que dá; quando o
aparelho está lento, o quadro vai ao servidor, é processado na memória e descartado. As perguntas feitas
a este assistente vão a um provedor de inteligência artificial e não são guardadas pelo Sinalume.

## limitacoes

O reconhecimento ainda erra, principalmente com pessoas, câmeras e luz diferentes das usadas no treino,
e não entende as expressões do rosto como parte da gramática. A tradução automática não substitui um
intérprete de Libras.
