"""
Property test: random jobs through the real merge, judged by an independent
interpreter (tests/gcode_oracle.py). For a longer run:

    python -m tests.test_oracle [seconds] [first seed]
"""
from __future__ import annotations

import random
import re
import shutil
import sys
import time
from pathlib import Path

import pytest

from tests import gcode_oracle as oracle
from tests import post_emulator as emu
from tests.e2e import Env, env  # noqa: F401  (fixture)

LOGS = Path("/home/user/lemontart_lcnc_config/logs/jobs")


class Runner:
    def __init__(self, env: Env):
        self.env = env
        self.rapids = env.mod("runtime_options")
        self.converted = 0

    def merge(self, setups, post_group, grouping, numbering, restore, combine):
        """
        Run the add-in over ``setups`` ([[(name, attrs), ...]]).
        ``post_group(op_names, stem)`` is the text Fusion would post.
        Returns (output files, [(op names, posted text)] in posting order).
        """
        env = self.env
        shutil.rmtree(env.out, ignore_errors=True)
        env.out.mkdir()
        fusion_setups = []
        for i, ops in enumerate(setups):
            made = []
            for name, tool in ops:
                op = env.F.Op(name, None if tool is None else env.F.Tool(*tool))
                op.hasToolpath = tool is not None
                made.append(op)
            fusion_setups.append(env.F.Setup(f"Setup{i + 1}", made))
        env.document(fusion_setups, settings={
            env.Settings.OPERATIONS_GROUPING: grouping,
            env.Settings.SHOW_LINE_SEQUENCING: numbering,
            env.Settings.LINE_SEQUENCE: numbering,
            env.Settings.COMBINE_TOOL: combine,
            env.Settings.INITIAL_DELAY: 1e-9,
            env.Settings.FILE_SEQUENCE: True,
        })
        self.rapids.restore_rapid_moves = restore
        self.rapids.rapid_moves_minimum_distance = 20.0
        program = env.program
        posted = []

        def post_process(options):
            folder = Path(program.parameters.itemByName("nc_program_output_folder").value.value)
            stem = program.parameters.itemByName("nc_program_filename").value.value
            names = [op.name for op in program.operations]
            text = post_group(names, stem)
            posted.append((names, text))
            (folder / f"{stem}.ngc").write_text(text, encoding="utf-8")
            return True

        program.postProcess = post_process
        written, error = env.post()
        if error is not None:
            raise error
        files = {k: v.decode("utf-8") for k, v in env.files().items()}
        return files, posted

    def check(self, setups, post_group, grouping, numbering, combine, tops=None):
        G = self.env.G
        plain, posted = self.merge(setups, post_group, grouping, numbering, False, combine)
        restored, posted_again = self.merge(setups, post_group, grouping, numbering, True, combine)
        setup_of = {name: i for i, ops in enumerate(setups) for name, _ in ops}
        groups: dict = {}
        for n, (names, text) in enumerate(posted):
            key = {G.SINGLE_FILE: 0, G.SETUP: setup_of[names[0]]}.get(grouping, n)
            groups.setdefault(key, []).append(text)
        if len(plain) != len(groups) or sorted(plain) != sorted(restored):
            raise oracle.Violation(f"files {sorted(plain)} / {sorted(restored)} for {len(groups)} groups")

        # Which output file is which: the one holding the group's first operation comment.
        unused = dict(plain)
        for key in sorted(groups):
            parts = [oracle.run(text) for text in groups[key]]
            first = next(names for names, text in posted if text == groups[key][0])
            marker = "(" + "-".join(first).replace("(", "[").replace(")", "]") + ")"
            matches = [f for f, text in unused.items() if marker in text]
            if len(matches) != 1:
                raise oracle.Violation(f"no single output file holds {marker}: {matches} of {sorted(plain)}")
            name = matches[0]
            del unused[name]
            try:
                if numbering:
                    found = [int(n) for n in re.findall(r"^N(\d+)", plain[name], re.M)]
                    if found != sorted(set(found)):
                        raise oracle.Violation("line numbers don't keep counting")
                merged = oracle.run(plain[name])
                oracle.check_standalone(merged)
                owner = oracle.check_concat(parts, merged)
                after = oracle.run(restored[name])
                oracle.check_standalone(after)
                self.converted += oracle.check_restore(merged, after, owner, tops)
            except oracle.Violation as error:
                error.files = (name, groups[key], plain[name], restored[name])
                raise

    def random_case(self, seed: int):
        rng = random.Random(seed)
        job = emu.random_job(rng)
        by_name, tops = {}, {}
        setups = []
        for sections in job.setups:
            ops = []
            for s in sections:
                by_name[s.name] = s
                ops.append((s.name, None if s.tool is None else (s.tool.number, s.tool.description)))
            setups.append(ops)

        def post_group(names, stem):
            text, found = emu.post([by_name[n] for n in names], job, stem)
            tops.update(found)
            return text

        G = self.env.G
        grouping = rng.choice([G.SINGLE_FILE, G.SINGLE_FILE, G.SETUP, G.SETUP_AND_TOOL, G.PER_OPERATION])
        self.check(setups, post_group, grouping, rng.random() < 0.4, rng.random() < 0.3, tops)


