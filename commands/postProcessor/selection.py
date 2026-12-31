"""
Turns what is selected in the CAM browser into what gets posted, and
describes it. Nothing in here imports ``adsk`` so it can be unit tested.
"""
from __future__ import annotations

from html import escape
from typing import Iterable

_SETUP = "adsk::cam::Setup"
_OPERATION = "adsk::cam::Operation"
_CONTAINERS = ("adsk::cam::CAMFolder", "adsk::cam::CAMPattern")


class Selection:
    """Whole setups, plus the ids of individually picked operations."""

    def __init__(self, entities: Iterable = ()):
        self.entities: list = []       # the CAM items that count, as picked
        self.setups: list = []
        self.operations: dict = {}     # operationId -> name
        for entity in entities or ():
            kind = getattr(entity, "objectType", "")
            if kind == _SETUP:
                self.setups.append(entity)
            elif kind == _OPERATION:
                self.operations[entity.operationId] = entity.name
            elif kind in _CONTAINERS:
                for operation in entity.allOperations:
                    self.operations[operation.operationId] = operation.name
            else:
                continue
            self.entities.append(entity)

    def __bool__(self) -> bool:
        return bool(self.entities)


def _live(operations) -> list:
    return [operation for operation in operations if not operation.isSuppressed]


def _tool_number(operation):
    try:
        return operation.tool.parameters.itemByName("tool_number").value.value
    except Exception:
        return None  # e.g. a manual NC step


def default_name(setups, program_name: str) -> str:
    """File name to suggest. Part of a setup never gets the setup's own name,
    so a snippet isn't aimed at the full program's file."""
    picked = [(setup, _live(setup.operations), _live(setup.allOperations)) for setup in setups]
    count = sum(len(chosen) for _, chosen, _ in picked)
    whole = all(len(chosen) == len(every) for _, chosen, every in picked)
    if len(picked) == 1:
        setup, chosen, _ = picked[0]
        if whole:
            return setup.name
        if count == 1:
            return chosen[0].name
        return f"{setup.name} - {count} ops"
    return program_name if whole else f"{program_name} - {count} ops"


def skipped_names(selection: Selection, setups) -> list[str]:
    """Picked operations that won't be posted (suppressed, or setup in error)."""
    posted = {operation.operationId for setup in setups for operation in _live(setup.operations)}
    return [name for key, name in selection.operations.items() if key not in posted]


def listed_operations(setups) -> dict:
    """{operationId: index of its setup} of everything that will be posted."""
    return {operation.operationId: setup.index for setup in setups for operation in _live(setup.operations)}


def describe(setups, skipped: Iterable[str], translate=lambda text: text) -> tuple[str, int]:
    """(HTML list of what will be posted in posting order, number of lines)."""
    picked = [(setup, _live(setup.operations), _live(setup.allOperations)) for setup in setups]
    count = sum(len(chosen) for _, chosen, _ in picked)
    if len(picked) == 1:
        setup, _, every = picked[0]
        text = "<b>{count} of {total} operations</b> from {setup}" if count < len(every) \
            else "<b>All {total} operations</b> from {setup}"
        lines = [translate(text).format(count=count, total=len(every), setup=escape(setup.name))]
    else:
        lines = [translate("<b>{count} operations</b> from {setups} setups").format(count=count, setups=len(picked))]
    for setup, chosen, _ in picked:
        if len(picked) > 1:
            lines.append(f"<b>{escape(setup.name)}</b>")
        for operation in chosen:
            number = _tool_number(operation)
            tool = f"T{number}" if number is not None else "-"
            lines.append(f"{tool}&nbsp;&nbsp;{escape(operation.name)}")
    skipped = list(skipped)
    if skipped:
        lines.append(translate("<b>Not posted</b> (suppressed or in error): {names}").format(
            names=escape(", ".join(skipped))))
    return "<br>".join(lines), len(lines)
