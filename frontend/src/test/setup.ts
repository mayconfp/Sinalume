import "@testing-library/jest-dom/vitest";

import { cleanup, configure } from "@testing-library/react";
import { afterEach } from "vitest";

// findBy*/waitFor esperam até 3 s (o padrão é 1 s). Com a máquina carregada (extração rodando, CI
// compartilhado), achar um botão pelo nome acessível já levava perto de 1 s e o teste falhava sem bug.
configure({ asyncUtilTimeout: 3000 });

afterEach(() => {
  cleanup();
});
