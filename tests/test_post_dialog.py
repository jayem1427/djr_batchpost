"""Post Combined dialog: checking the File name and Folder fields."""
from pathlib import PureWindowsPath as W

from tests.conftest import install_addin_package, install_adsk_stub

install_adsk_stub()
install_addin_package()

from batch_post.commands.postProcessor.quick_post_helpers import check_target  # noqa: E402
from batch_post.lib.fusionAddInUtils.general_utils import Utils  # noqa: E402


def check(folder, name, ext=".ngc"):
    return check_target(folder, name, ext,
                        lambda n: Utils.sanitizeFilename(n, preserveExtension=False, platformPolicy="windows"),
                        path_cls=W)


def test_folder_and_name():
    assert check(r"C:\gcode", "Top side") == (W(r"C:\gcode"), "Top side", None, None)
    assert check("C:/gcode", "Top side")[0] == W(r"C:\gcode")
    assert check(r' "D:\jobs\1042" ', " part ")[:2] == (W(r"D:\jobs\1042"), "part")


def test_extension_typed_by_user_is_dropped():
    assert check(r"C:\gcode", "part.NGC")[1] == "part"
    assert check(r"C:\gcode", "part.nc")[1] == "part.nc"  # not the post's extension: kept


def test_name_cannot_change_the_folder():
    assert check(r"C:\gcode", r"..\1/4 pass:")[:2] == (W(r"C:\gcode"), "1_4 pass")


def test_errors_name_the_field():
    assert check(r"C:\gcode", " ")[2:] == ("Enter a file name.", "name")
    assert check(r"C:\gcode", ".ngc")[3] == "name"
    assert check("", "part")[2:] == ("Choose an output folder.", "folder")
    assert check("gcode", "part")[3] == "folder"


def test_unc_folder_accepted():
    folder, name, error, _ = check(r"\\shop-pc\gcode", "part")
    assert error is None and name == "part"
