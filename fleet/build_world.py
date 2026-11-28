"""Build world/base.rl: the "real" world every fork is copied from.

Real layer (data/derived/bom_lines.csv): Manufacturer -MAKES-> Part -USED_IN{qty}-> Board.
Synthetic layer (seeded): Distributor -OFFERS{price, alloc}-> Part, on-hand stock,
Customer <-PLACED_BY- Order -FOR-> Board over a 12-week horizon.

Failure chain the fleet explains:
  Distributor/Manufacturer -> Part -> Board -> Order -> Customer
"""
import collections
import csv
import datetime as dt
import pathlib
import random
import shutil
import sys

import relate

ROOT = pathlib.Path(__file__).resolve().parent.parent
BOM = ROOT / "data" / "derived" / "bom_lines.csv"
WORLD = ROOT / "world" / "base.rl"

SEED = 20261211
HORIZON_WEEKS = 12
START = dt.date(2026, 12, 7)  # Monday of the first planning week

# name, catalogue coverage probability, categories it is strong in (None = all), annual account overhead $
DISTRIBUTORS = [
    ("Digi-Key", 0.85, None, 38_000),
    ("Mouser", 0.80, None, 36_000),
    ("Arrow", 0.30, None, 61_000),
    ("Avnet", 0.22, None, 74_000),
    ("Farnell", 0.50, None, 42_000),
    ("TTI", 0.55, {"Resistor", "Capacitor", "Inductor", "Ferrite bead", "Connector", "Fuse", "Switch"}, 33_000),
    ("Future Electronics", 0.18, None, 58_000),
    ("LCSC", 0.50, {"Resistor", "Capacitor", "Diode", "LED", "Transistor", "Ferrite bead", "Inductor"}, 21_000),
]

BROADLINE = {"Digi-Key", "Mouser", "Farnell"}

UNIT_PRICE = {  # USD range per unit at production volume
    "Resistor": (0.004, 0.03), "Capacitor": (0.01, 0.45), "Inductor": (0.08, 1.6), "Ferrite bead": (0.02, 0.12),
    "Diode": (0.03, 0.55), "LED": (0.04, 0.22), "Transistor": (0.05, 0.9), "IC": (0.45, 14.0),
    "Crystal": (0.18, 1.3), "Connector": (0.15, 6.5), "Switch": (0.12, 1.8), "Fuse": (0.08, 0.9),
    "Battery holder": (0.3, 1.5), "Transformer": (0.8, 4.0), "Varistor": (0.05, 0.3), "Module": (4.0, 40.0),
    "Other": (0.1, 2.5),
}
KNOWN_PRICE = {  # high-value parts where a category range would look wrong
    "SM-K26-XCL2GC": 349.0, "SA800U-WF": 289.0, "MPFS250T-FCVG484E": 236.0, "SC0294": 52.0,
    "G313-06329-00": 24.99, "LBEE5PK2AE": 7.8,
}

MFR_COUNTRY = {
    "Abracon": "US", "Alpha & Omega Semiconductor": "US", "Amphenol": "US", "Analog Devices": "US", "Bel Fuse": "US",
    "BL(Shanghai Belling)": "CN", "Bosch Sensortec": "DE", "Bourns": "US", "Broadcom": "US", "C&K": "US",
    "Coilcraft": "US", "Cooper Bussmann": "US", "Coral": "US", "CUI Devices": "US", "Cypress": "US", "Dialight": "GB",
    "Diodes Incorporated": "US", "E-Switch": "US", "ECS Inc. International": "US", "Erni": "DE",
    "Espressif Systems": "CN", "Feryster": "PL", "FTDI": "GB", "GCT": "GB", "Harwin": "GB", "Hirose": "JP",
    "Infineon Technologies": "DE", "Johanson Technology": "US", "JST": "JP", "JWT": "CN", "KEMET": "US",
    "Keystone": "US", "Kingbright": "TW", "Korean Hroparts Elec": "CN", "KYOCERA AVX": "US",
    "Lattice Semiconductor": "US", "Linx": "US", "Lite-On": "TW", "Littelfuse": "US", "Lontium": "CN",
    "Maxim Integrated Products": "US", "Micro Crystal": "CH", "Microchip Technology": "US", "Micron Technology": "US",
    "Molex": "US", "Monolithic Power Systems": "US", "Multicomp Pro": "GB", "Murata": "JP", "NDK": "JP",
    "Nexperia": "NL", "Nidec": "JP", "Nordic Semiconductor": "NO", "NXP Semiconductors": "NL", "Ohmite": "US",
    "OmniVision": "US", "On Shore Technology Inc.": "US", "onsemi": "US", "Optosupply": "HK", "ams OSRAM": "AT",
    "Panasonic": "JP", "Panjit": "TW", "Phoenix Contact": "DE", "Pulse Electronics": "US", "Quectel": "CN",
    "Raspberry Pi": "GB", "Realtek": "TW", "Renesas": "JP", "Richtek": "TW", "ROHM Semiconductor": "JP",
    "Rosenberger": "DE", "Samsung Electro-Mechanics": "KR", "Samtec": "US", "SanDisk": "US", "Schurter": "CH",
    "Seiko Instruments": "JP", "Semtech": "US", "STMicroelectronics": "CH", "Taiyo Yuden": "JP", "TDK": "JP",
    "TE Connectivity": "CH", "Texas Instruments": "US", "Toshiba": "JP", "TXC": "TW", "United Chemi-Con": "US",
    "Vishay": "US", "Walsin": "TW", "Winbond": "TW", "Würth Elektronik": "DE", "Xilinx": "US", "XKB": "CN",
    "Yageo": "TW", "UNI-ROYAL": "TW",
}

