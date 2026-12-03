// Chrome Web Store upload zip: dist/ without "key" (the store refuses it) and with a store version.
// Usage: node scripts/store-zip.mjs <version> [source dir] [out zip]
//   version: for example 1.0.0.62, higher than the last upload. Source: dist/. Out: out/guardian-store-<version>.zip.
import { execFileSync } from "node:child_process";
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const [version, src = join(root, "dist"), outArg] = process.argv.slice(2);
if (!version || !/^(0|[1-9]\d{0,4})(\.(0|[1-9]\d{0,4})){0,3}$/.test(version)) {
  console.error("usage: node scripts/store-zip.mjs <version, 1 to 4 numbers>");
  process.exit(2);
}
const tmp = mkdtempSync(join(tmpdir(), "pc-store-"));
try {
  cpSync(src, tmp, { recursive: true });
  rmSync(join(tmp, "config.json"), { force: true });
  const manifest = JSON.parse(readFileSync(join(tmp, "manifest.json"), "utf8"));
  delete manifest.key;
  manifest.version = version;
  writeFileSync(join(tmp, "manifest.json"), JSON.stringify(manifest, null, 2) + "\n");
  const out = outArg ?? join(root, "out", `guardian-store-${version}.zip`);
  mkdirSync(dirname(out), { recursive: true });
  rmSync(out, { force: true });
  execFileSync("zip", ["-X", "-q", "-r", out, "."], { cwd: tmp });
  console.log(out);
} finally {
  rmSync(tmp, { recursive: true, force: true });
}
