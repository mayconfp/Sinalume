/**
 * QR code desenhado pelo React a partir da matriz que a API devolve ("0"/"1" por módulo).
 * Sem imagem `data:` (o CSP tem `img-src 'self'`), sem `innerHTML` e sem biblioteca de QR.
 * Módulos escuros vizinhos na mesma linha viram um único <rect>.
 */
const BORDA = 4; // zona de silêncio exigida pela norma do QR

export function QrCode({ matriz, rotulo }: { matriz: readonly string[]; rotulo: string }) {
  const tamanho = matriz.length;
  const valido = tamanho > 0 && matriz.every((linha) => linha.length === tamanho && /^[01]+$/.test(linha));
  if (!valido) return null;
  const total = tamanho + 2 * BORDA;
  const blocos: { x: number; y: number; largura: number }[] = [];
  matriz.forEach((linha, y) => {
    let inicio = -1;
    for (let x = 0; x <= tamanho; x++) {
      const escuro = x < tamanho && linha[x] === "1";
      if (escuro && inicio < 0) inicio = x;
      if (!escuro && inicio >= 0) {
        blocos.push({ x: inicio, y, largura: x - inicio });
        inicio = -1;
      }
    }
  });
  return (
    <svg
      role="img"
      aria-label={rotulo}
      viewBox={`0 0 ${String(total)} ${String(total)}`}
      width={total * 5}
      height={total * 5}
      shapeRendering="crispEdges"
      data-testid="qr"
    >
      <rect width={total} height={total} fill="#ffffff" />
      {blocos.map((b) => (
        <rect key={`${String(b.x)}-${String(b.y)}`} x={b.x + BORDA} y={b.y + BORDA} width={b.largura} height={1} fill="#000000" />
      ))}
    </svg>
  );
}
