// Balanceador (docs/balanceamento.md): decisões com tempos simulados.
import { describe, expect, it } from "vitest";

import { Balanceador, LIMITES } from "./balanceador";

/** Quadros no aparelho a `qps` por segundo, de `inicio` até `fim` (ms). Devolve o último instante. */
function rodar(b: Balanceador, qps: number, inicio: number, fim: number): number {
  let t = inicio;
  for (; t <= fim; t += 1000 / qps) b.quadroNoAparelho(t);
  return t;
}

const DEPOIS_DO_AQUECIMENTO = LIMITES.aquecimentoMs + LIMITES.janelaMs + 500;

describe("extração", () => {
  it("aparelho rápido fica no aparelho", () => {
    const b = new Balanceador();
    rodar(b, 25, 0, 20_000);
    expect(b.extracao).toBe("aparelho");
  });

  it("aparelho lento (1,7 quadro por segundo, como o celular medido) vai para o servidor depois do aquecimento", () => {
    const b = new Balanceador();
    rodar(b, 1.7, 0, LIMITES.aquecimentoMs);
    expect(b.extracao).toBe("aparelho"); // ainda aquecendo (a GPU compila no começo)
    rodar(b, 1.7, LIMITES.aquecimentoMs, DEPOIS_DO_AQUECIMENTO);
    expect(b.extracao).toBe("servidor");
  });

  it("um quadro lento isolado não troca de lado (a janela é de 2 s)", () => {
    const b = new Balanceador();
    let t = rodar(b, 20, 0, 10_000);
    t += 300; // um engasgo
    b.quadroNoAparelho(t);
    rodar(b, 20, t + 50, t + 3000);
    expect(b.extracao).toBe("aparelho");
  });

  it("nunca usa o servidor com a escolha desligada ou sem suporte no navegador", () => {
    const desligado = new Balanceador();
    desligado.permitir(false, 0);
    rodar(desligado, 2, 0, 20_000);
    expect(desligado.extracao).toBe("aparelho");
    const semSuporte = new Balanceador();
    semSuporte.semServidor(0);
    rodar(semSuporte, 2, 0, 20_000);
    expect(semSuporte.extracao).toBe("aparelho");
  });

  it("desligar a escolha no meio volta ao aparelho na hora", () => {
    const b = new Balanceador();
    rodar(b, 2, 0, DEPOIS_DO_AQUECIMENTO);
    expect(b.extracao).toBe("servidor");
    b.permitir(false, DEPOIS_DO_AQUECIMENTO + 1);
    expect(b.extracao).toBe("aparelho");
  });

  it("servidor lento (ida e volta acima de 400 ms) volta ao aparelho e espera antes de tentar de novo", () => {
    const b = new Balanceador();
    let t = rodar(b, 2, 0, DEPOIS_DO_AQUECIMENTO);
    b.canalAberto();
    for (let i = 0; i < LIMITES.aquecimentoServidor + LIMITES.amostrasIdaEVolta; i++) b.quadroNoServidor((t += 100), 600);
    expect(b.extracao).toBe("aparelho");
    t = rodar(b, 2, t, t + DEPOIS_DO_AQUECIMENTO); // ainda bloqueado
    expect(b.extracao).toBe("aparelho");
    rodar(b, 2, t, t + LIMITES.esperaCheioMs);
    expect(b.extracao).toBe("servidor");
  });

  it("as primeiras respostas de cada conexão (o servidor criando os modelos) não contam", () => {
    const b = new Balanceador();
    let t = rodar(b, 2, 0, DEPOIS_DO_AQUECIMENTO);
    b.canalAberto();
    for (let i = 0; i < LIMITES.aquecimentoServidor; i++) b.quadroNoServidor((t += 100), 900);
    for (let i = 0; i < LIMITES.amostrasIdaEVolta; i++) b.quadroNoServidor((t += 70), 150);
    expect(b.extracao).toBe("servidor");
    expect(b.idaEVolta()).toBe(150);
    // Reconectou (sessão expirou): aquece de novo
    b.canalAberto();
    for (let i = 0; i < LIMITES.aquecimentoServidor; i++) b.quadroNoServidor((t += 100), 900);
    expect(b.extracao).toBe("servidor");
  });

  it("servidor rápido fica no servidor; uma resposta lenta isolada não volta", () => {
    const b = new Balanceador();
    let t = rodar(b, 2, 0, DEPOIS_DO_AQUECIMENTO);
    for (let i = 0; i < 20; i++) b.quadroNoServidor((t += 70), i === 10 ? 2000 : 120);
    expect(b.extracao).toBe("servidor");
    expect(b.idaEVolta()).toBe(120);
  });

  it("servidor cheio ou fora do ar volta ao aparelho com espera", () => {
    for (const [falha, espera] of [
      ["cheio", LIMITES.esperaCheioMs],
      ["fora", LIMITES.esperaForaMs],
    ] as const) {
      const b = new Balanceador();
      const t = rodar(b, 2, 0, DEPOIS_DO_AQUECIMENTO);
      b.servidorFalhou(t, falha);
      expect(b.extracao).toBe("aparelho");
      rodar(b, 2, t, t + espera - 1);
      expect(b.extracao).toBe("aparelho");
      rodar(b, 2, t + espera, t + espera + DEPOIS_DO_AQUECIMENTO);
      expect(b.extracao).toBe("servidor");
    }
  });

  it("sonda a cada 30 s; duas sondas rápidas seguidas voltam ao aparelho, uma lenta zera a conta", () => {
    const b = new Balanceador();
    let t = rodar(b, 2, 0, DEPOIS_DO_AQUECIMENTO);
    expect(b.deveSondar(t)).toBe(false);
    t += LIMITES.sondaMs;
    expect(b.deveSondar(t)).toBe(true);
    b.sondou(t, 40);
    expect(b.deveSondar(t + 1)).toBe(false);
    t += LIMITES.sondaMs;
    b.sondou(t, 300); // lenta: zera
    t += LIMITES.sondaMs;
    b.sondou(t, 40);
    expect(b.extracao).toBe("servidor");
    t += LIMITES.sondaMs;
    b.sondou(t, 50);
    expect(b.extracao).toBe("aparelho");
    // De volta, o aparelho é medido de novo antes de qualquer troca
    rodar(b, 25, t, t + 10_000);
    expect(b.extracao).toBe("aparelho");
  });
});