# Fictional customers: invented two-word names.
CUSTOMER_A = ["Kestrel", "Halden", "Brightwater", "Corvane", "Tidewell", "Oskarsson", "Marrow", "Ferngate",
              "Quillon", "Ardent", "Stellan", "Varrick", "Nordhal", "Ashgrove", "Pellucid", "Rookwood",
              "Calloway", "Tessaly", "Vantor", "Ironleaf", "Duskfield", "Maribel", "Orrin", "Silverfen"]
CUSTOMER_B = ["Robotics", "Avionics", "Medical Systems", "Marine", "Energy", "Automation", "Vision Labs",
              "Agritech", "Rail Systems", "Instruments", "Mobility", "Drones"]


def load_bom():
    rows = list(csv.DictReader(BOM.open(encoding="utf-8")))
    parts, boards, uses = {}, {}, []
    for r in rows:
        parts.setdefault(r["mpn"], {"mpn": r["mpn"], "manufacturer": r["manufacturer"], "category": r["category"],
                                    "value": r["value"], "description": r["description"]})
        boards.setdefault(r["product"], {"name": r["product"], "source": r["source_repo"], "license": r["license"]})
        uses.append({"mpn": r["mpn"], "board": r["product"], "qty": int(r["qty"]), "refs": r["refs"]})
    return parts, boards, uses


def generate(rng):
    parts, boards, uses = load_bom()
    bom = collections.defaultdict(list)
    for u in uses:
        bom[u["board"]].append(u)

    for p in parts.values():
        lo, hi = UNIT_PRICE.get(p["category"], UNIT_PRICE["Other"])
        p["unit_cost"] = KNOWN_PRICE.get(p["mpn"], round(rng.uniform(lo, hi), 4))

    for b in boards.values():
        b["bom_cost"] = round(sum(u["qty"] * parts[u["mpn"]]["unit_cost"] for u in bom[b["name"]]), 2)
        b["price"] = round(b["bom_cost"] * rng.uniform(2.3, 3.4) + 18, 2)
        b["weekly_volume"] = rng.randint(25, 140) if b["bom_cost"] < 120 else rng.randint(6, 30)

    # Customers and orders.
    names = rng.sample([f"{a} {b}" for a in CUSTOMER_A for b in CUSTOMER_B], 96)
    customers = [{"id": f"C-{1001 + i}", "name": n, "tier": "Strategic" if rng.random() < 0.18 else "Standard"}
                 for i, n in enumerate(names)]
    orders, seq = [], 24100
    for b in boards.values():
        buyers = rng.sample(customers, rng.randint(4, 11))
        for w in range(HORIZON_WEEKS):
            remaining = max(1, int(b["weekly_volume"] * rng.uniform(0.7, 1.3)))
            while remaining > 0:
                q = min(remaining, max(1, int(rng.choice([5, 10, 10, 20, 25, 50]) * rng.uniform(0.6, 1.4))))
                remaining -= q
                c = rng.choice(buyers)
                due = START + dt.timedelta(weeks=w, days=rng.randint(0, 4))
                seq += rng.randint(1, 3)
                orders.append({"id": f"SO-{seq}", "board": b["name"], "customer": c["id"], "qty": q,
                               "due": due.isoformat(), "week": w, "value": round(q * b["price"], 2)})

    # Requirement per part over the horizon.
    need = collections.Counter()
    board_units = collections.Counter()
    for o in orders:
        board_units[o["board"]] += o["qty"]
    for u in uses:
        need[u["mpn"]] += u["qty"] * board_units[u["board"]]

    # Distributor offers. Each source of a multi-sourced part could cover the net
    # requirement on its own (1.25-1.7x), so any one disruption is absorbed and every plan looks fine on
    # paper, but a part left with a single source has only that thin margin.
    # The few parts that are single-sourced by nature are already covered by stock on hand,
    # as a real planner would arrange.
    offers = []
    for p in parts.values():
        cands = [d for d in DISTRIBUTORS if d[2] is None or p["category"] in d[2]]
        single = rng.random() < 0.05
        chosen = [d for d in cands if rng.random() < d[1]]
        if single:
            chosen = chosen[:1] or [rng.choice(cands)]
        while len(chosen) < (1 if single else 2):
            # broadline catalogues carry nearly everything, so a forced second source comes from them
            extra = rng.choice(cands if single else [d for d in cands if d[0] in BROADLINE])
            if extra not in chosen:
                chosen.append(extra)
        n = need[p["mpn"]]
        if single:
            p["on_hand"] = int(n * rng.uniform(1.0, 1.15))
            allocs = [int(n * rng.uniform(1.3, 1.6)) + 1]
        else:
            p["on_hand"] = int(n * rng.uniform(0.15, 0.45))
            net = max(n - p["on_hand"], 1)
            allocs = [int(net * rng.uniform(1.25, 1.7)) + 1 for _ in chosen]
        for d, a in zip(chosen, allocs):
            offers.append({"dist": d[0], "mpn": p["mpn"], "alloc": a,
                           "price": round(p["unit_cost"] * rng.uniform(0.92, 1.12), 4),
                           "lead_days": rng.choice([0, 0, 0, 7, 7, 14, 21])})
        p["need"] = n

    dists = [{"name": d[0], "overhead": d[3]} for d in DISTRIBUTORS]
    mfrs = sorted({p["manufacturer"] for p in parts.values()})
    return parts, boards, uses, customers, orders, offers, dists, mfrs


