"""
The posting run shared by the Batch Post dialog and the one-click
"Post Combined" command: safety prompts, the post itself, the
overwrite prompt, and the completion message.
"""
from __future__ import annotations

import tempfile
from functools import partial
from html import escape
from pathlib import Path
from typing import Optional

import adsk.core

from . import config, run_report
from .output_writer import RunCancelled, safe_base_name
from .programs import Programs
from .setups.setups import Setups
from .settings.settings import Settings
from .strings import Strings
from .validation_helpers import should_warn_machine_lacks_a_axis
from .quick_post_helpers import (
    combined_output_path,
    common_folder,
    describe_outputs,
    open_in_file_browser,
)
from ...lib.fusionAddInUtils.general_utils import Utils


def confirm_safety(ui, rotate_a_axis: bool) -> bool:
    """Show the WCS / A-axis warnings. Returns False if the user cancels."""
    alignedWCS, badOrigins, badXAxes = Setups.getWCSAlignmentIssues()
    if not alignedWCS and Setups.Count > 1:
        Utils.log(f'PostRunner: WCS are not aligned for setups: {badOrigins} {badXAxes}', adsk.core.LogLevels.ErrorLogLevel)
        msg = '<i><u>Warning:</u></i><p>'
        if rotate_a_axis:
            msg += "Using 4th axis rotation while all Work Coordinate Systems isn't aligned properly may result in unexpected results, including damage to property and person.<p>"
        else:
            msg += "Some Work Coordinate Systems aren't aligned properly which may result in unexpected results, including damage to property and person.<p>"
        msg += "Do NOT use the result from this plug-in unless you have personally verified that the result can be used.<p>"
        res = ui.messageBox(msg,
                            "WARNING! Do not proceed!",
                            adsk.core.MessageBoxButtonTypes.OKCancelButtonType,
                            adsk.core.MessageBoxIconTypes.CriticalIconType)
        if res != adsk.core.DialogResults.DialogOK:
            Utils.log('PostRunner: User cancelled operation due to unaligned WCS.')
            return False

    needAAxisRotation, setups = Setups.AAxisRotationRequired()
    if should_warn_machine_lacks_a_axis(
        has_machine=Programs.Current.hasMachine,
        machine_has_a_axis=Programs.Current.machineHasAAxis,
        a_axis_rotation_required=needAAxisRotation,
    ):
        Utils.log(f'PostRunner: Machine {Programs.Current.machineName} does not support A axis but setups {setups} require A axis rotation.', adsk.core.LogLevels.WarningLogLevel)
        msg = '<i><u>Warning:</u></i><p>'
        msg += f"The selected machine '{Programs.Current.machineName}' does not support A axis rotation, but the following setups require A axis rotation:<p>"
        for setupName, angle in setups:
            msg += f"{escape(setupName)} ({angle}°)<p>"
        msg += "Using 4th axis rotation while the machine doesn't support it may result in unexpected results, including damage to property and person.<p>"
        msg += "Do NOT use the result from this plug-in unless you have personally verified that the result can be used.<p>"
        res = ui.messageBox(msg,
                            "WARNING! Do not proceed!",
                            adsk.core.MessageBoxButtonTypes.OKCancelButtonType,
                            adsk.core.MessageBoxIconTypes.CriticalIconType)
        if res != adsk.core.DialogResults.DialogOK:
            Utils.log('PostRunner: User cancelled operation due to unsupported A axis rotation.')
            return False
    return True


def confirm_rotated_setups_without_a_axis(ui, rotate_a_axis: bool) -> bool:
    """
    The dialog warns about this when the A-axis checkbox is toggled off.
    Without the dialog, warn before merging rotated setups into one file.
    """
    needsRotation, rotatedSetups = Setups.AAxisRotationRequired()
    if not needsRotation or rotate_a_axis:
        return True
    listing = ''.join(Strings("<li>{name}: {degrees}°</li>").format(name=name, degrees=degrees)
                      for name, degrees in ((escape(n), d) for n, d in rotatedSetups))
    msg = Strings("These setups are rotated relative to the first selected setup. Without A-axis rotation, combining them into one file may produce unexpected motion.<p>Rotated setups:<ul>{rotatedSetups}</ul><p>Do you want to continue?").format(rotatedSetups=listing)
    res = ui.messageBox(msg, config.CMD_NAME,
                        adsk.core.MessageBoxButtonTypes.OKCancelButtonType,
                        adsk.core.MessageBoxIconTypes.WarningIconType)
    return res == adsk.core.DialogResults.DialogOK


