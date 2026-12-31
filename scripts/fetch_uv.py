#!/usr/bin/env python3
"""Download the pinned uv release to a file and check it against a known hash.

python scripts/fetch_uv.py FILE
"""

import hashlib
import io
import platform
import sys
import tarfile
import urllib.request
from pathlib import Path

VERSION = "0.14.0"
SHA256 = {
    "x86_64": "5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9",
    "aarch64": "8c02faed8eca1fba99194a9ee56c4795ff78d894bb28559cc2898257d7a88fef",
}


def main() -> None:
    arch = platform.machine()
    if len(sys.argv) != 2 or arch not in SHA256:
        sys.exit(__doc__ if len(sys.argv) != 2 else "Only x86-64 and arm64 are supported")
    name = f"uv-{arch}-unknown-linux-gnu"
    url = f"https://github.com/astral-sh/uv/releases/download/{VERSION}/{name}.tar.gz"
    data = urllib.request.urlopen(url, timeout=60).read()  # noqa: S310
    if hashlib.sha256(data).hexdigest() != SHA256[arch]:
        sys.exit("The download does not match the expected hash; nothing was installed")
    target = Path(sys.argv[1])
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        target.write_bytes(archive.extractfile(f"{name}/uv").read())
    target.chmod(0o755)


if __name__ == "__main__":
    main()
