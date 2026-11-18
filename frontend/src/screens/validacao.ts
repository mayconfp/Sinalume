/** Validação só para experiência do usuário: o backend é quem decide (mesmos limites). */
export const SENHA_MINIMA = 12;
export const SENHA_MAXIMA = 128;

export function erroEmail(email: string): string | null {
  const valor = email.trim();
  if (!valor) return "Digite o seu e-mail.";
  if (valor.length > 254 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(valor)) return "Digite um e-mail válido, como nome@exemplo.com.";
  return null;
}

export function erroSenhaNova(senha: string): string | null {
  const tamanho = Array.from(senha.normalize("NFKC")).length;
  if (tamanho === 0) return "Crie uma senha.";
  if (tamanho < SENHA_MINIMA) return `Use ${SENHA_MINIMA} caracteres ou mais.`;
  if (tamanho > SENHA_MAXIMA) return `Use no máximo ${SENHA_MAXIMA} caracteres.`;
  return null;
}
