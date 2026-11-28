"""Derive one normalised BOM table from the raw open-hardware sources.

    data/raw/**  ->  data/derived/bom_lines.csv

One row per (product, manufacturer part number) with quantity and reference
designators. Only factual BOM fields are kept (no schematic content).
"""
import collections
import csv
import json
import pathlib
import re

HERE = pathlib.Path(__file__).parent
RAW = HERE / "raw"
OUT = HERE / "derived" / "bom_lines.csv"

SKIP_MPN = {"", "-", "~", "DNP", "NC", "N/A", "NA"}
SKIP_MFR = {"", "~", "-", "any", "n/a"}
# Reference prefixes that are not purchased parts.
SKIP_REF = re.compile(r"^(#|TP|H|MH|FID|LOGO|G\d|NT|JP\d)", re.I)

MFR_ALIASES = {
    "tayo yuden": "Taiyo Yuden",
    "taiyo yuden": "Taiyo Yuden",
    "ti": "Texas Instruments",
    "texas instruments": "Texas Instruments",
    "yageo": "Yageo",
    "samsung": "Samsung Electro-Mechanics",
    "samsung electro-mechanics": "Samsung Electro-Mechanics",
    "wurth": "Würth Elektronik",
    "wurth elektronik": "Würth Elektronik",
    "würth": "Würth Elektronik",
    "würth elektronik": "Würth Elektronik",
    "we": "Würth Elektronik",
    "murata": "Murata",
    "murata electronics": "Murata",
    "on semiconductor": "onsemi",
    "onsemi": "onsemi",
    "on semi": "onsemi",
    "st": "STMicroelectronics",
    "stmicroelectronics": "STMicroelectronics",
    "nxp": "NXP Semiconductors",
    "nxp semiconductors": "NXP Semiconductors",
    "nexperia": "Nexperia",
    "vishay": "Vishay",
    "vishay dale": "Vishay",
    "panasonic": "Panasonic",
    "kemet": "KEMET",
    "bourns": "Bourns",
    "molex": "Molex",
    "te connectivity": "TE Connectivity",
    "te": "TE Connectivity",
    "littelfuse": "Littelfuse",
    "diodes": "Diodes Incorporated",
    "diodes inc": "Diodes Incorporated",
    "diodes inc.": "Diodes Incorporated",
    "diodes incorporated": "Diodes Incorporated",
    "analog devices": "Analog Devices",
    "adi": "Analog Devices",
    "microchip": "Microchip Technology",
    "microchip technology": "Microchip Technology",
    "infineon": "Infineon Technologies",
    "infineon technologies": "Infineon Technologies",
    "rohm": "ROHM Semiconductor",
    "rohm semiconductor": "ROHM Semiconductor",
    "abracon": "Abracon",
    "c&k": "C&K",
    "c&k components": "C&K",
    "gct": "GCT",
    "global connector technology": "GCT",
    "amphenol": "Amphenol",
    "hirose": "Hirose",
    "hirose electric": "Hirose",
    "jst": "JST",
    "kyocera avx": "KYOCERA AVX",
    "avx": "KYOCERA AVX",
    "tdk": "TDK",
    "lite-on": "Lite-On",
    "liteon": "Lite-On",
    "susumu": "Susumu",
    "stackpole": "Stackpole Electronics",
    "stackpole electronics": "Stackpole Electronics",
    "uni-royal": "UNI-ROYAL",
    "uniroyal": "UNI-ROYAL",
    "amphenol fci": "Amphenol",
    "aosmd": "Alpha & Omega Semiconductor",
    "alpha & omega semiconductor inc.": "Alpha & Omega Semiconductor",
    "bel": "Bel Fuse",
    "cui": "CUI Devices",
    "cui inc": "CUI Devices",
    "epcos / tdk": "TDK",
    "tdk,yageo": "TDK",
    "ftdi chip": "FTDI",
    "johanson_dielectrics": "Johanson Technology",
    "jst automotive connectors": "JST",
    "lattice semiconductor corporation": "Lattice Semiconductor",
    "littlefuse": "Littelfuse",
    "multicomp": "Multicomp Pro",
    "multicomp pro": "Multicomp Pro",
    "murata electronics north america": "Murata",
    "nidec components": "Nidec",
    "osram": "ams OSRAM",
    "panasonic_electronic_components": "Panasonic",
    "panjit": "Panjit",
    "renesas electronics": "Renesas",
    "samtec inc.": "Samtec",
    "seiko": "Seiko Instruments",
    "st microelectronics": "STMicroelectronics",
    "wurth electronics": "Würth Elektronik",
    "walsin": "Walsin",
    "yaego": "Yageo",
    "yageo_(phycomp)": "Yageo",
    "kingbright": "Kingbright",
    "atmel": "Microchip Technology",
}


