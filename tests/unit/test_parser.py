"""Phase 2 acceptance: the parser handles every case the old PEG parser broke."""

from __future__ import annotations

from agentslurm.parsing.parser import ScriptParser
from agentslurm.parsing.tools import ToolRegistry

P = ScriptParser()


def _cmd(model, name):
    return next(c for c in model.commands if c.name == name)


def test_shebang_and_sbatch_directives() -> None:
    model = P.parse(
        "#!/bin/bash\n"
        "#SBATCH --mem=16G\n"
        "#SBATCH -c 16\n"
        "#SBATCH --exclusive\n"
    )
    assert model.shebang == "#!/bin/bash"
    keys = {d.key: d.value for d in model.directives}
    assert keys["--mem"] == "16G"
    assert keys["--cpus-per-task"] == "16"  # -c normalized to long form
    assert keys["--exclusive"] is None  # flag with no value
    # raw short flag preserved for traceability
    assert any(d.raw_key == "-c" for d in model.directives)


def test_directive_line_numbers_are_correct() -> None:
    # The old PEG parser was off-by-one here due to post-order visiting.
    model = P.parse("#!/bin/bash\n\n#SBATCH --time=02:00:00\n")
    d = model.directives[0]
    assert d.key == "--time" and d.value == "02:00:00"
    assert d.line == 3


def test_tool_and_subcommand_detection() -> None:
    model = P.parse("bwa mem ref.fa reads.fq > out.sam\n")
    c = _cmd(model, "bwa")
    assert c.subcommand == "mem"
    assert c.argv == ["bwa", "mem", "ref.fa", "reads.fq"]
    assert [(r.op, r.target) for r in c.redirects] == [(">", "out.sam")]


def test_lfs_setstripe_subcommand_and_numeric_arg() -> None:
    model = P.parse("lfs setstripe -c 8 /tmp/out\n")
    c = _cmd(model, "lfs")
    assert c.subcommand == "setstripe"
    assert c.argv == ["lfs", "setstripe", "-c", "8", "/tmp/out"]  # numeric arg kept


def test_line_continuation_is_one_command() -> None:
    model = P.parse("bwa mem \\\n  ref.fa \\\n  reads.fq\n")
    cmds = [c for c in model.commands if c.name == "bwa"]
    assert len(cmds) == 1
    assert cmds[0].argv == ["bwa", "mem", "ref.fa", "reads.fq"]
    assert cmds[0].line_start == 1 and cmds[0].line_end == 3


def test_hash_inside_quotes_not_truncated() -> None:
    model = P.parse('echo "size#1"  # trailing comment\n')
    c = _cmd(model, "echo")
    assert '"size#1"' in c.argv  # the '#' inside the string survived


def test_parameter_expansion_with_hash_in_assignment() -> None:
    model = P.parse("X=${VAR#prefix}\n")
    assert model.variables["X"] == "${VAR#prefix}"


def test_pipeline_marks_commands() -> None:
    model = P.parse("fastqc -o /tmp/out a.fq | tee log.txt\n")
    fastqc = _cmd(model, "fastqc")
    tee = _cmd(model, "tee")
    assert fastqc.in_pipeline and tee.in_pipeline


def test_heredoc_body_not_parsed_as_commands() -> None:
    model = P.parse("cat <<EOF\nhello #notacomment\nbwa mem should_not_count\nEOF\n")
    # 'bwa' appears only inside the heredoc body, so it must NOT be a detected command.
    assert all(c.name != "bwa" for c in model.commands)
    assert _cmd(model, "cat")


def test_simple_and_export_assignments() -> None:
    model = P.parse("OUT=/scratch/out\nexport OMP_NUM_THREADS=8\n")
    assert model.variables["OUT"] == "/scratch/out"
    assert model.variables["OMP_NUM_THREADS"] == "8"


def test_command_inside_control_flow_is_detected() -> None:
    model = P.parse("if [ -f ref.fa ]; then\n  gatk HaplotypeCaller\nfi\n")
    assert _cmd(model, "gatk")


def test_agent_directive_extracted() -> None:
    model = P.parse("# agent: why is this job slow?\nls\n")
    assert len(model.agent_directives) == 1
    assert model.agent_directives[0].message == "why is this job slow?"
    assert model.agent_directives[0].line == 1


def test_malformed_input_does_not_crash() -> None:
    # Unbalanced constructs should degrade to unparsed regions, never raise.
    model = P.parse("for i in; do done done )))\nbwa mem ref.fa\n")
    assert isinstance(model.commands, list)  # parser returned a model


def test_tool_registry_categories() -> None:
    reg = ToolRegistry.from_yaml()
    assert "bwa" in reg.names_in_category("large_file")
    assert "fastqc" in reg.names_in_category("small_file")
    assert reg.is_subcommand("lfs", "setstripe")
    assert not reg.is_subcommand("bwa", "setstripe")
