"""Selection, toolpath checks, program handling and dialog plumbing."""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

from tests.e2e import env  # noqa: F401  (fixture)


# --- 8. selection ---------------------------------------------------------------

@pytest.mark.parametrize("flag,why", [("hasError", "error"), ("isSuppressed", "suppressed")])
def test_selecting_only_an_excluded_setup_posts_nothing(env, flag, why):
    bad = env.setup("Bad", [env.op("x")], isSelected=True, **{flag: True})
    result, err = env.post([bad, env.setup("Good", [env.op("Face")])])
    assert result is None and err is None and env.posts == [] and env.files() == {}
    assert len(env.prompts) == 1 and "Bad" in env.prompts[0] and why in env.prompts[0]


@pytest.mark.parametrize("answer,posted", [("Cancel", False), ("OK", True)])
def test_partly_excluded_selection_warns(env, answer, posted):
    setups = [env.setup("Bad", [env.op("x")], isSelected=True, hasError=True),
              env.setup("Good", [env.op("Face")], isSelected=True)]
    result, err = env.post(setups, answers=[getattr(env, answer)])
    assert err is None and "Bad" in env.prompts[0]
    assert bool(env.files()) is posted


def test_nothing_selected_names_skipped_errored_setups(env):
    setups = [env.setup("Bad", [env.op("x")], hasError=True),
              env.setup("Off", [env.op("y")], isSuppressed=True),
              env.setup("Good", [env.op("Face")])]
    result, err = env.post(setups, answers=[env.OK])
    assert err is None and result
    assert "Bad" in env.prompts[0] and "Off" not in env.prompts[0]


def test_right_clicked_errored_setup_is_named(env):
    setups = [env.setup("Bad", [env.op("x")], hasError=True), env.setup("Good", [env.op("Face")])]
    env.document(setups)
    env.Setups.SelectOnly(setups)
    result, err = env.post(answers=[env.Cancel])
    assert result is None and "Bad" in env.prompts[0] and env.posts == []


def test_setup_that_errors_during_generation_is_not_silently_dropped(env):
    setups = [env.setup("A", [env.op("Face")]), env.setup("B", [env.op("Drill")])]
    env.document(setups)

    def check(setup):
        if setup.name == "B":
            setup.hasError = True
        return True

    env.cam.checkToolpath = check
    result, err = env.post(answers=[env.Cancel])
    assert result is None and "B" in env.prompts[0] and env.files() == {}


# --- 10. operations without a toolpath -------------------------------------------

@pytest.mark.parametrize("attrs", [{"hasToolpath": False, "strategy": "adaptive"},
                                   {"hasError": True, "strategy": "pocket2d"}])
def test_broken_operation_is_reported_before_posting(env, attrs):
    setups = [env.setup("A", [env.op("Face"), env.op("Broken", **attrs)])]
    result, err = env.post(setups, answers=[env.Cancel])
    assert result is None and err is None and env.posts == []
    assert "Broken" in env.prompts[0]


def test_manual_nc_is_not_reported(env):
    manual = env.op("Comment", hasToolpath=False, strategy="manual")
    other = env.op("Stop", hasToolpath=False)
    other.tool = None
    result, err = env.post([env.setup("A", [env.op("Face"), manual, other])])
    assert err is None and result and env.prompts == []


# --- 12. NC Program creation ------------------------------------------------------

def test_failed_post_attach_deletes_the_program(env):
    env.document([env.setup("A", [env.op("Face")])])
    cam = env.cam
    real_add = cam.ncPrograms.add

    def add(inp):
        program = real_add(inp)

        class Rejecting(type(program)):
            def __setattr__(self, key, value):
                if key == "postConfiguration" and value is not None:
                    raise RuntimeError("post rejected")
                object.__setattr__(self, key, value)

        program.__class__ = Rejecting
        return program

    cam.ncPrograms.add = add
    with pytest.raises(RuntimeError):
        env.mod("auto_program").create_program(cam, object(), {}, "x")
    assert [p.name for p in cam.ncPrograms] == ["Prog"]


