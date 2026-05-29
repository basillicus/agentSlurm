"""KnowledgeBase: persistent, schema-validated store of learned rules.

YAML at an XDG data path; every load validates through the `Rule` model (and drops rules from a
mismatched predicate schema version); every save is atomic. Rules are de-duplicated by their
structural trigger hash so the same pattern is never learned twice.
"""

from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path

import yaml

from agentslurm.models.predicates import PREDICATE_SCHEMA_VERSION
from agentslurm.models.rule import Rule, RuleStatus

logger = logging.getLogger("agentslurm")


def default_kb_path() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "agentslurm" / "rules.yaml"


class KnowledgeBase:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else default_kb_path()

    def load(self) -> list[Rule]:
        if not self.path.exists():
            return []
        raw = yaml.safe_load(self.path.read_text()) or {}
        rules: list[Rule] = []
        for spec in raw.get("rules", []):
            if spec.get("schema_version", PREDICATE_SCHEMA_VERSION) != PREDICATE_SCHEMA_VERSION:
                logger.warning("skipping rule %s: predicate schema mismatch", spec.get("id"))
                continue
            try:
                rules.append(Rule.model_validate(spec))
            except Exception as exc:  # noqa: BLE001 - one bad rule shouldn't poison the KB
                logger.warning("skipping unparseable rule %s: %s", spec.get("id"), exc)
        return rules

    def save(self, rules: list[Rule]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": PREDICATE_SCHEMA_VERSION,
            "rules": [r.model_dump(mode="json") for r in rules],
        }
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as fh:
                yaml.safe_dump(payload, fh, default_flow_style=False, sort_keys=False)
            os.replace(tmp, self.path)  # atomic
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def active_rules(self) -> list[Rule]:
        return [r for r in self.load() if r.status is RuleStatus.ACTIVE]

    def get(self, rule_id: str) -> Rule | None:
        return next((r for r in self.load() if r.id == rule_id), None)

    def add(self, rule: Rule) -> Rule:
        """Add a rule, de-duplicating by trigger hash. Returns the stored rule."""
        rules = self.load()
        new_hash = rule.trigger_hash()
        for existing in rules:
            if existing.trigger_hash() == new_hash:
                return existing
        rules.append(rule)
        self.save(rules)
        return rule

    def set_status(self, rule_id: str, status: RuleStatus) -> bool:
        rules = self.load()
        changed = False
        for rule in rules:
            if rule.id == rule_id:
                rule.status = status
                changed = True
        if changed:
            self.save(rules)
        return changed

    def record_hit(self, rule_id: str, script_sha: str | None = None) -> None:
        rules = self.load()
        hits = {r.id: r for r in rules}
        rule = hits.get(rule_id)
        if rule is None:
            return
        rule.stats.hits += 1
        rule.stats.distinct_scripts_hit += 1  # caller passes distinct scripts
        self.save(rules)

    def record_false_positive(self, rule_id: str) -> None:
        rules = self.load()
        for rule in rules:
            if rule.id == rule_id:
                rule.stats.false_positive_reports += 1
        self.save(rules)
