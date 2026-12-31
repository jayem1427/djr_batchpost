"""Merging posted operation files: header, tail, failed posts and A-axis moves."""
from __future__ import annotations

from io import StringIO
from pathlib import Path

import pytest

from tests.conftest import install_addin_package, install_adsk_stub

install_adsk_stub()
install_addin_package()

from batch_post.commands.postProcessor import runtime_options  # noqa: E402
from batch_post.commands.postProcessor.gcode_helpers import (  # noqa: E402
    PostFailedError,
    find_posted_output,
    format_a_axis_rotation_block,
)
from batch_post.commands.postProcessor.operations.operation.operation import Operation  # noqa: E402
from batch_post.commands.postProcessor.settings import settings as settings_mod  # noqa: E402
from batch_post.commands.postProcessor.setups.body import SetupsBody  # noqa: E402


def _reset(**overrides):
    base = dict(settings_mod.Settings._defaultSettings)
    base.update(overrides)
    settings_mod.Settings._default = dict(base)
    settings_mod.Settings._items = dict(base)
    runtime_options.restore_rapid_moves = False


class _Op(Operation):
    name = "Face"

    def __init__(self, path: Path):
        super().__init__(0)
        self._tempFilePath = path


def _parsed(tmp_path: Path, text: str) -> _Op:
    _reset()
    path = tmp_path / "abc.ngc"
    path.write_text(text, encoding="utf-8")
    op = _Op(path)
    op._parseFile(path)
    return op


def _out(write) -> str:
    handle = StringIO()
    handle.name = "job.ngc"
    write(handle)
    return handle.getvalue()


NO_TOOL_COMMENT = "(X)\nG90 G94 G17\nG21\nT3 M600\nG0 X0 Y0\nG1 Z-1 F100\nM30\n"


def test_header_without_tool_comment_is_written_once(tmp_path):
    op = _parsed(tmp_path, NO_TOOL_COMMENT)
    assert op._toolCommentLine == -1
    text = _out(op.WriteHeader)
    assert text.count("G21") == 1 and text.count("(X)") == 1
    assert "T3" not in text and "M30" not in text and "G0 X0" not in text
    assert _out(op.WriteToolComment) == ""


@pytest.mark.parametrize("call", ["o<park_after_job> call", "O<park> CALL [1] [2]", "N55 o<park> call"])
def test_o_call_keeps_the_tail_open(tmp_path, call):
    op = _parsed(tmp_path, f"(X)\nG21\nT3 M600\nG0 X0 Y0\nM9\n{call}\nM30\n")
    assert op._tailStartLine == 4


def test_o_call_does_not_open_a_tail_or_survive_body_lines(tmp_path):
    op = _parsed(tmp_path, "(X)\nG21\nT3 M600\nG0 X0\no<a> call\n")
    assert op._tailStartLine == -1
    op = _parsed(tmp_path, "(X)\nG21\nT3 M600\nM9\no<a> call\nG0 X0\nM30\n")
    assert op._tailStartLine == 6


def test_operation_without_tail_writes_no_tail(tmp_path):
    op = _parsed(tmp_path, "(X)\nG21\nT3 M600\nG0 X0\n")
    assert _out(op.WriteTail) == ""


def test_motion_without_a_body_is_an_error(tmp_path):
    with pytest.raises(Exception, match="Face"):
        _parsed(tmp_path, "(X)\n G0 X0 Y0\n G1 Z-1 F100\n M30\n")


def test_no_body_and_no_motion_is_fine(tmp_path):
    assert not _parsed(tmp_path, "(X)\n M30\n").hasBody


def test_find_posted_output_ignores_failed_and_log(tmp_path):
    (tmp_path / "abc.log").write_text("log\n")
    assert find_posted_output(tmp_path / "abc.ngc", before=set()) is None
    (tmp_path / "other.failed").write_text("Error\n")
    with pytest.raises(PostFailedError):
        find_posted_output(tmp_path / "abc.ngc", before=set())


def test_failed_file_beats_partial_output(tmp_path):
    (tmp_path / "abc.ngc").write_text("G0 X0\n")
    (tmp_path / "abc.failed").write_text("Error: Tool orientation is not supported.\n")
    with pytest.raises(PostFailedError, match="orientation"):
        find_posted_output(tmp_path / "abc.ngc")


def test_operation_parse_reports_a_failed_post(tmp_path, monkeypatch):
    from batch_post.commands.postProcessor import programs

    _reset()

    class Current:
        fileExtension = ".ngc"

        class Parameters:
            @staticmethod
            def Set(*_):
                pass

        def SetOutputFolder(self, folder):
            self.folder = folder

        def PostProcess(self, _):
            for p in [self.folder / "x.failed"]:
                p.write_text("Error: nope\n")
            return True

    monkeypatch.setattr(programs, "Programs", type("Fake", (), {"Current": Current()}))
    op = _Op(None)
    with pytest.raises(Exception, match="Face post processing failed.*nope"):
        op.Parse(tmp_path)


# A axis --------------------------------------------------------------------------

def test_a_axis_block_retracts_even_for_the_first_setup():
    assert format_a_axis_rotation_block(0, include_retract=False) == ["G90 G53 G0 Z-3", "G90 G54 G0 A0"]
    assert format_a_axis_rotation_block(0, include_retract=False, inch=True)[0] == "G90 G53 G0 Z-0.12"
    assert "G90 G53 G0 Z-0.12 Y-100" in format_a_axis_rotation_block(90, retract_y=True, y_coordinate=-100, inch=True)


def test_a_axis_retract_is_inch_in_a_g20_program(tmp_path):
    op = _parsed(tmp_path, "(X)\nG20\nT3 M600\nG0 X0 Y0\nM30\n")
    text = _out(lambda h: op.WriteBody(h, 90.0, False))
    assert "G53 G0 Z-0.12" in text and "Z-3" not in text


class _FakeOp:
    def __init__(self, body):
        self.hasBody = body


class _FakeSetup:
    def __init__(self, angle, body=True):
        self.angle, self.lineNumber, self.calls = angle, 0, []
        self._operations = [_FakeOp(body)]

    def GetRotationAroundXAxisRelativeToDeg(self, first):
        return self.angle

    def SetLineNumber(self, n):
        pass

    def WriteBody(self, rotationAngle, preserveRotation):
        self.calls.append((rotationAngle, preserveRotation))


@pytest.mark.parametrize("grouping", [0, 3])
def test_setup_without_body_does_not_advance_the_rotation(grouping):
    _reset(**{settings_mod.Settings.ROTATE_A_AXIS: True, settings_mod.Settings.OPERATIONS_GROUPING: grouping})
    setups = [_FakeSetup(0), _FakeSetup(90, body=False), _FakeSetup(90)]

    class S(SetupsBody):
        selected = setups

    S.WriteBody()
    assert setups[0].calls == [(0, True)]
    assert setups[2].calls == [(90, False)]


def test_first_written_setup_is_not_preserved_when_the_reference_is_empty():
    _reset(**{settings_mod.Settings.ROTATE_A_AXIS: True})
    setups = [_FakeSetup(0, body=False), _FakeSetup(90)]

    class S(SetupsBody):
        selected = setups

    S.WriteBody()
    assert setups[1].calls == [(90, False)]
