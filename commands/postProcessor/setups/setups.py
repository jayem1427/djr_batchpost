from __future__ import annotations
from pathlib import Path
from typing import List, Iterator

import adsk.cam
from ..settings.settings import Settings
from ..strings import Strings
from .. import runtime_options

from ....lib.fusionAddInUtils.general_utils import Utils, classproperty

from .setup.setup import Setup

from .body import SetupsBody
from .header import SetupsHeader
from .tail import SetupsTail

class _SetupsMeta(type):
    def __iter__(cls) -> Iterator[Setup]:
        """Iterate over stored setups.

        Typing hint ensures `for s in Setups:` is treated as `Setup` by
        type checkers (mypy/pyright).
        """
        return iter(cls._items)
    
class Setups(SetupsHeader, SetupsBody, SetupsTail, metaclass=_SetupsMeta):
    
    _items: List[Setup] = []
    _headerGenerated: bool = False
    _fileExtension: str = '.'
    _path: Path = None
    _fileName: str = None
    _lineNumber: int = 0

    @classmethod
    def SetLineNumber(cls, lineNumber: int) -> None:
        cls._lineNumber = lineNumber

    @classmethod
    def Load(cls, setups: adsk.cam.Setups) -> None:
        noneSelected = not any(setup.isSelected for setup in setups)
        cls._items: List[Setup] = [Setup(setup, index, noneSelected) for index, setup in enumerate(setups)]

    @classmethod
    def SelectOnly(cls, fusionSetups, operationIds=()) -> int:
        """Select exactly these Fusion setups, plus only the given operations
        of any other setup. Returns how many setups matched."""
        operationIds = set(operationIds)
        wanted = list(fusionSetups)
        count = 0
        for setup in cls._items:
            hit = False
            for other in wanted:
                try:
                    hit = setup._setup == other
                except Exception:
                    hit = False
                if hit:
                    break
            picked = None if hit else {o.operationId for o in setup.allOperations} & operationIds
            setup.SetOperationFilter(picked)
            hit = hit or bool(picked)
            setup.Select(hit)
            setup.SetRequested(hit)
            count += 1 if hit else 0
        return count

    @classmethod
    def Choice(cls) -> list:
        """What is chosen now, to put back with ``Restore`` after a reload."""
        return [(setup._setup, setup.isSelected, setup.isRequested, setup.operationFilter) for setup in cls._items]

    @classmethod
    def Restore(cls, choice: list) -> bool:
        """Choose exactly what ``choice`` holds. False if the document's
        setups are no longer the same ones."""
        if len(choice) != len(cls._items) or any(
                setup._setup != saved[0] for setup, saved in zip(cls._items, choice)):
            return False
        for setup, (_, selected, requested, operationIds) in zip(cls._items, choice):
            setup.Select(selected)
            setup.SetRequested(requested)
            setup.SetOperationFilter(operationIds)
        return True

    @classmethod
    def RefreshState(cls) -> None:
        """Re-read which setups have errors (generation can change that)."""
        for setup in cls._items:
            setup.RefreshState()

    @classmethod
    def excluded(cls) -> list:
        """(name, reason) of setups that will be left out although the user
        would expect them: asked for ones that are errored or suppressed, and,
        when nothing was asked for, errored ones."""
        asked = any(setup.isRequested for setup in cls._items)
        out = []
        for setup in cls._items:
            if asked and not setup.isRequested:
                continue
            if setup.hasError:
                out.append((setup.name, "has an error"))
            elif setup.isSuppressed and asked:
                out.append((setup.name, "is suppressed"))
        return out

    @classmethod
    def Parse(cls, tmpPath: Path) -> None:
        for setup in cls.selected:
            setup.Parse(tmpPath)
        return
    
    @classmethod
    def CheckAAxis(cls) -> None:
        """
        A posted A0 is only a leftover (and dropped) when no operation turns A.
        Otherwise it returns A after an indexed operation and must be kept,
        which can't be mixed with rotating A between setups here.
        """
        runtime_options.post_moves_a = any(
            operation._movesA for setup in cls.selected for operation in setup._operations or [])
        if runtime_options.post_moves_a and Settings(Settings.ROTATE_A_AXIS):
            raise RuntimeError(Strings(
                "The post already moves the A-axis in these operations. Turn off \"Rotate A-Axis between setups\" "
                "and post again. Nothing was written."))

    @classmethod
    def getWCSAlignmentIssues(cls) -> tuple[bool, list[str], list[str]]:
        misalignedOrigin = []
        misalignedXAxis = []
        first = None
        for setup in cls.selected:
            if first is None:
                first = setup
            else:
                if not first.origin.isEqualTo(setup.origin):
                    misalignedOrigin.append(setup.name)
                if not first.xNormal.isParallelTo(setup.xNormal):
                    misalignedXAxis.append(setup.name)
        return (len(misalignedOrigin) + len(misalignedXAxis) == 0, misalignedOrigin, misalignedXAxis)

    @classmethod
    def AAxisRotationRequired(cls) -> tuple[bool, list[tuple[str, float]]]:
        needsRotation = []
        first = None
        for setup in cls.selected:
            if first is None:
                first = setup
            else:
                signed_angle = round(first.GetRotationAroundXAxisRelativeToDeg(setup), 3)
                if signed_angle != 0:
                    needsRotation.append((setup.name, signed_angle))
                    Utils.log(f"Setups: WCS needs rotation: {signed_angle} degrees difference.")
        return (len(needsRotation) != 0, needsRotation)

    @classmethod
    def RenameAll(cls, find, replace, isRegex) -> None:
        for setup in cls._items:
            setup.Rename(find, replace, isRegex)

    @classproperty
    def selected(cls) -> List[Setup]:
        return [setup for setup in cls._items if setup.isSelected and not setup.isSuppressed and not setup.hasError]
    
    @classproperty
    def hasSelected(cls) -> bool:
        return any(setup.isSelected and not setup.isSuppressed for setup in cls._items)

    @classproperty
    def hasOperationWithTail(cls) -> bool:
        return any(setup.hasOperationWithTail and not setup.isSuppressed for setup in cls._items)

    @classproperty
    def Count(cls) -> int:
        return len(cls.selected)
    
    @classmethod
    def PlanOutputs(cls, root: Path, base_name: str, extension: str) -> None:
        """
        Decide every output file of this run once, under ``root``: folders per
        setup, and a name per setup or operation that header, body and tail all
        use. No two files share a path (compared case-insensitively).
        """
        grouping = Settings(Settings.OPERATIONS_GROUPING)
        groupings = Settings.OperationsGroupings
        numeric = bool(Settings(Settings.NUMERIC_NAME)) and base_name.isdecimal()
        single = grouping == groupings.SINGLE_FILE
        folder = root if single or Settings(Settings.FLAT_FILE_STRUCTURE) or numeric else root / base_name
        digits = max(Settings(Settings.FILE_SEQUENCE_DIGITS), len(base_name))
        sequence = Settings(Settings.FILE_SEQUENCE)
        used: set = set()
        number = int(base_name) if numeric else 0

        def numbered(index: int, name: str) -> str:
            if not sequence:
                return name
            return f"{str(index + 1).rjust(Settings(Settings.FILE_SEQUENCE_DIGITS), '0')}_{name}"

        def claim(where: Path, stem: str) -> str:
            candidate, n = stem, 1
            while str(where / f"{candidate}{extension}").casefold() in used:
                n += 1
                candidate = f"{stem}_{n}"
            used.add(str(where / f"{candidate}{extension}").casefold())
            return candidate

        def next_number(where: Path) -> str:
            nonlocal number
            name = claim(where, str(number).rjust(digits, '0'))
            number += 1
            return name

        for setup in cls.selected:
            where = folder
            if not (Settings(Settings.FLAT_FILE_STRUCTURE) or Settings(Settings.NUMERIC_NAME)
                    or grouping in (groupings.SINGLE_FILE, groupings.SETUP)):
                where = folder / numbered(setup.index, Utils.sanitizeFilename(setup.name, preserveExtension=False))
            setup.SetFileExtension(extension)
            setup.SetOutputPath(where)
            operations = setup._operations
            if len(operations) == 0:
                continue
            setup_name = numbered(setup.index, Utils.sanitizeFilename(setup.name, preserveExtension=False))

            if single or grouping == groupings.SETUP:
                if single:
                    name = base_name
                else:
                    name = next_number(where) if numeric else claim(where, setup_name)
                operations.PlanFileName(name)
                for operation in operations:
                    operation.SetFileName(name)
                continue

            tools: dict = {}
            for operation in operations:
                tools[operation.toolId] = count = tools.get(operation.toolId, 0) + 1
                if numeric:
                    operation.SetFileName(next_number(where))
                    continue
                if grouping == groupings.SETUP_AND_TOOL:
                    tool = f"T{operation.toolId}{'_' + str(count) if count > 1 else ''}"
                    stem = f"{setup_name}_{numbered(operation.index, tool)}"
                else:
                    stem = numbered(operation.index, operation.name)
                operation.SetFileName(claim(where, Utils.sanitizeFilename(stem, preserveExtension=False)))

    @classmethod
    def CheckProgramEnds(cls) -> None:
        """Refuse a merge that would end the program before its last operation."""
        files: dict = {}
        for setup in cls.selected:
            for operation in setup._operations or []:
                if operation.hasBody:
                    files.setdefault((setup._operations._path, operation.fileName), []).append(operation)
        for operations in files.values():
            for operation in operations[:-1]:
                if operation._programEndInBody:
                    raise RuntimeError(Strings(
                        "Operation {name} has a program end (M2 or M30) that would end the merged file early. "
                        "Check \"End codes\" (M5, M9, M30, plus M2 if your post writes it). Nothing was written."
                    ).format(name=operation.name))

    @classproperty
    def tools(cls) -> list[adsk.cam.Tool]:
        tools = list[adsk.cam.Tool]()
        for setup in cls.selected:
            tools.extend(setup.tools)
        return tools
    
    @classmethod
    def RenameSetups(cls, find: str, replace: str, isRegex: bool, onlySelected: bool) -> None:
        setupsToRename = cls.selected if onlySelected else cls._items
        for setup in setupsToRename:
            setup.Rename(find, replace, isRegex)