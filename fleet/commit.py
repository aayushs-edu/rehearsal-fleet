"""Write a plan that survived rehearsal to the company's live store.

world/base.rl is the committed snapshot every fork copies and is never modified.
world/company.rl is the "real" store the agent acts on: base.rl plus the committed plan.
Each commit rebuilds it from base.rl, so what is written is exactly what was rehearsed.
"""
import datetime as dt
import json
import shutil

import relate

from fleet import plan as plans
from fleet.runner import BASE

COMPANY = BASE.with_name("company.rl")


def commit(the_plan, econ, store=COMPANY):
    tmp = store.with_suffix(".writing.rl")
    shutil.copy(BASE, tmp)
    db = relate.connect(str(tmp))
    plans.apply(db, the_plan)
    db.execute("""CREATE (:Change {title:$t, at:$at, plan:$p, net_annual_savings:$s})""",
               {"t": the_plan["title"], "at": dt.datetime.now().isoformat(timespec="seconds"),
                "p": json.dumps(the_plan, sort_keys=True), "s": econ["net_annual_savings"]})
    changes = next(iter(db.execute("MATCH (c:Change) RETURN count(c) AS n")))["n"]
    del db
    tmp.replace(store)
    return {"store": str(store.relative_to(BASE.parent.parent)), "title": the_plan["title"],
            "net_annual_savings": econ["net_annual_savings"], "changes": changes}
