"""Browser libraries come from a CDN: each file must be reachable and match its integrity hash."""

import base64
import hashlib
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TAG = re.compile(r'(?:href|src)="(https://unpkg\.com/[^"]+)"\s+integrity="(sha256-[^"]+)"')


def main() -> int:
    found: dict[str, str] = {}
    for page in sorted((ROOT / "frontend").glob("*.html")):
        text = page.read_text(encoding="utf-8")
        tags = TAG.findall(text)
        if len(tags) != text.count('="https://unpkg.com/'):
            print(f"{page.name}: a CDN file has no integrity hash")
            return 1
        found.update(tags)
    bad = 0
    for url, expected in found.items():
        request = urllib.request.Request(url, headers={"User-Agent": "cdn-check/1.0"})
        with urllib.request.urlopen(request, timeout=60) as response:
            actual = "sha256-" + base64.b64encode(hashlib.sha256(response.read()).digest()).decode()
        print("ok " if actual == expected else "BAD", url)
        bad += actual != expected
    return 1 if bad or not any("pannellum" in url for url in found) else 0


if __name__ == "__main__":
    sys.exit(main())
