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


def a_axis(angle):
    return (HEADER + ["G53 G0 Z0.", "T1 M600", f"G0 A{angle}.", "S12000 M3", "G54", "G0 X0 Y0",
                      "G43 Z15. H1", "G1 Z-1. F300", "G53 G0 Z0."]
            + (["G0 A0."] if angle else []) + END)


def a_axis(angle):
    return (HEADER + ["G53 G0 Z0.", "T1 M600", f"G0 A{angle}.", "S12000 M3", "G54", "G0 X0 Y0",
                      "G43 Z15. H1", "G1 Z-1. F300", "G53 G0 Z0."]
            + (["G0 A0."] if angle else []) + END)


@pytest.mark.parametrize("grouping", ["SINGLE_FILE", "PER_OPERATION"])
def test_return_to_a0_survives_after_an_indexed_operation(env, grouping):
    value = getattr(env.G, grouping)
    files, error = posted(env, {"a": a_axis(0), "b": a_axis(90), "c": a_axis(0)},
                          settings={env.Settings.OPERATIONS_GROUPING: value})
    assert error is None, error
    if grouping == "SINGLE_FILE":
        lines = code_lines(env.files()["1001.ngc"].decode())
        cut = lines[lines.index("(c)"):]
        a_words = [x for x in lines[:lines.index("(c)")] + cut[:cut.index("G1 Z-1. F300")] if " A" in x]
        assert a_words[-1] == "G0 A0."
        assert "G0 A0." in cut[:cut.index("G1 Z-1. F300")]
    else:
        assert all(b"A0." in data or b"A90." in data for data in env.files().values())


def test_setup_rotation_is_refused_when_the_post_moves_a_itself(env):
    files, error = posted(env, {"a": a_axis(90), "b": a_axis(0)},
                          settings={env.Settings.ROTATE_A_AXIS: True})
    assert error is not None and "A-axis" in str(error)
    assert env.files() == {}


def test_operation_named_like_a_tool_comment(env):
    text = merged(env, {"T1 face": HEADER + ["(T1 FACE)"] + CUT + END, "b": HEADER + CUT + END})
    header = text[:text.index("(T1 face)")]
    assert "(T1 FACE)" not in header
    assert header.index("(T1  D=6.") < header.index("G21")


def test_temporary_file_name_comment_is_dropped_whatever_its_case(env):
    texts = {"a": ["%", "(@STEM@)"] + HEADER[1:] + CUT + END}
    lines = code_lines(merged(env, texts))
    assert "RESTORE RAPID" in lines[2].upper() and lines[3] == "(MACHINE)"


@pytest.mark.parametrize("key, bad", [("OPERATIONS_GROUPING", "0"), ("END_CODES", ["M30"]),
                                      ("LINE_SEQUENCE_DIGITS", "2"), ("OUTPUT_FOLDER", None)])
def test_settings_of_the_wrong_type_fall_back_to_the_default(env, key, bad):
    import json
    name = getattr(env.Settings, key)
    env.document([env.setup("S", [env.op("a")])])
    stored = dict(env.Settings._items)
    stored[name] = bad
    const = env.mod("const").Const
    env.doc.attributes.add(const.ATTR_GROUP, const.ATTR_NAME, json.dumps(stored))
    env.Settings.Load(env.doc.attributes)
    assert env.Settings(name) == env.Settings._defaultSettings[name]


def test_the_merged_file_ends_as_its_last_operation_did(env):
    # The first ending was used for the whole file: here it has no M9, so the
    # last operation's coolant-off was lost (found by tests/test_oracle.py).
    dry = ["N95 o<park_after_job> call", "N100 M30", "%"]
    text = merged(env, {"a": HEADER + CUT + dry, "b": HEADER + CUT + END})
    lines = code_lines(text)
    assert lines[-4:] == ["(b)", "M9", "o<park_after_job> call", "M30"]


def test_posted_line_numbers_keep_counting(env):
    # Lines the post had numbered all got the same number.
    text = merged(env, {"a": HEADER + CUT + END, "b": HEADER + CUT + END},
                  settings={env.Settings.LINE_SEQUENCE: True})
    numbers = [int(line.split()[0][1:]) for line in code_lines(text) if line.startswith("N")]
    assert len(numbers) > 20 and numbers == sorted(set(numbers))


def test_coolant_is_stopped_when_the_last_operation_does_not(env):
    # Whole-job MQL with a probing operation last: posted alone it writes no M9.
    wet = CUT[:5] + ["M8"] + CUT[5:]
    lines = code_lines(merged(env, {"a": HEADER + wet + END, "probe": HEADER + CUT + END[1:]}))
    off = [i for i, line in enumerate(lines) if line == "M9"]
    assert len(off) == 1 and off[0] < next(i for i, line in enumerate(lines) if "park" in line)


def test_no_coolant_off_is_added_to_a_dry_program(env):
    assert "M9" not in code_lines(merged(env, {"a": HEADER + CUT + END[1:], "b": HEADER + CUT + END[1:]}))
