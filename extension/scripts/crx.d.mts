export function extensionId(spki: Buffer): string;
export function packCrx(zip: Buffer, pem: Buffer | string): { id: string; publicKey: string; crx: Buffer };
