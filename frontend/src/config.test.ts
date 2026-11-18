import { describe, expect, it } from "vitest";

import { readPlayerOrigin } from "./config";

function docWith(content: string | null): Document {
  const doc = document.implementation.createHTMLDocument("t");
  if (content !== null) {
    const meta = doc.createElement("meta");
    meta.setAttribute("name", "sinalume-player-origin");
    meta.setAttribute("content", content);
    doc.head.append(meta);
  }
  return doc;
}

describe("readPlayerOrigin", () => {
  it("aceita só uma origem http(s) exata", () => {
    expect(readPlayerOrigin(docWith("http://127.0.0.1:8001"))).toBe("http://127.0.0.1:8001");
    expect(readPlayerOrigin(docWith("https://player.sinalume.app"))).toBe("https://player.sinalume.app");
  });

  it.each([null, "", "__PLAYER_ORIGIN__", "javascript:alert(1)", "http://127.0.0.1:8001/", "http://a.com/x", "data:text/html,x", "*"])(
    "recusa %s",
    (content) => {
      expect(readPlayerOrigin(docWith(content))).toBeNull();
    },
  );
});
