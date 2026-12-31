"""
How many link moves restore-rapids finds, per output file and for the whole
run. It only reads the posted temp files and sets header comments. A failure
is logged and the count left out; it never stops or changes a post.
"""
from __future__ import annotations

from typing import Optional

import adsk.core

from . import runtime_options
from .settings.settings import Settings
from ...lib.fusionAddInUtils.general_utils import Utils


def header_note(restore: bool, links: Optional[int]) -> str:
    """The header comment, without parentheses. ``links`` is None when unknown."""
    note = f"Restore rapid moves: {'ON' if restore else 'OFF'}"
    if links is None or (links == 0 and not restore):
        return note
    noun = "link" if links == 1 else "links"
    return f"{note}, {links} {noun} {'restored' if restore else 'at cutting feed'}"


def _operations_per_file(setups) -> list:
    """The operations that end up in each output file, one list per file."""
    grouping = Settings(Settings.OPERATIONS_GROUPING)
    per_setup = [list(setup._operations) for setup in setups if setup._operations is not None]
    everything = [operation for operations in per_setup for operation in operations]
    if grouping == Settings.OperationsGroupings.SINGLE_FILE:
        return [everything]
    if grouping == Settings.OperationsGroupings.SETUP:
        return per_setup
    return [[operation] for operation in everything]


def _count(operation) -> Optional[int]:
    try:
        links, others = operation.CountRapids()
        Utils.log(f"RapidReport: {operation.name}: {links} link(s), {others} entry/exit(s)")
        return links
    except Exception as error:
        Utils.log(f"RapidReport: could not count rapid moves: {error}", adsk.core.LogLevels.WarningLogLevel)
        return None


def _total(counts: list) -> Optional[int]:
    return None if None in counts else sum(counts)


def prepare(setups) -> Optional[int]:
    """
    Give every file its header comment. Returns the number of link moves left
    at cutting feed: 0 when restoring is on, None when unknown.
    """
    try:
        restore = runtime_options.restore_rapid_moves
        files = [[(operation, _count(operation)) for operation in operations]
                 for operations in _operations_per_file(setups)]
        for entries in files:
            note = header_note(restore, _total([count for _, count in entries]))
            for operation, _ in entries:
                operation.SetHeaderNote(note)
        if restore:
            return 0
        return _total([count for entries in files for _, count in entries])
    except Exception as error:
        Utils.log(f"RapidReport: {error}", adsk.core.LogLevels.WarningLogLevel)
        return None
