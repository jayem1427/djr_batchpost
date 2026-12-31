"""Names with < or & must not cut a message box short; local files stay out of the zip."""
from __future__ import annotations

import importlib.util
from pathlib import Path

from tests.e2e import env  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parents[1]


def test_setup_names_are_escaped_in_the_rotation_warning(env):
    tilted = env.F.Matrix([[1, 0, 0], [0, 0, -1], [0, 1, 0]])
    env.document([env.setup("top", [env.op("a")]),
                  env.setup("side <2", [env.op("b")], workCoordinateSystem=tilted)])
    env.ui.answers = [env.Cancel]
    env.runner.confirm_rotated_setups_without_a_axis(env.ui, False)
    assert "side &lt;2" in env.prompts[-1]


def test_zip_leaves_out_the_remembered_post():
    spec = importlib.util.spec_from_file_location("build_release", ROOT / "tools" / "build_release.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    local = ROOT / "commands" / "postProcessor" / "settings" / "remembered_post.json"
    existed = local.exists()
    if not existed:
        local.write_text("{}", encoding="utf-8")
    try:
        assert local not in list(build.iter_files())
    finally:
        if not existed:
            local.unlink()
