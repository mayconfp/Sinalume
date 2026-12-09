import { Navigate, Route, Routes } from "react-router";

import { ROTAS } from "./routes";
import { Aviso } from "./screens/Aviso";
import { Chamada } from "./screens/Chamada";
import { Cadastro } from "./screens/Cadastro";
import { Conversa } from "./screens/Conversa";
import { Conta } from "./screens/Conta";
import { Creditos } from "./screens/Creditos";
import { Entrar } from "./screens/Entrar";
import { EsqueciSenha } from "./screens/EsqueciSenha";
import { EntrarNaChamada } from "./screens/EntrarNaChamada";
import { Falar } from "./screens/Falar";
import { Privacidade } from "./screens/Privacidade";
import { RedefinirSenha } from "./screens/RedefinirSenha";
import { Seguranca } from "./screens/Seguranca";
import { Sinais } from "./screens/Sinais";
import { Sinalizar } from "./screens/Sinalizar";
import { Sobre } from "./screens/Sobre";
import { Termos } from "./screens/Termos";
import { VerificarEmail } from "./screens/VerificarEmail";
import { RotaProtegida } from "./sessao/RotaProtegida";
import { SessaoProvider } from "./sessao/Sessao";
import { ErroInesperado } from "./ui/ErroInesperado";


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
            path={ROTAS.conversa}
            element={
              <RotaProtegida>
                <Conversa />
              </RotaProtegida>
            }
          />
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
            path={ROTAS.sinais}
            element={
              <RotaProtegida>
                <Sinais />
              </RotaProtegida>
            }
          />
          <Route
            path={ROTAS.conta}
            element={
              <RotaProtegida>
                <Conta />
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
          <Route
            path={ROTAS.chamada}
            element={
              <RotaProtegida>
                <Chamada />
              </RotaProtegida>
            }
          />
          {/* Sem RotaProtegida: a tela lê o convite do endereço antes de mandar para Entrar. */}
          <Route path={ROTAS.entrarNaChamada} element={<EntrarNaChamada />} />
          <Route path={ROTAS.termos} element={<Termos />} />
          <Route path={ROTAS.privacidade} element={<Privacidade />} />
          <Route path={ROTAS.creditos} element={<Creditos />} />
          <Route path={ROTAS.sobre} element={<Sobre />} />
          <Route path={ROTAS.esqueciSenha} element={<EsqueciSenha />} />
          <Route path={ROTAS.redefinirSenha} element={<RedefinirSenha />} />
          <Route path="*" element={<Aviso titulo="Página não encontrada" mensagem="Este endereço não existe no Sinalume." />} />
        </Routes>
      </SessaoProvider>
    </ErroInesperado>
  );
}