def write(path, parts, boards, uses, customers, orders, offers, dists, mfrs):
    db = relate.connect(str(path))
    for label, key in [("Part", "mpn"), ("Board", "name"), ("Distributor", "name"), ("Manufacturer", "name"),
                       ("Customer", "id"), ("Order", "id")]:
        db.execute(f"CREATE INDEX FOR (n:{label}) ON (n.{key})")
    db.execute("UNWIND $rows AS r CREATE (:Manufacturer {name:r.name, country:r.country})",
               {"rows": [{"name": m, "country": MFR_COUNTRY.get(m, "")} for m in mfrs]})
    db.execute("UNWIND $rows AS r CREATE (:Distributor {name:r.name, overhead:r.overhead})", {"rows": dists})
    db.execute("""UNWIND $rows AS r CREATE (:Part {mpn:r.mpn, manufacturer:r.manufacturer, category:r.category,
                  value:r.value, description:r.description, unit_cost:r.unit_cost, on_hand:r.on_hand, need:r.need})""",
               {"rows": list(parts.values())})
    db.execute("""UNWIND $rows AS r CREATE (:Board {name:r.name, source:r.source, license:r.license,
                  bom_cost:r.bom_cost, price:r.price, weekly_volume:r.weekly_volume})""", {"rows": list(boards.values())})
    db.execute("UNWIND $rows AS r CREATE (:Customer {id:r.id, name:r.name, tier:r.tier})", {"rows": customers})
    db.execute("""UNWIND $rows AS r CREATE (:Order {id:r.id, qty:r.qty, due:r.due, week:r.week, value:r.value,
                  board:r.board, customer:r.customer})""", {"rows": orders})
    db.execute("MATCH (p:Part) MATCH (m:Manufacturer {name:p.manufacturer}) CREATE (m)-[:MAKES]->(p)")
    db.execute("""UNWIND $rows AS r MATCH (p:Part {mpn:r.mpn}) MATCH (b:Board {name:r.board})
                  CREATE (p)-[:USED_IN {qty:r.qty, refs:r.refs}]->(b)""", {"rows": uses})
    db.execute("""UNWIND $rows AS r MATCH (d:Distributor {name:r.dist}) MATCH (p:Part {mpn:r.mpn})
                  CREATE (d)-[:OFFERS {alloc:r.alloc, price:r.price, lead_days:r.lead_days}]->(p)""", {"rows": offers})
    db.execute("MATCH (o:Order) MATCH (b:Board {name:o.board}) CREATE (o)-[:FOR]->(b)")
    db.execute("MATCH (o:Order) MATCH (c:Customer {id:o.customer}) CREATE (o)-[:PLACED_BY]->(c)")
    counts = {r["l"]: r["c"] for r in db.execute("MATCH (n) RETURN labels(n)[0] AS l, count(*) AS c")}
    rels = {r["t"]: r["c"] for r in db.execute("MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS c")}
    del db
    return counts, rels


def main():
    rng = random.Random(SEED)
    world = generate(rng)
    WORLD.parent.mkdir(exist_ok=True)
    tmp = WORLD.with_suffix(".building.rl")
    if tmp.exists():
        (shutil.rmtree if tmp.is_dir() else tmp.unlink)(tmp)
    counts, rels = write(tmp, *world)
    if WORLD.exists():
        (shutil.rmtree if WORLD.is_dir() else WORLD.unlink)(WORLD)
    tmp.rename(WORLD)
    print(f"wrote {WORLD.relative_to(ROOT)} ({WORLD.stat().st_size / 1e6:.2f} MB)")
    print("nodes:", counts, "total", sum(counts.values()))
    print("rels: ", rels, "total", sum(rels.values()))


if __name__ == "__main__":
    sys.exit(main())
