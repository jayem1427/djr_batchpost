"""
A small, independent RS-274 / LinuxCNC interpreter, used as a test oracle.

It shares no code with the add-in. ``run(text)`` executes a program top to
bottom (no O-word flow control) and returns a list of events, each a dict with
the full machine state it happened in. Coordinates are floats in the active
work offset, ``("m", value)`` after a G53 move, or None when unknown.
"""
from __future__ import annotations

import re

AXES = "XYZA"
CYCLES = {730, 760, 810, 820, 830, 840, 850, 860, 870, 880, 890}
FEED_KINDS = ("G1", "G2", "G3", "CYCLE")

_NUM = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
_WORD = re.compile(rf"([A-Z])({_NUM})")
_COMMENT = re.compile(r"\(([^()]*)\)|;.*$")
_ACTIVE = re.compile(r"^\s*(MSG|DEBUG|PRINT|ABORT|LOG\w*|PROBE\w+)\s*,?", re.I)


def tokenize(line: str):
    """(words, comments, o_call) of one block. Raises ValueError on junk."""
    comments = [m.group(1) for m in _COMMENT.finditer(line) if m.group(1) is not None]
    code = _COMMENT.sub("", line)
    if "(" in code or ")" in code:
        raise ValueError("unbalanced comment")
    # LinuxCNC ignores white space and letter case outside comments.
    code = re.sub(r"\s+", "", code).upper().lstrip("/")
    code = re.sub(r"^N\d+", "", code)
    if code in ("", "%"):
        return [], comments, None
    if code.startswith("O"):
        return [], comments, code
    words, pos = [], 0
    for match in _WORD.finditer(code):
        if match.start() != pos:
            break
        words.append((match.group(1), float(match.group(2))))
        pos = match.end()
    if pos != len(code):
        raise ValueError(f"cannot read {code!r}")
    return words, comments, None


