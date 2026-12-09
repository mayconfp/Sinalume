# 006. Glosa por regras como padrão, modo neural opcional

**Status:** aceita (2026-11-06).

## Contexto
O `vlibras-translator` 1.3.3 tem dois modos: regras e um modelo neural (105 MB, PyTorch). O checkpoint
neural é um pickle e só carrega com segurança com `weights_only=True`. O pacote tem um fallback para
`weights_only=False`, que executaria código arbitrário de um arquivo adulterado.

## Medidas (10 frases)
- Por regras: mediana de 9 ms por frase, sem modelo extra.
- Neural: mudou o sentido de duas frases e foi cerca de 27 vezes mais lento.
- O pickle só referencia `argparse.Namespace`, `OrderedDict` e funções de reconstrução de tensor: carrega
  com `weights_only=True` mais `safe_globals([argparse.Namespace])`, sem conversão.

## Decisão
- Por regras é o padrão (`GLOSS_DEFAULT_MODE=regras`).
- O modo neural fica configurável e desligado. Ele só carrega com:
  - um loader estrito, sem o fallback do pacote;
  - o SHA-256 do modelo conferido antes;
  - um teste de que um checkpoint malicioso falha.
- Configuração incoerente impede a API de subir (modo neural como padrão com o carregamento desligado).

## Consequências
- Sem dependência de GPU nem de modelo grande para a glosa.
- As glosas dos dois modos ainda precisam da revisão de alguém fluente em Libras antes de escolher o modo
  de produção.
