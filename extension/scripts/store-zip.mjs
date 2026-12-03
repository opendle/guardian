// Chrome Web Store upload zip: dist/ without "key" (the store refuses it) and with a store version.
// Usage: node scripts/store-zip.mjs <version>   (for example 1.0.0.61: higher than the last upload)
import { execFileSync } from "node:child_process";
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const version = process.argv[2];
if (!version || !/^(0|[1-9]\d{0,4})(\.(0|[1-9]\d{0,4})){0,3}$/.test(version)) {
  console.error("usage: node scripts/store-zip.mjs <version, 1 to 4 numbers>");
  process.exit(2);
}
const tmp = mkdtempSync(join(tmpdir(), "pc-store-"));
try {
  cpSync(join(root, "dist"), tmp, { recursive: true });
  rmSync(join(tmp, "config.json"), { force: true });
  const manifest = JSON.parse(readFileSync(join(tmp, "manifest.json"), "utf8"));
  delete manifest.key;
  manifest.version = version;
  writeFileSync(join(tmp, "manifest.json"), JSON.stringify(manifest, null, 2) + "\n");
  mkdirSync(join(root, "out"), { recursive: true });
  const out = join(root, "out", `parental-control-store-${version}.zip`);
  rmSync(out, { force: true });
  execFileSync("zip", ["-X", "-q", "-r", out, "."], { cwd: tmp });
  console.log(out);
} finally {
  rmSync(tmp, { recursive: true, force: true });
}
