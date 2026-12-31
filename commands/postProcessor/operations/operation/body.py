import re
from typing import Optional, TextIO

from ... import runtime_options
from ...file_modes import FileModes
from ...gcode_helpers import (
    coalesce_min_distance,
    filter_merged_source_line,
    force_rapid_start_line,
    format_a_axis_rotation_block,
    last_feed_word,
    rapid_end_line,
    format_comment,
    should_inject_synthetic_a_axis,
    strip_inline_comments,
    to_rapid_line,
)
from ...line import Line
from ...settings.settings import Settings
from .rapidsParser import RapidsParser

class OperationBody(Line):
    def _refreshRapidsAnalysis(self):
        """
        Analyze the temp file immediately before writing.

        Fusion may still be flushing when ``_parseFile`` runs, so an earlier
        analysis can be empty even when restore-rapids is enabled. WriteBody
        runs only after every operation has posted, so the file is complete.
        """
        if not runtime_options.restore_rapid_moves:
            self._rapidsAnalysis = {}
            return
        if self._tempFilePath is None or not self._tempFilePath.exists():
            self._rapidsAnalysis = {}
            return
        links, extras = self._findRapids()
        self._rapidsAnalysis = RapidsParser.mergeSegments(links, extras)

    def _findRapids(self) -> tuple[list, list]:
        """Analyzed link segments and entry/exit segments of the temp file."""
        minDist = coalesce_min_distance(runtime_options.rapid_moves_minimum_distance, 20)
        links = RapidsParser.analyze(RapidsParser.parseFile(self._tempFilePath), minDist=minDist)
        # Entries/exits skip the distance rule: they're usually 10-17 mm.
        extras = RapidsParser.parseEntriesAndExits(self._tempFilePath)
        return links, extras

    def CountRapids(self) -> tuple[int, int]:
        """
        (links, entries and exits) that restoring would convert in this
        operation. Only reads the temp file.
        """
        if not self.hasBody:
            return 0, 0
        links, extras = self._findRapids()
        merged = RapidsParser.mergeSegments(links, extras)
        linkStarts = {s[RapidsParser.O_START_LINE] for s in links if s[RapidsParser.KEY_IS_VALID]}
        # WriteBody only rewrites the body lines.
        written = [start for start in merged
                   if start > self._bodyStartLine
                   and (self._tailStartLine == -1 or start <= self._tailStartLine)]
        count = sum(1 for start in written if start in linkStarts)
        return count, len(written) - count

    def WriteBody(self, fileHandler: TextIO, rotationAngle: Optional[float] = None, preserveRotation: Optional[bool] = False):
        self._refreshRapidsAnalysis()
        inject_a_axis = should_inject_synthetic_a_axis(
            has_native_rotation=self._rotationLine != -1,
            rotation_angle=rotationAngle,
        )
        with self._tempFilePath.open(FileModes.READ, encoding="utf-8", errors="replace") as operationFile:
            lines = operationFile.readlines()
        self._inch = any(self._hasWord(line, "G", 20) for line in lines)

        rapidsEnds = 0
        rapidFeed = None  # last F removed inside the current restored rapid
        for row, line in enumerate(lines):
            if self._tailStartLine != -1 and row >= self._tailStartLine:
                break  # WriteTail writes these
            if row < self._bodyStartLine:
                continue
            if row == self._bodyStartLine: # Add an extra line marking where this operation starts
                if self._allowBlankLines:
                    fileHandler.write('\n') # keep blank line before operation start
                self._lineNumber = self._writeLine(fileHandler, format_comment(self.name), self._lineNumber)
                if runtime_options.restore_rapid_moves:
                    self._lineNumber = self._writeLine(
                        fileHandler,
                        format_comment(f"Rapid restore: {len(self._rapidsAnalysis)} segment(s)"),
                        self._lineNumber,
                    )
                # Posts without a 4-axis machine omit G0 A0; insert A here.
                if inject_a_axis and rotationAngle is not None:
                    self._writeRotationBlock(
                        fileHandler,
                        rotationAngle,
                        include_retract=not preserveRotation,
                    )

            if row + 1 in self._rapidsAnalysis: # this line is the start of a rapid move
                rapidFeed = last_feed_word(line)
                self._lineNumber = self._write(fileHandler, force_rapid_start_line(line), self._lineNumber)
                rapidsEnds = self._rapidsAnalysis[row + 1]
            elif rapidsEnds:
                # Traverse/retract words: keep G0 modal, drop F.
                rapidFeed = last_feed_word(line) or rapidFeed
                code = to_rapid_line(line)
                self._lineNumber = self._write(fileHandler, code + "\n" if code else line, self._lineNumber)
            else:
                if not self._matchLine(fileHandler, line, row, rotationAngle, preserveRotation):
                    filtered = filter_merged_source_line(line)
                    if filtered is not None:
                        self._lineNumber = self._write(fileHandler, filtered, self._lineNumber)
                continue

            if row + 1 >= rapidsEnds:
                # Switch back to feed, restoring the feed the original lines set.
                self._lineNumber = self._write(fileHandler, rapid_end_line(rapidFeed), self._lineNumber)
                rapidsEnds, rapidFeed = 0, None

    @staticmethod
    def _hasWord(line: str, letter: str, value: float) -> bool:
        return any(
            found.upper() == letter and float(number) == value
            for found, number in RapidsParser.WORD_RE.findall(strip_inline_comments(line))
        )

    def _matchLine(self, fileHandler: TextIO, line: str, row: int, rotationAngle: Optional[float], preserveRotation: Optional[bool] = False) -> bool:
        """Handle the A0 rotation moves of the post. True when the line is dealt with."""
        if runtime_options.post_moves_a or not (self._hasWord(line, "G", 0) and self._hasWord(line, "A", 0)):
            return False
        # The rotation will always be 0 as the operations are always
        # generated one by one. There is a rotation added at the end making
        # things messy; we don't need it. Only the expected line is considered.
        if row == self._rotationLine and not self._handleRotation(fileHandler, rotationAngle, preserveRotation):
            return False
        # Keep any X, Y or Z move written on the same line.
        code = strip_inline_comments(line.rstrip("\r\n"))
        if any(letter.upper() in "XYZ" for letter, _ in RapidsParser.WORD_RE.findall(code)):
            code = re.sub(r"\s*A\s*[+-]?(?:\d+(?:\.\d*)?|\.\d+)", "", code, flags=re.IGNORECASE).strip()
            self._lineNumber = self._write(fileHandler, code + "\n", self._lineNumber)
        return True

    def _writeRotationBlock(self, fileHandler: TextIO, rotationAngle: float, *, include_retract: bool) -> None:
        for block_line in format_a_axis_rotation_block(
            rotationAngle,
            retract_y=bool(Settings(Settings.SAFE_Y_RETRACTION)),
            y_coordinate=Settings(Settings.Y_RETRACTION_COORDINATE),
            include_retract=include_retract,
            inch=getattr(self, "_inch", False),
        ):
            self._lineNumber = self._writeLine(fileHandler, block_line, self._lineNumber)

    def _handleRotation(self, fileHandler: TextIO, rotationAngle: Optional[float], preserveRotation: Optional[bool] = False) -> bool:
        if preserveRotation: # This is the first setup, so we want it to rotate to 0, so we keep the rotation line as is
            return False
        elif rotationAngle is None: # No rotation provided, ignore the line as it will rotate to 0 which we don't want.
            return True
        else: # Write our own rotation code based on the provided rotation angle
            self._writeRotationBlock(fileHandler, rotationAngle, include_retract=True)
            return True