"""Read-only Cypher for the agent, run against a throwaway copy of the world."""
import os
import re
import shutil
import tempfile

import relate

from fleet.runner import BASE

WRITE = re.compile(r"\b(CREATE|MERGE|SET|DELETE|DETACH|REMOVE|DROP|LOAD|CALL)\b", re.I)
MAX_ROWS = 60
TIMEOUT_S = 5


def _plain(v):
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    return str(v)


def run(cypher, base=BASE):
    """Return {"rows": [...], "truncated": bool} or {"error": "..."}."""
    if not isinstance(cypher, str) or not cypher.strip():
        return {"error": "cypher must be a non-empty string"}
    if WRITE.search(cypher):
        return {"error": "read-only: CREATE/MERGE/SET/DELETE/REMOVE/DROP/LOAD/CALL are not allowed"}
    tmp = tempfile.mkdtemp(prefix="rf-query-")
    path = os.path.join(tmp, "q.rl")
    shutil.copy(base, path)
    try:
        db = relate.connect(path)
        db.statement_timeout = TIMEOUT_S
        try:
            rows = []
            for i, r in enumerate(db.execute(cypher)):
                if i == MAX_ROWS:
                    return {"rows": rows, "truncated": True}
                rows.append(_plain(dict(r)))
            return {"rows": rows, "truncated": False}
        except Exception as e:  # surface Cypher errors to the agent instead of crashing the loop
            return {"error": f"{type(e).__name__}: {e}"}
        finally:
            del db
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
