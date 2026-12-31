"""One-click posting: auto NC Program + right-click on a setup."""
import importlib
import json
import shutil
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import fake_fusion

posts = []
F = fake_fusion.install(posts)
core = F.core
ADDIN_DIR = Path(sys.argv[1]).resolve()
pkg = types.ModuleType("djr_batchpost")
pkg.__path__ = [str(ADDIN_DIR)]
pkg.__file__ = str(ADDIN_DIR / "__init__.py")
sys.modules["djr_batchpost"] = pkg
entry = importlib.import_module("djr_batchpost.djr_batchpost")
from djr_batchpost.commands.postProcessor import config, post_memory

app = F.Application.get()
ui = app.userInterface
entry.run(None)
Yes, No = core.DialogResults.DialogYes, core.DialogResults.DialogNo

tmp = Path(tempfile.mkdtemp())
out = tmp / "gcode"
out.mkdir()
F.DEFAULT_OUT[0] = out
LIB = F.POST_LIBRARY
mypost = types.SimpleNamespace(description="LemonTart LinuxCNC", vendor="LinuxCNC", extension=".ngc", capability=1)
remember_file = post_memory.path()
if remember_file.exists():
    remember_file.unlink()


def make_doc(programs=()):
    t1, t2 = F.Tool(1, "6mm flat"), F.Tool(2, "drill")
    s1 = F.Setup("Top side", [F.Op("Face", t1), F.Op("Pocket", t1)])
    s2 = F.Setup("Bottom side", [F.Op("Drill", t2)])
    camp = F.CAMProduct(list(programs), [s1, s2])
    return F.Document(camp, "Test Bracket v7"), camp, s1, s2


def press(cmd_id, answers, hook=None):
    """Click a command. ``hook(cmd)`` plays the user in the dialog (edit inputs,
    click buttons); return False from it to press Cancel. Default: press Post."""
    ui.messages.clear()
    ui.answers = list(answers)
    ui.dialog_hook = hook
    ui.commandDefinitions.itemById(cmd_id).execute()
    ui.dialog_hook = None
    return [(t, m.split("<")[0][:100]) for t, m, _ in ui.messages]


def field(cmd, name):
    return ui.find(cmd, "djr_qp_" + name)


def set_file(folder, name):
    def hook(cmd):
        field(cmd, "folder").value = str(folder)
        field(cmd, "name").value = name
    return hook


# A. no NC Program, nothing remembered, two posts in the user's library -> explains, no dialog, nothing created
LIB.tree = {"loc0://": {"posts": [mypost, types.SimpleNamespace(description="Other", vendor="X", extension=".nc")]}}
doc, camp, s1, s2 = make_doc()
app.activeDocument = doc
msgs = press(config.QUICK_CMD_ID, [])
print("A:", msgs)
assert "No post processor chosen yet" in msgs[0][1] and len(camp.ncPrograms) == 0
assert ui.last_command.commandInputs.count == 0, "dialog shown although posting is impossible"

# B. exactly one post in the user's library (in a subfolder) -> dialog pre-filled with the doc name,
#    temporary NC Program created and deleted again
LIB.tree = {"loc0://": {"folders": ["loc0://shop"]}, "loc0://shop": {"posts": [mypost]}}
seen = {}
def hook_b(cmd):
    seen["name"] = field(cmd, "name").value
    seen["post"] = field(cmd, "post").formattedText
    seen["summary"] = field(cmd, "summary").formattedText
    seen["ok"] = cmd.okButtonText
    seen["ext"] = field(cmd, "ext").formattedText
    seen["programs_while_open"] = len(camp.ncPrograms)
    field(cmd, "folder").value = str(out)
