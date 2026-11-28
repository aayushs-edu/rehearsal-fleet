"""Write a plan that survived rehearsal to the company's live store.

world/base.rl is the committed snapshot every fork copies and is never modified.
world/company.rl is the "real" store the agent acts on; it starts as a copy of base.rl.
"""
import datetime as dt
import json
import shutil

import relate

from fleet import plan as plans
from fleet.runner import BASE

COMPANY = BASE.with_name("company.rl")


def commit(the_plan, econ, store=COMPANY):
    if not store.exists():
        shutil.copy(BASE, store)
    db = relate.connect(str(store))
    plans.apply(db, the_plan)
    db.execute("""CREATE (:Change {title:$t, at:$at, plan:$p, net_annual_savings:$s})""",
               {"t": the_plan["title"], "at": dt.datetime.now().isoformat(timespec="seconds"),
                "p": json.dumps(the_plan, sort_keys=True), "s": econ["net_annual_savings"]})
    changes = next(iter(db.execute("MATCH (c:Change) RETURN count(c) AS n")))["n"]
    del db
    return {"store": str(store.relative_to(BASE.parent.parent)), "title": the_plan["title"],
            "net_annual_savings": econ["net_annual_savings"], "changes": changes}