def norm_mfr(m):
    m = " ".join((m or "").split())
    return MFR_ALIASES.get(m.lower(), m)


def category(ref):
    p = re.match(r"[A-Za-z]+", ref)
    p = p.group(0).upper() if p else ""
    return {
        "R": "Resistor", "RN": "Resistor", "C": "Capacitor", "L": "Inductor", "FB": "Ferrite bead",
        "D": "Diode", "LED": "LED", "Q": "Transistor", "U": "IC", "IC": "IC", "Y": "Crystal",
        "X": "Crystal", "J": "Connector", "P": "Connector", "CN": "Connector", "SW": "Switch",
        "S": "Switch", "F": "Fuse", "K": "Relay", "BT": "Battery holder", "M": "Module",
        "T": "Transformer", "RV": "Varistor", "TH": "Thermistor", "BZ": "Buzzer", "A": "Module",
    }.get(p, "Other")


def kicad_parts(sheet_text):
    """Yield (refs, props) for every placed, BOM-included symbol in a .kicad_sch."""
    for chunk in re.split(r"\(symbol\s*\(lib_id", sheet_text)[1:]:
        head = chunk[: chunk.find("(instances")] if "(instances" in chunk else chunk[:8000]
        if re.search(r"\(in_bom no\)", head) or re.search(r"\(dnp yes\)", head):
            continue
        props = dict(re.findall(r'\(property "([^"]+)" "([^"]*)"', head))
        if props.get("DNP", "").strip():
            continue
        inst = chunk[chunk.find("(instances"):chunk.find("(instances") + 4000] if "(instances" in chunk else ""
        refs = set(re.findall(r'\(reference "([^"]+)"\)', inst)) or {props.get("Reference", "")}
        yield refs, props


def main():
    sources = json.loads((HERE / "sources.json").read_text())
    # (product, mfr, mpn) -> row
    lines = {}

    def add(src, ref_list, qty, mfr, mpn, value, desc):
        mpn, mfr = (mpn or "").strip(), norm_mfr(mfr)
        refs = [r for r in ref_list if r and not SKIP_REF.match(r)]
        if mpn.upper() in SKIP_MPN or mfr.lower() in SKIP_MFR or not refs:
            return
        key = (src["product"], mfr, mpn)
        row = lines.setdefault(key, {
            "product": src["product"], "source_repo": src["repo"], "source_sha": src["sha"][:12],
            "license": src["license"], "manufacturer": mfr, "mpn": mpn, "value": value.strip(),
            "category": category(refs[0]), "description": " ".join(desc.split())[:120], "refs": set(), "qty": 0,
        })
        new = set(refs) - row["refs"]
        row["refs"] |= new
        row["qty"] += qty if qty is not None else len(new)

    for s in sources["kicad_repos"]:
        d = RAW / s["repo"].replace("/", "__")
        for f in sorted(d.glob("*.kicad_sch")):
            for refs, p in kicad_parts(f.read_text(encoding="utf-8", errors="ignore")):
                add(s, sorted(refs), None, p.get("Manufacturer"), p.get("MPN"), p.get("Value", ""), p.get("Description", ""))

    for s in sources["csv_boms"]:
        f = RAW / s["repo"].replace("/", "__") / "bom.csv"
        for r in csv.DictReader(f.open(encoding="utf-8")):
            r = {(k or "").strip(): (v or "") for k, v in r.items()}
            refs = re.split(r"[\s,]+", r.get(s["ref_col"], "").strip())
            try:
                qty = int(float(r.get(s["qty_col"], "") or 0)) or len(refs)
            except ValueError:
                qty = len(refs)
            add(s, refs, qty, r.get(s["mfr_col"]), r.get(s["mpn_col"]), r.get(s["value_col"], ""), r.get("Description", ""))

    OUT.parent.mkdir(exist_ok=True)
    cols = ["product", "manufacturer", "mpn", "category", "value", "qty", "refs", "description", "source_repo", "source_sha", "license"]
    rows = sorted(lines.values(), key=lambda r: (r["product"], r["category"], r["mpn"]))
    with OUT.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({**r, "refs": " ".join(sorted(r["refs"], key=lambda x: (re.sub(r"\d", "", x), int(re.sub(r"\D", "", x) or 0))))})

    per_mpn = collections.Counter(r["mpn"] for r in rows)
    print(f"{len(rows)} BOM lines, {len({r['product'] for r in rows})} products, {len(per_mpn)} distinct MPNs, "
          f"{len({r['manufacturer'] for r in rows})} manufacturers")
    print(f"MPNs on >=2 products: {sum(c >= 2 for c in per_mpn.values())}, >=3: {sum(c >= 3 for c in per_mpn.values())}")


if __name__ == "__main__":
    main()
