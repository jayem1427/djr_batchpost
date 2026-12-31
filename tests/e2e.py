"""
Run the real add-in modules against tools/fusion_sim's fake Fusion inside a
pytest test. The package is imported as ``djr_e2e`` with the fake ``adsk``
installed, and everything is removed again afterwards so the stub-based unit
tests are unaffected.
"""
from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "fusion_sim"))
import fake_fusion  # noqa: E402

PKG = "djr_e2e"
_ADSK = ("adsk", "adsk.core", "adsk.cam")


class Env:
    def __init__(self, tmp_path: Path):
        self.tmp = tmp_path
        self.posts: list = []
        self.F = fake_fusion.install(self.posts)
        self.core = self.F.core
        pkg = types.ModuleType(PKG)
        pkg.__path__ = [str(ROOT)]
        pkg.__file__ = str(ROOT / "__init__.py")
        sys.modules[PKG] = pkg
        self.Settings = self.mod("settings.settings").Settings
        self.Settings._path = str(tmp_path / "defaults.settings")
        self.mod("post_memory")._FILE = tmp_path / "remembered_post.json"
        self.Programs = self.mod("programs").Programs
        self.Setups = self.mod("setups.setups").Setups
        self.runner = self.mod("post_runner")
        self.G = self.Settings.OperationsGroupings
        self.app = self.F.Application.get()
        self.ui = self.app.userInterface
        self.out = tmp_path / "out"
        self.out.mkdir()
        self.Yes = self.core.DialogResults.DialogYes
        self.No = self.core.DialogResults.DialogNo
        self.OK = self.core.DialogResults.DialogOK
        self.Cancel = self.core.DialogResults.DialogCancel

    def mod(self, name: str):
        return importlib.import_module(f"{PKG}.commands.postProcessor.{name}")

    def tool(self, number=1, description="flat"):
        return self.F.Tool(number, description)

    def op(self, name, tool=None, **attrs):
        op = self.F.Op(name, tool or self.tool())
        for key, value in attrs.items():
            setattr(op, key, value)
        return op

    def setup(self, name, ops, **attrs):
        setup = self.F.Setup(name, ops)
        for key, value in attrs.items():
            setattr(setup, key, value)
        return setup

    def document(self, setups, file_name="1001", settings=None, out=None):
        self.program = self.F.NCProgram("Prog", out or self.out, file_name)
        self.cam = self.F.CAMProduct([self.program], setups)
        self.doc = self.F.Document(self.cam)
        self.app.activeDocument = self.doc
        self.Settings._default = None
        self.Settings.Load(self.doc.attributes)
        for key, value in (settings or {}).items():
            self.Settings.Set(key, value)
        self.Programs.Load(self.cam)
        return self.program

    def post(self, setups=None, *, answers=(), **kwargs):
        """Run the shared posting flow. Returns (written files, exception)."""
        if setups is not None:
            self.document(setups, **kwargs)
        self.ui.messages.clear()
        self.ui.answers = list(answers)
        try:
            # What both Post buttons do.
            if not self.runner.confirm_setups(self.ui):
                return None, None
            return self.runner.run_with_overwrite_prompt(self.ui), None
        except Exception as exc:
            return None, exc

    def files(self, folder=None) -> dict:
        folder = folder or self.out
        return {p.relative_to(folder).as_posix(): p.read_bytes()
                for p in sorted(folder.rglob("*")) if p.is_file()}

    @property
    def prompts(self):
        return [text for _, text, _ in self.ui.messages]


@pytest.fixture
def env(tmp_path):
    saved = {name: sys.modules.get(name) for name in _ADSK}
    try:
        yield Env(tmp_path)
    finally:
        for name in [n for n in sys.modules if n == PKG or n.startswith(PKG + ".")]:
            del sys.modules[name]
        for name, module in saved.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module
