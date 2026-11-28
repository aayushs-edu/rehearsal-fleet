"""MCP server (stdio): lets any MCP client rehearse plans in the fleet.

    claude mcp add rehearsal-fleet -- /path/to/.venv/bin/python -m fleet.mcp_server

Tools: world_overview, query_world, rehearse, commit_plan. commit_plan rehearses the
plan again and writes it to world/company.rl only if no forked world misses an order.
Standard library only: newline-delimited JSON-RPC 2.0 over stdin/stdout.
"""
import json
import os
import sys

from fleet.runner import DEFAULT_SEED

PROTOCOL = "2025-06-18"
SUPPORTED = {"2024-11-05", "2025-03-26", "2025-06-18"}
COMMIT_FORKS = 200  # commit_plan always rehearses at least this many worlds on the fixed seed

TOOLS = [
    {"name": "world_overview",
     "description": "Schema of the supply-chain graph and the current distributor accounts. Call this first.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "query_world",
     "description": "Run one read-only Cypher query against the world graph (a throwaway copy). At most 60 rows are returned.",
     "inputSchema": {"type": "object", "properties": {"cypher": {"type": "string"}}, "required": ["cypher"],
                     "additionalProperties": False}},
    {"name": "rehearse",
     "description": ("Rehearse a plan in N forked copies of the world, each hit by different seeded disruptions. "
                     "Returns how many worlds missed customer orders, the plan's annual savings, the limiting parts "
                     "and example failure paths. Nothing is written."),
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["plan"], "properties": {
         "plan": {"type": "object", "description": (
             'JSON plan: {"title": str, "drop_distributors": [name], "add_sources": {mpn: distributor or [distributors]}, '
             '"buffer": {mpn: units}, "keep_offers": {distributor: [mpn]}}')},
         "n": {"type": "integer", "minimum": 10, "maximum": 1000, "default": 200},
         "seed": {"type": "integer", "default": DEFAULT_SEED}}}},
    {"name": "commit_plan",
     "description": ("Rehearse the plan again (at least 200 worlds, fixed seed) and, only if every world survives, "
                     "write it to the company's live store (world/company.rl)."),
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["plan"], "properties": {
         "plan": {"type": "object"}, "n": {"type": "integer", "minimum": 200, "maximum": 1000, "default": 200}}}},
]

_fleet = None


def fleet():
    global _fleet
    if _fleet is None:
        from fleet.runner import Fleet
        _fleet = Fleet()
    return _fleet


def overview():
    from agent import loop
    f = fleet()
    schema = loop.SYSTEM.split("Every turn, reply")[0].strip()
    return schema + "\n\n" + loop.opening(f.world).split("\n\nPropose")[0]


def rehearse(raw, n=200, seed=7):
    from agent import loop
    from fleet import plan as plans
    from fleet.runner import summarize
    f = fleet()
    p, notes = loop.validate(f.world, raw)
    econ = plans.economics(f.world, p)
    results, secs = f.run(p, n=n, seed=seed)
    text = loop.digest(results, econ, n) + f"\n({n} forks in {secs:.2f} s on {f.procs} processes.)"
    if notes:
        text += "\nIgnored plan entries: " + "; ".join(notes[:20])
    return p, econ, summarize(results)["red"], text


def call(name, args):
    if name == "world_overview":
        return overview()
    if name == "query_world":
        from fleet import query
        return json.dumps(query.run(args.get("cypher", "")), default=str)
    if name == "rehearse":
        n = max(10, min(int(args.get("n", 200)), 1000))
        return rehearse(args.get("plan"), n, int(args.get("seed", DEFAULT_SEED)))[3]
    if name == "commit_plan":
        # The caller cannot shrink the rehearsal or pick a lucky seed for a commit.
        from fleet import commit
        n = max(COMMIT_FORKS, min(int(args.get("n", COMMIT_FORKS)), 1000))
        p, econ, red, text = rehearse(args.get("plan"), n, DEFAULT_SEED)
        if red:
            return f"Not committed: {red} worlds failed.\n{text}"
        c = commit.commit(p, econ)
        return f"Committed to {c['store']} as change {c['changes']}: {c['title']} (net ${c['net_annual_savings']:,}/yr).\n{text}"
    raise KeyError(name)


def main():
    # Keep the protocol stream clean: the server writes JSON-RPC to a private copy of stdout,
    # and fd 1 (inherited by the fleet's worker processes) is pointed at stderr.
    out = os.fdopen(os.dup(1), "w", buffering=1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr

    def send(obj):
        out.write(json.dumps(obj) + "\n")
        out.flush()

    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
            continue
        if not isinstance(msg, dict):
            send({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request: expected one JSON object"}})
            continue
        mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
        if not isinstance(params, dict):
            params = {}
        if mid is None:
            continue  # notifications (initialized, cancelled) need no reply
        try:
            if method == "initialize":
                asked = params.get("protocolVersion")
                result = {"protocolVersion": asked if asked in SUPPORTED else PROTOCOL, "capabilities": {"tools": {}},
                          "serverInfo": {"name": "rehearsal-fleet", "version": "0.1.0"}}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                try:
                    result = {"content": [{"type": "text", "text": call(params["name"], params.get("arguments") or {})}]}
                except KeyError as e:
                    result = {"content": [{"type": "text", "text": f"Unknown tool or missing argument: {e}"}], "isError": True}
                except Exception as e:
                    result = {"content": [{"type": "text", "text": f"{type(e).__name__}: {e}"}], "isError": True}
            else:
                send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}})
                continue
            send({"jsonrpc": "2.0", "id": mid, "result": result})
        except Exception as e:
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(e)}})
    if _fleet:
        _fleet.close()


if __name__ == "__main__":
    main()
