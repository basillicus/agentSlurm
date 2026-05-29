"""Pipeline orchestration plus the deterministic stages (Parse, RuleEngine, Synthesis).

A stage failure degrades gracefully — a note is recorded and the run continues — except for
parsing, which is fatal (there is nothing to analyze without a model).
"""

from __future__ import annotations

import json
import logging

from pydantic import ValidationError

from agentslurm.engine.engine import RuleEngine
from agentslurm.learning.knowledge_base import KnowledgeBase
from agentslurm.learning.validator import CorpusEntry, RuleValidator
from agentslurm.llm.advisor import LLMAdvisor
from agentslurm.llm.correction import CorrectedScriptGenerator
from agentslurm.llm.induction import RuleInducer
from agentslurm.llm.prompts import build_directive_prompt
from agentslurm.llm.provider import LLMProvider
from agentslurm.models.finding import Finding, Severity, UserProfile
from agentslurm.models.rule import RuleStatus
from agentslurm.parsing.parser import ScriptParser
from agentslurm.parsing.tools import ToolRegistry, load_tool_registry
from agentslurm.pipeline.context import AnalysisContext
from agentslurm.pipeline.stage import Stage
from agentslurm.reporting.profiles import organize

logger = logging.getLogger("agentslurm")


class ParseError(RuntimeError):
    """Raised when the script cannot be parsed at all."""


class ParseStage:
    name = "parse"

    def __init__(self, parser: ScriptParser) -> None:
        self.parser = parser

    def run(self, ctx: AnalysisContext) -> None:
        ctx.model = self.parser.parse(ctx.raw, ctx.source_path)


class RuleEngineStage:
    name = "rules"

    def __init__(self, engine: RuleEngine) -> None:
        self.engine = engine

    def run(self, ctx: AnalysisContext) -> None:
        if ctx.model is None:
            raise ParseError("no parsed model available")
        ctx.findings.extend(self.engine.evaluate(ctx.model, ctx.profile))


class LLMAdvisorStage:
    name = "llm_advisor"

    def __init__(self, advisor: LLMAdvisor) -> None:
        self.advisor = advisor

    def run(self, ctx: AnalysisContext) -> None:
        if ctx.model is None:
            raise ParseError("no parsed model available")
        try:
            candidates = self.advisor.analyze(ctx.model, ctx.profile)
        except (json.JSONDecodeError, ValidationError) as exc:
            # Unparseable output is surfaced as ONE low-confidence finding, never learned,
            # and never fabricated into a fake rule (the old failure mode).
            logger.warning("LLM response could not be parsed: %s", exc)
            ctx.findings.append(
                Finding(
                    rule_id="LLM-UNPARSED",
                    category="OTHER",
                    severity=Severity.INFO,
                    title="LLM analysis could not be parsed",
                    message="The model returned a response that was not valid structured output.",
                    confidence=0.2,
                    source="llm:unparsed",
                )
            )
            return
        # Provider/network errors propagate to Pipeline.run -> graceful degraded note.
        ctx.llm_candidates.extend(candidates)
        ctx.findings.extend(c.to_finding() for c in candidates)


class LearningStage:
    """Induce → validate → persist (as shadow) deterministic rules from LLM findings.

    Writes the knowledge base. Only generalizable, sufficiently-confident findings are tried;
    a candidate must survive validation before it is stored, and it is stored as ``shadow`` so
    it never reaches users until promoted.
    """

    name = "learning"

    def __init__(
        self,
        inducer: RuleInducer,
        validator: RuleValidator,
        kb: KnowledgeBase,
        corpus: list[CorpusEntry] | None = None,
        *,
        min_confidence: float = 0.7,
    ) -> None:
        self.inducer = inducer
        self.validator = validator
        self.kb = kb
        self.corpus = corpus or []
        self.min_confidence = min_confidence

    def run(self, ctx: AnalysisContext) -> None:
        if ctx.model is None:
            raise ParseError("no parsed model available")
        learned: list[str] = []
        for candidate in ctx.llm_candidates:
            if not candidate.generalizable or candidate.confidence < self.min_confidence:
                continue
            rule = self.inducer.induce(candidate, ctx.model)
            if rule is None:
                continue
            ok, record = self.validator.validate(rule, ctx.model, self.corpus)
            if not ok:
                logger.info("rejected induced rule %s (validation failed)", rule.id)
                continue
            rule.validation = record
            rule.status = RuleStatus.SHADOW
            learned.append(self.kb.add(rule).id)
        if learned:
            ctx.findings.append(
                Finding(
                    rule_id="LEARNING-001",
                    category="OTHER",
                    severity=Severity.INFO,
                    title="Knowledge Base Updated",
                    message=(
                        f"Learned {len(learned)} new candidate rule(s) in shadow mode: "
                        f"{', '.join(learned)}. They will be evaluated (hidden) until promoted."
                    ),
                    source="engine:learned",
                )
            )


