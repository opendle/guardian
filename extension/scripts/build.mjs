// Builds the unpacked extension into dist/ (stable path: the Mac app bundles it).
// Usage: node scripts/build.mjs [--watch]
import * as esbuild from "esbuild";
import { cpSync, mkdirSync, rmSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const dist = join(root, "dist");
const watch = process.argv.includes("--watch");

function copyStatic() {
  cpSync(join(root, "public"), dist, { recursive: true });
  mkdirSync(join(dist, "fonts"), { recursive: true });
  cpSync(
    join(root, "node_modules/@fontsource-variable/nunito/files/nunito-latin-wght-normal.woff2"),
    join(dist, "fonts/nunito.woff2"),
  );
}

const common = {
  bundle: true,
  target: "chrome120",
  charset: "utf8",
  legalComments: "none",
  logLevel: watch ? "info" : "warning",
  sourcemap: watch ? "inline" : false,
};

const builds = [
  { entryPoints: { background: "src/background/index.ts" }, format: "esm" },
  { entryPoints: { content: "src/content/index.ts" }, format: "iife" },
  { entryPoints: { "youtube-main": "src/content/youtube-main.ts" }, format: "iife" },
  { entryPoints: { blocked: "src/pages/blocked.ts" }, format: "iife" },
].map((b) => ({ ...common, ...b, absWorkingDir: root, outdir: dist }));

rmSync(dist, { recursive: true, force: true });
mkdirSync(dist, { recursive: true });
copyStatic();

if (watch) {
  const copyPlugin = { name: "copy-static", setup: (b) => b.onEnd(() => copyStatic()) };
  for (const b of builds) await (await esbuild.context({ ...b, plugins: [copyPlugin] })).watch();
} else {
  await Promise.all(builds.map((b) => esbuild.build(b)));
}
