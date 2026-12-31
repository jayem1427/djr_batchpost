"""Output files: all-or-nothing writing, unique names, prompts, clear folder."""
from __future__ import annotations

import os
import types
from pathlib import Path

import pytest

from tests.e2e import env  # noqa: F401  (fixture)


def _two(env, names=("A", "B")):
    return [env.setup(names[0], [env.op("Face")]), env.setup(names[1], [env.op("Drill", env.tool(2))])]


def _fail_on_body(env, monkeypatch, op_name):
    body = env.mod("operations.operation.body").OperationBody
    real = body.WriteBody

    def write(self, *args, **kwargs):
        if op_name in self.name:
            raise OSError("disk full")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(body, "WriteBody", write)


# --- 1. atomic output -----------------------------------------------------------

def test_failure_leaves_existing_files_untouched(env, monkeypatch):
    (env.out / "A.ngc").write_bytes(b"OLD A\r\n")
    _fail_on_body(env, monkeypatch, "Drill")
    result, err = env.post(_two(env), settings={env.Settings.OPERATIONS_GROUPING: env.G.SETUP,
                                                env.Settings.OVERWRITE_FILES: True})
    assert isinstance(err, OSError)
    assert env.files(env.out) == {"1001/A.ngc": b"OLD A\r\n"} or env.files() == {"A.ngc": b"OLD A\r\n"}
    assert env.mod("run_report").written() == []


