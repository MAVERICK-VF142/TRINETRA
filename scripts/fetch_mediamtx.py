#!/usr/bin/env python3
"""Download the pinned MediaMTX release into .tools/ and check it against a known hash."""

import hashlib
import io
import platform
import sys
import tarfile
import urllib.request
from pathlib import Path

VERSION = "v1.23.0"
SHA256 = {
    "amd64": "cd82c51ba450f2a495a54e3a2780c63cfe06fc2686ef453171b71759f1c30bbc",
    "arm64": "012019f4a4b63f3b6a0fded157ec849b0731e16a650e074ce0111f6769dbb8ef",
}
ARCH = {"x86_64": "amd64", "aarch64": "arm64"}


def main() -> None:
    arch = ARCH.get(platform.machine())
    if platform.system() != "Linux" or arch is None:
        sys.exit("Only Linux on x86-64 or arm64 is supported by this script")
    name = f"mediamtx_{VERSION}_linux_{arch}.tar.gz"
    url = f"https://github.com/bluenviron/mediamtx/releases/download/{VERSION}/{name}"
    data = urllib.request.urlopen(url, timeout=60).read()  # noqa: S310
    if hashlib.sha256(data).hexdigest() != SHA256[arch]:
        sys.exit("The download does not match the expected hash; nothing was installed")
    target = Path(__file__).parents[1] / ".tools" / "mediamtx"
    target.parent.mkdir(exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        target.write_bytes(archive.extractfile("mediamtx").read())
    target.chmod(0o755)
    print(f"Installed MediaMTX {VERSION} at {target}")


if __name__ == "__main__":
    main()
