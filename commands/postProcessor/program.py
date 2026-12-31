from __future__ import annotations
import tempfile
import adsk
import adsk.cam
from pathlib import Path

from .strings import Strings
from .attributes import Attributes
from .setups.setups import Setups
from .settings.settings import Settings
from .parameters import Parameters
from . import rapid_report, run_report
from .output_writer import RunCancelled, clear_refusal, commit, safe_base_name

class Program():
    def __init__(self, program: adsk.cam.NCProgram):
        self._program: adsk.cam.NCProgram = program
        self._outputFolder: Path = None
        self._attributes: Attributes = Attributes(program.attributes)
        self._parameters: Parameters = Parameters(program.parameters)

    @property
    def name(self):
        """Returns the name of the NCProgram."""
        return self._program.name
    
    @property
    def hasError(self):
        """Returns whether the NCProgram has an error."""
        return self._program.hasError
    
    @property
    def isSelected(self):
        """Returns whether the NCProgram is selected."""
        return self._program.isSelected

    @property
    def isEmpty(self):
        """Returns whether the NCProgram is empty (has no operations)."""
        return len(self._program.operations) == 0
    
    @property
    def isSuppressed(self):
        """Returns whether the NCProgram is suppressed."""
        return self._program.isSuppressed
    
    @property
    def hasWarning(self):
        """Returns whether the NCProgram has a warning."""
        return self._program.hasWarning
    
    @property
    def warning(self):
        """Returns the warnings of the NCProgram."""
        return self._program.warning

    @property
    def Parameters(self):
        return self._parameters
    
    @property
    def attributes(self):
        return self._attributes
    
    @property
    def hasMachine(self):
        """Returns whether the NCProgram has a machine."""
        return self._program.machine is not None

    @property
    def canProcess(self) -> bool:
        """Returns whether the NCProgram has the minimum configuration to post."""
        return self.hasPostProcessor

    @property
    def machineName(self) -> str:
        """Returns the machine of the NCProgram."""
        return self._program.machine.model if self.hasMachine else Strings("<no machine selected>")

    @property
    def machineHasATC(self):
        """Returns whether the machine of the NCProgram has an ATC."""
        return self._program.machine.elements.itemById('tooling','default').isToolChangerAutomatic if self.hasMachine else False
    
    @property
    def machineToolSlots(self):
        """Returns the number of ATC slots of the machine of the NCProgram."""
        return self._program.machine.elements.itemById('tooling','default').maxToolCount if self.machineHasATC else 1

    @property
    def machineATCSlots(self) -> int:
        """Returns the number of ATC slots (alias of machineToolSlots)."""
        return self.machineToolSlots

    @property
    def machineHasAAxis(self):
        """Returns whether the machine has A axis."""
        return self._program.machine.elements.defaultItemByType('controller').axisConfigurations.itemById('U') is not None \
            if self._program.machine is not None \
            else False
    
    @property
    def hasPostProcessor(self):
        """Returns whether the NCProgram has a post processor."""
        return self._program.postConfiguration is not None

    @property
    def postProcessorDescription(self):
        """Returns the post processor of the current NCProgram."""
        return self._program.postConfiguration.description if self.hasPostProcessor else Strings("<no post processor selected>")
    
    @property
    def postFileName(self) -> str:
        """The post's file name (linuxcnc.cps), or its description if unknown."""
        from .post_memory import file_name_from_url
        return file_name_from_url(self.Parameters.Get(Parameters.POST)) or self.postProcessorDescription

    @property
    def fileName(self):
        """Returns the file name of the NCProgram."""
        return self.Parameters.Get(Parameters.FILE_NAME)

    def SetFileName(self, fileName: str):
        """Sets the file name of the NCProgram."""
        self.Parameters.Set(Parameters.FILE_NAME, fileName)

    @property
    def fileExtension(self):
        """Returns the file extension of the NCProgram, with a leading dot."""
        from .gcode_helpers import normalize_nc_extension

        param_ext = self.Parameters.Get(Parameters.EXTENSION)
        if param_ext:
            return normalize_nc_extension(param_ext)
        cfg = self._program.postConfiguration
        if cfg is not None and getattr(cfg, "extension", None):
            return normalize_nc_extension(cfg.extension)
        return ".nc"

    def CheckOutputSettings(self):
        """Refuse, before anything is posted, settings that would go wrong."""
        grouping = Settings(Settings.OPERATIONS_GROUPING)
        if Settings(Settings.NUMERIC_NAME) and grouping != Settings.OperationsGroupings.SINGLE_FILE \
                and not str(self.fileName or "").isdecimal():
            raise ValueError(Strings("\"Name must be numeric\" is on, but the file name '{name}' is not a number. Nothing was posted.").format(name=self.fileName))
        folder = self.GetOutputFolder()
        if folder.exists() and not folder.is_dir():
            raise NotADirectoryError(f"Output path exists but is not a folder: {folder}")
        if Settings(Settings.CLEAR_FOLDER) and folder.exists():
            reason = clear_refusal(folder)
            if reason is not None:
                raise ValueError(Strings("Refusing to clear the output folder<br>{folder}<br>because {reason}. Nothing was posted or deleted. Choose another folder or turn off \"Clear output folder\".").format(folder=str(folder), reason=Strings(reason)))

    def Process(self, tmpPath: Path):
        """Generate the initial G-code files from the Fusion NCProgram using the Post Processor 
            and gather information for generation of final files."""
        self.CheckOutputSettings()

        outputFolder = self.GetOutputFolder()
        fileName = self.fileName
        name = self.Parameters.Get(Parameters.NAME)
        openInEditor = self.Parameters.Get(Parameters.OPEN_IN_EDITOR)
        # PostProcess() points the NC Program at one operation group at a
        # time; put the user's operation list back afterwards.
        originalOperations = list(self._program.operations)

        try:
            Setups.Parse(tmpPath)
            Setups.CheckAAxis()
        finally:
            try:
                self._program.operations = originalOperations
            except Exception:
                pass
            self.SetOutputFolder(outputFolder)
            self.Parameters.Set(Parameters.FILE_NAME, fileName)
            self.Parameters.Set(Parameters.NAME, name)
            if openInEditor is not None:
                self.Parameters.Set(Parameters.OPEN_IN_EDITOR, openInEditor)

    def Generate(self, confirm_overwrite=None, confirm_clear=None):
        """
        Generate the final G-code files from the results of the post processing.

        Everything is built in a temporary folder first and moved into the
        output folder only when all of it was written and accepted.
        ``confirm_overwrite(paths)`` and ``confirm_clear(folder, count)`` ask
        the user; a No raises RunCancelled and nothing changes.
        """
        initialPath = self.GetOutputFolder()
        initialFileName = self.fileName
        programName = self.Parameters.Get(Parameters.NAME)

        committed = False
        try:
            self.CheckOutputSettings()
            with tempfile.TemporaryDirectory() as staging:
                staging = Path(staging)
                run_report.reset()
                Setups.PlanOutputs(staging, safe_base_name(initialFileName), self.fileExtension)
                Setups.CheckProgramEnds()

                linksAtFeed = rapid_report.prepare(Setups.selected)

                Setups.SetLineNumber(0)
                Setups.WriteHeader()
                Setups.WriteBody()
                Setups.WriteTail()

                written = run_report.written()
                written += sorted(p for p in staging.rglob('*') if p.is_file() and p not in written)
                run_report.reset()
                pairs = [(p, initialPath / p.relative_to(staging))
                         for p in written if p.is_file() and p.stat().st_size > 0]
                if not pairs:
                    raise RuntimeError(Strings("Nothing was written: the posted output was empty (are all operations suppressed?). Existing files are unchanged."))

                clear = bool(Settings(Settings.CLEAR_FOLDER)) and initialPath.is_dir()
                if clear:
                    count = sum(1 for _ in initialPath.iterdir())
                    if count and (confirm_clear is None or not confirm_clear(initialPath, count)):
                        raise RunCancelled()
                else:
                    existing = [final for _, final in pairs if final.exists()]
                    if existing and not Settings(Settings.OVERWRITE_FILES):
                        if confirm_overwrite is None:
                            raise FileExistsError(f"File {existing[0]} already exists and overwrite is not allowed.")
                        if not confirm_overwrite(existing):
                            raise RunCancelled()

                for final in commit(pairs, initialPath, clear):
                    run_report.record(final)
                run_report.set_links_at_feed(linksAtFeed)
                committed = True
        finally:
            if not committed:
                run_report.reset()  # staged files are not written files
            self.SetOutputFolder(initialPath)
            self.Parameters.Set(Parameters.FILE_NAME, initialFileName)
            self.Parameters.Set(Parameters.NAME, programName)

    def DisableOpenInEditor(self):
        """Convenience method for disabling "Open in Editor" option"""
        self.Parameters.Set(Parameters.OPEN_IN_EDITOR, False)

    def PostProcess(self, operations):
        if len(operations) == 0:
            return False # Nothing to process
        self._program.operations = operations
        return self._program.postProcess(adsk.cam.NCProgramPostProcessOptions.create())

    def SetOutputFolder(self, folder: Path):
        """Convenience method to set and verify output folder"""
        from .validation_helpers import unc_output_folder_value

        self.Parameters.Set(Parameters.OUTPUT_FOLDER, folder.as_posix())
        result = self.GetOutputFolder()
        if result != folder:
            unc = unc_output_folder_value(folder)
            if unc is not None:
                self.Parameters.Set(Parameters.OUTPUT_FOLDER, unc)
        return None

    def GetOutputFolder(self) -> Path:
        """Convenience method to get output folder"""
        return Path(self.Parameters.Get(Parameters.OUTPUT_FOLDER))