def test_failure_while_moving_restores_replaced_files(env, monkeypatch):
    folder = env.out / "1001"
    folder.mkdir()
    (folder / "A.ngc").write_bytes(b"OLD A")
    (folder / "B.ngc").write_bytes(b"OLD B")
    real = os.replace

    def replace(src, dst):
        if Path(dst).name == "B.ngc" and str(src).endswith(".tmp"):
            raise PermissionError("locked")
        return real(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    result, err = env.post(_two(env), settings={env.Settings.OPERATIONS_GROUPING: env.G.SETUP,
                                                env.Settings.OVERWRITE_FILES: True})
    assert isinstance(err, PermissionError)
    assert env.files() == {"1001/A.ngc": b"OLD A", "1001/B.ngc": b"OLD B"}
    assert env.mod("run_report").written() == []


def test_report_lists_final_paths(env):
    result, err = env.post(_two(env), settings={env.Settings.OPERATIONS_GROUPING: env.G.SETUP})
    assert err is None
    assert result == [env.out / "1001" / "A.ngc", env.out / "1001" / "B.ngc"]
    assert sorted(env.files()) == ["1001/A.ngc", "1001/B.ngc"]


# --- 2. same names --------------------------------------------------------------

def test_duplicate_setup_names_get_suffixes(env):
    result, err = env.post(_two(env, ("Setup1", "setup1")),
                           settings={env.Settings.OPERATIONS_GROUPING: env.G.SETUP})
    assert err is None
    files = env.files()
    assert sorted(files) == ["1001/Setup1.ngc", "1001/setup1_2.ngc"]
    for data, op in ((files["1001/Setup1.ngc"], b"(Face)"), (files["1001/setup1_2.ngc"], b"(Drill)")):
        assert op in data and data.count(b"M30") == 1 and b"Generated with" in data


def test_same_operation_name_flat_per_operation(env):
    setups = [env.setup("A", [env.op("Face")]), env.setup("B", [env.op("Face", env.tool(2))])]
    result, err = env.post(setups, settings={env.Settings.OPERATIONS_GROUPING: env.G.PER_OPERATION,
                                             env.Settings.FLAT_FILE_STRUCTURE: True,
                                             env.Settings.OVERWRITE_FILES: True})
    assert err is None
    files = env.files()
    assert sorted(files) == ["Face.ngc", "Face_2.ngc"]
    assert b"T1 M6" in files["Face.ngc"] and b"T2 M6" in files["Face_2.ngc"]
    assert all(data.count(b"M30") == 1 for data in files.values())


def test_tool_suffix_does_not_collide_with_dedupe(env):
    setups = [env.setup("S", [env.op("a"), env.op("b")]), env.setup("s", [env.op("c"), env.op("d")])]
    result, err = env.post(setups, settings={env.Settings.OPERATIONS_GROUPING: env.G.SETUP_AND_TOOL,
                                             env.Settings.FLAT_FILE_STRUCTURE: True})
    assert err is None
    names = [p.name.lower() for p in result]
    assert len(names) == 4 == len(set(names))


# --- 3. overwrite prompt --------------------------------------------------------

def test_one_prompt_lists_existing_files_and_no_reposting(env):
    folder = env.out / "1001"
    folder.mkdir()
    (folder / "A.ngc").write_bytes(b"OLD A")
    (folder / "B.ngc").write_bytes(b"OLD B")
    env.document(_two(env), settings={env.Settings.OPERATIONS_GROUPING: env.G.SETUP})
    result, err = env.post(answers=[env.Yes])
    assert err is None and len(env.prompts) == 1
    assert "A.ngc" in env.prompts[0] and "B.ngc" in env.prompts[0]
    assert len(env.posts) == 2  # one post per operation group, not repeated
    assert env.files()["1001/A.ngc"] != b"OLD A"


def test_declined_overwrite_changes_nothing(env):
    folder = env.out / "1001"
    folder.mkdir()
    (folder / "B.ngc").write_bytes(b"OLD B")
    env.document(_two(env), settings={env.Settings.OPERATIONS_GROUPING: env.G.SETUP})
    result, err = env.post(answers=[env.No])
    assert result is None and err is None
    assert env.files() == {"1001/B.ngc": b"OLD B"}


# --- 4. clear folder ------------------------------------------------------------

def _clear(env):
    return {env.Settings.CLEAR_FOLDER: True, env.Settings.OVERWRITE_FILES: True}


def test_clear_asks_with_folder_and_count(env):
    (env.out / "keep.ngc").write_bytes(b"x")
    (env.out / "sub").mkdir()
    env.document(_two(env), settings=_clear(env))
    result, err = env.post(answers=[env.Yes])
    assert err is None
    assert str(env.out) in env.prompts[0] and "2" in env.prompts[0]
    assert sorted(p.name for p in env.out.iterdir()) == ["1001.ngc"]


def test_clear_declined_changes_nothing(env):
    (env.out / "keep.ngc").write_bytes(b"x")
    env.document(_two(env), settings=_clear(env))
    result, err = env.post(answers=[env.No])
    assert result is None and err is None
    assert env.files() == {"keep.ngc": b"x"}


def test_clear_does_not_happen_when_build_fails(env, monkeypatch):
    (env.out / "keep.ngc").write_bytes(b"x")
    _fail_on_body(env, monkeypatch, "Drill")
    result, err = env.post(_two(env), settings=_clear(env))
    assert isinstance(err, OSError)
    assert env.files() == {"keep.ngc": b"x"} and env.prompts == []


def test_clear_is_undone_when_moving_fails(env, monkeypatch):
    (env.out / "keep.ngc").write_bytes(b"x")
    (env.out / "sub").mkdir()
    (env.out / "sub" / "y").write_bytes(b"y")
    real = os.replace

    def replace(src, dst):
        if str(src).endswith(".tmp"):
            raise PermissionError("locked")
        return real(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    env.document(_two(env), settings=_clear(env))
    result, err = env.post(answers=[env.Yes])
    assert isinstance(err, PermissionError)
    assert env.files() == {"keep.ngc": b"x", "sub/y": b"y"}
    assert sorted(p.name for p in env.out.iterdir()) == ["keep.ngc", "sub"]


@pytest.mark.parametrize("where", ["home", "home_parent", "Desktop", "Documents", "Downloads", "root", "addin", "relative"])
def test_clear_refused_for_dangerous_folders(env, monkeypatch, where):
    home = env.tmp / "users" / "me"
    for name in ("Desktop", "Documents", "Downloads"):
        (home / name).mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    addin = Path(__file__).resolve().parents[1]
    folder = {"home": home, "home_parent": home.parent, "root": Path(home.anchor),
              "addin": addin.parent, "relative": Path("")}.get(where, home / where)
    writer = env.mod("output_writer")
    assert writer.clear_refusal(folder)
    if where not in ("root", "addin", "relative"):
        (folder / "precious.txt").write_bytes(b"p")
        before = env.files(env.tmp / "users")
        env.document(_two(env), settings=_clear(env), out=folder)
        result, err = env.post(answers=[env.Yes])
        assert err is not None and env.posts == []
        assert env.files(env.tmp / "users") == before


def test_ordinary_folder_is_not_refused(env):
    assert env.mod("output_writer").clear_refusal(env.out) is None


# --- 5. setup and tool ----------------------------------------------------------

def test_every_setup_and_tool_file_has_a_full_header(env):
    setups = [env.setup("S", [env.op("Face"), env.op("Pocket")])]
    result, err = env.post(setups, settings={env.Settings.OPERATIONS_GROUPING: env.G.SETUP_AND_TOOL,
                                             env.Settings.LINE_SEQUENCE: True})
    assert err is None
    first, second = (p.read_text() for p in result)
    assert [p.name for p in result] == ["S_T1.ngc", "S_T1_2.ngc"]
    for text in (first, second):
        assert "Generated with" in text and "G21" in text and "(T1 flat)" in text
        assert text.count("M30") == 1
    numbers = lambda t: [line.split()[0] for line in t.splitlines() if line.startswith("N")][:3]
    assert numbers(first) == numbers(second)


# --- 6. numeric names -----------------------------------------------------------

def test_numeric_name_group_on_setup(env):
    result, err = env.post(_two(env), settings={env.Settings.OPERATIONS_GROUPING: env.G.SETUP,
                                                env.Settings.NUMERIC_NAME: True})
    assert err is None
    files = env.files()
    assert sorted(files) == ["1001.ngc", "1002.ngc"]
    assert b"(Face)" in files["1001.ngc"] and b"(Drill)" in files["1002.ngc"]
    assert all(d.count(b"M30") == 1 and b"Generated with" in d for d in files.values())
    assert env.program.parameters.itemByName("nc_program_filename").value.value == "1001"


@pytest.mark.parametrize("grouping", ["PER_OPERATION", "SETUP_AND_TOOL"])
def test_numeric_name_keeps_leading_zeros(env, grouping):
    result, err = env.post(_two(env), file_name="0099",
                           settings={env.Settings.OPERATIONS_GROUPING: getattr(env.G, grouping),
                                     env.Settings.NUMERIC_NAME: True})
    assert err is None
    assert sorted(env.files()) == ["0099.ngc", "0100.ngc"]


def test_non_numeric_start_name_is_refused_before_posting(env):
    result, err = env.post(_two(env), file_name="bracket",
                           settings={env.Settings.OPERATIONS_GROUPING: env.G.SETUP,
                                     env.Settings.NUMERIC_NAME: True})
    assert err is not None and "numeric" in str(err).lower()
    assert env.posts == [] and env.files() == {}


# --- 7. file names --------------------------------------------------------------

def test_setup_name_cannot_escape_the_folder(env):
    result, err = env.post([env.setup("../escaped", [env.op("Face")])],
                           settings={env.Settings.OPERATIONS_GROUPING: env.G.SETUP})
    assert err is None
    assert list(env.files()) == ["1001/escaped.ngc"]
    assert not (env.out / "escaped.ngc").exists()


@pytest.mark.parametrize("name", ["con.1", "nul.txt", "COM1 .a.b", "aux", "LPT9.ngc", "a. ", "b..."])
def test_sanitize_reserved_and_trailing(env, name):
    utils = env.mod("output_writer").Utils
    for keep in (True, False):
        out = utils.sanitizeFilename(name, preserveExtension=keep, platformPolicy="windows")
        assert out.split(".")[0].rstrip(" ").upper() not in {"CON", "NUL", "COM1", "AUX", "LPT9"}
        assert not out.endswith((" ", "."))


def test_sanitize_keeps_ordinary_names(env):
    utils = env.mod("output_writer").Utils
    assert utils.sanitizeFilename("Console v1.2", preserveExtension=False, platformPolicy="windows") == "Console v1.2"


# --- 9. nothing written ---------------------------------------------------------

def test_nothing_written_is_an_error(env):
    (env.out / "1001.ngc").write_bytes(b"OLD")
    result, err = env.post([env.setup("A", [env.op("Face", isSuppressed=True)])], answers=[env.Yes, env.Yes])
    assert err is not None and "nothing was written" in str(err).lower()
    assert env.files() == {"1001.ngc": b"OLD"}


def test_nothing_written_does_not_clear(env):
    (env.out / "keep").write_bytes(b"x")
    result, err = env.post([env.setup("A", [env.op("Face", isSuppressed=True)])],
                           settings=_clear(env), answers=[env.Yes])
    assert err is not None
    assert env.files() == {"keep": b"x"}


# --- encoding -------------------------------------------------------------------

def test_output_is_utf8(env):
    result, err = env.post([env.setup("Ö fäs 45°", [env.op("Fas 45°")])])
    assert err is None
    assert "Fas 45°" in result[0].read_bytes().decode("utf-8")
