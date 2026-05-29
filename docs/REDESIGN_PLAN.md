# AgentSlurm — Redesign Findings & Implementation Plan

> **Status:** Greenfield rebuild. No backward compatibility required. This document is the
> single source of truth for coding agents implementing the new system. Read the whole
> thing once before writing code; implement phase by phase; keep tests green at every phase.
>
> **Implementation status (2026-05-29):** Phases 0–8 implemented on branch
> `redesign/greenfield`. 74 tests pass; `ruff` and `mypy` (strict on models/engine/learning)
> clean. The learning loop is proven end-to-end in
> `tests/integration/test_learning_loop.py` (an LLM finding becomes a validated rule that
> fires deterministically with the LLM disabled).

---

## 1. Vision (what we are building)

A hybrid analyzer for SLURM job scripts in HPC environments:

1. **Deterministic rule engine** — the core. Fast, free, reproducible. Detects pitfalls,
   misconfigurations, and optimization opportunities, with a focus on **Lustre filesystem
   I/O**.
2. **Optional LLM advisor** — catches novel issues the deterministic rules don't cover.
3. **Self-learning loop (the differentiator)** — distills LLM findings into *deterministic,
   machine-evaluable rules*, **validates them against a corpus**, persists them, and applies
   them on future runs. This is genuine "learn from experience": the second time a pattern is
   seen, it is caught for free, deterministically, with no LLM call.
4. **Profile-tailored feedback** — Basic / Medium / Advanced.
5. **Optional corrected-script generation** — and we *verify* the fix by re-analyzing it.

The two structural failures of the previous implementation that this redesign exists to fix:

- **There was no rule executor.** "Deterministic rules" were data nobody evaluated.
- **The parser was the wrong tool** (a hand-rolled PEG that neither parsed bash nor needed a
  grammar for directives).

---

## 2. Findings from the review of the previous code (rationale)

Condensed; these justify the redesign decisions below.

### 2.1 The self-learning feature was non-functional at four independent layers
- **Generation gate dead:** `KnowledgeBaseUpdater.analyze_and_create_rules` only processed an
  insight `if "message" in insight`, but both callers (`LearningAgent._convert_findings_to_rules`,
  `LLMAgent._extract_pattern_for_rule_creation`) passed *rule-shaped* dicts with **no `message`
  key**. Result: **zero rules ever generated**; `rules.yaml` often never created.
- **Extraction nonsensical:** even if matched, "rules" were regex fragments mined from the
  LLM's English prose (`re.findall(r"([a-zA-Z][a-zA-Z0-9_-]+\s+[^\s]+)", message)`).
- **No trigger evaluator:** `trigger_conditions` were descriptive tags; **nothing executed
  them** against a future script.
- **No application:** nothing ever loaded `rules.yaml` back into analysis.
- Plus: two redundant learning paths (`LearningAgent` + `PipelineController._perform_learning…`)
  that both fed the dead gate differently; a timestamped KB backup written every run.

### 2.2 Parsing technique was wrong
- A SLURM script is two languages: a **regular `#SBATCH` directive sublanguage** (trivial; a
  regex) and **bash** (hard; not cleanly context-free). PEG is overkill for the first and
  incorrect/underpowered for the second.
- The grammar didn't actually parse commands — `command = ws ~r"[^#\n]+"` just regex-matched a
  whole line, then did substring classification. The PEG layer added a dependency, a
  `NodeVisitor`, and bugs while doing what the regex fallback already did.
