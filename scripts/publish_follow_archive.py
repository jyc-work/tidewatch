"""Publish rendered private archive files through SSH."""
import argparse
import base64
import hashlib
import re
import shlex
import subprocess
from pathlib import Path
from tempfile import TemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile

PAGE = r"(?:authors/author-[0-9a-f]{24}/)?index\.html"
IMAGE = r"screens/[0-9a-f]{64}\.(?:png|jpeg)"

REMOTE_IMAGES = """
import hashlib
import re
import sys
from pathlib import Path

root = Path(sys.argv[1]).resolve(strict=True)
if root.name != 'follow' or not root.is_dir():
    raise ValueError('Expected an existing private follow directory')
for path in (root / 'screens').glob('*'):
    name = path.relative_to(root).as_posix()
    if (re.fullmatch(sys.argv[2], name) and path.is_file() and not path.is_symlink()
            and path.resolve().is_relative_to(root)
            and hashlib.sha256(path.read_bytes()).hexdigest() == path.stem):
        print(name)
"""

REMOTE_PUBLISH = """
import hashlib
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZipFile

root = Path(sys.argv[1]).resolve(strict=True)
if root.name != 'follow' or not root.is_dir():
    raise ValueError('Expected an existing private follow directory')
with tempfile.TemporaryFile() as payload:
    shutil.copyfileobj(sys.stdin.buffer, payload)
    with ZipFile(payload) as package:
        pages = []
        for name in package.namelist():
            data = package.read(name)
            if re.fullmatch(sys.argv[3], name):
                if hashlib.sha256(data).hexdigest() != Path(name).stem:
                    raise ValueError('Screenshot checksum mismatch')
            elif re.fullmatch(sys.argv[2], name):
                pages.append((name, data))
            else:
                raise ValueError('Unexpected publication file')
        backup = None
        def replace(name, data, backup_page=False):
            target = root / name
            if target.is_file() and target.read_bytes() == data:
                return False
            if not target.resolve().is_relative_to(root):
                raise ValueError('Publication path leaves the archive')
            if backup_page and target.exists():
                saved = backup / name
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, saved)
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
                path = Path(stream.name)
                stream.write(data)
            try:
                path.chmod(0o644)
                os.replace(path, target)
            finally:
                path.unlink(missing_ok=True)
            return True
        images = [name for name in package.namelist() if re.fullmatch(sys.argv[3], name)]
        changed_images = sum(replace(name, package.read(name)) for name in images)
        if any(not (root / name).is_file() or (root / name).read_bytes() != data for name, data in pages):
            backup = Path(tempfile.mkdtemp(prefix='follow-pages-' + datetime.now(timezone.utc).strftime('%Y%m%d-'), dir=root.parent.parent))
        changed_pages = sum(replace(name, data, backup_page=True)
                            for name, data in sorted(pages, key=lambda page: page[0] == 'index.html'))
        print(f'Published {changed_pages} changed pages and {changed_images} image files')
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", type=Path)
    parser.add_argument("--host", required=True)
    parser.add_argument("--root", required=True)
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args()
    if not (args.site / "index.html").is_file():
        parser.error("Build and integrate the private archive before publishing")
    if not re.fullmatch(r"(?:[A-Za-z0-9_.-]+@)?[A-Za-z0-9][A-Za-z0-9.-]*", args.host):
        parser.error("Expected an SSH host or user@host")
    encoded = base64.b64encode(REMOTE_PUBLISH.encode()).decode()
    command = shlex.join(["python3", "-c", f"import base64; exec(base64.b64decode({encoded!r}))",
                          args.root, PAGE, IMAGE])
    files = {}
    digest = hashlib.sha256(f"{args.host}/{args.root}".encode())
    for path in sorted(args.site.rglob("*")):
        name = path.relative_to(args.site).as_posix()
        if path.is_file() and not path.is_symlink() and (re.fullmatch(IMAGE, name) or re.fullmatch(PAGE, name)):
            files[name] = path
            digest.update(name.encode() + b"\n")
            if re.fullmatch(PAGE, name):
                digest.update(hashlib.sha256(path.read_bytes()).digest())
    signature = digest.hexdigest()
    if args.receipt and args.receipt.is_file() and args.receipt.read_text().strip() == signature:
        print("No changes to publish")
        return
    ssh = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", args.host]
    inventory = shlex.join(["python3", "-c", REMOTE_IMAGES, args.root, IMAGE])
    existing_images = set(subprocess.check_output([*ssh, inventory], text=True, timeout=60).splitlines())
    with TemporaryFile() as bundle:
        with ZipFile(bundle, "w") as package:
            for name, path in files.items():
                if name in existing_images and re.fullmatch(IMAGE, name):
                    continue
                package.write(path, name, compress_type=ZIP_DEFLATED if re.fullmatch(PAGE, name) else None)
        bundle.seek(0)
        subprocess.run([*ssh, command], stdin=bundle, check=True)
    if args.receipt:
        from tidewatch.render.site_chrome import atomic_text
        atomic_text(args.receipt, signature + "\n")


if __name__ == "__main__":
    main()
