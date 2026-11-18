/**
 * Único ponto de importação do Zod no app (o lint proíbe importar "zod" direto).
 * `jitless` antes de qualquer schema: sem isso, o Zod 4 testa `new Function` na primeira validação,
 * o que gera violação de CSP e de Trusted Types (conferido no código do pacote: util.allowsEval).
 */
import { z } from "zod";

z.config({ jitless: true });

export { z };
