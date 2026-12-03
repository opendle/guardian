import { createPublicKey, generateKeyPairSync, verify } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { extensionId, packCrx } from "../../scripts/crx.mjs";

/** Minimal protobuf reader: length-delimited fields only (all CRX3 header fields are). */
function fields(buf: Buffer): Map<number, Buffer[]> {
  const out = new Map<number, Buffer[]>();
  let i = 0;
  const varint = () => {
    let n = 0;
    let shift = 0;
    for (;;) {
      const b = buf[i++]!;
      n += (b & 0x7f) * 2 ** shift;
      if (b < 0x80) return n;
      shift += 7;
    }
  };
  while (i < buf.length) {
    const tag = varint();
    expect(tag & 7).toBe(2);
    const len = varint();
    const num = Math.floor(tag / 8);
    out.set(num, [...(out.get(num) ?? []), buf.subarray(i, i + len)]);
    i += len;
  }
  return out;
}

describe("crx", () => {
  it("writes a CRX3 that Chrome can verify", () => {
    const { privateKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
    const pem = privateKey.export({ type: "pkcs8", format: "pem" });
    const zip = Buffer.from("PK\x03\x04 fake zip");
    const { crx, id, publicKey } = packCrx(zip, pem);

    expect(crx.subarray(0, 4).toString()).toBe("Cr24");
    expect(crx.readUInt32LE(4)).toBe(3);
    const headerLen = crx.readUInt32LE(8);
    const header = crx.subarray(12, 12 + headerLen);
    expect(crx.subarray(12 + headerLen).equals(zip)).toBe(true);

    const h = fields(header);
    const proof = fields(h.get(2)![0]!);
    const spki = proof.get(1)![0]!;
    const signature = proof.get(2)![0]!;
    const signedData = h.get(10000)![0]!;
    expect(spki.toString("base64")).toBe(publicKey);
    expect(extensionId(spki)).toBe(id);
    expect(fields(signedData).get(1)![0]!.toString("hex")).toHaveLength(32);

    const len = Buffer.alloc(4);
    len.writeUInt32LE(signedData.length);
    const message = Buffer.concat([Buffer.from("CRX3 SignedData\0", "binary"), len, signedData, zip]);
    const key = createPublicKey({ key: spki, format: "der", type: "spki" });
    expect(verify("sha256", message, key, signature)).toBe(true);
  });

  it("derives the fixed extension ID from the manifest key", () => {
    const manifest = JSON.parse(readFileSync(join(__dirname, "../../public/manifest.json"), "utf8")) as {
      key: string;
    };
    expect(extensionId(Buffer.from(manifest.key, "base64"))).toBe("bmelmhjknkcpdfhhpjhdmdpbjmjogcag");
  });
});
