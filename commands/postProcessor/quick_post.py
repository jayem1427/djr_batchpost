"""
"Post Combined": post what you pick into one combined G-code file.

- The toolbar button posts the setups, folders and operations selected in the
  CAM browser (every setup if none are selected).
- Right-click > "Post Combined (DJR)" posts exactly what was right-clicked.

Both open a small dialog: what will be posted, File name, Folder, Post and
NC Program, then Post / Cancel.

If the document has a usable NC Program it is used (its post properties
apply). Otherwise a temporary one is created with the remembered post and
deleted after the run; "Edit..." keeps a persistent one instead. Grouping
(Single file), clear-folder, file name and output folder are overridden for
the run only.
"""
from __future__ import annotations

import os
from html import escape
from pathlib import Path

import adsk.core
import adsk.cam

from . import auto_program, config, post_runner, runtime_options
from .const import Const
from .programs import Programs
from .settings.settings import Settings
from .setups.setups import Setups
from .strings import Strings
from .quick_post_helpers import check_target, program_file_name
from .selection import Selection, default_name, describe, listed_operations, skipped_names
from ...lib.fusionAddInUtils.general_utils import Utils
from ...lib.fusionAddInUtils.event_utils import Events

_DIALOG_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'dialog')
_EDIT_NC_PROGRAM_CMD = "IronEditNcProgram"  # Fusion's own NC Program editor
_CHANGED = "The operations changed after the dialog opened. Nothing was posted. Try again."
_MAX_SUMMARY_ROWS = 9  # then the list scrolls


def _default_folder() -> Path:
    """Where to post when nothing is remembered yet: Documents, else home."""
    documents = Path.home() / "Documents"
    return documents if documents.is_dir() else Path.home()


_SUMMARY = "djr_qp_summary"
_TABLE = "djr_qp_table"
_NAME = "djr_qp_name"
_EXT = "djr_qp_ext"
_FOLDER = "djr_qp_folder"
_BROWSE = "djr_qp_browse"
_POST = "djr_qp_post"
_PROGRAM = "djr_qp_program"
_EDIT = "djr_qp_edit"
_ERROR = "djr_qp_error"


