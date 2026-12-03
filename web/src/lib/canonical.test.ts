import { readFileSync } from "node:fs"
import { join } from "node:path"
import { expect, it } from "vitest"
import { canonicalUrl } from "./canonical"

const vectors = JSON.parse(
  readFileSync(join(__dirname, "../../../contracts/url-canonicalization.json"), "utf8"),
) as { in: string; out: string }[]

it("passes every contract vector", () => {
  for (const v of vectors) expect(canonicalUrl(v.in), v.in).toBe(v.out)
})
