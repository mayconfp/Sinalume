import { mensagemDeErro } from "../api/mensagens";
import type { ErroCamera } from "./useSinais";

/** O que dizer em cada erro da câmera e do reconhecimento: o que aconteceu e o que fazer. */
export const ERROS_CAMERA: Record<ErroCamera, string> = {
  camera_bloqueada: "Câmera bloqueada. Libere a câmera no cadeado ao lado do endereço e ligue de novo.",
  sem_camera: "Nenhuma câmera encontrada. Conecte uma câmera e ligue de novo.",
  sem_suporte: "Este navegador não reconhece sinais. Use um navegador atualizado.",
  interrompida: "A câmera desligou porque a aba ficou oculta ou a câmera foi desconectada. Ligue de novo.",
  modelo: "Não foi possível carregar o reconhecimento de sinais. Recarregue a página e tente de novo.",
  classificar: mensagemDeErro(null),
};
