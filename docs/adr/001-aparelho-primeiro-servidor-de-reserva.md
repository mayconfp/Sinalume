# 001. Reconhecimento no aparelho, com o servidor de reserva

**Status:** aceita (2026-12-05). Substitui a primeira versão, de 2026-11-29, que classificava no servidor.

## Contexto
O reconhecimento tem duas etapas: a extração dos pontos (MediaPipe, a cada quadro, pesada) e a
classificação (duas GRU, uma vez por sinal, leve). A imagem da câmera é dado pessoal, e o rosto é dado
biométrico.

A primeira versão extraía no navegador e mandava o tensor normalizado ao servidor (`POST
/signs/classificar`). Pelo túnel de teste, a ida e volta levava de 0,3 a 0,8 s por sinal.

Num celular Android, a extração ficou em 1,7 quadro por segundo, e nenhum sinal era reconhecido.

## Opções
1. **Tudo no servidor:** o vídeo sai sempre do aparelho, com o custo de servidor proporcional ao uso.
2. **Tudo no aparelho:** privacidade máxima, mas aparelhos fracos ficam sem reconhecimento.
3. **Aparelho primeiro, servidor de reserva**, decidido por medida, com a pessoa podendo desligar o
   servidor.

## Decisão
Opção 3.
- **Classificação:**
  - no aparelho, com os pesos entregues só com login, rate limit, sem cache e só de modelo com licenças
    redistribuíveis;
  - no servidor quando não há pesos ou quando classificar passa de 150 ms.
- **Extração:**
  - no aparelho, com a GPU tentada antes da CPU;
  - vai para o servidor (WebSocket `/signs/ao-vivo`, JPEG reduzido, só na memória) quando o aparelho fica
    abaixo de 10 quadros por segundo;
  - volta ao aparelho quando ele aguenta.

## Medidas que sustentam
- **GRU no aparelho:** cerca de 24 ms por sinal no notebook, com paridade testada contra o PyTorch.
- **GPU × CPU:** a diferença nos pontos é menor que o movimento entre quadros vizinhos.
- **JPEG 0,7 × quadro cru:** mesmas mãos em 93,9% dos quadros, diferença menor que a da GPU × CPU.
- **Celular pelo servidor:** 13,6 a 15,5 quadros por segundo.

## Consequências
- Nenhum número do sinal nem do rosto sai do aparelho quando ele dá conta.
- Os pesos do modelo ficam copiáveis por quem tem conta. Por isso, a regra: nunca de modelo treinado com
  dado de usuário, e só com licenças numa lista fechada.
- A imagem da câmera pode sair do aparelho, só na memória do servidor; a regra de privacidade, a política e
  os termos foram atualizados, com uma opção visível para desligar.
- O servidor precisa do MediaPipe (e das bibliotecas EGL/GLES no Linux) e de limites de sessão.

Detalhes: [balanceamento.md](../balanceamento.md).
