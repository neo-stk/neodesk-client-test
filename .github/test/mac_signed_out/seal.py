"""Seals the results of a run for the holder of one key, and opens them:

    seal.py open <results.sealed> <private key file> <folder>
"""

import io
import json
import sys
import tarfile
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

READER = "7315a6a624323c43ec25f4661cef34f45a6c98e8df1459e3cbf706b43fc7a201"


def key_of(shared, once):
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=once, info=b"neodesk e2e results").derive(shared)


def write(out, found, everything=False):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as tar:
        text = json.dumps(found, indent=1).encode()
        entry = tarfile.TarInfo("found.json")
        entry.size = len(text)
        tar.addfile(entry, io.BytesIO(text))
        if everything:
            for path in sorted(Path(out).iterdir()):
                if not path.name.startswith("results."):
                    tar.add(path, arcname=f"out/{path.name}")
    once = X25519PrivateKey.generate()
    raw = once.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    key = key_of(once.exchange(X25519PublicKey.from_public_bytes(bytes.fromhex(READER))), raw)
    # The key is this file's alone, so the nonce may be the same
    new = Path(out) / "results.sealed.new"
    new.write_bytes(raw + ChaCha20Poly1305(key).encrypt(b"\0" * 12, data.getvalue(), None))
    new.replace(Path(out) / "results.sealed")


def read(sealed, private, folder):
    data = Path(sealed).read_bytes()
    own = X25519PrivateKey.from_private_bytes(bytes.fromhex(Path(private).read_text().strip()))
    key = key_of(own.exchange(X25519PublicKey.from_public_bytes(data[:32])), data[:32])
    with tarfile.open(fileobj=io.BytesIO(ChaCha20Poly1305(key).decrypt(b"\0" * 12, data[32:], None))) as tar:
        tar.extractall(folder, filter="data")


if __name__ == "__main__" and sys.argv[1:2] == ["open"]:
    read(*sys.argv[2:5])
