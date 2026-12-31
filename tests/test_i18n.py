"""Every literal Strings() key is translated, with the same placeholders."""
import ast
import json
import string
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "commands"
I18N = ROOT / "postProcessor" / "resources" / "i18n"


def _flatten(node, out):
    for key, value in node.items():
        if key.upper() == "__META__":
            continue
        if isinstance(value, dict):
            _flatten(value, out)
        else:
            out[key] = value
    return out


def _fields(text):
    return sorted(name for _, name, _, _ in string.Formatter().parse(text) if name is not None)


def _literal_calls():
    for path in ROOT.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "Strings"
                    and node.args and isinstance(node.args[0], ast.Constant)):
                yield node.args[0].value, sorted(k.arg for k in node.keywords)


@pytest.mark.parametrize("language", ["en", "sv"])
def test_translations_match_the_code(language):
    table = _flatten(json.loads((I18N / f"{language}.json").read_text(encoding="utf-8")), {})
    for key, arguments in _literal_calls():
        assert key in table, key
        if arguments:
            assert _fields(key) == arguments, key
    for key, value in table.items():
        assert _fields(key) == _fields(value), key
