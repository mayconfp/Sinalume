import { describe, expect, it } from "vitest";

import { safeExternalUrl } from "./urls";

describe("safeExternalUrl", () => {
  it("aceita http e https", () => {
    expect(safeExternalUrl("https://spacy.io/")).toBe("https://spacy.io/");
    expect(safeExternalUrl("http://exemplo.com/a?b=1")).toBe("http://exemplo.com/a?b=1");
  });

  it.each(["javascript:alert(1)", "JaVaScRiPt:alert(1)", " javascript:alert(1)", "data:text/html,<script>", "vbscript:x", "file:///etc/passwd", "/interno", "//evil.com", ""])(
    "recusa %s",
    (value) => {
      expect(safeExternalUrl(value)).toBeNull();
    },
  );
});
