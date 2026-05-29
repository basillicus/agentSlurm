"""RuleValidator: a candidate rule must reproduce on its origin and survive corpus regression.

This is the "from experience" gate. A rule is trusted only if it fires on the script that
produced it AND never fires on a script labelled known-good for the rule's category.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import yaml

from agentslurm.engine.facts import EvalContext
from agentslurm.models.rule import Rule, ValidationRecord
from agentslurm.models.script import ScriptModel
from agentslurm.parsing.parser import ScriptParser
from agentslurm.parsing.tools import ToolRegistry, load_tool_registry


@dataclass
class CorpusEntry:
    path: str
    model: ScriptModel
    expect: list[str] = field(default_factory=list)
    known_good: list[str] = field(default_factory=list)


def load_corpus(directory: str | Path, parser: ScriptParser | None = None) -> list[CorpusEntry]:
    parser = parser or ScriptParser()
    entries: list[CorpusEntry] = []
    for script_path in sorted(Path(directory).glob("*.slurm")):
        expected_path = script_path.with_suffix(".expected.yaml")
        expected = (
            yaml.safe_load(expected_path.read_text()) if expected_path.exists() else {}
        ) or {}
        entries.append(
            CorpusEntry(
                path=str(script_path),
                model=parser.parse(script_path.read_text(), str(script_path)),
                expect=list(expected.get("expect", [])),
                known_good=list(expected.get("known_good", [])),
            )
        )
    return entries


class RuleValidator:
    def __init__(self, tools: ToolRegistry | None = None, *, min_precision: float = 0.9) -> None:
        self.tools = tools or load_tool_registry()
        self.min_precision = min_precision

    def validate(
        self, rule: Rule, origin: ScriptModel, corpus: list[CorpusEntry]
    ) -> tuple[bool, ValidationRecord]:
        reproduced = rule.trigger.evaluate(EvalContext(origin, self.tools))

        true_positives = 0
        false_positives = 0
        for entry in corpus:
            if rule.trigger.evaluate(EvalContext(entry.model, self.tools)):
                if rule.category in entry.known_good:
                    false_positives += 1  # fired where we declared this category clean
                else:
                    true_positives += 1

        decided = true_positives + false_positives
        precision = (true_positives / decided) if decided else 1.0
        record = ValidationRecord(
            last_validated=datetime.now(),
            corpus_size=len(corpus),
            true_positives=true_positives,
            false_positives=false_positives,
            precision=precision,
            reproduced_on_origin=reproduced,
        )
        ok = reproduced and false_positives == 0 and precision >= self.min_precision
        return ok, record