class AgentDirectiveStage:
    """Answer in-script ``# agent: <question>`` requests via the LLM (a real feature now)."""

    name = "agent_directives"

    def __init__(self, provider: LLMProvider) -> None:
        self.provider = provider

    def run(self, ctx: AnalysisContext) -> None:
        if ctx.model is None or not ctx.model.agent_directives:
            return
        for directive in ctx.model.agent_directives:
            answer = self.provider.complete(
                build_directive_prompt(directive.message, ctx.model.raw)
            )
            ctx.agent_answers.append((directive.message, answer.strip()))


class CorrectionStage:
    """Generate a corrected script and verify which findings it actually clears."""

    name = "correction"

    def __init__(self, generator: CorrectedScriptGenerator) -> None:
        self.generator = generator

    def run(self, ctx: AnalysisContext) -> None:
        if ctx.model is None:
            raise ParseError("no parsed model available")
        targeted = [
            f for f in ctx.findings if f.rule_id not in ("LEARNING-001", "LLM-UNPARSED")
        ]
        ctx.corrected = self.generator.generate(ctx.model, targeted, ctx.profile)


class SynthesisStage:
    name = "synthesis"

    def __init__(self, tools: ToolRegistry) -> None:
        self.tools = tools

    def run(self, ctx: AnalysisContext) -> None:
        rm = organize(
            ctx.findings,
            ctx.profile,
            ctx.focus,
            tools=self._detected_tools(ctx),
            source_path=ctx.source_path,
            degraded_notes=ctx.degraded_notes,
        )
        rm.agent_answers = ctx.agent_answers
        if ctx.corrected is not None:
            rm.corrected_script = ctx.corrected.corrected_script
            rm.corrected_cleared = ctx.corrected.cleared
            rm.corrected_residual = ctx.corrected.residual
        ctx.report_model = rm

    def _detected_tools(self, ctx: AnalysisContext) -> list[str]:
        if ctx.model is None:
            return []
        found: set[str] = set()
        for cmd in ctx.model.commands:
            info = self.tools.classify(cmd.name)
            if info and info.category in ("large_file", "small_file"):
                found.add(cmd.name)
        return sorted(found)


class Pipeline:
    def __init__(self, stages: list[Stage]) -> None:
        self.stages = stages

    def run(self, ctx: AnalysisContext) -> AnalysisContext:
        for stage in self.stages:
            try:
                stage.run(ctx)
            except Exception as exc:  # noqa: BLE001 - stages degrade, parse is fatal
                if isinstance(stage, ParseStage):
                    raise ParseError(str(exc)) from exc
                logger.warning("stage %s failed: %s", stage.name, exc)
                ctx.degraded_notes.append(f"{stage.name} stage failed: {exc}")
        return ctx


def build_default_pipeline(
    engine: RuleEngine | None = None,
    parser: ScriptParser | None = None,
    tools: ToolRegistry | None = None,
    provider: LLMProvider | None = None,
    kb: KnowledgeBase | None = None,
    learn: bool = False,
    corpus: list[CorpusEntry] | None = None,
    answer_directives: bool = False,
    correct: bool = False,
) -> Pipeline:
    tools = tools or load_tool_registry()
    parser = parser or ScriptParser(tools)
    # Active learned rules join the built-ins in the same engine — one evaluation path.
    learned_active = kb.active_rules() if kb is not None else []
    engine = engine or RuleEngine.with_builtins(extra=learned_active, tools=tools)

    stages: list[Stage] = [ParseStage(parser), RuleEngineStage(engine)]
    if provider is not None:
        stages.append(LLMAdvisorStage(LLMAdvisor(provider)))
        if learn and kb is not None:
            stages.append(
                LearningStage(RuleInducer(provider), RuleValidator(tools), kb, corpus)
            )
        if answer_directives:
            stages.append(AgentDirectiveStage(provider))
        if correct:
            stages.append(CorrectionStage(CorrectedScriptGenerator(provider, engine, parser)))
    stages.append(SynthesisStage(tools))
    return Pipeline(stages)


def run_analysis(
    text: str,
    *,
    profile: UserProfile,
    source_path: str | None = None,
    focus: list[str] | None = None,
    pipeline: Pipeline | None = None,
) -> AnalysisContext:
    ctx = AnalysisContext(
        raw=text, profile=profile, source_path=source_path, focus=focus or []
    )
    (pipeline or build_default_pipeline()).run(ctx)
    return ctx
