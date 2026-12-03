import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { canonicalUrl, subjectKey } from "../../src/shared/canonical";

const vectors = JSON.parse(
  readFileSync(new URL("../../../contracts/url-canonicalization.json", import.meta.url), "utf8"),
) as { in: string; out: string }[];

describe("canonicalUrl", () => {
  it.each(vectors)("$in", (v) => {
    expect(canonicalUrl(v.in)).toBe(v.out);
  });

  it("is idempotent on every contract vector", () => {
    for (const v of vectors) expect(canonicalUrl(v.out)).toBe(v.out);
  });

  it("keeps encoded params as they are", () => {
    expect(canonicalUrl("https://example.com/s?q=a%20b&utm_medium=x")).toBe("https://example.com/s?q=a%20b");
  });

  it("builds the subject key", () => {
    expect(subjectKey("https://example.com/")).toBe("web:https://example.com/");
  });
});
