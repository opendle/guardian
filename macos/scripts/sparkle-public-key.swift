// Prints the Sparkle EdDSA public key (base64) for a private key file (base64 seed, as Sparkle exports it).
import CryptoKit
import Foundation

let raw = try String(contentsOfFile: CommandLine.arguments[1], encoding: .utf8)
guard let data = Data(base64Encoded: raw.trimmingCharacters(in: .whitespacesAndNewlines)), data.count >= 32 else {
    FileHandle.standardError.write(Data("bad Sparkle key file\n".utf8))
    exit(1)
}
if data.count == 96 {
    // Legacy format: 64-byte expanded private key + 32-byte public key.
    print(data.suffix(32).base64EncodedString())
} else {
    print(try Curve25519.Signing.PrivateKey(rawRepresentation: data.prefix(32)).publicKey.rawRepresentation.base64EncodedString())
}
