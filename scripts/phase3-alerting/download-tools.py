#!/usr/bin/env python3
"""Fetch checksum-verified official tools matching the deployed monitoring stack."""
import argparse
import hashlib
import json
from pathlib import Path
import platform
import re
import shutil
import tarfile
import tempfile
import time
import urllib.error
import urllib.request

TOOLS = [('prometheus', '3.7.2', 'promtool'), ('alertmanager', '0.28.1', 'amtool')]

def open_release_asset_api(url):
    match = re.fullmatch(r'https://github.com/prometheus/(prometheus|alertmanager)/releases/download/(v[0-9.]+)/([^/?]+)', url)
    if not match:
        raise ValueError('Unexpected official release URL')
    repo, tag, name = match.groups()
    api = f'https://api.github.com/repos/prometheus/{repo}/releases'
    headers = {'User-Agent': 'reab-checksum-verified-monitoring-tools'}
    with urllib.request.urlopen(urllib.request.Request(f'{api}/tags/{tag}', headers=headers), timeout=60) as response:
        release = json.load(response)
    assets = [asset for asset in release.get('assets', []) if asset.get('name') == name]
    if len(assets) != 1 or type(assets[0].get('id')) is not int or assets[0]['id'] <= 0:
        raise ValueError(f'No unique official release asset for {name}')
    request = urllib.request.Request(f"{api}/assets/{assets[0]['id']}", headers={**headers, 'Accept': 'application/octet-stream'})
    return urllib.request.urlopen(request, timeout=60)

def open_official_download(url):
    """Retry transient release-host failures; retain the same source and checksums."""
    for attempt in range(3):
        try:
            return urllib.request.urlopen(url, timeout=60)
        except (urllib.error.URLError, TimeoutError) as error:
            if isinstance(error, urllib.error.HTTPError) and error.code not in {408, 429, 500, 502, 503, 504}:
                raise
            if attempt == 2:
                # The same official asset can remain reachable through the API
                # when the browser download route returns gateway errors. The
                # caller still verifies its published SHA-256 before extraction.
                return open_release_asset_api(url)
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