class QuickPostCommand:

    _local_handlers = []
    _menu_handler = None
    _terminated_handler = None
    _pending: list = []         # items right-clicked for the context command
    _plan = None                # what the open dialog will post
    _resume = None              # dialog to reopen after editing the NC Program
    _ICON_FOLDER = os.path.join(_DIALOG_FOLDER, 'resources_quick', '')

    # ------------------------------------------------------------------ setup
    @classmethod
    def _definition(cls, ui, cmd_id: str, name: str, description: str, created):
        old = ui.commandDefinitions.itemById(cmd_id)
        if old:
            try:
                old.deleteMe()
            except Exception:
                Utils.log(f'QuickPost.start: could not delete stale definition {cmd_id}.', adsk.core.LogLevels.WarningLogLevel)
        definition = ui.commandDefinitions.itemById(cmd_id)
        if definition is None:
            definition = ui.commandDefinitions.addButtonDefinition(cmd_id, name, description, cls._ICON_FOLDER)
        Events.add(definition.commandCreated, created)
        return definition

    @classmethod
    def start(cls):
        ui = adsk.core.Application.get().userInterface
        panel = ui.workspaces.itemById(Const.CAM_WORKSPACE_ID).toolbarPanels.itemById(Const.CAM_ACTIONS_PANEL_ID)

        old_control = panel.controls.itemById(config.QUICK_CMD_ID)
        if old_control:
            try:
                old_control.deleteMe()
            except Exception:
                Utils.log('QuickPost.start: could not delete stale control.', adsk.core.LogLevels.WarningLogLevel)

        cmd_def = cls._definition(ui, config.QUICK_CMD_ID, config.QUICK_CMD_NAME,
                                  config.QUICK_CMD_DESCRIPTION, cls.commandCreated)
        cls._definition(ui, config.QUICK_CTX_CMD_ID, config.QUICK_CTX_CMD_NAME,
                        config.QUICK_CTX_CMD_DESCRIPTION, cls.contextCommandCreated)

        control = panel.controls.itemById(config.QUICK_CMD_ID)
        if control is None:
            try:
                control = panel.controls.addCommand(cmd_def, config.CMD_ID, False)  # after the dialog button
            except Exception:
                control = panel.controls.addCommand(cmd_def)
        control.isPromoted = True

        # Right-click menu entry on setups, folders and operations.
        cls._menu_handler = Events.add(ui.markingMenuDisplaying, cls.markingMenuDisplaying)
        cls._terminated_handler = Events.add(ui.commandTerminated, cls.commandTerminated)

    @classmethod
    def stop(cls):
        ui = adsk.core.Application.get().userInterface
        if cls._menu_handler is not None:
            try:
                ui.markingMenuDisplaying.remove(cls._menu_handler)
            except Exception:
                pass
            cls._menu_handler = None
        if cls._terminated_handler is not None:
            try:
                ui.commandTerminated.remove(cls._terminated_handler)
            except Exception:
                pass
            cls._terminated_handler = None
        panel = ui.workspaces.itemById(Const.CAM_WORKSPACE_ID).toolbarPanels.itemById(Const.CAM_ACTIONS_PANEL_ID)
        control = panel.controls.itemById(config.QUICK_CMD_ID)
        if control:
            control.deleteMe()
        for cmd_id in (config.QUICK_CMD_ID, config.QUICK_CTX_CMD_ID):
            definition = ui.commandDefinitions.itemById(cmd_id)
            if definition:
                definition.deleteMe()

    # ------------------------------------------------------------ right-click
    @classmethod
    def markingMenuDisplaying(cls, args):
        selection = Selection(args.selectedEntities)
        if not selection:
            return
        cls._pending = selection.entities
        ui = adsk.core.Application.get().userInterface
        definition = ui.commandDefinitions.itemById(config.QUICK_CTX_CMD_ID)
        controls = args.linearMarkingMenu.controls
        if definition is not None and controls.itemById(config.QUICK_CTX_CMD_ID) is None:
            controls.addSeparator(config.QUICK_CTX_CMD_ID + '_separator')
            controls.addCommand(definition)

    # ---------------------------------------------------------------- commands
    @classmethod
    def commandCreated(cls, args: adsk.core.CommandCreatedEventArgs):
        selected = [s.entity for s in adsk.core.Application.get().userInterface.activeSelections]
        cls._open(args.command, Selection(selected))

    @classmethod
    def contextCommandCreated(cls, args: adsk.core.CommandCreatedEventArgs):
        entities, cls._pending = cls._pending, []
        cls._open(args.command, Selection(entities))

    @classmethod
    def commandDestroy(cls, args):
        cls._local_handlers = []
        cls._plan = None

    # ------------------------------------------------------------- the dialog
    @classmethod
    def _prepare(cls, selection: Selection):
        """Work out what will be posted and the default file. None = can't post
        (the reason has been shown)."""
        app = adsk.core.Application.get()
        ui = app.userInterface
        doc = app.activeDocument
        product = doc.products.itemByProductType(Const.CAM_PRODUCT_ID) if doc is not None else None
        cam = adsk.cam.CAM.cast(product) if product is not None else None
        if cam is None:
            ui.messageBox(Strings("This document has no Manufacture (CAM) data to post."), config.CMD_NAME)
            return None

        Settings.Load(doc.attributes)
        Strings.set_language(Settings(Settings.LANGUAGE))
        Programs.Load(cam)

        plan = {"cam": cam, "doc": doc, "selection": selection, "post": None, "info": {}}
        program = Programs.Current
        if program is not None and program.canProcess:
            plan.update(program=program, folder=program.GetOutputFolder(), name=program.fileName,
                        ext=program.fileExtension or "", postName=program.postFileName,
                        postDescription=program.postProcessorDescription)
        else:
            post, info = auto_program.resolve_post()
            if post is None:
                if info:
                    msg = Strings("Couldn't find the post processor '{name}' you used last time in your post libraries.<p>Create an NC Program with your post processor in this document, then try again.").format(name=info.get('description', ''))
                else:
                    msg = Strings("No post processor chosen yet.<p>Open Utilities > Add-Ins > Configure DJR Batch Post and pick your post processor, then try again.")
                ui.messageBox(msg, config.CMD_NAME)
                return None
            ext = getattr(post, "extension", "") or info.get("extension", "")
            if ext and not ext.startswith("."):
                ext = "." + ext
            plan.update(program=None, post=post, info=info,
                        folder=Path(info.get("outputFolder") or _default_folder()),
                        name=program_file_name(doc.name), ext=ext,
                        postName=auto_program.post_file_name(post),
                        postDescription=getattr(post, "description", ""))
        if selection:
            Setups.SelectOnly(selection.setups, selection.operations)
        setups = [setup for setup in Setups.selected if any(not o.isSuppressed for o in setup.operations)]
        skipped = [name for name, _ in Setups.excluded()] + skipped_names(selection, setups)
        if not setups:
            ui.messageBox(Strings("Nothing to post. Unsuppress an operation or fix its setup's errors, then try again."), config.CMD_NAME)
            return None
        plan["choice"], plan["listed"] = Setups.Choice(), listed_operations(setups)
        plan["programName"] = Utils.sanitizeFilename(plan["name"] or "program", preserveExtension=False)
        if selection:
            plan["name"] = default_name(setups, plan["name"])
        plan["summary"] = describe(setups, skipped, Strings)
        plan["name"] = Utils.sanitizeFilename(plan["name"] or "program", preserveExtension=False)
        return plan

    @classmethod
    def _open(cls, command, selection: Selection):
        resume, cls._resume = cls._resume, None
        cls._plan = plan = cls._prepare(selection)
        Events.add(command.destroy, cls.commandDestroy, local_handlers=cls._local_handlers)
        Events.add(command.execute, cls.commandExecute, local_handlers=cls._local_handlers)
        if plan is None:
            return  # no inputs: Fusion runs execute at once, which does nothing
        folder, name = str(plan["folder"]), plan["name"]
        if resume:  # back from the NC Program editor: keep what was typed
            folder, name = resume["folder"], resume["name"]

        command.okButtonText = Strings("Post")
        command.setDialogInitialSize(560, 420)
        command.setDialogMinimumSize(420, 300)
        inputs = command.commandInputs
        text, lines = plan["summary"]
        summary = inputs.addTextBoxCommandInput(_SUMMARY, "", text, min(lines, _MAX_SUMMARY_ROWS), True)
        summary.isFullWidth = True

        # One row per question: label | value | the thing that changes it.
        table = inputs.addTableCommandInput(_TABLE, "", 3, "6:15:3")
        table.tablePresentationStyle = adsk.core.TablePresentationStyles.transparentBackgroundTablePresentationStyle
        table.minimumVisibleRows = table.maximumVisibleRows = 4
        table.isFullWidth = True
        cells = table.commandInputs

        def label(row: int, text: str):
            table.addCommandInput(cells.addTextBoxCommandInput(f"djr_qp_label{row}", "", text, 1, True), row, 0)

        def button(row: int, id_: str, icon: str, text: str, tooltip: str):
            folder = os.path.join(_DIALOG_FOLDER, icon, "")
            control = cells.addBoolValueInput(id_, text, False, folder, False)
            control.tooltip = tooltip
            table.addCommandInput(control, row, 2)

        label(0, Strings("File name"))
        table.addCommandInput(cells.addStringValueInput(_NAME, "", name), 0, 1)
        table.addCommandInput(cells.addTextBoxCommandInput(_EXT, "", plan["ext"], 1, True), 0, 2)

        label(1, Strings("Folder"))
        table.addCommandInput(cells.addStringValueInput(_FOLDER, "", folder), 1, 1)
        button(1, _BROWSE, "resources_browse", Strings("Browse…"), Strings("Choose the output folder"))

        label(2, Strings("Post processor"))
        post = cells.addTextBoxCommandInput(_POST, "", escape(plan["postName"]), 1, True)
        post.tooltip = plan["postDescription"]
        table.addCommandInput(post, 2, 1)

        label(3, Strings("NC Program"))
        program = plan["program"]
        value = cells.addTextBoxCommandInput(
            _PROGRAM, "", escape(program.name) if program else Strings("Temporary"), 1, True)
        value.tooltip = Strings("Its post settings (e.g. 4th axis) are used.") if program else \
            Strings("Created for this post and removed afterwards. Edit… keeps one in this document.")
        table.addCommandInput(value, 3, 1)
        button(3, _EDIT, "resources_edit", Strings("Edit…"), Strings("Change post settings in Fusion's NC Program window"))

        error = inputs.addTextBoxCommandInput(_ERROR, "", "", 1, True)
        error.isFullWidth = True
        error.isVisible = False
        plan["fields"] = {i: cells.itemById(i) for i in (_NAME, _FOLDER)}
        plan["error"], plan["programField"] = error, value
        Events.add(command.inputChanged, cls.inputChanged, local_handlers=cls._local_handlers)
        Events.add(command.validateInputs, cls.validateInputs, local_handlers=cls._local_handlers)

    @classmethod
    def _target(cls):
        fields = cls._plan["fields"]
        return check_target(fields[_FOLDER].value, fields[_NAME].value, cls._plan["ext"],
                            lambda n: Utils.sanitizeFilename(n, preserveExtension=False))

    @classmethod
    def validateInputs(cls, args):
        if cls._plan is None:
            return
        _, _, error, field = cls._target()
        args.areInputsValid = error is None
        cls._plan["fields"][_NAME].isValueError = field == "name"
        cls._plan["fields"][_FOLDER].isValueError = field == "folder"
        box = cls._plan["error"]
        box.formattedText = f'<span style="color:#e06c5c">{Strings(error)}</span>' if error else ""
        box.isVisible = error is not None

    @classmethod
    def inputChanged(cls, args):
        changed = args.input
        if cls._plan is None:
            return
        if changed.id == _BROWSE:
            changed.value = False
            cls._browse()
        elif changed.id == _EDIT:
            changed.value = False
            cls._edit_program()

    @classmethod
    def _browse(cls):
        field = cls._plan["fields"][_FOLDER]
        dialog = adsk.core.Application.get().userInterface.createFolderDialog()
        dialog.title = Strings("Choose the output folder")
        start = Path(field.value.strip().strip('"') or cls._plan["folder"])
        if start.is_dir():
            dialog.initialDirectory = str(start)
        if dialog.showDialog() == adsk.core.DialogResults.DialogOK:
            field.value = str(Path(dialog.folder))

    @classmethod
    def _edit_program(cls):
        """Open Fusion's NC Program editor, then come back to this dialog.
        Without an NC Program, a persistent one is created first."""
        plan = cls._plan
        ui = adsk.core.Application.get().userInterface
        try:
            fields = plan["fields"]
            resume = {"doc": plan["doc"], "entities": plan["selection"].entities,
                      "name": fields[_NAME].value, "folder": fields[_FOLDER].value}
            program = plan["program"]._program if plan["program"] else None
            if program is None:
                program = auto_program.create_program(plan["cam"], plan["post"], plan["info"], plan["programName"],
                                                      auto_program.AUTO_PROGRAM_NAME)
                Settings(Settings.NC_PROGRAM, program.name)
                Settings.Save(plan["doc"].attributes)
                Programs.Load(plan["cam"])
                loaded = Programs.Current
                if loaded is None or loaded._program != program:
                    raise RuntimeError("the new NC Program isn't ready to post")
                plan["program"] = loaded  # if this dialog stays open, Post uses it
                plan["programField"].formattedText = escape(loaded.name)
            editor = ui.commandDefinitions.itemById(_EDIT_NC_PROGRAM_CMD)
            ui.activeSelections.clear()
            ui.activeSelections.add(program)
            if editor is None:
                ui.messageBox(Strings("NC Program <b>{program}</b> is selected in the browser. Close this dialog and double-click it to change its post settings.").format(program=program.name),
                              config.CMD_NAME)
                return
            cls._resume = resume
            editor.execute()  # closes this dialog; commandTerminated reopens it
        except Exception as e:
            cls._resume = None
            Utils.log(f'QuickPost: Edit NC Program failed: {e}', adsk.core.LogLevels.ErrorLogLevel)
            ui.messageBox(f"Couldn't open the NC Program: {e}", config.CMD_NAME)

    @classmethod
    def commandTerminated(cls, args):
        if cls._resume is None or args.commandId != _EDIT_NC_PROGRAM_CMD:
            return
        app = adsk.core.Application.get()
        ui = app.userInterface
        if app.activeDocument != cls._resume["doc"]:
            cls._resume = None  # its operations belong to the other document
            return
        cls._pending = cls._resume["entities"]
        # Select what is being posted again; also, with no items picked, a
        # selected NC Program must not linger as the browser selection.
        ui.activeSelections.clear()
        for entity in cls._pending:
            ui.activeSelections.add(entity)
        ui.commandDefinitions.itemById(config.QUICK_CTX_CMD_ID).execute()

    @classmethod
    def commandExecute(cls, args):
        plan = cls._plan
        if plan is None:
            return
        folder, name, error, _ = cls._target()
        if error:
            adsk.core.Application.get().userInterface.messageBox(Strings(error), config.CMD_NAME)
            return
        cls.run(plan, folder, name)

    # -------------------------------------------------------------------- run
    @classmethod
    def run(cls, plan, folder: Path, name: str):
        ui = adsk.core.Application.get().userInterface
        cam, doc = plan["cam"], plan["doc"]
        temp = None
        saved_nc_program = Settings(Settings.NC_PROGRAM)
        saved_grouping = Settings(Settings.OPERATIONS_GROUPING)
        saved_clear = Settings(Settings.CLEAR_FOLDER)
        program = plan["program"]
        saved_file_name = saved_folder = None
        try:
            if program is None:
                temp = auto_program.create_program(cam, plan["post"], plan["info"], name,
                                                   auto_program.TEMP_PROGRAM_NAME)
                Settings(Settings.NC_PROGRAM, temp.name)
                Programs.Load(cam)
                # Only the program just created will do: Load picks another
                # one if this one is unusable.
                program = Programs.Current
                if program is None or program._program != temp or not program.canProcess:
                    ui.messageBox(Strings("Created an NC Program, but it isn't ready to post. Open DJR Batch Post to check it."), config.CMD_NAME)
                    return
            # Loading a program reloads the setups: choose what the dialog
            # listed again, whatever is selected in the browser by now.
            if not Setups.Restore(plan["choice"]):
                ui.messageBox(Strings(_CHANGED), config.CMD_NAME)
                return
            if not post_runner.confirm_setups(ui):
                return
            # confirm_setups names the setups it leaves out; apart from those,
            # post exactly the listed operations.
            posting = {setup.index for setup in Setups.selected}
            if listed_operations(Setups.selected) != {o: i for o, i in plan["listed"].items() if i in posting}:
                ui.messageBox(Strings(_CHANGED), config.CMD_NAME)
                return

            rotate = bool(Settings(Settings.ROTATE_A_AXIS))
            if not post_runner.confirm_safety(ui, rotate):
                return
            if not post_runner.confirm_rotated_setups_without_a_axis(ui, rotate):
                return

            # This run only: one combined file at the chosen path, never wipe the folder.
            saved_file_name, saved_folder = program.fileName, program.GetOutputFolder()
            Settings.Set(Settings.OPERATIONS_GROUPING, Settings.OperationsGroupings.SINGLE_FILE)
            Settings.Set(Settings.CLEAR_FOLDER, False)
            folder.mkdir(parents=True, exist_ok=True)
            program.SetFileName(name)
            program.SetOutputFolder(Path(folder))
            runtime_options.sync_from_settings()
            outputs = post_runner.run_with_overwrite_prompt(ui)
            if outputs is not None:
                post_runner.report_success(ui, outputs)
        except Exception as e:
            Utils.log(f'QuickPost: error during post processing: {e}', adsk.core.LogLevels.ErrorLogLevel)
            ui.messageBox(f"An error occurred during post processing: {e}", "Error!",
                          adsk.core.MessageBoxButtonTypes.OKButtonType,
                          adsk.core.MessageBoxIconTypes.CriticalIconType)
        finally:
            if temp is None and program is not None and saved_file_name is not None:
                program.SetFileName(saved_file_name)
                program.SetOutputFolder(saved_folder)
            Settings.Set(Settings.OPERATIONS_GROUPING, saved_grouping)
            Settings.Set(Settings.CLEAR_FOLDER, saved_clear)
            if temp is not None:
                Settings(Settings.NC_PROGRAM, saved_nc_program)
                auto_program.delete_program(temp)
            Settings.Save(doc.attributes)
