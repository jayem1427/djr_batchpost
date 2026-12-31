from pathlib import Path

from ..file_modes import FileModes
from .. import run_report
from .operation.operation import Operation

class OperationsHeader:
    @property
    def hasHeader(self):
        return self._operationWithHeader is not None

    def WriteFirstHeaderStart(self) -> None:
        # SINGLE_FILE, SETUP
        if len(self._operations) != 0:
            pathToOpen: Path = self._path / f"{self._fileName}{self._fileExtension}"

            # Always OVERWRITE on first header as it indcates a new file
            run_report.record(pathToOpen)
            with pathToOpen.open(FileModes.OVERWRITE, encoding="utf-8", errors="replace") as fileHandler:
                self._operations[0].WriteHeaderStart(fileHandler)
                self._lineNumber = self._operations[0].lineNumber

    def WriteToolComments(self) -> None:
        # SINGLE_FILE, SETUP
        if len(self._operations) == 0:
            return

        for operation in self._operations:
            pathToOpen: Path = self._path / f"{self._fileName}{self._fileExtension}"
            with pathToOpen.open(FileModes.APPEND, encoding="utf-8", errors="replace") as fileHandler:
                operation.SetLineNumber(self._lineNumber)
                operation.WriteToolComment(fileHandler)
                self._lineNumber = operation.lineNumber

    def WriteFirstHeaderEnd(self) -> None:
        # SINGLE_FILE, SETUP
        if len(self._operations) != 0:
            pathToOpen: Path = self._path / f"{self._fileName}{self._fileExtension}"
            with pathToOpen.open(FileModes.APPEND, encoding="utf-8", errors="replace") as fileHandler:
                self._operations[0].SetLineNumber(self._lineNumber)
                self._operations[0].WriteHeaderEnd(fileHandler)
                self._lineNumber = self._operations[0].lineNumber

    def WriteHeader(self) -> None:
        # SETUP_AND_TOOL, PER_OPERATION: every file gets a full header and its
        # own line numbering.
        operation: Operation
        for operation in self:
            pathToOpen: Path = self._path / f"{operation.fileName}{self._fileExtension}"
            run_report.record(pathToOpen)
            with pathToOpen.open(FileModes.OVERWRITE, encoding="utf-8", errors="replace") as fileHandler:
                operation.SetLineNumber(0)
                operation.WriteHeaderStart(fileHandler)
                operation.WriteToolComment(fileHandler)
                operation.WriteHeaderEnd(fileHandler)
                self._lineNumber = operation.lineNumber