def run_cases(runner: Runner, seeds, seconds: float, failures: list) -> int:
    start, count = time.monotonic(), 0
    for seed in seeds:
        if time.monotonic() - start > seconds:
            break
        try:
            runner.random_case(seed)
        except Exception as error:  # noqa: BLE001 - collected and reported
            failures.append((seed, error))
        count += 1
    return count


def test_random_jobs_keep_the_invariants(env):
    runner, failures = Runner(env), []
    count = run_cases(runner, range(1000, 1220), 8.0, failures)
    assert not failures, f"seed {failures[0][0]}: {failures[0][1]!r}"
    assert count >= 40 and runner.converted > 100


# -- the real posted files ----------------------------------------------------

def split_real(text: str):
    """(header, [op block, ...], ending) of a merged file posted on the machine."""
    lines = text.splitlines()
    comment = re.compile(r"^\s*\(.*\)\s*$")
    changes = [i for i, line in enumerate(lines) if re.match(r"^\s*T\d+ M600", line)]
    starts = []
    for i in changes:
        j = i - 1
        while j >= 0 and (comment.match(lines[j]) or re.match(r"^\s*G53 G0 Z0\.", lines[j])):
            if re.match(r"^\s*\(T\d+\s", lines[j]) and "D=" in lines[j]:
                break
            j -= 1
            # the retract of the operation before stays with that operation
            if re.match(r"^\s*G53", lines[j]) and not comment.match(lines[j + 1]):
                break
        while not comment.match(lines[j + 1]) and j + 1 < i:
            j += 1
        starts.append(j + 1)
    first_code = next(i for i, line in enumerate(lines) if re.match(r"^\s*G90", line))
    header_end = next(i for i in range(first_code, len(lines)) if re.match(r"^\s*G2[01]\b", lines[i]))
    end = len(lines) - 1
    while re.match(r"^\s*(M9|M30|o<[^>]*> call|%)?\s*$", lines[end], re.I):
        end -= 1
    while comment.match(lines[end]):
        end -= 1
    ending = [line for line in lines[end + 1:] if not comment.match(line)]
    bounds = starts + [end + 1]
    blocks = [lines[a:b] for a, b in zip(bounds, bounds[1:])]
    return lines[:header_end + 1], blocks, ending


def check_real(runner: Runner, path: Path) -> int:
    header, blocks, ending = split_real(path.read_text(encoding="utf-8", errors="replace"))
    ops, texts = [], {}
    for i, block in enumerate(blocks):
        number = int(next(m for m in map(re.compile(r"^\s*T(\d+) M600").match, block) if m).group(1))
        name = f"op {i + 1}"
        ops.append((name, (number, f"tool {number}")))
        body = block[1:]  # the first line is the add-in's own operation comment
        # The post numbered its blocks; the merge removed N and left the space.
        code = [re.sub(r"^ ", f"N{10 + 5 * n} ", line) for n, line in enumerate(header + body + ending)]
        texts[name] = "\n".join(code) + "\n"

    def post_group(names, stem):
        assert len(names) == 1
        return texts[names[0]]

    G = runner.env.G
    for grouping in (G.SINGLE_FILE, G.SETUP, G.SETUP_AND_TOOL, G.PER_OPERATION):
        for numbering in (False, True):
            split = [ops[:len(ops) // 2], ops[len(ops) // 2:]] if len(ops) > 1 else [ops]
            runner.check(split, post_group, grouping, numbering, False)
    return len(blocks)


@pytest.mark.skipif(not LOGS.is_dir(), reason="machine logs not checked out")
def test_a_real_posted_file_keeps_the_invariants(env):
    path = min(LOGS.glob("**/*.ngc"), key=lambda p: (p.stat().st_size < 5000, p.stat().st_size))
    assert check_real(Runner(env), path) >= 1


def main(argv):
    import collections
    import tempfile
    seconds = float(argv[0]) if argv else 60.0
    first = int(argv[1]) if len(argv) > 1 else 0
    with tempfile.TemporaryDirectory() as tmp:
        runner, failures = Runner(Env(Path(tmp))), []
        count = run_cases(runner, iter(range(first, 10 ** 9)), seconds, failures)
        print(f"{count} random cases, {runner.converted} converted moves, {len(failures)} violations")
        kinds = collections.defaultdict(list)
        for seed, error in failures:
            text = f"{type(error).__name__}: {error}"
            kinds[re.sub(r"-?\d+(\.\d+)?", "#", text)[:110]].append((seed, text))
        for found in sorted(kinds.values(), key=len, reverse=True)[:15]:
            print(len(found), "x seed", found[0][0], found[0][1][:600])
        for path in sorted(LOGS.glob("**/*.ngc")):
            before = runner.converted
            try:
                blocks = check_real(runner, path)
                print("real ok:", path.name, blocks, "ops,", runner.converted - before, "converted")
            except Exception as error:  # noqa: BLE001
                print("real FAIL:", path.name, repr(error)[:600])


if __name__ == "__main__":
    main(sys.argv[1:])
