"""Cifra das tuas posições reais, para as guardar num repositório público.

AES-256-GCM com chave derivada da palavra-passe (segredo HOLDINGS_KEY) por PBKDF2-SHA256.
O mesmo formato é decifrado no browser (Web Crypto), se deres a chave ao site.
Sem a chave, o ficheiro é só texto ilegível.
"""
from __future__ import annotations

import base64
import json
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

ITERATIONS = 200_000


def _key(passphrase: str, salt: bytes) -> bytes:
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=ITERATIONS)
    return kdf.derive(passphrase.encode("utf-8"))


def encrypt(data, passphrase: str) -> dict:
    salt, iv = os.urandom(16), os.urandom(12)
    ct = AESGCM(_key(passphrase, salt)).encrypt(iv, json.dumps(data).encode("utf-8"), None)
    b64 = lambda b: base64.b64encode(b).decode("ascii")  # noqa: E731
    return {"v": 1, "kdf": "PBKDF2-SHA256", "iter": ITERATIONS, "salt": b64(salt), "iv": b64(iv), "ct": b64(ct)}


def decrypt(blob: dict, passphrase: str):
    try:
        salt, iv, ct = (base64.b64decode(blob[k]) for k in ("salt", "iv", "ct"))
        kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=int(blob.get("iter", ITERATIONS)))
        return json.loads(AESGCM(kdf.derive(passphrase.encode("utf-8"))).decrypt(iv, ct, None))
    except (InvalidTag, KeyError, ValueError) as e:
        raise ValueError("não consegui decifrar as posições: a chave HOLDINGS_KEY está certa?") from e


def load(path: str, passphrase: str) -> list:
    try:
        with open(path, encoding="utf-8") as f:
            blob = json.load(f)
    except (OSError, ValueError):
        return []
    return decrypt(blob, passphrase)


def save(path: str, data, passphrase: str) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(encrypt(data, passphrase), f)
    os.replace(tmp, path)
