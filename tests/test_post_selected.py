"""Posting picked operations: the dialog's list, the checks and the file must agree."""
from __future__ import annotations

import types

import pytest

from tests.e2e import env  # noqa: F401  (fixture)

MESSAGE = "The operations changed after the dialog opened"


class Dialog:
    """Drives Post Combined the way the toolbar and right-click menu do."""

    def __init__(self, env, setups, programs=True):
        self.env, self.setups, self.opened = env, setups, []
        env.document(setups)
        self.quick = env.mod("quick_post").QuickPostCommand
        self.config = env.mod("config")
        if not programs:
            env.cam.ncPrograms.clear()
            env.mod("post_memory").save({"description": "Mill", "vendor": "", "extension": ".ngc"})
            env.F.POST_LIBRARY.tree = {"loc0://": {"posts": [types.SimpleNamespace(
                description="Mill", vendor="", extension=".ngc")]}}
        self.quick.start()

    def field(self, cmd, name):
        return self.env.ui.find(cmd, "djr_qp_" + name)

    def post(self, picked, *, answers=(), while_open=None, folder=None, toolbar=False):
        env = self.env
        env.posts.clear()
        env.cam.checked.clear()
        env.ui.messages.clear()
        env.ui.answers = list(answers)

        def user(cmd):
            self.opened.append(self.field(cmd, "summary").formattedText)
            self.field(cmd, "folder").value = str(folder or env.out)
            self.field(cmd, "name").value = "part"
            return while_open(cmd) if while_open else None

        env.ui.dialog_hook = user
        if toolbar:
            env.ui.activeSelections.items = list(picked)
            command = self.config.QUICK_CMD_ID
        else:
            assert self.config.QUICK_CTX_CMD_ID in env.ui.right_click(picked)
            command = self.config.QUICK_CTX_CMD_ID
        env.ui.commandDefinitions.itemById(command).execute()
        return [name for group in env.posts for name in group]

    def text(self):
        return self.env.files().get("part.ngc", b"").decode()


def _two_setups(env):
    a = env.setup("A", [env.op(n, env.tool(i, f"t{i}")) for i, n in enumerate(("Face", "Rough", "Finish"), 1)])
    b = env.setup("B", [env.op("Drill", env.tool(4, "t4")), env.op("Bore", env.tool(5, "t5"))])
    return a, b


@pytest.mark.parametrize("programs", [True, False])
def test_only_the_picked_operations_are_generated_listed_and_posted(env, programs):
    a, b = _two_setups(env)
    dialog = Dialog(env, [a, b], programs)
    picked = [b.allOperations[0], a.allOperations[1]]
    assert dialog.post(picked, answers=[env.No]) == ["Rough", "Drill"]
    assert set(env.cam.checked) == {"Rough", "Drill"}
    assert "Rough" in dialog.opened[0] and "Drill" in dialog.opened[0]
    assert "Face" not in dialog.opened[0] and "Bore" not in dialog.opened[0]
    assert dialog.text().count("M30") == 1 and "(Face)" not in dialog.text()
    assert len(env.cam.ncPrograms) == (1 if programs else 0)


def test_checks_look_at_the_picked_operations_only(env):
    good, broken = env.op("Good", env.tool(1, "a")), env.op("Broken", env.tool(1, "b"), hasError=True)
    dialog = Dialog(env, [env.setup("A", [good, broken])])
    assert dialog.post([good], answers=[env.No]) == ["Good"]
    assert len(env.prompts) == 1 and "Wrote 1" in env.prompts[0]


def test_checks_still_see_a_picked_problem(env):
    a, b = env.op("One", env.tool(7, "a")), env.op("Two", env.tool(7, "b"))
    bad = env.op("Broken", env.tool(8), hasError=True)
    dialog = Dialog(env, [env.setup("A", [a, b, bad])])
    assert dialog.post([a, b], answers=[env.Cancel]) == [] and "T7" in env.prompts[0]
    assert dialog.post([a, bad], answers=[env.Cancel]) == [] and "Broken" in env.prompts[0]
    assert env.files() == {}


def test_errored_setup_is_named_in_the_dialog_and_before_posting(env):
    a, b = _two_setups(env)
    b.hasError = True
    dialog = Dialog(env, [a, b])
    assert dialog.post([a, b], answers=[env.Cancel]) == []
    assert "Not posted" in dialog.opened[0] and "B" in dialog.opened[0].split("Not posted")[1]
    assert "B: has an error" in env.prompts[0]


@pytest.mark.parametrize("programs", [True, False])
@pytest.mark.parametrize("pick", [(), (0,)])
def test_browser_selection_changing_under_the_dialog_changes_nothing(env, programs, pick):
    a, b = _two_setups(env)
    dialog = Dialog(env, [a, b], programs)
    a.isSelected = not pick  # with nothing picked, the browser's selected setup counts

    def reselect(cmd):
        a.isSelected, b.isSelected = False, True

    picked = [a.allOperations[i] for i in pick]
    posted = dialog.post(picked, answers=[env.No], while_open=reselect, toolbar=True)
    assert posted == (["Face"] if pick else ["Face", "Rough", "Finish"])


