"""Download the pinned open-hardware BOM sources into data/raw/.

Only needed to regenerate data/derived/bom_lines.csv; the derived CSV and
world/base.rl are committed, so the demo never needs network access.
"""
import json
import pathlib
import ssl
import urllib.parse
import urllib.request

try:  # python.org macOS builds ship without a CA bundle
    import certifi
    SSL_CTX = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    SSL_CTX = ssl.create_default_context()

HERE = pathlib.Path(__file__).parent
RAW = HERE / "raw"


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "rehearsal-fleet-fetch"})
    with urllib.request.urlopen(req, timeout=60, context=SSL_CTX) as r:
        return r.read()


def raw_url(repo, sha, path):
    return f"https://raw.githubusercontent.com/{repo}/{sha}/{urllib.parse.quote(path)}"


def main():
    sources = json.loads((HERE / "sources.json").read_text())
    for s in sources["kicad_repos"]:
        out = RAW / s["repo"].replace("/", "__")
        out.mkdir(parents=True, exist_ok=True)
        tree = json.loads(get(f"https://api.github.com/repos/{s['repo']}/git/trees/{s['sha']}?recursive=1"))
        sheets = [t["path"] for t in tree["tree"] if t["path"].endswith(".kicad_sch") and "lib" not in t["path"].lower()]
        for p in sheets:
            (out / p.replace("/", "__")).write_bytes(get(raw_url(s["repo"], s["sha"], p)))
        print(f"{s['repo']}: {len(sheets)} sheets")
    for s in sources["csv_boms"]:
        out = RAW / s["repo"].replace("/", "__")
        out.mkdir(parents=True, exist_ok=True)
        (out / "bom.csv").write_bytes(get(raw_url(s["repo"], s["sha"], s["path"])))
        print(f"{s['repo']}: bom.csv")


if __name__ == "__main__":
    main()