def single_file_target() -> Optional[Path]:
    """The combined file that will be written, when grouping is Single file."""
    if Settings(Settings.OPERATIONS_GROUPING) != Settings.OperationsGroupings.SINGLE_FILE:
        return None
    program = Programs.Current
    return combined_output_path(program.GetOutputFolder(), safe_base_name(program.fileName),
                                program.fileExtension)


def _ask(ui, msg: str, buttons, icon):
    return ui.messageBox(msg, config.CMD_NAME, buttons, icon)


def _ask_yes_no(ui, msg: str) -> bool:
    return _ask(ui, msg, adsk.core.MessageBoxButtonTypes.YesNoButtonType,
                adsk.core.MessageBoxIconTypes.QuestionIconType) == adsk.core.DialogResults.DialogYes


def _ask_continue(ui, msg: str) -> bool:
    return _ask(ui, msg, adsk.core.MessageBoxButtonTypes.OKCancelButtonType,
                adsk.core.MessageBoxIconTypes.WarningIconType) == adsk.core.DialogResults.DialogOK


def ask_overwrite(ui, existing: list) -> bool:
    """Ask once about every file the run would replace."""
    if len(existing) == 1:
        msg = Strings("{path} already exists.").format(path=str(existing[0])) + "<p>" + Strings("Overwrite it?")
    else:
        msg = Strings("This output already exists ({count} files):<br>{files}").format(
            count=len(existing), files="<br>".join(escape(str(p)) for p in existing[:20])
            + ("<br>…" if len(existing) > 20 else "")) + "<p>" + Strings("Overwrite them?")
    return _ask_yes_no(ui, msg)


def ask_clear(ui, folder: Path, count: int) -> bool:
    return _ask_yes_no(ui, Strings("Clear output folder is on. This deletes {count} item(s) in:<br>{folder}<p>Continue?").format(
        count=count, folder=escape(str(folder))))


def confirm_setups(ui) -> bool:
    """
    Generate the toolpaths that will be posted, then report what would be left
    out or is broken. When only some operations of a setup were picked, only
    those are generated and checked. Returns False if nothing should be posted.
    """
    for setup in Setups.selected:
        setup.GenerateToolpaths()
    Setups.RefreshState()

    listing = "".join(f"<li>{escape(name)}: {Strings(reason)}</li>" for name, reason in Setups.excluded())
    if not Setups.selected:
        if listing:
            ui.messageBox(Strings("Nothing was posted. These setups can't be posted:<ul>{setups}</ul>").format(setups=listing), config.CMD_NAME)
        else:
            ui.messageBox(Strings("No setups to post. Unsuppress a setup or fix its errors, then try again."), config.CMD_NAME)
        return False
    if listing and not _ask_continue(ui, Strings("These setups will NOT be posted:<ul>{setups}</ul>Continue with the others?").format(setups=listing)):
        return False

    broken = [f"<li>{escape(setup.name)}: {escape(name)}</li>"
              for setup in Setups.selected for name in _broken_operations(setup.operations)]
    if broken and not _ask_continue(ui, Strings("These operations have an error or no toolpath:<ul>{operations}</ul>Post anyway? The output may be missing cuts.").format(operations="".join(broken))):
        return False

    clashes = "".join(f"<li>T{number}: {escape(' / '.join(tools))}</li>" for number, tools in _tool_number_clashes(Setups.selected))
    if clashes and not _ask_continue(ui, Strings("Different tools share a tool number:<ul>{tools}</ul>The machine will not stop to change between them. Post anyway?").format(tools=clashes)):
        return False
    return True


