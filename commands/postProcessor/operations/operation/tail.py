import re
from typing import TextIO

from ...file_modes import FileModes
from ...gcode_helpers import filter_merged_source_line, format_comment, strip_inline_comments

_COOLANT_ON_RE = re.compile(r"M\s*0*[78](?![0-9.])", re.IGNORECASE)
_COOLANT_OFF_RE = re.compile(r"M\s*0*9(?![0-9.])", re.IGNORECASE)

class OperationTail():
    def coolantAfterBody(self, isOn: bool) -> bool:
        """Is coolant on after this operation's body, without its ending?"""
        for line in self._codeLines(0, self._tailStartLine):
            if _COOLANT_ON_RE.search(line):
                isOn = True
            elif _COOLANT_OFF_RE.search(line):
                isOn = False
        return isOn

    @property
    def endsCoolant(self) -> bool:
        return self._tailStartLine != -1 and any(
            _COOLANT_OFF_RE.search(line) for line in self._codeLines(self._tailStartLine, -1))

    def _codeLines(self, firstRow: int, endRow: int):
        with self._tempFilePath.open(FileModes.READ, encoding="utf-8", errors="replace") as operationFile:
            for row, line in enumerate(operationFile):
                if row == endRow:
                    return
                if row >= firstRow:
                    yield strip_inline_comments(line)

    def WriteTail(self, fileHandler: TextIO):

        with self._tempFilePath.open(FileModes.READ, encoding="utf-8", errors="replace") as operationFile:
            # Without a tail there's nothing to write (row >= -1 would copy the whole file).
            line = operationFile.readline() if self._tailStartLine != -1 else ""
            row = 0
            while len(line) != 0:
                if row == self._tailStartLine: # Add an extra line marking where this operation tail starts
                    if(self._allowBlankLines):
                        fileHandler.write("\n") # ensure blank line before operation tail
                    self._lineNumber = self._writeLine(fileHandler, format_comment(self.name), self._lineNumber)
                if row >= self._tailStartLine:
                    filtered = filter_merged_source_line(line)
                    if filtered is not None:
                        self._lineNumber = self._write(fileHandler, filtered, self._lineNumber)
                line = operationFile.readline()
                row += 1
        # For numeric file names
        from ...programs import Programs
        from ...settings.settings import Settings

        if Settings(Settings.NUMERIC_NAME) and Programs.Current.fileName.isnumeric():
            Programs.Current.SetFileName(str(int(Programs.Current.fileName) + 1).rjust(Settings(Settings.FILE_SEQUENCE_DIGITS), '0'))
    #endregion