describe("extração: aparelho mais rápido que o servidor", () => {
  it("volta ao aparelho quando a sonda é bem mais rápida que o servidor, mesmo abaixo de 15 por segundo", () => {
    const b = new Balanceador();
    let t = rodar(b, 8, 0, DEPOIS_DO_AQUECIMENTO); // o notebook ocupado, medido abaixo de 10
    expect(b.extracao).toBe("servidor");
    b.canalAberto();
    for (let i = 0; i < LIMITES.aquecimentoServidor + 30; i++) b.quadroNoServidor((t += 1000 / 7.6), 180);
    expect(b.quadrosPorSegundoServidor()).toBeCloseTo(7.6, 0);
    t += LIMITES.sondaMs;
    b.sondou(t, 74); // ~13,5 por segundo no aparelho, contra 7,6 do servidor
    expect(b.extracao).toBe("servidor"); // uma sonda só não basta
    t += LIMITES.sondaMs;
    b.sondou(t, 74);
    expect(b.extracao).toBe("aparelho");
  });

  it("não volta quando o aparelho só empata com o servidor", () => {
    const b = new Balanceador();
    let t = rodar(b, 2, 0, DEPOIS_DO_AQUECIMENTO);
    b.canalAberto();
    for (let i = 0; i < LIMITES.aquecimentoServidor + 30; i++) b.quadroNoServidor((t += 1000 / 12), 150);
    for (let i = 0; i < 3; i++) b.sondou((t += LIMITES.sondaMs), 80); // 12,5 contra 12: sem vantagem
    expect(b.extracao).toBe("servidor");
  });
});

describe("extração: volta pela sonda que não se sustenta", () => {
  it("dobra o intervalo da sonda a cada volta curta, até o teto, e volta ao normal numa volta que dura", () => {
    const b = new Balanceador();
    let t = rodar(b, 7, 0, DEPOIS_DO_AQUECIMENTO);
    expect(b.extracao).toBe("servidor");
    const ciclo = (intervalo: number) => {
      expect(b.deveSondar(t + intervalo - 1000)).toBe(false); // a troca foi pouco antes de t
      expect(b.deveSondar(t + intervalo)).toBe(true);
      b.sondou((t += intervalo), 50);
      b.sondou((t += intervalo), 50);
      expect(b.extracao).toBe("aparelho");
      t = rodar(b, 7, t, t + DEPOIS_DO_AQUECIMENTO); // no uso contínuo, lento de novo
      expect(b.extracao).toBe("servidor");
    };
    ciclo(LIMITES.sondaMs);
    ciclo(2 * LIMITES.sondaMs);
    ciclo(4 * LIMITES.sondaMs);
    ciclo(8 * LIMITES.sondaMs);
    ciclo(LIMITES.maxSondaMs); // teto
    // Uma volta que se sustenta zera o intervalo
    b.sondou((t += LIMITES.maxSondaMs), 50);
    b.sondou((t += LIMITES.maxSondaMs), 50);
    t = rodar(b, 25, t, t + LIMITES.voltaCurtaMs + 1000);
    t = rodar(b, 7, t, t + DEPOIS_DO_AQUECIMENTO);
    expect(b.extracao).toBe("servidor");
    expect(b.deveSondar(t + LIMITES.sondaMs)).toBe(true);
  });
});

describe("classificação", () => {
  it("passa de 150 ms no aparelho: vai ao servidor; volta quando a sonda fica abaixo de 100 ms", () => {
    const b = new Balanceador();
    expect(b.classificarNoAparelho(0)).toBe(true);
    b.classificou(0, 279); // o celular medido
    expect(b.ladoClassificacao).toBe("servidor");
    expect(b.classificarNoAparelho(1000)).toBe(false);
    expect(b.classificarNoAparelho(LIMITES.sondaMs)).toBe(true); // sonda
    b.classificou(LIMITES.sondaMs, 200);
    expect(b.ladoClassificacao).toBe("servidor");
    expect(b.classificarNoAparelho(LIMITES.sondaMs + 1)).toBe(false);
    expect(b.classificarNoAparelho(2 * LIMITES.sondaMs)).toBe(true);
    b.classificou(2 * LIMITES.sondaMs, 60);
    expect(b.ladoClassificacao).toBe("aparelho");
  });

  it("aparelho rápido sempre classifica no aparelho; um sinal lento isolado não troca", () => {
    const b = new Balanceador();
    for (let i = 0; i < 10; i++) b.classificou(i * 1000, 36);
    b.classificou(11_000, 200);
    expect(b.ladoClassificacao).toBe("aparelho");
  });
});
