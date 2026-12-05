# Segurança

O Sinalume é um MVP em desenvolvimento. Mesmo assim, a segurança é levada a sério: as regras do projeto
estão em [docs/security.md](docs/security.md) e são conferidas por testes.

## Como relatar uma vulnerabilidade

**Não abra uma issue pública.** Use o relato privado do GitHub: na aba **Security** do repositório,
**Report a vulnerability**. Só o mantenedor vê o relato.

Ajuda muito se o relato tiver:
- o que é afetado (rota, tela ou arquivo) e o impacto;
- os passos para reproduzir;
- a versão (o hash do commit) em que você testou.

A resposta inicial vem em até 7 dias. Quando a correção sair, o relato é creditado a você, se quiser.

## Escopo

Dentro do escopo: o código deste repositório (API, app web, servidor do player e scripts).

Fora do escopo:
- testes contra instâncias que não sejam suas (rode localmente: o README explica como);
- negação de serviço por volume, engenharia social e ataques físicos;
- vulnerabilidades em bibliotecas de terceiros sem um caminho de exploração no Sinalume (relate ao
  projeto de origem);
- o player do VLibras, que é de terceiros e roda isolado numa origem separada (ver `docs/security.md`).

**Nunca envie dados pessoais de outras pessoas, nem vídeos ou gravações de sinais**, junto com o relato.
