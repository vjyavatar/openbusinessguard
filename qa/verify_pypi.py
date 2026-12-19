"""Verify that each published distribution matches the exact locally built bytes."""
import argparse
import hashlib
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

def verify(version, directory):
    expected = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                for p in Path(directory).iterdir() if p.name.endswith((".whl", ".tar.gz"))}
    if len(expected) != 2:
        raise RuntimeError("Expected exactly one wheel and one source distribution")
    url = f"https://pypi.org/pypi/openbusinessguard/{version}/json"
    for attempt in range(12):
        try:
            with urllib.request.urlopen(url, timeout=15) as response:
                data = json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
        else:
            actual = {p["filename"]: p["digests"]["sha256"] for p in data["urls"]}
            if any(name in actual and actual[name] != digest for name, digest in expected.items()):
                raise RuntimeError("PyPI returned a different artifact for this version")
            if data["info"]["project_urls"].get("Repository") != "https://github.com/vjyavatar/openbusinessguard":
                raise RuntimeError("Unexpected PyPI project ownership metadata")
            if all(actual.get(name) == value for name, value in expected.items()):
                print(f"Verified both published distribution SHA256 hashes for {version}")
                return
        if attempt < 11:
            time.sleep(10)
    raise RuntimeError("Expected release artifacts were not confirmed by PyPI")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("version")
    parser.add_argument("directory")
    args = parser.parse_args()
    verify(args.version, args.directory)
