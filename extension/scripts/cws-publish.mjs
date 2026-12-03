// Uploads a store zip to the Chrome Web Store item and submits it for review (API v2, service account).
// Usage: node scripts/cws-publish.mjs <zip>          (upload + publish)
//        node scripts/cws-publish.mjs --status       (print the item status and public key)
// Env: CWS_SERVICE_ACCOUNT_JSON (key file content) or CWS_SERVICE_ACCOUNT (key file path).
//      CWS_PUBLISHER_ID, CWS_ITEM_ID: default from store.json.
//      CWS_REPLACE_PENDING=1: cancel a submission that waits for review and submit this one.
import { createSign } from "node:crypto";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const store = JSON.parse(readFileSync(join(root, "store.json"), "utf8"));
const publisher = process.env.CWS_PUBLISHER_ID || store.publisher_id;
const item = process.env.CWS_ITEM_ID || store.item_id;
const API = "https://chromewebstore.googleapis.com";
const base = `${API}/v2/publishers/${publisher}/items/${item}`;

function fail(msg) {
  console.error(`cws-publish: ${msg}`);
  process.exit(1);
}

function serviceAccount() {
  const raw =
    process.env.CWS_SERVICE_ACCOUNT_JSON ||
    (process.env.CWS_SERVICE_ACCOUNT && readFileSync(process.env.CWS_SERVICE_ACCOUNT, "utf8"));
  if (!raw) fail("set CWS_SERVICE_ACCOUNT_JSON or CWS_SERVICE_ACCOUNT.");
  return JSON.parse(raw);
}

const b64url = (v) => Buffer.from(typeof v === "string" ? v : JSON.stringify(v)).toString("base64url");

async function accessToken() {
  const sa = serviceAccount();
  const now = Math.floor(Date.now() / 1000);
  const aud = sa.token_uri || "https://oauth2.googleapis.com/token";
  const unsigned = `${b64url({ alg: "RS256", typ: "JWT" })}.${b64url({
    iss: sa.client_email,
    scope: "https://www.googleapis.com/auth/chromewebstore",
    aud,
    iat: now,
    exp: now + 3600,
  })}`;
  const sig = createSign("RSA-SHA256").update(unsigned).sign(sa.private_key).toString("base64url");
  const res = await fetch(aud, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      grant_type: "urn:ietf:params:oauth:grant-type:jwt-bearer",
      assertion: `${unsigned}.${sig}`,
    }),
  });
  const body = await res.json();
  if (!res.ok) fail(`token: ${res.status} ${JSON.stringify(body)}`);
  return body.access_token;
}

async function call(token, method, url, body, headers = {}) {
  const res = await fetch(url, { method, headers: { Authorization: `Bearer ${token}`, ...headers }, body });
  const text = await res.text();
  const json = text ? JSON.parse(text) : {};
  if (!res.ok) fail(`${method} ${url.replace(API, "")}: ${res.status} ${text}`);
  return json;
}

const status = (token) => call(token, "GET", `${base}:fetchStatus`);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

if (!publisher || !item) fail("store.json needs publisher_id and item_id.");
const token = await accessToken();

if (process.argv[2] === "--status") {
  console.log(JSON.stringify(await status(token), null, 2));
  process.exit(0);
}

const zip = process.argv[2];
if (!zip) fail("usage: node scripts/cws-publish.mjs <zip> | --status");

let s = await status(token);
if (s.submittedItemRevisionStatus?.state === "PENDING_REVIEW") {
  if (process.env.CWS_REPLACE_PENDING !== "1") {
    console.log("cws-publish: a version waits for review. Skipped (CWS_REPLACE_PENDING=1 replaces it).");
    process.exit(0);
  }
  await call(token, "POST", `${base}:cancelSubmission`);
}

let up = await call(token, "POST", `${API}/upload/v2/publishers/${publisher}/items/${item}:upload`, readFileSync(zip), {
  "Content-Type": "application/zip",
});
for (let i = 0; i < 60 && ["IN_PROGRESS", "UPLOAD_IN_PROGRESS"].includes(up.uploadState); i++) {
  await sleep(5000);
  s = await status(token);
  up = { uploadState: s.lastAsyncUploadState };
}
if (up.uploadState !== "SUCCEEDED") fail(`upload: ${JSON.stringify(up)}`);

const pub = await call(token, "POST", `${base}:publish`, JSON.stringify({ publishType: "DEFAULT_PUBLISH" }), {
  "Content-Type": "application/json",
});
const warnings = pub.warningInfo?.warnings?.map((w) => w.description).join("; ");
console.log(
  `cws-publish: ${up.crxVersion ?? zip} submitted, state ${pub.state}${warnings ? `, warnings: ${warnings}` : ""}`,
);
