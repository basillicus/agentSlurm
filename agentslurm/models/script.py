"""The intermediate representation (IR) every downstream component reads.

`ScriptModel` decouples the rest of the system from the bash parser: the engine, rules, LLM
layer, and reporting never see bash syntax, only this structured model. Swapping the parser
(see Open Decision D1) must not change anything below this file.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

# --------------------------------------------------------------------------------------------
# #SBATCH directive key normalization.
# Predicates always query the canonical long key, so short flags are mapped here.
# --------------------------------------------------------------------------------------------
_DIRECTIVE_ALIASES: dict[str, str] = {
    "-c": "--cpus-per-task",
    "-N": "--nodes",
    "-n": "--ntasks",
    "-t": "--time",
    "-J": "--job-name",
    "-o": "--output",
    "-e": "--error",
    "-p": "--partition",
    "-a": "--array",
    "-G": "--gpus",
    "-d": "--dependency",
    "-w": "--nodelist",
    "-C": "--constraint",
    "-q": "--qos",
    "-A": "--account",
    "-D": "--chdir",
    "-m": "--distribution",
}


def normalize_directive_key(raw_key: str) -> str:
    """Map a directive key as written (`-c`, `--cpus-per-task`) to its canonical long form."""
    key = raw_key.strip()
    if key in _DIRECTIVE_ALIASES:
        return _DIRECTIVE_ALIASES[key]
    return key


class Redirect(BaseModel):
    op: str  # '>', '>>', '<', '2>', '&>'
    target: str  # token as written (may contain $VARS)


class Command(BaseModel):
    name: str  # executable, e.g. 'bwa', 'lfs', 'srun'
    subcommand: str | None = None  # e.g. 'mem', 'setstripe'
    argv: list[str] = Field(default_factory=list)  # full token list including name
    redirects: list[Redirect] = Field(default_factory=list)
    in_pipeline: bool = False
    line_start: int
    line_end: int  # > line_start when joined across '\' continuations
    raw: str


class SbatchDirective(BaseModel):
    key: str  # canonical long form (e.g. '--cpus-per-task')
    raw_key: str  # as written ('-c')
    value: str | None = None
    line: int
    raw: str


class AgentDirective(BaseModel):
    """An in-script user request: `# agent: <message>`."""

    message: str
    line: int


class UnparsedRegion(BaseModel):
    """Bash the parser could not fully model. Still available for keyword scanning."""

    raw: str
    line_start: int
    line_end: int


class ScriptModel(BaseModel):
    raw: str
    source_path: str | None = None
    shebang: str | None = None
    directives: list[SbatchDirective] = Field(default_factory=list)
    commands: list[Command] = Field(default_factory=list)
    agent_directives: list[AgentDirective] = Field(default_factory=list)
    variables: dict[str, str] = Field(default_factory=dict)
    unparsed_regions: list[UnparsedRegion] = Field(default_factory=list)
