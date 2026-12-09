# Treino do classificador de sinais

Projeto separado da API (Python 3.12, `uv`). Dados, modelo e medidas:
[docs/machine-learning.md](../docs/machine-learning.md).
Datasets e atribuição: [CREDITS.md](../CREDITS.md).

Todos os dados ficam em `SINALUME_DATA_DIR` (no `.env` da raiz), fora do repositório. Os scripts se
recusam a usar uma pasta dentro do repositório.

```bash
cd training
uv sync --frozen                                    # torch só de CPU, do índice do PyTorch

uv run python -m treino.fontes tudo                 # baixa IFCE e MINDS (RGB), confere os hashes
uv run python -m treino.extrair tudo                # landmarks (MINDS: um zip extraído por vez)
uv run python -m treino.manifesto                   # confere o SHA-256 de cada arquivo de landmarks

uv run python -m treino.webcam --listar             # câmeras e sinais do vocabulário
uv run python -m treino.webcam --sessao 1 --nenhum --tomadas 20    # "nenhum sinal"
uv run python -m treino.webcam --sessao 1 --sinais AMOR,AZUL       # avaliação na sua câmera

uv run python -m treino.treinar                     # RF + GRU, relatório e pesos em execucoes/
uv run pytest -q
```

- A webcam grava só landmarks: o vídeo fica na memória e é descartado. Na primeira gravação o
  script pede o consentimento, que fica registrado junto dos dados.
- "Nenhum sinal": as sessões 1, 2 e 3 vão para treino, validação e teste (`divisao.json`); grave
  pelo menos três sessões, em momentos e lugares diferentes.
- Os pesos saem em `safetensors` com `modelo.json` (classes, limite de confiança, versões do
  extrator e da normalização) e `modelo.sha256`.
- Mudou o extrator ou a normalização: suba a versão em `landmarks.py` ou `normalizar.py`. O
  navegador e o servidor precisam fazer exatamente a mesma coisa (os fixtures de paridade conferem).
