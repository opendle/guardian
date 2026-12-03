// CRX3 packing (Chrome's signed extension format), with no dependency.
// Format: "Cr24", version 3, header length, CrxFileHeader (protobuf), zip.
// Reference: chromium/src/components/crx_file/crx3.proto.
import { createHash, createPrivateKey, createPublicKey, sign } from "node:crypto";

function varint(n) {
  const out = [];
  while (n > 0x7f) {
    out.push((n & 0x7f) | 0x80);
    n >>>= 7;
  }
  out.push(n);
  return Buffer.from(out);
}

/** Length-delimited protobuf field. */
function field(num, bytes) {
  return Buffer.concat([varint((num << 3) | 2), varint(bytes.length), bytes]);
}

function le32(n) {
  const b = Buffer.alloc(4);
  b.writeUInt32LE(n);
  return b;
}

/** Extension ID: first 16 bytes of SHA-256(SPKI DER), hex digits mapped to a-p. */
export function extensionId(spki) {
  const hex = createHash("sha256").update(spki).digest("hex").slice(0, 32);
  return [...hex].map((c) => String.fromCharCode(97 + parseInt(c, 16))).join("");
}

/** Signed CRX3 bytes for a zip archive and a PEM RSA private key. */
export function packCrx(zip, pem) {
  const key = createPrivateKey(pem);
  const spki = createPublicKey(key).export({ type: "spki", format: "der" });
  const crxId = createHash("sha256").update(spki).digest().subarray(0, 16);
  const signedData = field(1, crxId);
  const signature = sign(
    "sha256",
    Buffer.concat([Buffer.from("CRX3 SignedData\0", "binary"), le32(signedData.length), signedData, zip]),
    key,
  );
  const header = Buffer.concat([
    field(2, Buffer.concat([field(1, spki), field(2, signature)])),
    field(10000, signedData),
  ]);
  return {
    id: extensionId(spki),
    publicKey: spki.toString("base64"),
    crx: Buffer.concat([Buffer.from("Cr24"), le32(3), le32(header.length), header, zip]),
  };
}