def _tool_number_clashes(setups) -> list:
    """(number, [tool, ...]) for each number used by more than one tool."""
    seen: dict = {}
    for setup in setups:
        for operation in setup.operations:
            try:
                if operation.isSuppressed or not operation.hasToolpath or operation.tool is None:
                    continue
                parameters = operation.tool.parameters
                number = parameters.itemByName("tool_number").value.value
                diameter = parameters.itemByName("tool_diameter")
                key = (str(operation.tool.description).strip(),
                       None if diameter is None else round(float(diameter.value.value), 4))
                seen.setdefault(number, {}).setdefault(key, f"{key[0] or '?'}"
                                                       + ("" if key[1] is None else f" ({key[1] * 10:g} mm)"))
            except Exception:
                continue  # an unreadable tool is no reason to ask
    return [(number, list(tools.values())) for number, tools in sorted(seen.items()) if len(tools) > 1]


def _broken_operations(operations) -> list:
    """Names of unsuppressed toolpath operations that failed to generate.
    Manual NC entries have no tool or toolpath and are left alone."""
    names = []
    for operation in operations:
        try:
            if operation.isSuppressed:
                continue
            if "manual" in str(getattr(operation, "strategy", "")).lower():
                continue
            if not getattr(operation, "hasError", False):
                if getattr(operation, "hasToolpath", True):
                    continue
                try:
                    if operation.tool is None:
                        continue
                except Exception:
                    continue
            names.append(operation.name)
        except Exception:
            names.append(str(getattr(operation, "name", "?")))
    return names


def run_post(ui=None) -> list[Path]:
    """Post every selected setup and write the output files. Without ``ui``
    nothing can be asked, so existing files are never replaced or deleted."""
    run_report.reset()
    with tempfile.TemporaryDirectory() as tmpdir:
        Programs.Current.Process(Path(tmpdir))
        Programs.Current.Generate(
            confirm_overwrite=None if ui is None else partial(ask_overwrite, ui),
            confirm_clear=None if ui is None else partial(ask_clear, ui))
    return run_report.written()


def run_with_overwrite_prompt(ui) -> Optional[list[Path]]:
    """
    Run the post, asking before overwriting instead of failing.

    For Single file output the target is checked up front, so the user is
    asked before any time is spent posting. Otherwise the files are known once
    they have been built, and the user is asked before they are moved.

    Returns the written files, or None if the user said no.
    """
    previous = Settings(Settings.OVERWRITE_FILES)
    try:
        Programs.Current.CheckOutputSettings()
        if not previous:
            target = single_file_target()
            if target is not None and target.exists():
                if not ask_overwrite(ui, [target]):
                    return None
                Settings.Set(Settings.OVERWRITE_FILES, True)
        try:
            return run_post(ui)
        except RunCancelled:
            return None
    finally:
        Settings.Set(Settings.OVERWRITE_FILES, previous)


def report_success(ui, outputs: list[Path]) -> None:
    """Tell the user what was written and offer to open the folder."""
    from . import auto_program
    auto_program.remember(Programs.Current)  # so new documents can get an NC Program automatically
    folder = common_folder(outputs) or Programs.Current.GetOutputFolder()
    files = describe_outputs(outputs)
    links = run_report.links_at_feed()
    if links == 1:
        files += "<p>" + Strings("1 link move is at cutting feed. Turn on Restore rapid moves to make it a rapid.")
    elif links:
        files += "<p>" + Strings("{count} link moves are at cutting feed. Turn on Restore rapid moves to make them rapids.").format(count=links)
    msg = Strings("Wrote {count} file(s) to:<br>{folder}<p>{files}<p>Open the folder?").format(
        count=len(outputs), folder=escape(str(folder)), files=files)
    res = ui.messageBox(msg, config.CMD_NAME,
                        adsk.core.MessageBoxButtonTypes.YesNoButtonType,
                        adsk.core.MessageBoxIconTypes.InformationIconType)
    if res == adsk.core.DialogResults.DialogYes:
        if not open_in_file_browser(folder):
            Utils.log(f'PostRunner: could not open folder {folder}', adsk.core.LogLevels.WarningLogLevel)
