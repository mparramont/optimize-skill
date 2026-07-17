# optimize-skill

An agent skill that benchmarks and minimises the cost of other agent skills.
It measures what a skill spends per trigger (cache-aware, in tokens and
dollars) and shrinks the recurring cost without losing capability.

Works with Claude Code and any runner that reads a `SKILL.md` and executes
shell. The analyzer is pure stdlib Python, no dependencies.

## Install

Copy this directory into your skills folder, e.g.:

```bash
git clone https://github.com/mparramont/optimize-skill ~/.agents/skills/optimize-skill
# Claude Code reads ~/.claude/skills; symlink if needed:
ln -s ~/.agents/skills/optimize-skill ~/.claude/skills/optimize-skill
```

## Usage

Ask your agent to "optimize this skill", "what does this skill cost", or
"benchmark my skills". Or run the analyzer directly:

```bash
# Dollar cost of a real run, cache-aware, per model
python3 analyze.py cost <transcript.jsonl> [--price price.json]

# Static per-trigger token weight of one or more skills
python3 analyze.py audit ~/.agents/skills/<name> [...]
```

On Bedrock or other regional pricing, copy `price.json.example` to
`price.json`, edit the rates, and pass `--price price.json`.

See [SKILL.md](SKILL.md) for the full process and guardrails.
