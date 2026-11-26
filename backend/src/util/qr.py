"""QR code do cadastro do MFA como matriz de módulos (segno, BSD-3-Clause).

A API devolve a matriz, e o front a desenha como `<svg>` com `<rect>`: sem imagem `data:`, sem
`innerHTML` e sem biblioteca de QR no navegador. A borda (zona de silêncio) fica por conta do front.
"""

import segno

MAX_SIZE = 177  # versão 40, o maior QR possível


def qr_matrix(text: str) -> list[str]:
    """Linhas de "0" e "1" (1 = módulo escuro), sem a borda."""
    code = segno.make_qr(text, error="m")
    rows = ["".join("1" if module else "0" for module in row) for row in code.matrix]
    if not rows or len(rows) > MAX_SIZE:
        raise ValueError("QR fora do tamanho esperado")
    return rows
