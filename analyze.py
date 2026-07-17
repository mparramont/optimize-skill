#!/usr/bin/env python3
"""Deterministic cost analyzer for agent skills.

Two modes, both pure stdlib so any agent runner can execute them:

  cost   <transcript.jsonl> [--price price.json]
         Parse a Claude Code / Bedrock transcript and total the dollar cost of
         every model call, with cache-read and cache-write accounted
         separately. Attributes cost to skill sidechains when detectable.

  audit  <skill-dir> [skill-dir ...]
         Static token-weight analysis. SKILL.md is loaded into context on every
         trigger, so its weight is a recurring per-invocation tax; reference
         files load only on demand. Flags bloat that is safe to move to
         progressive-disclosure references.

Resilience contract: this script never aborts the caller on bad data. Anything
it cannot resolve deterministically is emitted as a record with
"status":"needs_model" and processing continues, so the agent can resolve the
residue instead of the run dying. Exit code is 0 unless the invocation itself
is malformed (bad args / unreadable path).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Pricing. USD per 1,000,000 tokens. Defaults are Anthropic list prices; on
# Bedrock the numbers differ per region, so override with --price pointing at a
# JSON of the same shape. cache_write is the multiplier on input for a 5m
# ephemeral write (1.25x); cache_read is the multiplier for a cache hit (0.1x).
# ---------------------------------------------------------------------------
DEFAULT_PRICING = {
    "cache_write_mult": 1.25,
    "cache_read_mult": 0.10,
    "models": {
        # match by substring of the model id, longest match wins
        "opus": {"input": 15.0, "output": 75.0},
        "sonnet": {"input": 3.0, "output": 15.0},
        "haiku": {"input": 0.80, "output": 4.0},
        "fable": {"input": 3.0, "output": 15.0},
    },
    "fallback": {"input": 15.0, "output": 75.0},
}

CHARS_PER_TOKEN = 3.7  # heuristic; good enough for relative weight, no tokenizer dep


def price_for(model: str, pricing: dict) -> dict:
    models = pricing.get("models", {})
    best, best_len = None, -1
    for key, rates in models.items():
        if key in (model or "") and len(key) > best_len:
            best, best_len = rates, len(key)
    return best or pricing.get("fallback", DEFAULT_PRICING["fallback"])


def call_cost(usage: dict, model: str, pricing: dict) -> dict:
    """Dollar cost of one model call, splitting cache read/write from fresh input."""
    rates = price_for(model, pricing)
    in_rate = rates["input"] / 1e6
    out_rate = rates["output"] / 1e6
    cw_mult = pricing.get("cache_write_mult", 1.25)
    cr_mult = pricing.get("cache_read_mult", 0.10)

    fresh_in = usage.get("input_tokens", 0) or 0
    cache_write = usage.get("cache_creation_input_tokens", 0) or 0
    cache_read = usage.get("cache_read_input_tokens", 0) or 0
    out = usage.get("output_tokens", 0) or 0

    cost = (
        fresh_in * in_rate
        + cache_write * in_rate * cw_mult
        + cache_read * in_rate * cr_mult
        + out * out_rate
    )
    return {
        "model": model,
        "fresh_input": fresh_in,
        "cache_write": cache_write,
        "cache_read": cache_read,
        "output": out,
        "usd": round(cost, 6),
    }


def cost_mode(path: str, price_path: str | None) -> int:
    pricing = DEFAULT_PRICING
    if price_path:
        try:
            pricing = json.loads(Path(price_path).read_text())
        except Exception as e:  # resilient: fall back, tell the model
            print(json.dumps({"status": "needs_model",
                              "where": "load_pricing", "error": str(e),
                              "hint": "price.json unreadable; used defaults"}))

    p = Path(path)
    if not p.exists():
        print(json.dumps({"error": f"transcript not found: {path}"}))
        return 2

    calls = []
    residue = []
    for lineno, line in enumerate(p.read_text(errors="replace").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except Exception:
            residue.append({"status": "needs_model", "where": f"line {lineno}",
                            "hint": "unparseable JSONL line"})
            continue
        msg = rec.get("message") or {}
        usage = msg.get("usage")
        if not usage:
            continue
        model = msg.get("model", "unknown")
        c = call_cost(usage, model, pricing)
        c["sidechain"] = bool(rec.get("isSidechain"))
        calls.append(c)

    total = round(sum(c["usd"] for c in calls), 4)
    by_model: dict[str, dict] = {}
    for c in calls:
        m = by_model.setdefault(c["model"], {"calls": 0, "usd": 0.0,
                                             "output": 0, "cache_read": 0,
                                             "cache_write": 0, "fresh_input": 0})
        m["calls"] += 1
        m["usd"] = round(m["usd"] + c["usd"], 4)
        for k in ("output", "cache_read", "cache_write", "fresh_input"):
            m[k] += c[k]

    sidechain_usd = round(sum(c["usd"] for c in calls if c["sidechain"]), 4)
    out = {
        "transcript": str(p),
        "total_usd": total,
        "sidechain_usd": sidechain_usd,
        "call_count": len(calls),
        "by_model": by_model,
        "residue": residue,
    }
    print(json.dumps(out, indent=2))
    return 0


# ---------------------------------------------------------------------------
# audit mode
# ---------------------------------------------------------------------------
CODE_FENCE = re.compile(r"```")


def est_tokens(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN)


def audit_one(skill_dir: Path) -> dict:
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.exists():
        return {"skill": skill_dir.name, "status": "needs_model",
                "hint": "no SKILL.md found"}

    body = skill_md.read_text(errors="replace")
    always_tokens = est_tokens(body)

    # on-demand reference files (anything else that is text-ish in the dir)
    ref_tokens = 0
    refs = []
    for f in sorted(skill_dir.rglob("*")):
        if f.is_file() and f.name != "SKILL.md" and f.suffix in {
            ".md", ".txt", ".json"
        }:
            t = est_tokens(f.read_text(errors="replace"))
            ref_tokens += t
            refs.append({"file": str(f.relative_to(skill_dir)), "tokens": t})

    # bloat signals inside SKILL.md
    lines = body.splitlines()
    code_lines = 0
    in_fence = False
    for ln in lines:
        if CODE_FENCE.search(ln):
            in_fence = not in_fence
            continue
        if in_fence:
            code_lines += 1
    tables = body.count("\n|")
    headings = len(re.findall(r"(?m)^#{1,6}\s", body))

    flags = []
    # SKILL.md is the recurring tax. Anthropic guidance: keep it lean, push
    # detail to references. Thresholds are heuristic inspection signals.
    if always_tokens > 1500:
        flags.append({
            "signal": "heavy_skill_md",
            "detail": f"SKILL.md ~{always_tokens} tok loads on every trigger",
            "suggest": "move examples/checklists/tables to references/, keep "
                       "SKILL.md to overview + when-to-use + process + pointers",
        })
    if code_lines > 120:
        flags.append({
            "signal": "example_heavy",
            "detail": f"~{code_lines} fenced code lines inline",
            "suggest": "relocate long code samples to references/examples.md",
        })
    if always_tokens > 800 and ref_tokens == 0:
        flags.append({
            "signal": "no_progressive_disclosure",
            "detail": "sizeable SKILL.md with zero reference files",
            "suggest": "split detail into references/ so it loads only on demand",
        })

    return {
        "skill": skill_dir.name,
        "always_loaded_tokens": always_tokens,
        "on_demand_tokens": ref_tokens,
        "reference_files": refs,
        "code_lines_inline": code_lines,
        "tables": tables,
        "headings": headings,
        "flags": flags,
    }


def audit_mode(dirs: list[str]) -> int:
    results = []
    for d in dirs:
        p = Path(d)
        try:
            results.append(audit_one(p))
        except Exception as e:  # resilient
            results.append({"skill": p.name, "status": "needs_model",
                            "where": "audit", "error": str(e)})
    results.sort(key=lambda r: r.get("always_loaded_tokens", 0), reverse=True)
    print(json.dumps({"audited": len(results), "skills": results}, indent=2))
    return 0


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    mode = argv[1]
    if mode == "cost":
        if len(argv) < 3:
            print(json.dumps({"error": "usage: cost <transcript.jsonl> [--price f]"}))
            return 2
        price_path = None
        if "--price" in argv:
            i = argv.index("--price")
            price_path = argv[i + 1] if i + 1 < len(argv) else None
        return cost_mode(argv[2], price_path)
    if mode == "audit":
        if len(argv) < 3:
            print(json.dumps({"error": "usage: audit <skill-dir> [skill-dir ...]"}))
            return 2
        return audit_mode(argv[2:])
    print(json.dumps({"error": f"unknown mode: {mode}"}))
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
