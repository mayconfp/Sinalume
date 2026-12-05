/** Controles da voz da frase: a chave "Voz da frase" e, com uma frase na tela, "Ouvir de novo". */
import { Botao } from "../ui/Botao";
import type { VozDaFrase } from "./useVozDaFrase";

interface ChaveProps {
  voz: VozDaFrase;
  className?: string | undefined;
}

/** A chave fica junto das outras opções da tela (mesmo estilo de "Mostrar pontos"). */
export function ChaveVoz({ voz, className }: ChaveProps) {
  return (
    <label className={className}>
      <input
        type="checkbox"
        checked={voz.ligada}
        onChange={(evento) => {
          voz.alternar(evento.target.checked);
        }}
      />
      Voz da frase
    </label>
  );
}

interface OuvirProps {
  voz: VozDaFrase;
  frase: string;
  className?: string | undefined;
}

/** "Ouvir de novo" e o estado da voz. Mesmo com a voz desligada, o toque aqui lê a frase uma vez. */
export function OuvirDeNovo({ voz, frase, className }: OuvirProps) {
  const ocupada = voz.estado !== "parada";
  return (
    <div className={className}>
      <Botao
        icone="som"
        secundario
        aria-busy={voz.estado === "carregando"}
        onClick={() => {
          if (ocupada) {
            voz.parar();
            return;
          }
          voz.preparar();
          void voz.falar(frase);
        }}
      >
        {voz.estado === "carregando" ? "Preparando a voz" : voz.estado === "tocando" ? "Parar a voz" : "Ouvir de novo"}
      </Botao>
      {voz.erro !== null && <span role="status">{voz.erro}</span>}
    </div>
  );
}