- Concrete correctness bugs caused by the approach: `#` inside commands/strings truncates them
  (incl. parameter expansion `${VAR#prefix}`); line continuations (`\`) mis-segment multi-line
  tool invocations; heredocs misclassified; **post-order visit ordering produced off-by-one
  line numbers**; the PEG path and regex fallback **diverged** (different tool lists).

### 2.3 Other correctness / design issues (for the record)
- Severity enum values were title-case (`"Info"`) but report code looked them up with
  upper-case keys → **all severity icons silently rendered as `"•"`**.
- `ParserAgent` and `LustreAgent` had **divergent tool lists**: tools like `star`, `bowtie2`
  were "supported" by the analyzer but never tagged by the parser → rules silently never fired.
- LLM API errors were returned as **fake findings** (`{"rule_id":"OPENAI-ERROR",…}`) at
  confidence 0.8 → surfaced as normal findings and (would have been) "learned."
- Lustre checks were script-global and path-blind (a `setstripe` on any unrelated dir
  suppressed LUSTRE-001); stripe count parsed only as `-c\s+(\d+)`.
- Dead/over-claimed: `WorkflowInference`/`inferred_workflow` never populated; in-script
  `# Agent SLURM:` commands parsed but never consumed; `--focus-on` only sorted, never filtered;
  `langchain` pinned but unused; Pydantic v2 deprecations (`.copy`, `.dict`); `print()` debug
  noise mixed into the report on stdout.
- "Design patterns" were over-claimed (Chain of Responsibility / Observer / Strategy). It was a
  linear pipeline over a shared mutable object — which is fine, and which we keep, *named
  honestly* as a Pipeline over a Blackboard.

---

## 3. Target architecture

```
                         ┌──────────────────────────────────────────────┐
                         │              AnalysisContext (blackboard)       │
                         │  raw script · ScriptModel · findings · report   │
                         └──────────────────────────────────────────────┘
                                          ▲  (each stage reads/enriches)
  SLURM script ─► [ParseStage] ─► [RuleEngineStage] ─► [LLMAdvisorStage?] ─► [LearningStage?] ─► [SynthesisStage] ─► report
                       │                  │                    │                    │
                       ▼                  ▼                    ▼                    ▼
                  ScriptModel        RuleEngine          LLMProvider         RuleInduction
                  (tree-sitter)   (Predicate DSL eval)  (structured out)   + RuleValidator + KB
                                        ▲                                          │
                                        └──────────  loads active rules  ◄─────────┘
                                              (built-in + learned/promoted)
```

Key principles:
- **One IR (`ScriptModel`) decouples everything from the parser.** Downstream code never sees
  bash syntax.
- **The rule engine is the heart.** Built-in rules and learned rules are the *same kind of
  object* (`Rule`) evaluated by the *same engine*. There is exactly one executor.
- **The trigger language is a closed, serializable, safe DSL.** Learned rules are *data*; we
  never `eval` LLM-provided code.
- **Learning is gated by validation + a promotion lifecycle.** A rule is not trusted just
  because an LLM emitted it once.
- **Stages are honest:** a linear `Pipeline` over a `AnalysisContext` blackboard. (Externally
  you may still brand them "agents.")

---

## 4. Repository structure

```
agentslurm/
  __init__.py
  cli.py                       # Typer app (analyze, rules, learn, corpus)
  config.py                    # pydantic-settings: env + config file + flags
  models/
    script.py                  # ScriptModel, Command, Redirect, SbatchDirective, AgentDirective
    finding.py                 # Severity, UserProfile, Finding
    rule.py                    # Rule, FeedbackTemplate, Provenance, RuleStatus, RuleStats, ValidationRecord
    predicates.py              # Predicate DSL (discriminated union) + .evaluate()
  parsing/
    parser.py                  # ScriptParser: bash AST -> ScriptModel
    tools.py                   # ToolRegistry loader
    data/tools.yaml            # tool name -> {category, io_profile, subcommands}
  engine/
    engine.py                  # RuleEngine.evaluate(model, profile) -> list[Finding]
    facts.py                   # EvalContext: cached fact lookups over ScriptModel
    builtin/                   # declarative core rules
      lustre.yaml
      resources.yaml
      shell.yaml
  llm/
    provider.py                # LLMProvider protocol + get_provider() factory
    providers/{openai,anthropic,ollama,huggingface}.py
    advisor.py                 # LLMAdvisor: structured findings
    induction.py               # RuleInducer: finding -> candidate Rule (DSL)
    correction.py              # CorrectedScript generator + verification
    prompts.py                 # prompt templates + JSON schemas
  learning/
    knowledge_base.py          # KnowledgeBase: load/save/add/promote/record (YAML, validated)
    validator.py               # RuleValidator: reproduce-on-origin + corpus regression
    promotion.py               # PromotionPolicy
  pipeline/
    context.py                 # AnalysisContext (blackboard)
    stage.py                   # Stage protocol
    pipeline.py                # Pipeline orchestrator + stage assembly
  reporting/
    renderers.py               # MarkdownRenderer, JsonRenderer, TextRenderer
    profiles.py                # profile-aware finding selection/formatting
tests/
  unit/                        # per-module
  integration/                 # end-to-end, learning loop with fake LLM
  corpus/                      # *.slurm + *.expected.yaml  (also used by RuleValidator)
docs/
  REDESIGN_PLAN.md             # this file
pyproject.toml
```

---

## 5. Technology choices

| Concern | Choice | Notes |
|---|---|---|
| Language | Python ≥ 3.11 | modern typing, `Literal`, `match` |
| Models | Pydantic v2 | discriminated unions for the DSL; `model_dump`/`model_validate` |
| Bash parsing | **tree-sitter-bash** (default) | MIT-licensed, robust, real AST. See Open Decision D1 |
| CLI | Typer | subcommands, good help |
| Terminal output | Rich (optional) | report to stdout, logs to stderr |
| Persistence | YAML (rules KB) | human-auditable; **always** validated through pydantic on load |
| LLM SDKs | official `openai`, `anthropic`, `huggingface_hub` | structured/JSON output where available |
| Lint/format | ruff | |
| Types | mypy (strict on `models/`, `engine/`, `learning/`) | |
| Tests | pytest | golden corpus + mocked LLM |

Remove forever: `langchain`, `parsimonious`, the regex fallback parser, the two old learning paths.

---

## 6. Core data contracts

These are the load-bearing interfaces. Implement them first (Phase 1); everything else depends
on them. Sketches are illustrative — keep the field names and semantics.

### 6.1 `models/script.py`

```python
class Redirect(BaseModel):
    op: str                      # '>', '>>', '<', '2>', '&>'
    target: str                  # token as written (may contain $VARS)

class Command(BaseModel):
    name: str                    # executable, e.g. 'bwa', 'lfs', 'srun'
    subcommand: str | None       # e.g. 'mem', 'setstripe' (first arg if it's a known subcmd)
    argv: list[str]              # full token list including name
    redirects: list[Redirect]
    in_pipeline: bool            # part of a '|' pipeline
    line_start: int
    line_end: int                # > line_start when joined across '\' continuations
    raw: str

class SbatchDirective(BaseModel):
    key: str                     # normalized long form (e.g. '--mem'); see normalization table
    raw_key: str                 # as written ('-c', '--cpus-per-task')
    value: str | None
    line: int
    raw: str

class AgentDirective(BaseModel): # in-script user request: '# agent: <message>'
    message: str
    line: int

class UnparsedRegion(BaseModel): # bash the parser couldn't fully model; still keyword-scannable
    raw: str
    line_start: int
    line_end: int

class ScriptModel(BaseModel):
    raw: str
    source_path: str | None = None
    shebang: str | None = None
    directives: list[SbatchDirective] = []
    commands: list[Command] = []
    agent_directives: list[AgentDirective] = []
    variables: dict[str, str] = {}      # simple top-level VAR=value assignments
    unparsed_regions: list[UnparsedRegion] = []
```

**Directive key normalization:** maintain a small table mapping short flags to canonical long
keys (`-c`→`--cpus-per-task`, `-N`→`--nodes`, `-n`→`--ntasks`, `-t`→`--time`, `-J`→`--job-name`,
`-o`→`--output`, `-p`→`--partition`, `--mem`, `--mem-per-cpu`, …). Predicates always query
canonical keys.

### 6.2 `models/finding.py`

```python
class Severity(str, Enum):
    INFO = "INFO"; WARNING = "WARNING"; ERROR = "ERROR"   # value == name; no case mismatch

class UserProfile(str, Enum):
    BASIC = "BASIC"; MEDIUM = "MEDIUM"; ADVANCED = "ADVANCED"

class Finding(BaseModel):
    rule_id: str
    category: str                 # LUSTRE, RESOURCE, SHELL, PERFORMANCE, SECURITY, OTHER
    severity: Severity
    title: str
    message: str
    remediation: str | None = None
    line: int | None = None
    confidence: float = 1.0       # 1.0 for deterministic rules
    source: str                   # "engine:builtin" | "engine:learned" | "llm" | "llm:unparsed"
```

### 6.3 `models/predicates.py` — the trigger DSL (closed, serializable, safe)

```python
class EvalContext: ...            # see facts.py; exposes cached lookups

class Predicate(BaseModel, ABC):
    def evaluate(self, ctx: "EvalContext") -> bool: ...

# --- combinators ---
class AllOf(Predicate):    type: Literal["all_of"];   operands: list["AnyPredicate"]
class AnyOf(Predicate):    type: Literal["any_of"];   operands: list["AnyPredicate"]
class Not(Predicate):      type: Literal["not"];      operand: "AnyPredicate"

# --- leaf predicates over ScriptModel facts ---
class ToolPresent(Predicate):       # any command whose tool maps to these names/category
    type: Literal["tool_present"]; tools: list[str] | None = None; category: str | None = None
class DirectivePresent(Predicate):  type: Literal["directive_present"]; key: str
class DirectiveAbsent(Predicate):   type: Literal["directive_absent"];  key: str
class DirectiveCompare(Predicate):
    type: Literal["directive_compare"]; key: str
    op: Literal["eq","ne","lt","le","gt","ge"]; value: float | str
class CommandPresent(Predicate):    type: Literal["command_present"]; name: str; subcommand: str | None = None
class CommandMatches(Predicate):    type: Literal["command_matches"]; pattern: str  # regex over Command.raw
class StripeCount(Predicate):
    type: Literal["stripe_count"]; op: Literal["eq","ne","lt","le","gt","ge"]; value: int
    scope: Literal["any","tool_output_dir"] = "any"   # path-aware variant; see §7
class WritesLargeFiles(Predicate):  type: Literal["writes_large_files"]

AnyPredicate = Annotated[
    Union[AllOf, AnyOf, Not, ToolPresent, DirectivePresent, DirectiveAbsent,
          DirectiveCompare, CommandPresent, CommandMatches, StripeCount, WritesLargeFiles],
    Field(discriminator="type"),
]
```

**Why this matters:** because the union is closed and discriminated, an LLM-supplied rule with an
unknown `type` **fails validation at deserialize time** — no arbitrary code, no surprises. New
primitives are added deliberately by humans, never by the model. `evaluate` is a pure
interpreter over facts; there is no `eval`/`exec` anywhere.

**Versioning:** maintain `PREDICATE_SCHEMA_VERSION`. Persisted rules record the version they were
authored against; loader rejects/migrates mismatches.

### 6.4 `models/rule.py`

```python
class RuleStatus(str, Enum):
    CANDIDATE = "candidate"   # just induced; not evaluated in production
    SHADOW    = "shadow"      # evaluated, findings logged but NOT shown to user
    ACTIVE    = "active"      # evaluated and shown
    RETIRED   = "retired"     # disabled

class FeedbackTemplate(BaseModel):
    title: str
    message: str              # may contain {placeholders}; rendered from facts
    remediation: str | None = None

class Provenance(BaseModel):
    source: Literal["builtin", "llm"]
    created_at: datetime
    model: str | None = None          # LLM model id, if learned
    origin_script_sha256: str | None = None
    origin_finding_id: str | None = None

class ValidationRecord(BaseModel):
    last_validated: datetime
    corpus_size: int
    true_positives: int
    false_positives: int
    precision: float
    reproduced_on_origin: bool

class RuleStats(BaseModel):
    hits: int = 0
    distinct_scripts_hit: int = 0
    false_positive_reports: int = 0

class Rule(BaseModel):
    id: str                          # builtin: "LUSTRE-001"; learned: "LEARNED-<hash8>"
    schema_version: int
    version: int = 1
    category: str
    severity: Severity
    status: RuleStatus = RuleStatus.ACTIVE
    trigger: AnyPredicate
    feedback: dict[UserProfile, FeedbackTemplate]
    provenance: Provenance
    validation: ValidationRecord | None = None
    stats: RuleStats = RuleStats()
    doc_url: str | None = None

    def trigger_hash(self) -> str: ...   # stable structural hash for dedup
```

---

## 7. Parsing layer (`parsing/`)

**Approach:** one parser, real bash AST, graceful partial degradation — never two divergent
paths.

1. `ScriptParser.parse(text, source_path) -> ScriptModel`:
   - Extract `shebang` (line 1 if `#!`).
   - Extract `#SBATCH` directives via the AST's comment nodes (or a dedicated comment pass);
     normalize keys (§6.1). `#SBATCH` is only meaningful before the first command — record all,
     but `EvalContext` may expose "effective" directives.
   - Extract `# agent: <msg>` comments → `AgentDirective`.
   - Walk command/pipeline nodes → `Command` objects with `name`, `subcommand`, `argv`,
     `redirects`, `in_pipeline`, and **joined line ranges** (continuations handled by the AST).
   - Capture simple `VAR=value` assignments → `variables`.
   - Any subtree the parser cannot model → `UnparsedRegion` (raw + line span). **Do not crash.**
2. **Quoting/expansion correctness is the parser's job, not ours.** `${VAR#prefix}`, `echo "a#b"`,
   heredocs, and `\` continuations must round-trip correctly — these are the exact cases the old
   parser broke. Add golden tests for each.
3. **Subcommand detection** (e.g., `lfs setstripe`, `bwa mem`): if `argv[1]` is in the tool's
   known subcommands (from `tools.yaml`), set `subcommand`.

**`parsing/tools.py` + `data/tools.yaml`:** single source of truth for tool knowledge, shared by
parser and engine (kills the divergent-list bug).

```yaml
# data/tools.yaml
tools:
  bwa:      { category: large_file, subcommands: [mem, aln, index] }
  gatk:     { category: large_file }
  samtools: { category: large_file, subcommands: [sort, index, view] }
  vasp:     { category: large_file }
  star:     { category: large_file }
  hisat2:   { category: large_file }
  bowtie2:  { category: large_file }
  fastqc:   { category: small_file }
  multiqc:  { category: small_file }
  blastn:   { category: small_file }
  blastp:   { category: small_file }
  diamond:  { category: small_file }
  lfs:      { category: filesystem, subcommands: [setstripe, getstripe, find] }
```

`ToolRegistry.classify(command.name) -> ToolInfo | None`. Tool matching is by **command name
(token 0)**, never substring-over-line.

**Path-aware Lustre facts (enables real LUSTRE rules):** `EvalContext` derives, per command, the
output directory from redirects and known output flags (`-o`, `--output`, positional output args
per tool), and the set of directories targeted by `lfs setstripe`. This is what powers
`StripeCount(scope="tool_output_dir")` and the "is the dir this tool writes to actually striped?"
rule that the old code couldn't express. Implement a best-effort heuristic; when a path is an
unresolved variable, record it as "unknown" and have path-scoped predicates treat unknown
conservatively (documented behavior + tests).

---

## 8. Rule engine (`engine/`)

```python
class RuleEngine:
    def __init__(self, rules: list[Rule], tools: ToolRegistry): ...
    def evaluate(self, model: ScriptModel, profile: UserProfile,
                 include_shadow: bool = False) -> list[Finding]:
        ctx = EvalContext(model, self.tools)
        findings = []
        for rule in self._rules_for(include_shadow):     # active (+shadow if requested)
            if rule.trigger.evaluate(ctx):
                findings.append(self._render(rule, ctx, profile))
        return findings
```

- `EvalContext` (`facts.py`) computes and **caches** facts: tools present (by category),
  directive map (canonical), setstripe commands + counts, output-dir → striped? map, etc.
- `_render` fills `FeedbackTemplate` placeholders from facts and produces a `Finding`
  (deterministic → `confidence=1.0`, `source="engine:builtin"|"engine:learned"`).
- **Built-in rules live as declarative YAML** in `engine/builtin/` and are loaded into `Rule`
  objects at startup (status `active`, provenance `builtin`). Porting the old rules:

```yaml
# engine/builtin/lustre.yaml
- id: LUSTRE-001
  category: LUSTRE
  severity: WARNING
  trigger:
    type: all_of
    operands:
      - { type: tool_present, category: large_file }
      - { type: not, operand: { type: command_present, name: lfs, subcommand: setstripe } }
  feedback:
    BASIC:    { title: "Missing Lustre Striping", message: "..." }
    MEDIUM:   { title: "Missing Lustre Striping Configuration", message: "..." }
    ADVANCED: { title: "Suboptimal Lustre I/O Configuration", message: "..." }

- id: LUSTRE-002
  category: LUSTRE
  severity: WARNING
  trigger:
    type: all_of
    operands:
      - { type: tool_present, category: small_file }
      - { type: stripe_count, op: gt, value: 1 }
  feedback: { BASIC: {...}, MEDIUM: {...}, ADVANCED: {...} }
```

(LUSTRE-001 can later be sharpened to `stripe_count(scope=tool_output_dir)` once path facts land.)

---

## 9. LLM integration (`llm/`)

- `LLMProvider` **protocol** with one method: `complete(prompt, *, response_schema=None,
  temperature, max_tokens) -> str`. Real strategy objects, one file per provider. `get_provider(name, model, api_key, base_url)` factory. **No if/elif ladders in business logic.**
- **Errors raise.** Never fabricate findings on API failure. The pipeline catches at the stage
  boundary, records a `degraded` note in the report ("LLM analysis unavailable: <reason>"), and
  continues with deterministic results. API errors are never "learned."
- **Structured output:** use JSON mode / tool-use where the provider supports it; always
  validate against a pydantic schema. On parse failure, emit at most one low-confidence
  `source="llm:unparsed"` finding (truncated), and do **not** feed it to learning.
- `LLMAdvisor.analyze(model, profile) -> list[Finding]`: one comprehensive structured call
  (bounded; no per-line fan-out, no duplicate full-script passes). Findings carry an
  LLM-assigned `generalizable: bool` and `confidence`.

---

## 10. Learning loop (`learning/` + `llm/induction.py`) — done correctly

The pipeline:

1. **Select** LLM findings worth learning: `generalizable == true` AND `confidence ≥ τ_induce`
   (config; default 0.7) AND not already covered by an existing rule (by category + similarity).
2. **Induce** (`RuleInducer.induce(finding, model) -> Rule | None`): a *separate* structured LLM
   call whose job is "express this finding as a rule using ONLY this predicate vocabulary,"
   given the DSL schema + few-shot examples. The model returns JSON; we `model_validate` it into
   a `Rule` with `status=CANDIDATE`, `provenance.source="llm"`. **If it doesn't validate against
   the closed DSL, reject it.** No prose mining, ever.
3. **Validate** (`RuleValidator.validate(rule, corpus) -> ValidationRecord`):
   - **Reproduce on origin:** the rule MUST fire on the `ScriptModel` that produced the finding.
     If not, reject (the induced trigger doesn't capture the case).
   - **Corpus regression:** evaluate against `tests/corpus/` (and any user corpus). Compute
     precision against labels. **Hard requirement: zero false positives on scripts labeled
     known-good for the rule's category.** Soft requirement: precision ≥ `τ_precision`
     (default 0.9).
   - Record everything in `ValidationRecord`.
4. **Persist & promote** (`KnowledgeBase` + `PromotionPolicy`):
   - Dedup by `trigger_hash()`; if an equivalent rule exists, bump its stats instead of adding.
   - Validation pass → store as `SHADOW` (evaluated on future runs but findings hidden/logged).
   - `SHADOW → ACTIVE` when **either** a human runs `agentslurm rules promote <id>` **or**
     `stats.distinct_scripts_hit ≥ min_distinct_hits` (default 3) with zero
     `false_positive_reports` (PromotionPolicy; configurable, see Open Decision D2).
   - Validation fail → discard (or keep as `CANDIDATE` with the failure recorded, for human
     inspection via `agentslurm rules list --status candidate`).
5. **Load & apply:** `KnowledgeBase.load()` returns validated `Rule`s; `active` ones are added to
   the `RuleEngine` alongside built-ins on every run. **This is the payoff that was missing.**

`KnowledgeBase` storage: single YAML at `$XDG_DATA_HOME/agentslurm/rules.yaml` (fallback
`~/.local/share/agentslurm/rules.yaml`), schema-validated on load, **atomic writes**
(temp file + rename), no per-run backups (use the version field + git-friendliness instead).

**Shadow mode is the safety valve:** new learned rules never reach users until they've proven
themselves, so one LLM hallucination cannot pollute everyone's output.

---

## 11. Pipeline, reporting, CLI, config

- `pipeline/context.py` — `AnalysisContext`: holds `raw`, `model`, `findings`,
  `degraded_notes`, `report`, `profile`, `config`. The blackboard.
- `pipeline/stage.py` — `Stage` protocol: `run(ctx) -> None` (mutates ctx). Stages:
  `ParseStage`, `RuleEngineStage`, `LLMAdvisorStage` (opt), `LearningStage` (opt),
  `AgentDirectiveStage` (opt; answers in-script `# agent:` questions via the LLM — make this
  feature *real* or omit it, but don't leave it dead), `SynthesisStage`.
- `pipeline/pipeline.py` — assembles stages from config and runs them in order; one stage
  failing degrades gracefully (records a note) rather than aborting, except `ParseStage`.
- `reporting/` — `Finding` list → renderers (`markdown`/`json`/`text`). Profile logic
  (`profiles.py`) selects/orders findings (Basic: top N + educational framing; Medium/Advanced:
  full). `--focus` **actually filters** (or filters+orders) by category — match the help text.
  Severity icons keyed on the (now consistent) enum values.
- **Corrected script** (`llm/correction.py`): generate fix → **re-parse + re-run engine** →
  assert targeted findings cleared; report any residual. This verification loop is a feature.
- `cli.py` (Typer):
  - `agentslurm analyze SCRIPT [--profile] [--use-llm] [--provider] [--model] [--base-url]
    [--focus LUSTRE,RESOURCE] [--format md|json|text] [-o FILE] [--correct]`
  - `agentslurm rules list|show|promote|retire|validate`
  - `agentslurm learn SCRIPT` (explicit learning run; requires `--use-llm`)
  - `agentslurm corpus add SCRIPT --expect RULE_ID...` (grow the validation/golden corpus)
- `config.py` — pydantic-settings: precedence flags > env > config file. API keys from env by
  provider. **Logs → stderr; report → stdout/file.** No debug prints in the report stream.

---

## 12. Testing & evals

- **Unit tests** per module. `models/`, `engine/`, `learning/` held to mypy-strict + high
  coverage.
- **Parser golden tests:** one case per hard bash feature (continuations, `${VAR#…}`,
  `echo "a#b"`, heredoc, pipelines, redirects, `lfs setstripe` subcommand, short/long
  directives). Assert exact `ScriptModel`.
- **Engine tests:** one per predicate primitive + per built-in rule (positive and negative
  scripts).
- **Corpus** (`tests/corpus/*.slurm` + `*.expected.yaml`): doubles as the golden end-to-end
  suite *and* the `RuleValidator` corpus. Every script labeled with expected rule hits and
  category "known-good" flags.
- **Learning integration test (critical):** a `FakeLLMProvider` returns (a) a finding, then
  (b) a valid DSL rule for it. Assert the full loop: induce → validate (reproduces on origin,
  zero FP on corpus) → persist as SHADOW → promote → **fires deterministically on a fresh script
  with the LLM disabled.** This test is the proof that the differentiator works end to end.
- **Provider tests** mocked; no network in CI.
- CI: `ruff check`, `mypy`, `pytest`.

---

## 13. Phased implementation plan

Each phase ends with green tests and (from Phase 4) a usable tool. Tasks are sized for a coding
agent; respect the dependency order.

### Phase 0 — Scaffolding
- **T0.1** `pyproject.toml` (deps from §5), `ruff`/`mypy`/`pytest` config, package skeleton,
  empty modules per §4, CI workflow.
- **Acceptance:** `pytest` runs (0 tests ok), `ruff` and `mypy` pass on empty skeleton.

### Phase 1 — Data contracts (no behavior)
- **T1.1** `models/finding.py` (Severity/UserProfile with `value==name`; Finding).
- **T1.2** `models/script.py` (all IR models + directive-normalization table).
- **T1.3** `models/predicates.py` (discriminated union + `evaluate` signatures; combinators
  implemented, leaves may raise `NotImplementedError` until facts exist) + `PREDICATE_SCHEMA_VERSION`.
- **T1.4** `models/rule.py` (Rule + sub-models + `trigger_hash`).
- **T1.5** Round-trip tests: every model serializes to YAML/JSON and back; unknown predicate
  `type` is rejected.
- **Acceptance:** models import, serialize round-trip, mypy-strict clean.

### Phase 2 — Parser
- **T2.1** `parsing/tools.py` + `data/tools.yaml` + `ToolRegistry`.
- **T2.2** `parsing/parser.py`: bash AST → `ScriptModel` (directives, commands, redirects,
  continuations, subcommands, agent directives, variables, unparsed regions).
- **T2.3** Parser golden tests (§12) incl. all the old breakage cases.
- **Acceptance:** all golden parser tests pass; `${VAR#…}` / `echo "a#b"` / continuations /
  heredocs handled correctly; no crashes on malformed input (degrades to `UnparsedRegion`).

### Phase 3 — Rule engine + built-in rules
- **T3.1** `engine/facts.py` (`EvalContext` with cached facts; path-aware output-dir + striped
  map).
- **T3.2** Implement all predicate `evaluate` methods against `EvalContext`.
- **T3.3** `engine/engine.py` (`RuleEngine`, rendering, placeholder fill).
- **T3.4** `engine/builtin/*.yaml` — port LUSTRE-001/002; add a couple of RESOURCE/SHELL rules
  (e.g., missing `--time`, missing `set -euo pipefail`).
- **T3.5** Engine + per-rule + corpus tests; seed `tests/corpus/`.
- **Acceptance:** deterministic analysis works end to end in tests; LUSTRE-001/002 reproduce the
  intended behavior on corpus scripts with correct line numbers.

### Phase 4 — Reporting + CLI (ship deterministic-only)
- **T4.1** `reporting/` renderers + `profiles.py` (real `--focus` filter; correct severity icons).
- **T4.2** `pipeline/` context + stage protocol + `ParseStage`, `RuleEngineStage`,
  `SynthesisStage`.
- **T4.3** `config.py` + `cli.py` `analyze` command (no LLM yet). Logs→stderr, report→stdout/`-o`.
- **T4.4** End-to-end CLI tests on corpus.
- **Acceptance:** `agentslurm analyze script.slurm --profile MEDIUM` produces a correct report;
  **this is a shippable deterministic tool.**

### Phase 5 — LLM advisor (optional path)
- **T5.1** `llm/provider.py` + `providers/*` (errors raise; structured output + schema).
- **T5.2** `llm/advisor.py` + `LLMAdvisorStage` (bounded calls; graceful degradation).
- **T5.3** `cli.py` `--use-llm/--provider/--model/--base-url`; `FakeLLMProvider` for tests.
- **Acceptance:** with `--use-llm`, LLM findings merge into the report; API failure degrades to a
  noted, still-successful deterministic run; no fabricated findings.

### Phase 6 — Learning loop (the differentiator)
- **T6.1** `learning/knowledge_base.py` (load/save/add/promote/record; atomic; schema-validated;
  XDG path).
- **T6.2** `llm/induction.py` (`RuleInducer`: structured finding→DSL `Rule`; reject invalid).
- **T6.3** `learning/validator.py` (reproduce-on-origin + corpus regression + precision).
- **T6.4** `learning/promotion.py` + `LearningStage` (induce→validate→persist SHADOW→promote).
- **T6.5** Load active learned rules into the engine on every run.
- **T6.6** `cli.py` `rules` + `learn` + `corpus` commands.
- **T6.7** Learning integration test (§12) — the proof.
- **Acceptance:** the integration test passes: a learned rule, after validation+promotion, fires
  deterministically with the LLM disabled. Hallucinated/invalid rules never reach `active`.

### Phase 7 — Corrected script + in-script directives
- **T7.1** `llm/correction.py` with re-analysis verification.
- **T7.2** `AgentDirectiveStage` (answer `# agent:` questions) or explicit removal of the feature.
- **T7.3** `--correct` flag + tests.
- **Acceptance:** `--correct` emits a fix and reports which findings it verifiably clears.

### Phase 8 — Hardening & docs
- **T8.1** Observability (structured logging), error messages, `--version`.
- **T8.2** Rewrite README + developer guide to match reality (no over-claimed patterns/features).
- **T8.3** Packaging (entry point `agentslurm`), example scripts, sample report images.
- **Acceptance:** fresh clone → install → `agentslurm analyze` works per README; CI green.

---

## 14. Open decisions for the human (defaults chosen; change if needed)

- **D1 — Bash parser license.** Default **tree-sitter-bash (MIT)**. Alternative: `bashlex`
  (Python port of bash's parser, **GPLv3** — may be unacceptable for distribution). If GPL is
  fine and you prefer it, swap in Phase 2 only; the `ScriptModel` IR keeps the rest unaffected.
- **D2 — Learned-rule promotion gate.** Default: auto `candidate→shadow` on validation;
  `shadow→active` requires **either** human `rules promote` **or** ≥3 distinct-script hits with
  zero FP reports. Stricter option: always require human approval for `active`.
- **D3 — Confidence thresholds.** `τ_induce=0.7`, `τ_precision=0.9`, `min_distinct_hits=3`.
  Tune in `config.py`.
- **D4 — KB scope.** Per-user (`$XDG_DATA_HOME`) by default. If you want a shared/site-wide KB
  for a whole HPC center, add a second read-only KB source in `KnowledgeBase.load()` (merge
  order: site → user).

---

## 15. Working agreement for coding agents

- Implement **in phase order**; do not start a phase whose dependencies aren't green.
- Keep `ruff`, `mypy`, and `pytest` green at the end of every task.
- **No `eval`/`exec` of LLM output, ever.** Learned rules are data validated through the closed
  DSL.
- **Errors raise; the pipeline degrades at stage boundaries.** Never fabricate findings.
- One source of truth for tool knowledge (`data/tools.yaml`); no hardcoded tool lists elsewhere.
- Report goes to stdout/file; everything else (logs, debug) goes to stderr.
- Add a test with every behavior change; extend `tests/corpus/` whenever a new rule or parser
  case appears.
- Match surrounding style; keep comment density consistent with the existing module.
```
