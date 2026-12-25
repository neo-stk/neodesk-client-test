"""A 2FA secret as the app stores it, and its codes (password-kept.sh).

  totp.py plant <value file> <secret file>   on Windows: a new secret, sealed with this computer's key
  totp.py code <secret file>                 the code of now, one that still holds for ten seconds
"""
import base64
import hashlib
import hmac
import json
import os
import struct
import sys
import time


def plant(value, secret_file):
    import winreg
    from nacl.secret import SecretBox

    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                        winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
        machine = winreg.QueryValueEx(key, "MachineGuid")[0].encode()
    secret = os.urandom(20)
    sealed = b"00" + base64.b64encode(b"\x01" + bytes(SecretBox((machine + bytes(32))[:32]).encrypt(secret)))
    info = {"name": "password-kept", "secret": list(sealed), "digits": 6, "created_at": int(time.time())}
    with open(value, "w", encoding="ascii") as f:
        json.dump(info, f, separators=(",", ":"))
    with open(secret_file, "w", encoding="ascii") as f:
        f.write(secret.hex())


def code(secret_file):
    with open(secret_file, encoding="ascii") as f:
        secret = bytes.fromhex(f.read())
    if time.time() % 30 > 20:
        time.sleep(30 - time.time() % 30)
    digest = hmac.new(secret, struct.pack(">Q", int(time.time()) // 30), hashlib.sha1).digest()
    at = digest[-1] & 15
    print(f"{(struct.unpack('>I', digest[at:at + 4])[0] & 0x7FFFFFFF) % 1000000:06d}")


{"plant": plant, "code": code}[sys.argv[1]](*sys.argv[2:])
