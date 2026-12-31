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
            tail: Operation = self._operationWithTail
            tail.SetLineNumber(self._lineNumber)
            # The endings of the earlier operations were dropped, and with them
            # their M9. The last one may have none (a dry or probing operation).
            if not tail.endsCoolant and self._coolantLeftOn():
                tail.SetLineNumber(tail._writeLine(fileHandler, "M9", self._lineNumber))
            tail.WriteTail(fileHandler)

    def _coolantLeftOn(self) -> bool:
        isOn = False
        for operation in self._operationsInFile():
            isOn = operation.coolantAfterBody(isOn)
        return isOn

    def _operationsInFile(self) -> list:
        from ..settings.settings import Settings
        from ..setups.setups import Setups

        if Settings(Settings.OPERATIONS_GROUPING) != Settings.OperationsGroupings.SINGLE_FILE:
            return list(self)
        return [operation for setup in Setups.selected for operation in setup._operations or []]

    def WriteTail(self):
        # SETUP_AND_TOOL, PER_OPERATION
        if self._operationWithTail is None:
            return 

        operation: Operation
        for operation in self:
            pathToOpen: Path = self._path / f"{operation.fileName}{self._fileExtension}"
            with pathToOpen.open(FileModes.APPEND, encoding="utf-8", errors="replace") as fileHandler:
                operation.WriteTail(fileHandler)
