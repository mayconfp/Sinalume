import { Navigate, Route, Routes } from "react-router";

import { ROTAS } from "./routes";
import { Aviso } from "./screens/Aviso";
import { Cadastro } from "./screens/Cadastro";
import { Creditos } from "./screens/Creditos";
import { Entrar } from "./screens/Entrar";
import { Falar } from "./screens/Falar";
import { Seguranca } from "./screens/Seguranca";
import { Sinalizar } from "./screens/Sinalizar";
import { Sobre } from "./screens/Sobre";
import { Termos } from "./screens/Termos";
import { VerificarEmail } from "./screens/VerificarEmail";
import { RotaProtegida } from "./sessao/RotaProtegida";
import { SessaoProvider } from "./sessao/Sessao";
import { ErroInesperado } from "./ui/ErroInesperado";

const AVISO_SENHA = "Esta tela ainda não está pronta. Fale com o suporte para trocar a senha.";

export function App() {
  return (
    <ErroInesperado>
      <SessaoProvider>
        <Routes>
          <Route path={ROTAS.inicio} element={<Navigate to={ROTAS.falar} replace />} />
          <Route path={ROTAS.entrar} element={<Entrar />} />
          <Route path={ROTAS.cadastro} element={<Cadastro />} />
          <Route path={ROTAS.verificarEmail} element={<VerificarEmail />} />
          <Route
            path={ROTAS.falar}
            element={
              <RotaProtegida>
                <Falar />
              </RotaProtegida>
            }
          />
          <Route
            path={ROTAS.sinalizar}
            element={
              <RotaProtegida>
                <Sinalizar />
              </RotaProtegida>
            }
          />
          <Route
            path={ROTAS.seguranca}
            element={
              <RotaProtegida>
                <Seguranca />
              </RotaProtegida>
            }
          />
          <Route path={ROTAS.termos} element={<Termos />} />
          <Route path={ROTAS.creditos} element={<Creditos />} />
          <Route path={ROTAS.sobre} element={<Sobre />} />
          <Route path={ROTAS.esqueciSenha} element={<Aviso titulo="Esqueci a senha" mensagem={AVISO_SENHA} />} />
          <Route path={ROTAS.redefinirSenha} element={<Aviso titulo="Redefinir senha" mensagem={AVISO_SENHA} />} />
          <Route path="*" element={<Aviso titulo="Página não encontrada" mensagem="Este endereço não existe no Sinalume." />} />
        </Routes>
      </SessaoProvider>
    </ErroInesperado>
  );
}
