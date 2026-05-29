"""Stage protocol. A stage reads and mutates the AnalysisContext in place."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from agentslurm.pipeline.context import AnalysisContext


@runtime_checkable
class Stage(Protocol):
    name: str

    def run(self, ctx: AnalysisContext) -> None: ...
