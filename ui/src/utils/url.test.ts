import { describe, expect, it } from "vitest";
import { extractSafeHttpUrl } from "./url";

describe("extractSafeHttpUrl", () => {
  it("trims and normalizes HTTP and HTTPS URLs", () => {
    expect(extractSafeHttpUrl("  HTTPS://Example.com/pr/1\n")).toBe("https://example.com/pr/1");
    expect(extractSafeHttpUrl("http://localhost:8080")).toBe("http://localhost:8080/");
  });

  it.each([
    "",
    "  ",
    "https://example.com/two words",
    "https://exa\tmple.com/",
    "https://",
    "javascript:alert(1)",
    "data:text/html,<h1>Example</h1>",
    "vbscript:msgbox(1)",
    "file:///tmp/report.html",
    "mailto:person@example.com",
    "/relative/path",
    "//example.com/",
    null,
    42,
    { href: "https://example.com" },
  ])("rejects %j", value => {
    expect(extractSafeHttpUrl(value)).toBeNull();
  });
});
