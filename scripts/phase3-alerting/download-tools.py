#!/usr/bin/env python3
"""Fetch checksum-verified official tools matching the deployed monitoring stack."""
import argparse
import hashlib
from pathlib import Path
import platform
import shutil
import tarfile
import tempfile
import time
import urllib.error
import urllib.request

TOOLS = [('prometheus', '3.7.2', 'promtool'), ('alertmanager', '0.28.1', 'amtool')]

def open_official_download(url):
    """Retry transient release-host failures; retain the same source and checksums."""
    for attempt in range(3):
        try:
            return urllib.request.urlopen(url, timeout=60)
        except (urllib.error.URLError, TimeoutError) as error:
            if isinstance(error, urllib.error.HTTPError) and error.code not in {408, 429, 500, 502, 503, 504}:
                raise
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('directory', type=Path)
    args = parser.parse_args()
    system = platform.system().lower()
    arch = {'x86_64':'amd64','aarch64':'arm64','arm64':'arm64'}.get(platform.machine())
    if system not in {'linux','darwin'} or not arch:
        raise SystemExit('Unsupported platform')
    args.directory.mkdir(parents=True, exist_ok=True)
    for repo, version, tool in TOOLS:
        name = f'{repo}-{version}.{system}-{arch}'
        archive = f'{name}.tar.gz'
        base = f'https://github.com/prometheus/{repo}/releases/download/v{version}'
        with open_official_download(f'{base}/sha256sums.txt') as response:
            sums = response.read().decode().splitlines()
        expected = [line.split()[0] for line in sums if line.split()[-1].lstrip('*') == archive]
        if len(expected) != 1:
            raise SystemExit(f'No unique published checksum for {archive}')
        with tempfile.TemporaryDirectory() as tmp:
            downloaded = Path(tmp)/archive
            with open_official_download(f'{base}/{archive}') as response, downloaded.open('wb') as output:
                shutil.copyfileobj(response, output)
            with downloaded.open('rb') as archive_file:
                actual = hashlib.file_digest(archive_file, 'sha256').hexdigest()
            if actual != expected[0]:
                raise SystemExit(f'Checksum mismatch for {archive}')
            binaries = [tool, 'alertmanager'] if repo == 'alertmanager' else [tool]
            for binary in binaries:
                target = args.directory/binary
                with tarfile.open(downloaded, 'r:gz') as tar, tar.extractfile(f'{name}/{binary}') as source, target.open('wb') as output:
                    shutil.copyfileobj(source, output)
                target.chmod(0o755)
                print(f'Verified {binary} {version} ({system}/{arch})')

if __name__ == '__main__':
    main()
