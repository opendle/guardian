// Packs an unpacked extension folder into a signed .crx (for the Chrome force-install policy).
// Usage: node scripts/pack-crx.mjs <extension dir> <key.pem> <out.crx>
// The key must match manifest.json "key": the extension ID must not change.
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { packCrx } from "./crx.mjs";

const [dir, keyFile, out] = process.argv.slice(2);
if (!dir || !keyFile || !out) {
  console.error("usage: node scripts/pack-crx.mjs <extension dir> <key.pem> <out.crx>");
  process.exit(2);
}

const manifest = JSON.parse(readFileSync(join(dir, "manifest.json"), "utf8"));
const tmp = mkdtempSync(join(tmpdir(), "pc-crx-"));
try {
  const zipPath = join(tmp, "ext.zip");
  execFileSync("zip", ["-X", "-q", "-r", zipPath, "."], { cwd: resolve(dir) });
  const { crx, id, publicKey } = packCrx(readFileSync(zipPath), readFileSync(keyFile));
  if (manifest.key && manifest.key !== publicKey) {
    console.error(`pack-crx: the key does not match manifest.json "key" (would give ID ${id}).`);
    process.exit(1);
  }
  writeFileSync(out, crx);
  console.log(`${id} ${manifest.version} ${out}`);
} finally {
  rmSync(tmp, { recursive: true, force: true });
}
