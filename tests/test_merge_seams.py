"""Seams between posted operations, with files shaped like linuxcnc-djr.cps writes them."""
from __future__ import annotations

from pathlib import Path

import pytest

from tests.e2e import env  # noqa: F401  (fixture)

HEADER = ["%", "(MACHINE)", "(T1  D=6. CR=0. - ZMIN=-1 - FLAT END MILL)", "N10 G90 G94 G17 G91.1", "N15 G21"]
CUT = ["N40 T1 M600", "N45 S12000 M3", "N50 G54", "N60 G0 X0 Y0", "N65 G43 Z15. H1",
       "N70 G1 Z-1. F300", "N75 X10. F800", "N80 Z15.", "N85 G53 G0 Z0."]
END = ["N90 M9", "N95 o<park_after_job> call", "N100 M30", "%"]


def posted(env, texts, settings=None, names=None):
    """Post one setup whose operations produce ``texts`` (name -> lines)."""
    ops = [env.op(name, env.tool(1 + i)) for i, name in enumerate(texts)]
    env.document([env.setup("S", ops)], settings=settings)
    program = env.program

    def post_process(options):
        folder = Path(program.parameters.itemByName("nc_program_output_folder").value.value)
        stem = program.parameters.itemByName("nc_program_filename").value.value
        lines = texts[program.operations[0].name]
        lines = [line.replace("@STEM@", stem.upper()) for line in lines]
        (folder / f"{stem}.ngc").write_text("\n".join(lines) + "\n")
        return True

    program.postProcess = post_process
    return env.post()


def merged(env, texts, **kwargs):
    files, error = posted(env, texts, **kwargs)
    assert error is None, error
    return env.files()["1001.ngc"].decode()


def code_lines(text):
    return [line.strip() for line in text.splitlines() if line.strip()]


@pytest.mark.parametrize("before", [
    ["(MSG, FLIP THE PART)", "M0"],
    ["(CHECK CLAMPS)", "M0"],
    ["(B)", "M9"],
])
def test_code_before_the_tool_change_is_kept(env, before):
    text = merged(env, {"a": HEADER + CUT + END, "b": HEADER + before + CUT + END})
    lines = code_lines(text)
    second = lines[lines.index("(b)"):]
    assert [x for x in before if x != "(CHECK CLAMPS)" and x != "(B)"] == second[1:second.index("T1 M600")]


def test_a_message_before_the_tool_change_is_kept(env):
    text = merged(env, {"a": HEADER + CUT + END, "b": HEADER + ["(B)", "(MSG, check the vise)"] + CUT + END})
    assert "(MSG, check the vise)" in text


def test_dry_operation_does_not_park_between_operations(env):
    dry_end = ["N95 o<park_after_job> call", "N100 M30", "%"]
    text = merged(env, {"a": HEADER + CUT + dry_end, "b": HEADER + CUT + END})
    assert text.count("park_after_job") == 1
    assert text.index("park_after_job") > text.index("(b)")


@pytest.mark.parametrize("codes", ["M05\nM09\nM30", "M5, M9, M30", "m5 m9 m30"])
def test_end_codes_are_read_leniently(env, codes):
    end = ["M5", "M9", "M30", "%"]
    text = merged(env, {"a": HEADER + CUT + end, "b": HEADER + CUT + end},
                  settings={env.Settings.END_CODES: codes})
    assert code_lines(text).count("M30") == 1 and code_lines(text).count("M9") == 1


@pytest.mark.parametrize("end, codes", [(["M9", "M2", "%"], "M5\nM9\nM30"),
                                        (["M9", "M30", "%"], "M5\nM9")])
def test_a_program_end_in_the_middle_is_refused(env, end, codes):
    files, error = posted(env, {"a": HEADER + CUT + end, "b": HEADER + CUT + end},
                          settings={env.Settings.END_CODES: codes})
    assert error is not None and "program end" in str(error)
    assert env.files() == {}


def test_single_operation_with_unlisted_end_code_still_posts(env):
    assert "M2" in merged(env, {"a": HEADER + CUT + ["M2", "%"]})
