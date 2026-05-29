# AgentSlurm

AgentSlurm analyzes SLURM job scripts for HPC pitfalls, misconfigurations, and optimization
opportunities — with a focus on Lustre filesystem I/O. Its core is a **fast, deterministic rule
engine**; an **optional LLM advisor** adds deeper analysis; and a **self-learning loop** distills
LLM insights into *validated deterministic rules* that are applied for free on future runs.

## Architecture

```
SLURM script
   │
   ▼
ParseStage ──► RuleEngineStage ──► [LLMAdvisorStage] ──► [LearningStage] ──► [Correction] ──► SynthesisStage ──► report
(tree-sitter   (built-in + learned   (structured LLM      (induce→validate    (verified fix)
 -bash → IR)    rules, one engine)    findings)            →shadow→active)
```

- **One IR (`ScriptModel`).** A real bash parser (tree-sitter-bash) produces a structured model;
  nothing downstream touches bash syntax. Line continuations, quoted `#`, `${VAR#…}`, heredocs,
  and pipelines are handled correctly.
- **One rule engine.** Triggers are a closed, serializable **predicate DSL**. Built-in and
  learned rules are the same `Rule` object evaluated by the same engine. There is no `eval` of
  model output — a rule is data that either validates against the DSL or is rejected.
- **A real learning loop.** The LLM emits a *rule in the DSL* (not prose). A candidate must
  **reproduce on the script that produced it** and survive **corpus regression with zero false
  positives** before it is stored — as a **shadow** rule (evaluated but hidden). It becomes
  **active** only by human promotion or after proving itself on enough distinct scripts.

## Install

```bash
pip install -e ".[parsing]"          # core + bash parser
pip install -e ".[parsing,llm,dev]"  # everything (LLM providers + dev tools)
```

## Usage

```bash
# Deterministic analysis (no network, no API key)
agentslurm analyze job.slurm --profile Medium

# Filter to categories, choose a format, write to a file
agentslurm analyze job.slurm --focus LUSTRE,RESOURCE --format json -o report.json

# Add LLM analysis and a verified corrected script
agentslurm analyze job.slurm --use-llm --provider openai --model gpt-4o-mini --correct

# Offline demo (no API key): the bundled fake provider
agentslurm analyze job.slurm --use-llm --provider fake --model fake
```

### Learning rules

```bash
# Analyze with the LLM and learn validated rules into the knowledge base (shadow mode)
agentslurm learn job.slurm --provider openai --model gpt-4o-mini --corpus tests/corpus

agentslurm rules list                 # see learned rules and their status
agentslurm rules show LEARNED-ABCD1234
agentslurm rules promote LEARNED-ABCD1234   # shadow -> active (shown to users)
agentslurm rules retire LEARNED-ABCD1234

# Grow the validation corpus
agentslurm corpus add good.slurm --dir tests/corpus --known-good LUSTRE RESOURCE
```

The knowledge base lives at `$XDG_DATA_HOME/agentslurm/rules.yaml`
(default `~/.local/share/agentslurm/rules.yaml`).

## Profiles

`Basic` (concise, educational, capped), `Medium` (full detail), `Advanced` (full detail with
technical recommendations). The report goes to stdout (or `--output`); logs go to stderr.

## Built-in rules

- **LUSTRE-001** — large-file workflow without `lfs setstripe`.
- **LUSTRE-002** — many-small-files workflow with wide striping (stripe count > 1).
- **RESOURCE-001** — no `#SBATCH --time`.
- **SHELL-001** — no `set -e` / strict mode.

## Development

```bash
ruff check . && mypy agentslurm && pytest
```

See [docs/REDESIGN_PLAN.md](docs/REDESIGN_PLAN.md) for the full design and phase plan.
