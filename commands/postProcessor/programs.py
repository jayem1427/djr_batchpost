from __future__ import annotations
import time
from typing import TYPE_CHECKING, ClassVar, Optional

import adsk
import adsk.cam

from .program import Program
from .setups.setups import Setups
from .settings.settings import Settings
from ...lib.fusionAddInUtils.general_utils import classproperty

class _ProgramsMeta(type):
    def __iter__(cls):
        return iter(cls._items)
    def __setattr__(cls, name, value):
        # If the attribute is a classproperty with a registered setter, call it.
        desc = cls.__dict__.get(name)
        if desc is not None and hasattr(desc, 'fset') and callable(getattr(desc, 'fset')):
            desc.fset(cls, value)
            return
        return super().__setattr__(name, value)
    
class Programs(metaclass=_ProgramsMeta):
    _current: Optional[Program] = None
    _items: list[Program] = []
    _cam: adsk.cam.CAM = None
    GENERATION_TIMEOUT = 30 * 60
    if TYPE_CHECKING:
        # Help type checkers/IDE infer the type of Programs.Current (runtime uses @classproperty)
        Current: ClassVar[Optional["Program"]]

    @classmethod
    def Load(cls, cam: adsk.cam.CAM):
        """Loads all NCPrograms from the current document."""
        cls._cam = cam
        cls._items = [Program(program) for program in cam.ncPrograms]

        # Preselect the saved program, or the first usable one with a post
        # processor, so the dialog opens ready to Process instead of
        # making the user pick from a one-item dropdown every time.
        from .quick_post_helpers import pick_default_program
        cls._current = pick_default_program(cls._items, Settings(Settings.NC_PROGRAM))
        if cls._current is not None and Settings(Settings.NC_PROGRAM) != cls._current.name:
            # The dropdown marks the item matching this setting as selected.
            Settings(Settings.NC_PROGRAM, cls._current.name)

        Setups.Load(cam.setups)

    @classproperty
    def Current(cls) -> Optional["Program"]:
        """Returns the current NCProgram."""
        return cls._current
    
    @Current.setter
    def Current(cls, program: Optional["Program"]):
        """Sets the current NCProgram."""
        cls._current = program

    @classmethod
    def CheckAndGenerateToolpath(cls, item):
        """Ensure that the toolpaths of a setup or operation are generated."""
        if not cls._cam.checkToolpath(item):
            genStat = cls._cam.generateToolpath(item)
            deadline = time.monotonic() + cls.GENERATION_TIMEOUT
            while not genStat.isGenerationCompleted:
                if time.monotonic() > deadline:
                    raise TimeoutError(
                        f"Toolpath generation for '{getattr(item, 'name', '?')}' did not finish within "
                        f"{cls.GENERATION_TIMEOUT / 60:.0f} minutes. Nothing was posted; generate the "
                        "toolpaths in Fusion and try again.")
                # Let Fusion process its events, or generation can stall.
                pump = getattr(adsk, "doEvents", None)
                if pump is not None:
                    pump()
                time.sleep(.1)
