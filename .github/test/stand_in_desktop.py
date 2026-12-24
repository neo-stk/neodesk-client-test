#!/usr/bin/env python3
"""Makes the packages of a Desktop build run into a release the stand-in for
GitHub serves (fake_github.py), so an installed Desktop updates itself to a
build that is not published (test repo only).

    stand_in_desktop.py release <packages> <root> <key file>
    stand_in_desktop.py trust <librustdesk.dll> <key file>

release: <packages> is the folder of a run's artifact neodesk-desktop-<version>-<sha>.
Its Windows packages go to <root>/neo-stk/neodesk-client/desktop-v<version>/
with a manifest, SHA256SUMS and a signature by a key made here, whose public
half goes into <key file>. Prints the version.

trust: puts that public key in place of the release key in an installed app
on this runner, once, so it accepts the stand-in's signature. The build it
updates to is not changed.
"""

import base64
import datetime
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

RELEASE_KEY = base64.b64decode("iwissiXvSjeFFsG8SdKEZq11uAtRLWCrD7Ky1vfY2n4=")
REPO = "neo-stk/neodesk-client"


def release(packages: Path, root: Path, key_file: Path) -> str:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    found = {}
    for p in packages.rglob("*"):
        if m := re.fullmatch(r"neodesk-(\d.*)-windows-x86_64\.(msi|exe)", p.name):
            found[p] = m.group(1)
    if len(found) != 2 or len(set(found.values())) != 1:
        sys.exit(f"{packages}: not the exe and the MSI of one Desktop build ({[p.name for p in found]})")
    version = next(iter(found.values()))
    tag = f"desktop-v{version}"
    target = root / REPO / tag
    target.mkdir(parents=True)
    assets = []
    for p in sorted(found):
        shutil.copy(p, target / p.name)
        assets.append({"name": p.name, "sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "size": p.stat().st_size})
    manifest = target / "neodesk-desktop-manifest.json"
    manifest.write_bytes(json.dumps({"schema_version": 1, "product": "neodesk-desktop", "version": version, "assets": assets}).encode())
    sums = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in sorted(target.iterdir())).encode()
    (target / "SHA256SUMS").write_bytes(sums)
    key = Ed25519PrivateKey.generate()
    (target / "SHA256SUMS.sig").write_bytes(base64.b64encode(key.sign(sums)) + b"\n")
    key_file.write_bytes(key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    (root / REPO / f"{tag}.json").write_text(json.dumps({
        "tag_name": tag, "draft": False, "prerelease": True, "created_at": now, "published_at": now,
        "assets": [{"name": p.name, "size": p.stat().st_size,
                    "browser_download_url": f"https://github.com/{REPO}/releases/download/{tag}/{p.name}"} for p in sorted(target.iterdir())],
    }), encoding="utf-8")
    return version


def trust(library: Path, key_file: Path) -> None:
    data = library.read_bytes()
    if data.count(RELEASE_KEY) != 1:
        sys.exit(f"{library}: the release key is in it {data.count(RELEASE_KEY)} times, not once")
    library.write_bytes(data.replace(RELEASE_KEY, key_file.read_bytes()))


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "release":
        print(release(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])))
    elif len(sys.argv) == 4 and sys.argv[1] == "trust":
        trust(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        sys.exit(__doc__)