msgs = press(config.QUICK_CMD_ID, [No], hook_b)
print("B:", msgs, seen)
assert seen["name"] == "Test Bracket" and seen["post"] == "post0.cps" and "from 2 setups" in seen["summary"]
assert seen["ok"] == "Post" and seen["ext"] == ".ngc"
assert seen["programs_while_open"] == 0, "dialog must not create an NC Program"
assert len(camp.ncPrograms) == 0, "temporary NC Program not deleted"
assert (out / "Test Bracket.ngc").is_file(), list(out.iterdir())
assert "Wrote 1 file(s)" in msgs[-1][1]
remembered = json.loads(remember_file.read_text())
print("   remembered:", remembered)
assert remembered["description"] == "LemonTart LinuxCNC" and remembered["outputFolder"] == out.as_posix()
assert json.loads(doc.attributes.itemByName("BatchPost_Post_Processor", "settings").value)["ncProgram"] != "DJR Batch Post (temporary)"

# C. new document, remembered post found among many (Fusion library); remembered folder pre-filled
LIB.tree = {"loc0://": {"posts": [types.SimpleNamespace(description="A", vendor="A", extension=".nc"),
                                  types.SimpleNamespace(description="B", vendor="B", extension=".nc")]},
            "loc5://": {"posts": [mypost]}}
shutil.rmtree(out); out.mkdir()
F.DEFAULT_OUT[0] = tmp / "somewhere-else"
doc, camp, s1, s2 = make_doc()
app.activeDocument = doc
msgs = press(config.QUICK_CMD_ID, [No])
print("C:", msgs)
assert (out / "Test Bracket.ngc").is_file(), "remembered output folder not used"
assert len(camp.ncPrograms) == 0

# D. right-click 'Bottom side' -> file named after the setup, only that setup posted
ids = ui.right_click([s2])
print("D menu:", ids)
assert config.QUICK_CTX_CMD_ID in ids
assert ui.right_click([types.SimpleNamespace(objectType="adsk::fusion::BRepBody")]) == [], "menu entry on non-setup"
ui.right_click([s2])
n = len(posts)
msgs = press(config.QUICK_CTX_CMD_ID, [No])
print("D:", msgs, posts[n:])
assert posts[n:] == [["Drill"]], posts[n:]
t = (out / "Bottom side.ngc").read_text()
assert "(Drill)" in t and "(Face)" not in t

# E. right-click both setups -> one combined file named after the document
ui.right_click([s1, s2])
(out / "Test Bracket.ngc").unlink()
press(config.QUICK_CTX_CMD_ID, [No])
t = (out / "Test Bracket.ngc").read_text()
assert "(Face)" in t and "(Drill)" in t
print("E: both setups -> Test Bracket.ngc ok")

# F. edited name + new folder (created on the fly), typed extension dropped
newdir = tmp / "jobs" / "1042"
ui.right_click([s1])
press(config.QUICK_CTX_CMD_ID, [No], set_file(newdir, "Reducer rev B.ngc"))
assert (newdir / "Reducer rev B.ngc").is_file(), list(newdir.parent.rglob("*"))
assert not (out / "Top side.ngc").exists()
print("F: edited name/folder ok")

# G. Cancel posts nothing; an invalid file blocks Post
n = len(posts)
press(config.QUICK_CMD_ID, [], lambda cmd: False)
press(config.QUICK_CMD_ID, [], set_file("no folder", "part"))
press(config.QUICK_CMD_ID, [], set_file(out, " "))
assert len(posts) == n and len(camp.ncPrograms) == 0
print("G: cancel/invalid ok")

# H. Edit... keeps a persistent NC Program, opens Fusion's editor on it, and comes back
#    to the same dialog with the same operations and the typed name
opened = []
editor = ui.commandDefinitions.addButtonDefinition("IronEditNcProgram", "Edit", "", "")
editor.execute = lambda: opened.append(list(ui.activeSelections.items))
def hook_h(cmd):
    field(cmd, "name").value = "typed name"
    ui.click(cmd, "djr_qp_edit")
    return False  # opening the editor closes this dialog
