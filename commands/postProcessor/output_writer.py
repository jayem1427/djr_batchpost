"""
Moves a finished run's files from the staging folder to the output folder,
all or nothing, and decides which folders may be cleared. Nothing in here
imports ``adsk``.
"""
from __future__ import annotations

import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Optional, Sequence

from ...lib.fusionAddInUtils.general_utils import Utils

_ADDIN_DIR = Path(__file__).resolve().parents[2]


class RunCancelled(Exception):
    """The user said no; nothing was changed."""


def _norm(path) -> str:
    return os.path.normcase(os.path.realpath(str(path)))


def safe_base_name(name: str) -> str:
    """The NC Program's file name, cleaned only if it couldn't be one file
    name (separators, dots only, Windows-forbidden or reserved)."""
    name = name or "program"
    reserved = re.match(r"(?i)^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])\s*(\.|$)", name)
    if reserved or re.search(r'[\x00-\x1f<>:"/\\|?*]', name) or name.strip(" .") == "":
        return Utils.sanitizeFilename(name, preserveExtension=False)
    return name


def clear_refusal(folder) -> Optional[str]:
    """Why ``folder`` must never be cleared, or None if it may be."""
    if not Path(folder).is_absolute():
        return "it is not a full path"
    resolved = Path(os.path.realpath(str(folder)))
    target = _norm(resolved)
    if resolved.parent == resolved:
        return "it is the root of a drive"
    home = Path(os.path.realpath(str(Path.home())))
    if target == _norm(home) or target in {_norm(p) for p in home.parents}:
        return "it is your home folder or a folder above it"
    for base in (home, home / "OneDrive"):
        for name in ("Desktop", "Documents", "Downloads"):
            if target == _norm(base / name):
                return f"it is your {name} folder"
    if target == _norm(home / "OneDrive"):
        return "it is your OneDrive folder"
    if target == _norm(_ADDIN_DIR) or target in {_norm(p) for p in _ADDIN_DIR.parents}:
        return "it contains this add-in"
    return None


def commit(pairs: Sequence[tuple], destination: Path, clear: bool = False) -> list:
    """
    Move each ``(staged, final)`` pair into place. With ``clear``, everything
    else in ``destination`` is removed, but only once every file is in place.
    On any failure the destination is put back as it was and the error raised.
    """
    token = uuid.uuid4().hex[:8]
    trash: Optional[Path] = None
    trashed: list = []
    made_dirs: list = []
    temps: list = []
    backups: dict = {}
    moved: list = []

    def make_dirs(folder: Path) -> None:
        missing = []
        while not folder.exists():
            missing.append(folder)
            folder = folder.parent
        for part in reversed(missing):
            part.mkdir()
            made_dirs.append(part)

    try:
        if clear and destination.is_dir():
            children = list(destination.iterdir())
            if children:
                trash = destination / f".djr_old_{token}"
                trash.mkdir()
                for child in children:
                    try:
                        os.rename(child, trash / child.name)
                    except OSError as exc:
                        raise PermissionError(f"Could not clear output folder item: {child}") from exc
                    trashed.append(child)

        # Copy everything next to its target first (works across drives, and
        # disk-full or permission errors show up before anything is replaced).
        for staged, final in pairs:
            if final.is_dir():
                raise IsADirectoryError(f"A folder is in the way of the output file: {final}")
            make_dirs(final.parent)
            temp = final.with_name(f"{final.name}.{token}.tmp")
            temps.append((temp, final))
            shutil.copyfile(staged, temp)

        for temp, final in temps:
            if final.exists():
                backup = final.with_name(f"{final.name}.{token}.bak")
                backups[final] = backup
                shutil.copy2(final, backup)
            os.replace(temp, final)
            moved.append(final)
    except BaseException:
        _roll_back(temps, moved, backups, made_dirs, trash, trashed)
        raise

    for backup in backups.values():
        _remove(backup)
    if trash is not None:
        shutil.rmtree(trash, ignore_errors=True)
        if trash.exists():
            Utils.log(f"OutputWriter: could not delete everything in {trash}")
    return [final for _, final in pairs]


def _remove(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _roll_back(temps, moved, backups, made_dirs, trash, trashed) -> None:
    for final in moved:
        backup = backups.pop(final, None)
        if backup is None:
            _remove(final)
            continue
        try:
            os.replace(backup, final)
        except OSError:  # keep the backup: it is the only copy of the old file
            Utils.log(f"OutputWriter: the previous {final} is saved as {backup}")
    for backup in backups.values():  # their targets were never replaced
        _remove(backup)
    for temp, _ in temps:
        _remove(temp)
    for folder in reversed(made_dirs):
        try:
            folder.rmdir()
        except OSError:
            pass
    if trash is None:
        return
    for child in trashed:
        try:
            os.rename(trash / child.name, child)
        except OSError:
            Utils.log(f"OutputWriter: {child} is saved in {trash}")
    try:
        trash.rmdir()
    except OSError:
        pass
