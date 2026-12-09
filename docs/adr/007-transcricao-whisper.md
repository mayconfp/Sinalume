# 007. Whisper large-v3-turbo local, com a API como opção

**Status:** aceita (2026-12-04).

## Contexto
No primeiro teste pelo celular, um nome próprio e uma palavra comum saíram errados. Com áudio limpo, o
modelo `small` acertava as palavras comuns: o erro vinha da captura (microfone, distância, ruído e taxa de
bits). O ponto fraco continuava em palavras pouco comuns e de fora.

## Medidas
**Captura:** beam 1 → 5 não mudou o tempo; a captura passou a ser mono, com ganho automático, a 128 kbit/s.

**Modelos,** em 8 frases neutras do dia a dia (com Pix, WhatsApp, CPF e metrô), áudio sintético limpo,
int8 na CPU, beam 5, com a máquina ocupada por outra tarefa:

| Modelo | Palavras erradas | Tempo médio por frase |
| --- | --- | --- |
| small | 2 de 82 | 23 s |
| large-v3-turbo | 0 de 82 | 55 s |

## Decisão
- `large-v3-turbo` (MIT), fixado por revisão e conferido por SHA-256, no lugar do `small`.
- Transcrição pela API da Groq como opção de configuração (`TRANSCRIPTION_PROVIDER=groq`), desligada por
  padrão.
  - Vai só o trecho com fala, em WAV sem metadados, para um endereço fixo, sem seguir redirecionamento.
  - É transferência internacional de dados: só é ligada com a política de privacidade citando o provedor.

## Consequências
- Custo de cerca de 2,4 vezes o tempo do `small`. Com a CPU livre, a estimativa é de poucos segundos por
  frase; ainda falta medir.
- Voltar ao `small` é só configuração (o manifesto dele continua no repositório).
- Nomes próprios continuam o ponto fraco; uma lista de palavras do usuário (`hotwords`) exigiria tabela
  nova, com RLS e criptografia.