ui.right_click([s1.allOperations[1]])
press(config.QUICK_CTX_CMD_ID, [], hook_h)
assert [p.name for p in camp.ncPrograms] == ["DJR Batch Post"]
assert opened == [[camp.ncPrograms[0]]], opened
n = len(posts)
ui.answers = [No]
ui.commandTerminated.fire(types.SimpleNamespace(commandId="SelectCommand"))
assert len(posts) == n, "reopened after an unrelated command"
ui.commandTerminated.fire(types.SimpleNamespace(commandId="IronEditNcProgram"))
assert posts[n:] == [["Pocket"]] and (newdir / "typed name.ngc").is_file(), posts[n:]
ui.commandTerminated.fire(types.SimpleNamespace(commandId="IronEditNcProgram"))
assert len(posts) == n + 1, "reopened twice"
editor.deleteMe()
ui.activeSelections.clear()
press(config.QUICK_CMD_ID, [No])
assert [p.name for p in camp.ncPrograms] == ["DJR Batch Post"], "persistent program deleted"
print("H: edit and return ok")
# F's folder is now the remembered last-used folder, so posts default there.
assert (newdir / "Test Bracket.ngc").is_file()

# I. existing NC Program: used as-is; its file name and folder are restored after an edited post
doc, camp, s1, s2 = make_doc([F.NCProgram("Mine", out, "9000")])
app.activeDocument = doc
press(config.QUICK_CMD_ID, [No])
assert len(camp.ncPrograms) == 1 and (out / "9000.ngc").is_file()
press(config.QUICK_CMD_ID, [No], set_file(newdir, "other"))
p = camp.ncPrograms[0].parameters
assert (newdir / "other.ngc").is_file()
assert p.itemByName("nc_program_filename").value.value == "9000"
assert p.itemByName("nc_program_output_folder").value.value in (str(out), out.as_posix())
print("I: existing program used and restored")

# K. picked operations: only those, in setup order, toolpaths of the others left alone,
#    and never aimed at the full setup's file
face, pocket = s1.allOperations
drill = s2.allOperations[0]
s1.allOperations.append(F.Op("Contour", F.Tool(3, "ball")))
def grab(cmd):
    seen["name"] = field(cmd, "name").value
    seen["summary"] = field(cmd, "summary").formattedText
def pick(entities, toolbar=False):
    posts.clear(); camp.checked.clear()
    for old in out.glob("*.ngc"):
        old.unlink()  # no overwrite prompt
    if toolbar:
        ui.activeSelections.items = list(entities)
    else:
        assert config.QUICK_CTX_CMD_ID in ui.right_click(entities)
    msgs = press(config.QUICK_CMD_ID if toolbar else config.QUICK_CTX_CMD_ID, [No], grab)
    ui.activeSelections.clear()
    return [name for group in posts for name in group], seen["name"], msgs
assert pick([pocket])[:2] == (["Pocket"], "Pocket")
assert set(camp.checked) == {"Pocket"}, camp.checked
t = (out / "Pocket.ngc").read_text()
assert "(Pocket)" in t and "(Face)" not in t and "(Contour)" not in t and t.count("M30") == 1
assert pick([pocket, face])[:2] == (["Face", "Pocket"], "Top side - 2 ops")
assert "2 of 3 operations" in seen["summary"]
assert pick([face, pocket], toolbar=True)[:2] == (["Face", "Pocket"], "Top side - 2 ops")
assert pick([F.Folder("Roughing", [face, pocket])])[:2] == (["Face", "Pocket"], "Top side - 2 ops")
assert pick([drill, pocket])[:2] == (["Pocket", "Drill"], "9000 - 2 ops")
assert pick([s1, pocket])[:2] == (["Face", "Pocket", "Contour"], "Top side"), "setup + its own operation"
pocket.isSuppressed = True
assert pick([face, pocket])[0] == ["Face"] and "Not posted" in seen["summary"] and "Pocket" in seen["summary"]
n = len(posts)
ui.right_click([pocket])
msgs = press(config.QUICK_CTX_CMD_ID, [])
assert "Nothing to post" in msgs[0][1] and len(posts) == n
print("K: picked operations ok")

# J. stop removes buttons, definitions and the right-click hook
entry.stop(None)
assert not ui.commandDefinitions._items and ui.markingMenuDisplaying.handlers == [] and ui.commandTerminated.handlers == []
assert [c.id for c in ui.panel._controls] == ["IronPostProcess"]
remember_file.unlink()
print("\nALL ONE-CLICK CHECKS PASSED")