def test_unusable_temporary_program_never_falls_back(env):
    env.document([env.setup("A", [env.op("Face")])])
    quick = env.mod("quick_post").QuickPostCommand
    real_add = env.cam.ncPrograms.add

    def add(inp):
        program = real_add(inp)
        program.hasError = True
        return program

    env.cam.ncPrograms.add = add
    before = {k: env.program.parameters.itemByName(k).value.value
              for k in ("nc_program_filename", "nc_program_output_folder")}
    quick.run({"cam": env.cam, "doc": env.doc, "choice": env.Setups.Choice(), "listed": {}, "info": {}, "program": None,
               "post": types.SimpleNamespace(description="p", extension=".ngc")}, env.out / "new", "other")
    assert env.posts == [] and env.files() == {}
    assert [p.name for p in env.cam.ncPrograms] == ["Prog"]
    after = {k: env.program.parameters.itemByName(k).value.value for k in before}
    assert after == before


# --- 13. open in editor -----------------------------------------------------------

def test_open_in_editor_is_restored(env):
    env.document([env.setup("A", [env.op("Face")])])
    env.post()
    assert env.program.parameters.itemByName("nc_program_openInEditor").value.value is True


# --- 15. dialog handlers ----------------------------------------------------------

def test_handlers_are_cleared(env):
    registry = env.mod("dialog.event_registry").EventRegistry
    registry.register("x", lambda i: None)
    registry._last_values["x"] = 1
    registry.clear()
    assert not registry._registry and not registry._last_values


def test_dialog_clears_registry_on_open(env, monkeypatch):
    env.document([env.setup("A", [env.op("Face")])])
    dialog = env.mod("dialog.dialog").PostDialog
    registry = env.mod("dialog.event_registry").EventRegistry
    registry.register("stale", lambda i: None)
    monkeypatch.setattr(dialog, "createLayout", classmethod(lambda cls, c: None))
    command = types.SimpleNamespace()
    events = env.mod("dialog.dialog").Events
    monkeypatch.setattr(events, "add", lambda *a, **k: None)
    command.execute = command.inputChanged = command.validateInputs = command.destroy = None
    dialog.commandCreated(types.SimpleNamespace(command=command))
    assert "stale" not in registry._registry


# --- 11. typed output folder --------------------------------------------------------

def test_typed_output_folder_takes_effect(env):
    env.document([env.setup("A", [env.op("Face")])])
    tab = env.mod("dialog.layout.output_tab")
    assert tab.typed_folder(f'"{env.tmp / "typed"}"') == env.tmp / "typed"
    assert tab.typed_folder("relative/dir") is None
    assert tab.typed_folder("") is None
    (env.tmp / "afile").write_text("x")
    assert tab.typed_folder(str(env.tmp / "afile")) is None
    tab.apply_typed_folder(types.SimpleNamespace(value=str(env.tmp / "typed"), isValueError=False))
    result, err = env.post()
    assert result == [env.tmp / "typed" / "1001.ngc"]


# --- 16. toolpath generation wait -----------------------------------------------

def test_generation_wait_pumps_events_and_times_out(env):
    env.document([env.setup("A", [env.op("Face")])])
    programs = env.mod("programs")
    calls = []
    sys.modules["adsk"].doEvents = lambda: calls.append(1)
    env.cam.checkToolpath = lambda s: False
    env.cam.generateToolpath = lambda s: types.SimpleNamespace(isGenerationCompleted=False)
    programs.Programs.GENERATION_TIMEOUT = 0.3
    with pytest.raises(TimeoutError):
        programs.Programs.CheckAndGenerateToolpath(env.cam.setups[0])
    assert calls


# --- tool numbers ----------------------------------------------------------------

@pytest.mark.parametrize("answer,posted", [("Cancel", False), ("OK", True)])
def test_two_tools_with_one_number_are_reported(env, answer, posted):
    ops = [env.op("Face", env.F.Tool(12, "3/8 FLAT")), env.op("Thread", env.F.Tool(12, "M6 thread mill"))]
    result, err = env.post([env.setup("A", ops)], answers=[getattr(env, answer)])
    assert err is None and "T12" in env.prompts[0] and "thread mill" in env.prompts[0]
    assert bool(env.files()) is posted


def test_the_same_tool_twice_is_not_reported(env):
    ops = [env.op("Face", env.F.Tool(12, "3/8 FLAT")), env.op("Pocket", env.F.Tool(12, "3/8 FLAT"))]
    result, err = env.post([env.setup("A", ops)])
    assert err is None and result and env.prompts == []
