"""Command-line interface.

The report goes to stdout (or ``--output`` file); all diagnostics go to stderr. ``rules``,
``learn``, and ``corpus`` commands land in Phase 6.
"""

from __future__ import annotations

import logging
import os
import sys
from importlib.metadata import version as _pkg_version
from pathlib import Path

import typer

from agentslurm.config import parse_focus, parse_profile
from agentslurm.learning.knowledge_base import KnowledgeBase
from agentslurm.learning.validator import load_corpus
from agentslurm.llm.provider import LLMProvider, get_provider
from agentslurm.models.rule import RuleStatus
from agentslurm.pipeline.pipeline import ParseError, build_default_pipeline, run_analysis
from agentslurm.reporting.renderers import render

_API_KEY_ENV = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "huggingface": "HF_TOKEN",
}


def _resolve_provider(
    use_llm: bool, provider: str, model: str, api_key: str | None, base_url: str | None
) -> LLMProvider | None:
    if not use_llm:
        return None
    key = api_key or os.environ.get(_API_KEY_ENV.get(provider.lower(), ""), None)
    return get_provider(provider, model=model, api_key=key, base_url=base_url)

app = typer.Typer(help="Agentic SLURM job-script analyzer.", no_args_is_help=True)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"agentslurm {_pkg_version('agentslurm')}")
        raise typer.Exit


@app.callback()
def _main(
    version: bool = typer.Option(
        False, "--version", callback=_version_callback, is_eager=True, help="Show version and exit"
    ),
) -> None:
    """AgentSlurm CLI."""
    logging.basicConfig(
        level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr
    )


@app.command()
def analyze(
    script: Path = typer.Argument(..., exists=True, readable=True, help="SLURM script to analyze"),
    profile: str = typer.Option("Medium", "--profile", "-P", help="Basic | Medium | Advanced"),
    focus: str = typer.Option("", "--focus", help="Comma-separated categories, e.g. LUSTRE,SHELL"),
    output_format: str = typer.Option("md", "--format", "-f", help="md | text | json"),
    output: Path | None = typer.Option(None, "--output", "-o", help="Write report to a file"),
    use_llm: bool = typer.Option(False, "--use-llm", help="Add LLM-based deep analysis"),
    provider: str = typer.Option("openai", "--provider", help="fake|openai|ollama|anthropic|hf"),
    model: str = typer.Option("gpt-4o-mini", "--model", help="LLM model id"),
    api_key: str | None = typer.Option(None, "--api-key", help="Override provider API key"),
    base_url: str | None = typer.Option(None, "--base-url", help="Custom provider endpoint"),
    correct: bool = typer.Option(False, "--correct", help="Generate a verified corrected script"),
) -> None:
    """Analyze a SLURM script with the deterministic rule engine (and optionally an LLM)."""
    try:
        user_profile = parse_profile(profile)
    except ValueError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc

    try:
        llm_provider = _resolve_provider(use_llm, provider, model, api_key, base_url)
    except ValueError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc

    text = script.read_text()
    try:
        ctx = run_analysis(
            text,
            profile=user_profile,
            source_path=str(script),
            focus=parse_focus(focus),
            pipeline=build_default_pipeline(
                provider=llm_provider, answer_directives=use_llm, correct=correct
            ),
        )
    except ParseError as exc:
        typer.echo(f"error: could not parse script: {exc}", err=True)
        raise typer.Exit(1) from exc

    assert ctx.report_model is not None
    try:
        rendered = render(ctx.report_model, output_format)
    except ValueError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc

    if output is not None:
        output.write_text(rendered)
        typer.echo(f"report written to {output}", err=True)
    else:
        typer.echo(rendered, nl=False)


@app.command()
def learn(
    script: Path = typer.Argument(..., exists=True, readable=True),
    provider: str = typer.Option("openai", "--provider", help="fake|openai|ollama|anthropic|hf"),
    model: str = typer.Option("gpt-4o-mini", "--model"),
    api_key: str | None = typer.Option(None, "--api-key"),
    base_url: str | None = typer.Option(None, "--base-url"),
    corpus_dir: Path | None = typer.Option(None, "--corpus", help="Validation corpus directory"),
    profile: str = typer.Option("Medium", "--profile", "-P"),
) -> None:
    """Analyze a script with the LLM and learn validated deterministic rules (shadow mode)."""
    try:
        user_profile = parse_profile(profile)
        llm_provider = _resolve_provider(True, provider, model, api_key, base_url)
    except ValueError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc

    kb = KnowledgeBase()
    corpus = load_corpus(corpus_dir) if corpus_dir else []
    ctx = run_analysis(
        script.read_text(),
        profile=user_profile,
        source_path=str(script),
        pipeline=build_default_pipeline(provider=llm_provider, kb=kb, learn=True, corpus=corpus),
    )
    learning = [f for f in ctx.findings if f.rule_id == "LEARNING-001"]
    typer.echo(learning[0].message if learning else "No new rules learned.", err=True)


rules_app = typer.Typer(help="Inspect and manage learned rules.", no_args_is_help=True)
app.add_typer(rules_app, name="rules")


@rules_app.command("list")
def rules_list() -> None:
    """List all learned rules and their lifecycle status."""
    rules = KnowledgeBase().load()
    if not rules:
        typer.echo("No learned rules yet.")
        return
    for r in rules:
        typer.echo(f"{r.id}  {r.status.value:<9} {r.severity.value:<8} {r.category:<12} {r.id}")


@rules_app.command("show")
def rules_show(rule_id: str = typer.Argument(...)) -> None:
    """Show a learned rule's full definition as JSON."""
    rule = KnowledgeBase().get(rule_id)
    if rule is None:
        typer.echo(f"error: no rule '{rule_id}'", err=True)
        raise typer.Exit(1)
    typer.echo(rule.model_dump_json(indent=2))


@rules_app.command("promote")
def rules_promote(rule_id: str = typer.Argument(...)) -> None:
    """Promote a shadow rule to active (it will be shown to users)."""
    if KnowledgeBase().set_status(rule_id, RuleStatus.ACTIVE):
        typer.echo(f"{rule_id} -> active")
    else:
        typer.echo(f"error: no rule '{rule_id}'", err=True)
        raise typer.Exit(1)


@rules_app.command("retire")
def rules_retire(rule_id: str = typer.Argument(...)) -> None:
    """Retire (disable) a rule."""
    if KnowledgeBase().set_status(rule_id, RuleStatus.RETIRED):
        typer.echo(f"{rule_id} -> retired")
    else:
        typer.echo(f"error: no rule '{rule_id}'", err=True)
        raise typer.Exit(1)


corpus_app = typer.Typer(help="Manage the validation corpus.", no_args_is_help=True)
app.add_typer(corpus_app, name="corpus")


@corpus_app.command("add")
def corpus_add(
    script: Path = typer.Argument(..., exists=True, readable=True),
    directory: Path = typer.Option(..., "--dir", help="Corpus directory"),
    expect: list[str] = typer.Option([], "--expect", help="Rule IDs expected to fire"),
    known_good: list[str] = typer.Option([], "--known-good", help="Categories this is clean of"),
) -> None:
    """Add a script (and its expectations) to a validation corpus."""
    import yaml

    directory.mkdir(parents=True, exist_ok=True)
    dest = directory / script.name
    dest.write_text(script.read_text())
    dest.with_suffix(".expected.yaml").write_text(
        yaml.safe_dump({"expect": list(expect), "known_good": list(known_good)})
    )
    typer.echo(f"added {dest}")


if __name__ == "__main__":
    app()
