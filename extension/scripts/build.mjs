// Builds the unpacked extension into dist/ (Chrome) or dist-safari/ (Safari).
// Usage: node scripts/build.mjs [--target=chrome|safari] [--watch]
import * as esbuild from "esbuild";
import { cpSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { buildSafariManifest } from "./safari-manifest.mjs";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const watch = process.argv.includes("--watch");
const targetArg = process.argv.find((a) => a.startsWith("--target="));
const target = targetArg ? targetArg.slice("--target=".length) : "chrome";

if (target !== "chrome" && target !== "safari") {
  console.error(`Unknown --target=${target} (expected chrome or safari)`);
  process.exit(1);
}

const isSafari = target === "safari";
const outDir = join(root, isSafari ? "dist-safari" : "dist");

function copyStatic() {
  if (isSafari) {
    cpSync(join(root, "public/blocked.html"), join(outDir, "blocked.html"));
    cpSync(join(root, "public/icons"), join(outDir, "icons"), { recursive: true });
    const chromeManifest = JSON.parse(readFileSync(join(root, "public/manifest.json"), "utf8"));
    const safariManifest = buildSafariManifest(chromeManifest);
    writeFileSync(join(outDir, "manifest.json"), `${JSON.stringify(safariManifest, null, 2)}\n`);
  } else {
    cpSync(join(root, "public"), outDir, { recursive: true });
  }
  mkdirSync(join(outDir, "fonts"), { recursive: true });
  cpSync(
    join(root, "node_modules/@fontsource-variable/nunito/files/nunito-latin-wght-normal.woff2"),
    join(outDir, "fonts/nunito.woff2"),
  );
}

const common = {
  bundle: true,
  target: isSafari ? "safari17" : "chrome120",
  charset: "utf8",
  legalComments: "none",
  logLevel: watch ? "info" : "warning",
  sourcemap: watch ? "inline" : false,
};

const builds = [
  {
    entryPoints: { background: isSafari ? "src/background/index-safari.ts" : "src/background/index.ts" },
    format: isSafari ? "iife" : "esm",
  },
  { entryPoints: { content: "src/content/index.ts" }, format: "iife" },
  { entryPoints: { "youtube-main": "src/content/youtube-main.ts" }, format: "iife" },
  { entryPoints: { blocked: "src/pages/blocked.ts" }, format: "iife" },
].map((b) => ({ ...common, ...b, absWorkingDir: root, outdir: outDir }));

rmSync(outDir, { recursive: true, force: true });
mkdirSync(outDir, { recursive: true });
copyStatic();

if (watch) {
  const copyPlugin = { name: "copy-static", setup: (b) => b.onEnd(() => copyStatic()) };
  for (const b of builds) await (await esbuild.context({ ...b, plugins: [copyPlugin] })).watch();
} else {
  await Promise.all(builds.map((b) => esbuild.build(b)));
}
