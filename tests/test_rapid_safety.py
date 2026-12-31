"""
Safety rules for "Restore rapid moves": a feed move must only become G0 when it
can be shown to stay clear of the part. All samples are inline.
"""
from __future__ import annotations

from io import StringIO
from pathlib import Path

import pytest

from tests.conftest import install_addin_package, install_adsk_stub

install_adsk_stub()
install_addin_package()

from batch_post.commands.postProcessor import runtime_options  # noqa: E402
from batch_post.commands.postProcessor.gcode_helpers import force_rapid_start_line, normalize_encoding  # noqa: E402
from batch_post.commands.postProcessor.operations.operation.body import OperationBody  # noqa: E402
from batch_post.commands.postProcessor.operations.operation.rapidsParser import RapidsParser as RP  # noqa: E402
from batch_post.commands.postProcessor.settings import settings as settings_mod  # noqa: E402

HEAD = "G90 G94 G17 G91.1\nG21\nT3 M600\nG0 X0. Y0.\nG43 Z40. H3\n"
APPROACH = "G1 Z5. F3000.\nZ-5. F200.\n"      # approach (feed) height is Z5
CUT = "X0. F1000.\n"


def _src(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "op.ngc"
    path.write_text(text, encoding="utf-8")
    return path


def _links(tmp_path: Path, text: str, min_dist: float = 5) -> list[tuple[int, int]]:
    segs = RP.analyze(RP.parseFile(_src(tmp_path, text)), minDist=min_dist)
    return [(s[RP.O_START_LINE], s[RP.O_END_LINE]) for s in segs if s[RP.KEY_IS_VALID]]


def _extras(tmp_path: Path, text: str) -> list[tuple[str, int, int]]:
    return [(s[RP.O_KIND], s[RP.O_START_LINE], s[RP.O_END_LINE])
            for s in RP.parseEntriesAndExits(_src(tmp_path, text))]


class _Body(OperationBody):
    def __init__(self, path: Path, tail_start: int = -1):
        self._tempFilePath = path
        self._bodyStartLine = 0
        self._tailStartLine = tail_start
        self._rotationLine = -1
        self._allowBlankLines = False
        self._lineNumber = 0
        self._rapidsAnalysis = {}
        self.name = "Op"


def _write(tmp_path: Path, text: str, *, tail_start: int = -1, min_dist: float = 5) -> list[str]:
    base = dict(settings_mod.Settings._defaultSettings)
    base[settings_mod.Settings.LINE_SEQUENCE] = False
    settings_mod.Settings._default = dict(base)
    settings_mod.Settings._items = dict(base)
    runtime_options.restore_rapid_moves = True
    runtime_options.rapid_moves_minimum_distance = min_dist
    try:
        out = StringIO()
        _Body(_src(tmp_path, text), tail_start).WriteBody(out)
        return out.getvalue().splitlines()
    finally:
        runtime_options.restore_rapid_moves = False


GOOD_LINK = HEAD + APPROACH + "X10. F800.\nZ5.\nX40.\nZ-5.\nZ-6. F200.\nX60. F800.\nG0 Z40.\n"


def test_good_link_is_converted(tmp_path):
    # lines: 9 = Z5. rise, 10 = X40., 11 = Z-5. (feed differs on line 12)
    assert _links(tmp_path, GOOD_LINK) == [(9, 11)]


# 1: word parsing ------------------------------------------------------------------

def test_words_without_spaces_and_lower_case(tmp_path):
    text = GOOD_LINK.replace(" F", "F").replace("Z5.\nX40.", "g1z5.\nx40.")
    assert _links(tmp_path, text) == [(9, 11)]


@pytest.mark.parametrize("middle", [
    "X40. A30.", "X40. B1.", "X40. C1.", "X40. U1.", "X40. V1.", "X40. W1.",
    "X#101", "X[10+30]", "o100 call", "o<park> call",
])
def test_blocked_words_never_converted(tmp_path, middle):
    assert _links(tmp_path, GOOD_LINK.replace("X40.\n", middle + "\n")) == []


def test_g91_converts_nothing(tmp_path):
    text = HEAD + "G91\nG1 Z6. F3000.\nX40.\nZ-6.\nZ-1. F200.\nX5.\nG90\nG0 Z40.\n"
    assert _links(tmp_path, text) == []
    assert _extras(tmp_path, text) == []


@pytest.mark.parametrize("cycle", ["G73", "G76", "G81", "G83", "G89", "G33", "G38.2"])
def test_z_unknown_after_cycle_or_probe(tmp_path, cycle):
    text = HEAD + f"{cycle} X1. Z-1. R5. F100.\nG80\nG1 Z5. F3000.\nX40.\nZ-5.\nZ-6. F200.\nX60.\n"
    assert _links(tmp_path, text) == []


def test_g53_does_not_set_work_z(tmp_path):
    text = HEAD + "G53 G0 Z0.\nG1 Z5. F3000.\nX40.\nZ-5.\nZ-6. F200.\nX60.\n"
    assert _links(tmp_path, text) == []


def test_exit_not_converted_with_multiaxis_or_g91(tmp_path):
    assert _extras(tmp_path, HEAD + "G1 Z-1. F100.\nX9.\nZ5. A90.\nG0 Z40.\n") == []
    assert _extras(tmp_path, HEAD + "G1 Z-1. F100.\nX9.\nG91\nZ5.\nG0 Z40.\n") == []


# 2a: travel stays level, no arcs ---------------------------------------------------

@pytest.mark.parametrize("middle", ["X20. Z0.\nX40.", "X20.\nX40. Z8.", "G3 X40. I5. J0.\nG1 X41."])
def test_link_middle_must_stay_level(tmp_path, middle):
    assert _links(tmp_path, GOOD_LINK.replace("X40.\n", middle + "\n")) == []


def test_link_middle_same_z_word_is_fine(tmp_path):
    assert _links(tmp_path, GOOD_LINK.replace("X40.\n", "X40. Z5.\n")) == [(9, 11)]


# 2b: travel at or above the approach height --------------------------------------

def test_link_below_approach_height_not_converted(tmp_path):
    assert _links(tmp_path, GOOD_LINK.replace("Z5.\nX40.", "Z2.\nX40.")) == []


def test_approach_is_g0_level_when_first_descent_is_the_cut(tmp_path):
    # G0 Z40 then one plunge to the cut: clearance is 40, a Z5 traverse is not proven.
    text = HEAD + "G1 Z-5. F200.\nX10. F800.\nZ5.\nX40.\nZ-5.\nZ-6. F200.\nX60.\n"
    assert _links(tmp_path, text) == []


def test_no_g0_approach_means_no_conversion(tmp_path):
    text = "G21\nG1 Z0. F100.\nG1 Z5. F1200.\nX40.\nZ0.\nZ-1. F100.\nX0.\n"
    assert _links(tmp_path, text) == []


def test_rotation_forgets_the_approach_height(tmp_path):
    text = HEAD + "G1 A30.\nG1 Z2. F800.\nZ-10. F3000.\nX54. F200.\nG1 Z5.\nX0.\nZ-10.\nZ-11. F90.\nX9.\n"
    assert _links(tmp_path, text) == []


# 2c: travel strictly above every XY feed move -------------------------------------

def test_link_at_the_height_of_a_cut_not_converted(tmp_path):
    text = GOOD_LINK + "G1 Z5. F300.\nX0. F800.\nG0 Z40.\n"
    assert _links(tmp_path, text) == []


def test_link_below_a_ramp_cut_not_converted(tmp_path):
    text = HEAD + APPROACH + "X10. Z8. F300.\nX0. Z-5.\nX10. F800.\nZ5.\nX40.\nZ-5.\nZ-6. F200.\nX60.\n"
    assert _links(tmp_path, text) == []


def test_link_below_a_later_arc_cut_not_converted(tmp_path):
    text = GOOD_LINK + "G1 Z6. F200.\nG3 I-10. J0.\nG0 Z40.\n"
    assert _links(tmp_path, text) == []


# 2d: the final descent -------------------------------------------------------------

def test_descent_stays_at_feed_without_a_following_plunge(tmp_path):
    text = HEAD + APPROACH + "X10. F800.\nZ5.\nX40.\nZ-10.\nX60.\nG0 Z40.\n"
    assert _links(tmp_path, text) == [(9, 10)]
    lines = _write(tmp_path, text)
    i = len(lines) - 1 - lines[::-1].index("G0 Z5. (Rapid movement start)")  # [0] is the entry
    assert lines[i + 1:i + 4] == ["X40.", "G1 (Rapid movement end)", "Z-10."]


def test_descent_stays_at_feed_when_following_f_is_the_same(tmp_path):
    text = GOOD_LINK.replace("Z-6. F200.", "Z-6. F800.")
    assert _links(tmp_path, text) == [(9, 10)]


def test_descent_with_its_own_new_feed_is_the_plunge(tmp_path):
    text = GOOD_LINK.replace("Z-5.\nZ-6. F200.", "Z-5. F300.\nZ-6. F100.")
    assert _links(tmp_path, text) == [(9, 10)]


def test_minimum_distance_is_converted_to_inches(tmp_path):
    inch = GOOD_LINK.replace("G21", "G20")
    assert _links(tmp_path, inch, min_dist=500) == [(9, 11)]   # 500 mm = 19.7 in, XY 30 in
    assert _links(tmp_path, GOOD_LINK, min_dist=500) == []


def test_restored_feed_and_explicit_g1_in_the_middle(tmp_path):
    text = GOOD_LINK.replace("Z5.\nX40.", "G1Z5.F3000.\nG1X40.F2000.")
    lines = _write(tmp_path, text)
    i = lines.index("G0Z5. (Rapid movement start)")
    assert lines[i + 1:i + 5] == ["G0X40.", "Z-5.", "G1 F2000. (Rapid movement end)", "Z-6. F200."]


# 3: entry --------------------------------------------------------------------------

def test_entry_with_feed_change_in_a_hole_is_left_alone(tmp_path):
    for after in ("G0 Z40.\n", "G1 Z5.\n", "G53 G0 Z0.\n", "G0 X9. Y9.\n", ""):
        text = HEAD + "G1 Z2. F300.\nZ-5. F100.\n" + after
        assert [e for e in _extras(tmp_path, text) if e[0] == "entry"] == [], after


@pytest.mark.parametrize("between", ["T4 M600", "G1 A30.", "M6 T4"])
def test_entry_is_not_confirmed_across_a_tool_change_or_rotation(tmp_path, between):
    text = HEAD + f"G1 Z8. F100.\nZ-1. F3000.\n{between}\nG3 I-9. J0. F800.\n"
    assert [e for e in _extras(tmp_path, text) if e[0] == "entry"] == []


def test_entry_second_descent_without_space(tmp_path):
    text = HEAD + "G1Z5.F3000.\nZ2.\nZ-5.F200.\nX10.F800.\nG0Z40.\n"
    assert ("entry", 6, 7) in _extras(tmp_path, text)


@pytest.mark.parametrize("plunge", ["Z-5. F#101", "Z-5. F[100*2]"])
def test_entry_aborts_on_parametric_feed(tmp_path, plunge):
    text = HEAD + f"G1 Z5. F3000.\n{plunge}\nZ-6. F200.\nX10. F800.\nG0 Z40.\n"
    assert [e for e in _extras(tmp_path, text) if e[0] == "entry"] == []


# body.py ----------------------------------------------------------------------------

@pytest.mark.parametrize("line,expected", [
    ("N35G1Z5.\n", "N35 G0Z5."), ("G1Z5.\n", "G0Z5."), ("N35Z5.\n", "N35 G0 Z5."),
    ("G01Z5.F 100\n", "G0Z5."),
])
def test_force_rapid_without_spaces(line, expected):
    out = force_rapid_start_line(line).replace(" (Rapid movement start)\n", "")
    assert out.replace("N35G", "N35 G") == expected


def test_one_line_exit_does_not_write_the_tail_in_the_body(tmp_path):
    text = HEAD + APPROACH + "X10. F800.\nZ40.\nM9\nM30\n"
    lines = _write(tmp_path, text, tail_start=9)
    assert "G0 Z40. (Rapid movement start)" in lines
    assert "M9" not in lines and "M30" not in lines
    assert lines[-1] == "G1 (Rapid movement end)"


def test_g0_a0_with_axes_keeps_the_axes(tmp_path):
    text = "T1 M6\nG0 A0.\nG0 X10. Y5. A0.\nG0 A0. Z40.\nG0 A0\n"
    lines = _write(tmp_path, text)
    assert lines == ["(Op)", "(Rapid restore: 0 segment[s])", "T1 M6", "G0 X10. Y5.", "G0 Z40."]


def test_faster_second_plunge_keeps_the_first_at_feed(tmp_path):
    text = HEAD + "G1 Z5. F200.\nZ-3. F900.\nX10. F800.\nG0 Z40.\n"
    assert [e for e in _extras(tmp_path, text) if e[0] == "entry"] == []


@pytest.mark.parametrize("raw", [
    "(45\u00b0 \u00d86)\n".encode("cp1252"), "(45\u00b0 \u00d86)\n".encode("utf-8"),
    "(45\u00b0 \u00d86)\n".encode("utf-8-sig"), "(45\u00b0 \u00d86)\n".encode("utf-16"),
])
def test_posted_file_is_read_as_utf8_whatever_it_was(tmp_path, raw):
    path = tmp_path / "op.ngc"
    path.write_bytes(raw)
    normalize_encoding(path)
    assert path.read_bytes() == "(45\u00b0 \u00d86)\n".encode("utf-8")


def test_a_combined_toolpath_does_not_inherit_the_approach_height(tmp_path):
    # Same tool twice in one posted file: no retract between them. The second
    # one's lift at Z4.6 is below its own heights, not above the first one's.
    text = "\n".join([
        "G90 G94 G17", "G21", "T1 M600", "G54", "G0 X0 Y0", "G43 Z13.5 H1",
        "G1 Z3.5 F5000", "Z0.5", "Z-3. F300", "X20. F900", "Z13.5 F5000",
        "G0 X14. Y30.", "G1 Z5.5 F3000", "Z4. F400", "X29.",
        "Z4.6 F3000", "X-40. Y34.", "Z4. F400", "X-25.",
    ]) + "\n"
    lines = _write(tmp_path, text)
    assert "X-40. Y34." in lines
    assert not any(line.startswith("G0 Z4.6") for line in lines)
