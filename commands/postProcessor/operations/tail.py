from pathlib import Path
from ..file_modes import FileModes

from .operation.operation import Operation

class OperationsTail:
    @property
    def hasTail(self):
        return self._operationWithTail is not None

    def WriteFirstTail(self) -> None:
        # SINGLE_FILE, SETUP
        pathToOpen: Path = self._path / f"{self._fileName}{self._fileExtension}"
        with pathToOpen.open(FileModes.APPEND, encoding="utf-8", errors="replace") as fileHandler:
            self._operationWithTail.SetLineNumber(self._lineNumber)
            self._operationWithTail.WriteTail(fileHandler)

    def WriteTail(self):
        # SETUP_AND_TOOL, PER_OPERATION
        if self._operationWithTail is None:
            return 

        operation: Operation
        for operation in self:
            pathToOpen: Path = self._path / f"{operation.fileName}{self._fileExtension}"
            with pathToOpen.open(FileModes.APPEND, encoding="utf-8", errors="replace") as fileHandler:
                operation.WriteTail(fileHandler)
