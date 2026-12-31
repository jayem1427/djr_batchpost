"""Issue #8: say how many links are at cutting feed, in the header and the result message."""
from __future__ import annotations

import pytest

from tests.e2e import env  # noqa: F401  (fixture)

# The fake post has one link per operation (Z25 up, XY, Z down) over 20 mm.


def _setups(env):
    return [env.setup("A", [env.op("Face"), env.op("Pocket", env.tool(3))]),
            env.setup("B", [env.op("Drill", env.tool(2))])]


def _post(env, restore=False, setups=None, **settings):
    env.mod("runtime_options").restore_rapid_moves = restore
    result, err = env.post(setups or _setups(env),
                           settings={getattr(env.Settings, k): v for k, v in settings.items()})
    assert err is None
    return result


def _notes(path):
    return [line for line in path.read_text().splitlines() if "Restore rapid moves" in line]


def _message(env, outputs):
    env.ui.messages.clear()
    env.ui.answers = [env.No]
    env.runner.report_success(env.ui, outputs)
    return env.prompts[-1]


def test_off_counts_links_in_header_and_message(env):
    outputs = _post(env)
    assert _notes(outputs[0]) == ["(Restore rapid moves: OFF, 3 links at cutting feed)"]
    assert outputs[0].read_text().splitlines()[2] == _notes(outputs[0])[0]
    assert ("3 link moves are at cutting feed. Turn on Restore rapid moves to make them rapids."
            in _message(env, outputs))


def test_on_reports_restored_links_and_no_message(env):
    outputs = _post(env, restore=True)
    assert _notes(outputs[0]) == ["(Restore rapid moves: ON, 3 links restored)"]
    assert outputs[0].read_text().count("(Rapid movement start)") == 3
    assert "cutting feed" not in _message(env, outputs)


def test_no_candidates_means_no_message(env):
    env.mod("runtime_options").rapid_moves_minimum_distance = 500.0
    outputs = _post(env)
    assert _notes(outputs[0]) == ["(Restore rapid moves: OFF)"]
    assert "cutting feed" not in _message(env, outputs)


@pytest.mark.parametrize("grouping,expected", [
    ("SETUP", [2, 1]), ("SETUP_AND_TOOL", [1, 1, 1]), ("PER_OPERATION", [1, 1, 1])])
def test_count_is_per_file(env, grouping, expected):
    outputs = _post(env, OPERATIONS_GROUPING=getattr(env.G, grouping))
    noun = {1: "link", 2: "links"}
    assert [_notes(p) for p in outputs] == [
        [f"(Restore rapid moves: OFF, {n} {noun[n]} at cutting feed)"] for n in expected]
    assert "3 link moves" in _message(env, outputs)


def test_off_keeps_every_posted_line(env, monkeypatch):
    operation = env.mod("operations.operation.operation").Operation
    real = operation.Parse
    posted = []

    def parse(self, tmp):
        real(self, tmp)
        lines = self.tempFilePath.read_text().splitlines()
        posted.extend(lines[self._bodyStartLine:self._tailStartLine])

    monkeypatch.setattr(operation, "Parse", parse)
    output = _post(env, setups=[env.setup("A", [env.op("Face")])])[0]
    code = [line for line in output.read_text().splitlines() if line and not line.startswith("(")]
    header = ["G90 G94 G17", "G21"]
    body = [line for line in posted if not line.startswith("(")]
    assert code == header + body + ["M5", "M9", "M30"]


@pytest.mark.parametrize("restore,state", [(False, "OFF"), (True, "ON")])
def test_counting_failure_leaves_the_post_alone(env, monkeypatch, restore, state):
    body = env.mod("operations.operation.body").OperationBody

    def broken(self):
        raise RuntimeError("boom")

    good = _post(env, restore)[0].read_text()
    monkeypatch.setattr(body, "CountRapids", broken)
    outputs = _post(env, restore, OVERWRITE_FILES=True)
    text = outputs[0].read_text()
    assert _notes(outputs[0]) == [f"(Restore rapid moves: {state})"]
    strip = lambda t: [line for line in t.splitlines() if "Restore rapid moves" not in line]
    assert strip(text) == strip(good)
    assert "cutting feed" not in _message(env, outputs)


def test_singular_message(env):
    outputs = _post(env, setups=[env.setup("A", [env.op("Face")])])
    assert "1 link move is at cutting feed." in _message(env, outputs)