@pytest.mark.parametrize("change", ["suppress", "unsuppress", "add", "delete"])
def test_operations_changing_after_the_dialog_opened_stops_the_post(env, change):
    a, b = _two_setups(env)
    a.allOperations[2].isSuppressed = True
    dialog = Dialog(env, [a, b])

    def alter(cmd):
        if change == "suppress":
            a.allOperations[0].isSuppressed = True
        elif change == "unsuppress":
            a.allOperations[2].isSuppressed = False
        elif change == "add":
            a.allOperations.append(env.op("New"))
        else:
            del a.allOperations[1]

    assert dialog.post([a], while_open=alter) == []
    assert MESSAGE in env.prompts[-1] and env.files() == {}


def test_setup_failing_during_generation_is_left_out_only_after_asking(env):
    a, b = _two_setups(env)
    dialog = Dialog(env, [a, b])
    check = env.cam.checkToolpath

    def fails(item):
        b.hasError = b.hasError or item.name == "Drill"
        return check(item)

    env.cam.checkToolpath = fails
    posted = dialog.post([a.allOperations[0], b.allOperations[0]], answers=[env.OK, env.No])
    assert posted == ["Face"] and "B: has an error" in env.prompts[0]


@pytest.mark.parametrize("fail", ["post", "cancel", "changed"])
def test_temporary_program_is_deleted_whatever_happens(env, fail):
    a, b = _two_setups(env)
    dialog = Dialog(env, [a, b], programs=False)
    answers, hook = [], None
    if fail == "post":
        env.F.NCProgram.postProcess = lambda self, options: False
    elif fail == "cancel":
        a.allOperations[0].hasError = True
        answers = [env.Cancel]
    else:
        hook = lambda cmd: a.allOperations.append(env.op("New")) or None  # noqa: E731
    dialog.post([a], answers=answers, while_open=hook)
    assert len(env.cam.ncPrograms) == 0 and env.files() == {} and env.prompts


ENDING = {"Wet": ["M5", "M9", "o<park_after_job> call", "M30"], "Dry": ["o<park_after_job> call", "M30"],
          "Unpicked": ["M5", "M9", "G53 G0 Z0", "(unpicked end)", "M30"]}


def _posts(self, options):
    (op,), p = self.operations, self.parameters
    number = op.tool.parameters.itemByName("tool_number").value.value
    lines = ["%", "(x)", f"(T{number} t)", "G90 G94 G17", "G21", f"({op.name})", f"T{number} M6", "S1000 M3",
             *(["M8"] if op.name != "Dry" else []), "G0 X0 Y0", "G1 Z-1 F100", "G0 Z5", *ENDING[op.name], "%"]
    from pathlib import Path
    folder = p.itemByName("nc_program_output_folder").value.value
    assert "\\" not in folder, folder
    (Path(folder) / (p.itemByName("nc_program_filename").value.value + ".ngc")).write_text("\n".join(lines) + "\n")
    return True


@pytest.mark.parametrize("order", [("Wet", "Dry"), ("Dry", "Wet")])
def test_file_ends_as_the_last_picked_operation(env, order):
    env.F.NCProgram.postProcess = _posts
    ops = [env.op(name, env.tool(i)) for i, name in enumerate((*order, "Unpicked"), 1)]
    dialog = Dialog(env, [env.setup("A", ops)])
    dialog.post(ops[:2], answers=[env.No], folder=env.out)
    text = dialog.text()
    assert text, env.prompts
    assert text.count("park_after_job") == 1 and text.count("M30") == 1 and "unpicked end" not in text
    tail = text[text.rindex("G0 Z5"):]
    assert "M9" in tail and tail.index("M9") < tail.index("M30")
    assert "park_after_job" in tail


def test_edit_that_cannot_open_the_editor_keeps_using_the_new_program(env):
    a, b = _two_setups(env)
    dialog = Dialog(env, [a, b], programs=False)

    def edit(cmd):
        env.ui.click(cmd, "djr_qp_edit")
        assert dialog.field(cmd, "program").formattedText == "DJR Batch Post"

    assert dialog.post([a.allOperations[1]], answers=[env.OK, env.No], while_open=edit) == ["Rough"]
    assert [p.name for p in env.cam.ncPrograms] == ["DJR Batch Post"]


def test_dialog_is_not_reopened_on_another_document(env):
    a, b = _two_setups(env)
    dialog = Dialog(env, [a, b])
    editor = env.ui.commandDefinitions.addButtonDefinition("IronEditNcProgram", "Edit", "", "")
    editor.execute = lambda: None
    dialog.post([a], while_open=lambda cmd: env.ui.click(cmd, "djr_qp_edit") or False)
    env.app.activeDocument = env.F.Document(env.cam)
    before = len(dialog.opened)
    env.ui.commandTerminated.fire(types.SimpleNamespace(commandId="IronEditNcProgram"))
    env.app.activeDocument = env.doc
    env.ui.commandTerminated.fire(types.SimpleNamespace(commandId="IronEditNcProgram"))
    assert len(dialog.opened) == before
