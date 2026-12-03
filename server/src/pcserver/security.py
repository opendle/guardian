from __future__ import annotations

import hashlib
import secrets

PAIRING_ALPHABET = "23456789ABCDEFGHJKMNPQRSTVWXYZ"


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def new_token(prefix: str = "") -> str:
    return prefix + secrets.token_urlsafe(32)


def new_pairing_code() -> str:
    return "".join(secrets.choice(PAIRING_ALPHABET) for _ in range(8))


def new_unlock_code() -> str:
    return f"{secrets.randbelow(10**6):06d}"


def normalize_pairing_code(code: str) -> str:
    return "".join(c for c in code.upper() if c not in "- \t")


def format_pairing_code(code: str) -> str:
    return f"{code[:4]}-{code[4:]}"