class Machine:
    def __init__(self):
        self.pos = dict.fromkeys(AXES)
        self.motion = None          # "G0".."G3" or a cycle number * 10
        self.plane = None
        self.units = None
        self.absolute = None
        self.arc_absolute = None
        self.feed_mode = None
        self.retract_mode = 98
        self.feed = None
        self.speed = None
        self.spindle = "M5"
        self.coolant = frozenset()
        self.wcs = None
        self.h = None
        self.comp = 40
        self.tool = None            # in the spindle
        self.selected = None        # last T word
        self.cycle = {}             # sticky Z R Q P of the active cycle
        self.cycle_start_z = None
        self.tag = None             # last comment naming a section (SECn)
        self.events: list = []

    # -- events ---------------------------------------------------------
    def emit(self, kind, line_no, **data):
        event = {"kind": kind, "line": line_no, "tag": self.tag}
        event.update(data)
        self.events.append(event)
        return event

    def state(self):
        return dict(plane=self.plane, units=self.units, absolute=self.absolute,
                    feed_mode=self.feed_mode, F=self.feed, S=self.speed, spindle=self.spindle,
                    coolant=self.coolant, wcs=self.wcs, H=self.h, comp=self.comp, tool=self.tool)

    def forget(self, axes=AXES):
        for axis in axes:
            self.pos[axis] = None

    # -- one block ------------------------------------------------------
    def block(self, line: str, n: int):
        try:
            words, comments, o_word = tokenize(line)
        except ValueError as error:
            self.emit("ERROR", n, what=str(error))
            return
        for comment in comments:
            if _ACTIVE.match(comment):
                self.emit("MESSAGE", n, what=comment.strip())
            found = re.search(r"SEC\d+", comment.upper())
            if found:
                self.tag = found.group(0)
        if o_word is not None:
            self.emit("OCALL", n, what=o_word)
            self.motion = None
            return
        if not words:
            return

        g = {int(round(v * 10)) for letter, v in words if letter == "G"}
        m = [int(v) for letter, v in words if letter == "M"]
        values = {}
        for letter, v in words:
            if letter in "GMN":
                continue
            if letter in values:
                self.emit("ERROR", n, what=f"repeated {letter}")
            values[letter] = v

        # order of execution, LinuxCNC "G-Code Order of Execution"
        for code, mode in ((930, 93), (940, 94), (950, 95)):
            if code in g:
                if mode != self.feed_mode and 93 in (mode, self.feed_mode):
                    self.feed = None
                self.feed_mode = mode
        if "F" in values:
            self.feed = values["F"]
        if "S" in values:
            self.speed = values["S"]
        if "T" in values:
            self.selected = int(values["T"])
        for code in m:
            if code in (6, 600):
                self.tool = self.selected
                self.forget()
                self.motion = None if self.motion not in (None, "G0", "G1") else self.motion
                self.emit("TOOLCHANGE", n, what=f"M{code} T{self.selected}")
        if "T" in values and not any(c in (6, 600) for c in m):
            self.emit("SELECT", n, what=f"T{self.selected}")
        for code in m:
            if code in (3, 4, 5):
                self.spindle = f"M{code}"
                self.emit("SPINDLE", n, what=self.spindle, S=self.speed)
            elif code == 9:
                self.coolant = frozenset()
                self.emit("COOLANT", n, what="M9")
            elif code in (7, 8):
                self.coolant = self.coolant | {f"M{code}"}
                self.emit("COOLANT", n, what=f"M{code}")
            elif code not in (0, 1, 2, 30, 6, 600, 60):
                self.emit("MCODE", n, what=f"M{code} {sorted(values.items())}")
        if 40 in g:
            self.emit("DWELL", n, what=values.pop("P", None))
        for code in (170, 180, 190):
            if code in g:
                self.plane = code // 10
        for code in (200, 210):
            if code in g:
                if self.units not in (None, code // 10):
                    self.forget()
                self.units = code // 10
        for code in (400, 410, 420):
            if code in g:
                self.comp = code // 10
        if g & {430, 431, 432}:
            h = int(values.pop("H", self.tool or 0))
            if h != self.h and "Z" not in values:
                self.forget("Z")
            self.h = h
        if 490 in g:
            self.h = None
            self.forget("Z")
        for code in (540, 550, 560, 570, 580, 590, 591, 592, 593):
            if code in g:
                if self.wcs != code:
                    self.forget()
                self.wcs = code
        if 900 in g:
            self.absolute = True
        if 910 in g:
            self.absolute = False
        if 901 in g:
            self.arc_absolute = True
        if 911 in g:
            self.arc_absolute = False
        if 980 in g:
            self.retract_mode = 98
        if 990 in g:
            self.retract_mode = 99

        self._motion(g, values, n)

        for code in m:
            if code in (0, 1, 60):
                self.emit("STOP", n, what=f"M{code}")
            elif code in (2, 30):
                self.emit("END", n, what="END")
                self.spindle, self.coolant, self.motion = "M5", frozenset(), None

    def _motion(self, g, values, n):
        explicit = None
        for code in g:
            if code in (0, 10, 20, 30):
                explicit = f"G{code // 10}"
            elif code in CYCLES:
                explicit = code
            elif code in (330, 331, 382, 383, 384, 385):
                self.emit("ERROR", n, what="probing / threading not modelled")
        if 800 in g:
            self.motion, self.cycle = None, {}
        if explicit is not None:
            if explicit != self.motion:
                self.cycle = {}
                self.cycle_start_z = self.pos["Z"]
            self.motion = explicit
        axes = {a: values[a] for a in AXES if a in values}
        arc = {k: values[k] for k in "IJKR" if k in values}

        if g & {280, 300}:
            self.emit("HOME", n, what=sorted(axes.items()), **self.state())
            for axis in axes or AXES:
                self.pos[axis] = ("m", "home")
            return
        if g & {100, 920, 520}:
            self.emit("OFFSET", n, what=sorted(values.items()))
            self.forget()
            return
        if 530 in g and self.motion not in ("G0", "G1"):
            self.emit("ERROR", n, what="G53 without G0 or G1")
            return
        moves = bool(axes) or (self.motion in ("G2", "G3") and bool(arc))
        if not moves:
            return
        if self.motion is None:
            self.emit("ERROR", n, what="axis words with no motion mode")
            return

        start = dict(self.pos)
        if isinstance(self.motion, int):
            return self._cycle(start, axes, values, n)
        if self.motion in ("G0", "G1") and arc:
            self.emit("ERROR", n, what="I J K R with G0/G1")
        if self.motion == "G1" or self.motion in ("G2", "G3"):
            if not self.feed:
                self.emit("ERROR", n, what="feed move without feed rate")
        for axis, v in axes.items():
            if 530 in g:
                self.pos[axis] = ("m", v)
            elif self.absolute is False:
                old = self.pos[axis]
                self.pos[axis] = old + v if isinstance(old, float) else None
            else:
                self.pos[axis] = v
        self.emit(self.motion, n, start=start, end=dict(self.pos), words=tuple(sorted(axes)),
                  arc=tuple(sorted(arc.items())), machine=530 in g, **self.state())

    def _cycle(self, start, axes, values, n):
        for key in "ZRQP":
            if key in values:
                self.cycle[key] = values[key]
        if "Z" not in self.cycle or "R" not in self.cycle:
            self.emit("ERROR", n, what="cycle without Z or R")
            return
        for axis in "XYA":
            if axis in axes:
                self.pos[axis] = axes[axis]
        initial = self.cycle_start_z
        r = self.cycle["R"]
        out = initial if self.retract_mode == 98 and isinstance(initial, float) and initial > r else r
        self.pos["Z"] = out
        self.emit("CYCLE", n, start=start, end=dict(self.pos), code=self.motion,
                  hole=tuple(sorted(self.cycle.items())), retract=self.retract_mode,
                  words=tuple(sorted(axes)), machine=False, **self.state())


def run(text: str) -> list:
    machine = Machine()
    for number, line in enumerate(text.splitlines(), 1):
        machine.block(line, number)
    return machine.events


# -- invariants -----------------------------------------------------------

_MOTION_KINDS = ("G0", "G1", "G2", "G3", "CYCLE", "HOME")
_CUT_STATE = ("plane", "units", "absolute", "feed_mode", "F", "S", "spindle",
              "coolant", "wcs", "H", "comp", "tool")


class Violation(AssertionError):
    pass


def only_a(event) -> bool:
    return event["kind"] == "G0" and event["words"] == ("A",)


def strip_end_run(events: list) -> list:
    """Drop the program ending that only the last posted file may keep."""
    out = list(events)
    while out:
        e = out[-1]
        if e["kind"] == "END" or (e["kind"] == "OCALL" and "PARK" in e["what"]) \
                or (e["kind"] == "COOLANT" and e["what"] == "M9") \
                or (e["kind"] == "SPINDLE" and e["what"] == "M5"):
            out.pop()
        else:
            break
    return out


def _coords_match(want, got):
    # A position the separate file can't know may be anything in the merged one.
    return all(want[a] is None or want[a] == got[a] for a in "XYZ")


def same_event(want, got) -> str | None:
    """Why ``got`` (merged) differs from ``want`` (separate file), or None."""
    if want["kind"] != got["kind"]:
        return f"kind {want['kind']} -> {got['kind']}"
    kind = want["kind"]
    if kind not in _MOTION_KINDS:
        return None if want.get("what") == got.get("what") else f"{want.get('what')} -> {got.get('what')}"
    if kind == "HOME":
        return None
    for name in ("start", "end"):
        if not _coords_match(want[name], got[name]):
            return f"{name} {want[name]} -> {got[name]}"
    keys = ["units", "absolute", "machine"]
    if kind in FEED_KINDS:
        keys += list(_CUT_STATE)
    if kind == "CYCLE":
        keys += ["code", "hole", "retract"]
    if kind in ("G2", "G3"):
        keys += ["arc"]
    for key in keys:
        if want[key] != got[key]:
            return f"{key} {want[key]} -> {got[key]}"
    return None


def check_concat(parts: list, merged: list) -> list:
    """
    Invariant 1. ``parts``: event lists of the posted files, in order.
    Returns the part index of every expected event, aligned with the merged
    events (A-only rapids removed from both).
    """
    expected, owner = [], []
    for index, events in enumerate(parts):
        kept = events if index == len(parts) - 1 else strip_end_run(events)
        kept = [e for e in kept if not only_a(e)]
        expected += kept
        owner += [index] * len(kept)
    got = [e for e in merged if not only_a(e)]
    for i, (want, have) in enumerate(zip(expected, got)):
        why = same_event(want, have)
        if why:
            raise Violation(f"inv1: event {i}, merged line {have['line']} "
                            f"(part {owner[i]} line {want['line']}): {why}")
    if len(expected) != len(got):
        longer = expected if len(expected) > len(got) else got
        extra = longer[min(len(expected), len(got))]
        raise Violation(f"inv1: {len(expected)} events expected, {len(got)} found; first extra {extra}")
    return owner


def _z_only(e, direction) -> bool:
    if e["kind"] not in ("G0", "G1") or e["words"] != ("Z",) or e["machine"]:
        return False
    a, b = e["start"]["Z"], e["end"]["Z"]
    return isinstance(a, float) and isinstance(b, float) and (b - a) * direction > 0


def _travels_xy(e) -> bool:
    return e["kind"] in ("G1", "G2", "G3") and ("X" in e["words"] or "Y" in e["words"] or bool(e.get("arc")))


def _link_shaped(moves: list) -> set:
    """Indexes of level G1 XY moves between a G1 Z-only rise and descent."""
    found: set = set()
    for i, e in enumerate(moves):
        if not (e["kind"] == "G1" and _z_only(e, 1)):
            continue
        level = e["end"]["Z"]
        run = []
        j = i + 1
        while (j < len(moves) and moves[j]["kind"] == "G1" and _travels_xy(moves[j])
               and moves[j]["end"]["Z"] == level and moves[j]["start"]["Z"] in (level, None)):
            run.append(j)
            j += 1
        if 0 < len(run) <= 3 and j < len(moves) and moves[j]["kind"] == "G1" and _z_only(moves[j], -1):
            found.update(run)
    return found


def check_restore(plain: list, restored: list, owner: list, tops: dict | None = None) -> int:
    """
    Invariant 2. ``plain`` / ``restored``: events of the merged file without and
    with "Restore rapid moves". ``owner``: part index per plain event (from
    ``check_concat``). ``tops``: section tag -> stock top, when known.
    Returns the number of converted moves.
    """
    plain = [e for e in plain if not only_a(e)]
    restored = [e for e in restored if not only_a(e)]
    if len(plain) != len(restored):
        raise Violation(f"inv2: {len(plain)} events became {len(restored)}")
    converted = set()
    for i, (a, b) in enumerate(zip(plain, restored)):
        if a["kind"] == "G1" and b["kind"] == "G0":
            b = dict(b, kind="G1")
            for key in _CUT_STATE:
                b[key] = a[key]
            converted.add(i)
        why = same_event(a, b)
        if not why and a["kind"] in _MOTION_KINDS and a["kind"] != "HOME":
            why = next((f"{k} {a[k]} -> {b[k]}" for k in ("plane", "wcs", "H", "tool", "comp")
                        if a[k] != b[k]), None)
        if why:
            raise Violation(f"inv2: event {i}, restored line {restored[i]['line']}: {why}")

    for part in sorted({owner[i] for i in converted}):
        indexes = [i for i in range(len(plain)) if owner[i] == part and plain[i]["kind"] in _MOTION_KINDS]
        moves = [plain[i] for i in indexes]
        links = _link_shaped(moves)
        links |= {k for k, i in enumerate(indexes) if i in converted and _travels_xy(moves[k])}
        cuts = []
        for k, e in enumerate(moves):
            if k in links or not _travels_xy(e):
                continue
            zs = [z for z in (e["start"]["Z"], e["end"]["Z"]) if isinstance(z, float)]
            if zs:
                cuts.append(max(zs))
        highest = max(cuts, default=float("-inf"))

        approach, pending, first = None, False, None
        for k, e in enumerate(moves):
            i = indexes[k]
            line = restored[i]["line"]
            if e["kind"] == "G0" and "Z" in e["words"] and isinstance(e["end"]["Z"], float):
                approach, pending, first = e["end"]["Z"], True, None
            elif not pending and e["kind"] == "G0" and e["words"] and set(e["words"]) <= {"X", "Y"}:
                # a new toolpath in the same file: its heights are its own
                approach, pending, first = e["end"]["Z"], isinstance(e["end"]["Z"], float), None
            elif pending:
                if e["kind"] == "G1" and _z_only(e, -1):
                    if first is None:
                        first = e["end"]["Z"]
                    else:
                        approach, pending = first, False
                elif not (first is None and e["kind"] == "G0" and "Z" not in e["words"]):
                    pending = False
            if i not in converted:
                continue
            start_z, end_z = e["start"]["Z"], e["end"]["Z"]
            low = min([z for z in (start_z, end_z) if isinstance(z, float)], default=None)
            top = (tops or {}).get(e["tag"])
            if _travels_xy(e):
                z = end_z
                if not isinstance(z, float) or start_z != z:
                    raise Violation(f"inv2a: line {line}: converted XY move is not level: {start_z} -> {end_z}")
                if z <= highest:
                    raise Violation(f"inv2a: line {line}: converted XY move at Z{z}, a cut reaches Z{highest}")
                if approach is None or z < approach:
                    raise Violation(f"inv2a: line {line}: converted XY move at Z{z} below approach {approach}")
                if top is not None and z <= top:
                    raise Violation(f"inv2a: line {line}: converted XY move at Z{z} inside stock (top {top})")
            elif _z_only(e, -1):
                if top is not None and low is not None and end_z <= top:
                    raise Violation(f"inv2a: line {line}: converted descent to Z{end_z}, stock top {top}")
                # It must stop where a slower, fed descent takes over.
                rest = next((m for m, j in zip(moves[k + 1:], indexes[k + 1:]) if j not in converted), None)
                if rest is None or not (rest["kind"] == "G1" and _z_only(rest, -1) and rest["F"] < e["F"]):
                    raise Violation(f"inv2a: line {line}: converted descent to Z{end_z} not followed by a "
                                    f"slower plunge")
            elif not _z_only(e, 1):
                raise Violation(f"inv2a: line {line}: converted move is neither level XY nor Z-only: "
                                f"{e['start']} -> {e['end']}")
    return len(converted)


def check_standalone(events: list) -> None:
    """Invariant 3: one output file is safe to run on its own."""
    ends = [i for i, e in enumerate(events) if e["kind"] == "END"]
    if len(ends) != 1 or ends[0] != len(events) - 1:
        raise Violation(f"inv3: program end events at {ends} of {len(events)}")
    for e in events:
        if e["kind"] == "ERROR":
            raise Violation(f"inv3: line {e['line']}: {e['what']}")
    first = next((e for e in events if e["kind"] in FEED_KINDS), None)
    if first is None:
        return
    missing = [k for k in ("units", "plane", "absolute", "feed_mode", "wcs", "H", "S", "F")
               if first[k] is None]
    # "T only" posts no M6: the T word is all there is.
    if first["tool"] is None and not any(e["kind"] == "SELECT" for e in events[:events.index(first)]):
        missing.append("tool")
    if first["spindle"] not in ("M3", "M4"):
        missing.append("spindle")
    if missing:
        raise Violation(f"inv3: line {first['line']}: first cutting move without {', '.join(missing)}")
