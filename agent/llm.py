"""One function, ask(), with saved answers so the demo replays without any key.

Backends, chosen with RF_LLM:
  replay      (default) only saved answers in agent/cache/; a missing answer is an error
  claude-cli  Claude Code headless (`claude -p`), runs on a Claude subscription
  anthropic   Anthropic API via the `anthropic` SDK (needs ANTHROPIC_API_KEY)

Live backends still read the cache first, so re-running a recorded demo costs nothing.
The cache key is the conversation itself, independent of which backend answered it.
Set RF_FRESH=1 with a live backend to skip the cache and ask the model every turn (a judge
running with their own key); those answers go to tmp/fresh/, so the recorded run is never overwritten.
"""
import hashlib
import json
import os
import pathlib
import subprocess
import tempfile
import time

CACHE = pathlib.Path(__file__).resolve().parent / "cache"
FRESH = CACHE.parent.parent / "tmp" / "fresh"
MODEL = "claude-opus-5-5"


class MissingAnswer(RuntimeError):
    pass


def _key(system, messages):
    blob = json.dumps({"model": MODEL, "system": system, "messages": messages}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()[:24]


def ask(system, messages, backend=None):
    """messages: [{"role": "user"|"assistant", "content": str}, ...] ending with a user turn."""
    return ask_with_meta(system, messages, backend)[0]


def ask_with_meta(system, messages, backend=None):
    """Like ask(), plus {"replayed": bool, "backend", "seconds"} for the viewer."""
    backend = backend or os.environ.get("RF_LLM", "replay")
    fresh = backend != "replay" and os.environ.get("RF_FRESH") == "1"
    path = (FRESH if fresh else CACHE) / f"{_key(system, messages)}.json"
    if path.exists() and not fresh:
        saved = json.loads(path.read_text(encoding="utf-8"))
        return saved["response"], {"replayed": True, "backend": saved["backend"], "seconds": saved["seconds"]}
    if backend == "replay":
        raise MissingAnswer(
            f"No saved answer for this conversation ({path.name}). Record one with "
            "RF_LLM=claude-cli (Claude subscription) or RF_LLM=anthropic (API key).")
    t0 = time.time()
    text = {"claude-cli": _claude_cli, "anthropic": _anthropic}[backend](system, messages)
    seconds = round(time.time() - t0, 1)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"model": MODEL, "backend": backend, "seconds": seconds,
                                "system": system, "messages": messages, "response": text},
                               indent=1, ensure_ascii=False), encoding="utf-8")
    return text, {"replayed": False, "backend": backend, "seconds": seconds}


def _claude_cli(system, messages):
    # Claude Code has no multi-turn stdin for a fresh session, so the transcript is rendered as one prompt.
    turns = "\n\n".join(f'<turn role="{m["role"]}">\n{m["content"]}\n</turn>' for m in messages)
    prompt = (f"{turns}\n\nYou are the assistant in the transcript above. "
              "Write your next turn: exactly one JSON object, no prose around it.")
    cmd = ["claude", "-p", "--output-format", "json", "--model", "opus", "--tools", "",
           "--no-session-persistence", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
           "--setting-sources", "", "--disable-slash-commands", "--system-prompt", system]
    # Run outside the repo so no project CLAUDE.md is picked up.
    out = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                         cwd=tempfile.gettempdir(), timeout=600)
    if out.returncode != 0:
        raise RuntimeError(f"claude -p failed: {out.stderr.strip() or out.stdout[:500]}")
    res = json.loads(out.stdout)
    if res.get("is_error"):
        raise RuntimeError(f"claude -p error: {res.get('result')}")
    return res["result"]


def _anthropic(system, messages):
    import anthropic  # optional dependency: pip install anthropic

    client = anthropic.Anthropic()
    # Server-side fallback re-runs a declined request on another model inside the same call.
    resp = client.beta.messages.create(
        model=MODEL, max_tokens=16000, system=system, messages=messages,
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError(f"model declined: {resp.stop_details}")
    return "".join(b.text for b in resp.content if b.type == "text")
