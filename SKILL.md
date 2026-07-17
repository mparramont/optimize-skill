---
name: optimize-skill
description: >-
  Benchmark and minimise the cost of an agent skill. Measures the
  tokens/dollars a skill spends (cache-aware) and shrinks its recurring
  per-trigger cost without losing capability. Use when a skill feels bloated,
  when you want to know what a skill costs to run, or when asked to
  optimize/benchmark/minimise a skill. Trigger: "optimize this skill", "what
  does this skill cost", "benchmark my skills", "the skill is too heavy".
---

# Optimize Skill

## Why this exists

Every model call is tokens, and tokens are money. For a skill, the biggest
recurring cost is usually invisible: the `SKILL.md` body is loaded into the
context window on **every** trigger, so a fat SKILL.md taxes every invocation
forever. Reference files, by contrast, load only on demand. Optimising a skill
means moving weight off the always-loaded path without losing capability, and
cutting redundant model calls in how the skill drives work.

Do the deterministic thing in code; delegate only the judgement to the model.

## The tool: `analyze.py`

Pure stdlib Python, portable to any runner. Two modes, both emit JSON.

```bash
# 1. COST: dollar cost of a real run, cache-aware, per model
python3 ~/.agents/skills/optimize-skill/analyze.py cost <transcript.jsonl>
python3 ~/.agents/skills/optimize-skill/analyze.py cost <transcript.jsonl> --price price.json

# 2. AUDIT: static per-trigger token weight of one or more skills
python3 ~/.agents/skills/optimize-skill/analyze.py audit ~/.agents/skills/<name> [...]
```

**cost** parses a Claude Code / Bedrock transcript JSONL and totals every model
call, splitting fresh input, cache writes (1.25x), and cache reads (0.1x) so the
number reflects what you actually pay. Reports totals by model and the portion
spent in sidechains (subagents).

**audit** measures `always_loaded_tokens` (the SKILL.md tax paid every trigger)
vs `on_demand_tokens` (reference files), and flags bloat: `heavy_skill_md`,
`example_heavy`, `no_progressive_disclosure`.

### Pricing (Bedrock override)

Defaults are Anthropic list prices per 1M tokens. On Bedrock, rates differ by
region: copy `price.json.example`, edit, and pass `--price`. Cache multipliers
are separate keys so you can match your contract.

## Process

1. **Benchmark.** Run `audit` across the target skills to rank them by
   always-loaded weight. If a real run transcript exists, run `cost` on it to
   see live dollar spend and where it goes (which model, sidechains, cache
   efficiency).
2. **Pick the wins.** Highest `always_loaded_tokens` with `example_heavy` or
   `no_progressive_disclosure` flags are the cheapest, safest wins: they cut the
   recurring tax with zero behaviour change.
3. **Minimise deterministically.** The lever is progressive disclosure: keep
   SKILL.md to frontmatter + overview + when-to-use + the process + pointers;
   move long code samples, checklists, and lookup tables into `references/*.md`
   that load only when the agent needs them. Never delete capability, relocate
   it. Preserve every trigger phrase in the description.
4. **Cut redundant calls.** In the skill's own logic, prefer one deterministic
   script pass over several model round-trips. A skill that shells out to a
   Python/bash helper for parsing/formatting spends far less than one that asks
   the model to do it.
5. **Re-audit.** Confirm `always_loaded_tokens` dropped and no trigger phrase or
   step was lost. The description must still fire on the same intents.

## Resilience contract

`analyze.py` never aborts the caller on bad data. Anything it cannot resolve
(unparseable transcript line, missing pricing, unreadable skill) is emitted as a
record with `"status":"needs_model"` and processing continues. When you see
those records, resolve them yourself (model-side): inspect the offending file,
decide the intent, and proceed. The code owns the deterministic 95%; you own the
messy residue. Never let a caught error stop the optimisation, hand it to the
model and keep going.

## Guardrails

- **Behaviour-preserving only.** Moving text between files must not change what
  the skill does or when it fires. Re-read the description's trigger list after.
- **Don't over-split.** A 10-line skill needs no references/ dir. Progressive
  disclosure pays off above ~800 always-loaded tokens.
- **Verify the rewrite.** After editing, re-run `audit`; the always-loaded count
  must drop and the reference links must resolve.
- Run `sync-skills-to-agents-md` after any skill edit (see that skill).
