"""Promotion policy: when a shadow rule has earned its way to active.

Shadow rules are evaluated but hidden from users. They become active either by explicit human
promotion or after proving themselves on enough distinct scripts with no false-positive reports.
"""

from __future__ import annotations

from dataclasses import dataclass

from agentslurm.models.rule import Rule, RuleStatus


@dataclass(frozen=True)
class PromotionPolicy:
    min_distinct_hits: int = 3

    def should_activate(self, rule: Rule) -> bool:
        return (
            rule.status is RuleStatus.SHADOW
            and rule.stats.distinct_scripts_hit >= self.min_distinct_hits
            and rule.stats.false_positive_reports == 0
        )
