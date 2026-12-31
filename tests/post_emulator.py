"""
Random jobs, written the way linuxcnc-djr.cps writes them when Fusion Personal
posts (rapids inside a toolpath arrive as feed moves). ``post(sections, job)``
follows the post's onOpen / onSection / onSectionEnd / onClose, including its
modal output, so lines without G words and missing words are the real ones.
"""
from __future__ import annotations

import random
import re
from dataclasses import dataclass, field

PERMITTED = set(" ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.,=_-")
ODD_NAMES = ["Adaptive", "T1 face", "Bore (2)", "M30", "G0 X0", "o<x> call", "a;b", "100% #5",
             "Ø6 — slot", "M9", "T3 M600", "(", "2D Contour", "drill, D3.1"]
ODD_NOTES = ["CHECK CLAMPS", "T2 D=3. - DRILL", "M30 LATER", "G1 X0 F100", "MSG, flip the part",
             "FIXTURE 2 - OP1", "Z-5 DEEP"]
MANUAL = [["M0"], ["M1"], ["(MSG, FLIP THE PART)", "M0"], ["(CHECK THE VISE)"], ["G94 G4 P2.000"],
          ["M5", "M0"], ["(DEBUG, STEP)"], ["M9"]]


@dataclass
class Tool:
    number: int
    description: str
    comment: str = ""
    coolant: str = "flood"          # flood | mist | off


@dataclass
class Section:
    ident: int
    name: str
    kind: str                       # rough | contour | bore | drill | manual
    wcs: int = 54
    tool: Tool | None = None
    rpm: int = 12000
    seed: int = 0
    lines: list = field(default_factory=list)  # manual NC


@dataclass
class Job:
    numbers: bool = True
    spaces: bool = True
    mql: bool = False
    change: str = "M600"
    park: bool = True
    four_axis: bool = False
    g28: bool = False
    setups: list = field(default_factory=list)   # [[Section, ...], ...]


def num(v: float) -> str:
    text = f"{v:.3f}".rstrip("0")
    return "0." if text in ("-0.", "0.") else text


def comment(text: str) -> str:
    return "(" + "".join(c for c in text.upper() if c in PERMITTED) + ")"


class Writer:
    def __init__(self, job: Job):
        self.job = job
        self.out: list = []
        self.sequence = 10
        self.modal: dict = {}
        self.feed_off = None

    def block(self, *words):
        words = [w for w in words if w]
        if not words:
            return
        sep = " " if self.job.spaces else ""
        if self.job.numbers:
            words = [f"N{self.sequence}"] + words
            self.sequence += 5
        self.out.append(sep.join(words))

    def raw(self, line):
        self.out.append(line)

    def var(self, letter, v):
        text = num(v)
        if self.modal.get(letter) == text:
            return ""
        self.modal[letter] = text
        return letter + text

    def g(self, group, code):
        if self.modal.get(group) == code:
            return ""
        self.modal[group] = code
        if group in ("plane", "feedmode"):
            self.modal.pop("motion", None)
        return f"G{code}"

    def force(self, letters="XYZAF"):
        for letter in letters:
            self.modal.pop(letter, None)

    # -- moves ----------------------------------------------------------
    def rapid(self, x=None, y=None, z=None):
        words = [self.var(a, v) for a, v in zip("XYZ", (x, y, z)) if v is not None]
        if any(words):
            self.block(self.g("motion", 0), *words)
            self.force("F")

    def linear(self, x=None, y=None, z=None, f=None):
        words = [self.var(a, v) for a, v in zip("XYZ", (x, y, z)) if v is not None]
        feed = self.var("F", f) if f is not None else ""
        if any(words):
            self.block(self.g("feedmode", 94), self.g("motion", 1), *words, feed)
        elif feed:
            self.force("F")      # "try not to output feed without motion"

    def arc(self, code, plane, end, centre, start, f):
        axes = {17: ("X", "Y", "I", "J"), 18: ("X", "Z", "I", "K"), 19: ("Y", "Z", "J", "K")}[plane]
        words = [self.g("abs", 90), self.g("plane", plane), self.g("feedmode", 94), self.g("motion", code)]
        full = all(abs(end[a] - start[a]) < 1e-9 for a in "XYZ")
        if not full:
            words += [self.var(a, end[a]) for a in "XYZ"]
        words += [axes[2] + num(centre[axes[0]] - start[axes[0]]),
                  axes[3] + num(centre[axes[1]] - start[axes[1]])]
        words.append(self.var("F", f))
        self.block(*words)


class Post:
    def __init__(self, job: Job):
        self.job = job
        self.w = Writer(job)
        self.coolant = None
        self.coolant_off = "M9"
        self.ending = False
        self.retracted = False
        self.wcs = None
        self.work_plane = None
        self.rpm = None
        self.force_rpm = False
        self.pos = {"X": 0.0, "Y": 0.0, "Z": 0.0}
        self.tops: dict = {}

    def set_coolant(self, coolant):
        job, w = self.job, self.w
        if job.mql and not self.ending:
            if coolant == "off":
                return
            if self.coolant is None:
                self.coolant = "off"
                if job.change != "M600":
                    w.block("M202")
            coolant = "flood"
        if coolant == self.coolant:
            return
        blocks = []
        if coolant != "off" and self.coolant != "off":
            blocks.append(self.coolant_off)
        code = self.coolant_off if coolant == "off" else {"flood": "M8", "mist": "M7"}[coolant]
        self.coolant_off = "M9"
        self.coolant = coolant
        for block in blocks + [code]:
            w.block(block)

    def retract(self):
        w = self.w
        if self.job.g28:
            w.modal.pop("abs", None)
            w.block("G28", w.g("abs", 91), "Z0.")
            w.block(w.g("abs", 90))
        else:
            w.block(w.g("abs", 90), "G53", w.g("motion", 0), "Z0.")
        self.retracted = True
        w.force("Z")

    def open(self, sections, program_name):
        w = self.w
        w.raw("%")
        w.raw(comment(program_name))
        w.raw("(MACHINE)")
        w.raw("(  VENDOR LINUXCNC)")
        for tool in {s.tool.number: s.tool for s in sections if s.tool}.values():
            w.raw(comment(f"T{tool.number}  D=6. CR=0. - ZMIN=-1. - {tool.description}"))
        w.block(w.g("abs", 90), w.g("feedmode", 94), w.g("plane", 17), "G91.1")
        w.block(w.g("unit", 21))

    def section(self, s: Section, previous: Section | None, following: Section | None):
        job, w = self.job, self.w
        tool = s.tool
        insert = previous is None or tool.number != previous.tool.number
        self.retracted = False
        if insert or previous.wcs != s.wcs:
            self.retract()
        w.raw(comment(f"{s.name} SEC{s.ident}"))
        if insert:
            self.work_plane = None
            self.set_coolant("off")
            if previous is not None:
                w.block("M1")
            word = f"T{tool.number}"
            if job.change == "T_ONLY":
                w.block(word)
            else:
                w.block(word, job.change)
            if tool.comment:
                w.raw(comment(tool.comment))
        if insert or self.force_rpm or s.rpm != self.rpm:
            self.force_rpm = False
            self.rpm = s.rpm
            w.block(f"S{s.rpm}", "M3")
        if insert:
            self.wcs = None
        if s.wcs != self.wcs:
            if s.wcs > 59:
                w.block("G59.1" if s.wcs == 591 else f"G59.{s.wcs - 590}")
            else:
                w.block(f"G{s.wcs}")
            self.wcs = s.wcs
        w.force("XYZ")
        if job.four_axis and self.work_plane is None:
            if not self.retracted:
                self.retract()
            w.modal.pop("motion", None)
            w.block(w.g("motion", 0), "A0.")
            self.work_plane = 0
        self.set_coolant("flood" if job.mql else tool.coolant)
        w.force()
        w.modal.pop("motion", None)
        heights = Heights(random.Random(s.seed))
        self.tops[f"SEC{s.ident}"] = heights.top
        start = heights.start_xy()
        if not self.retracted and not insert and self.pos["Z"] < heights.clearance:
            w.rapid(z=heights.clearance)
        if insert or self.retracted:
            w.modal.pop("motion", None)
            w.block(w.g("plane", 17))
            w.block(w.g("abs", 90), w.g("motion", 0), w.var("X", start[0]), w.var("Y", start[1]))
            w.block(w.g("motion", 0), "G43", w.var("Z", heights.clearance), f"H{tool.number}")
            w.modal.pop("motion", None)
        else:
            w.block(w.g("abs", 90), w.g("motion", 0), w.var("X", start[0]), w.var("Y", start[1]))
        self.pos = {"X": start[0], "Y": start[1], "Z": heights.clearance}
        Body(self, s, heights).write()
        w.block(w.g("plane", 17))
        w.force()

    def manual(self, s: Section):
        for line in s.lines:
            if line.startswith("("):
                self.w.raw(line)
            else:
                words = line.split()
                self.w.block(*words)
                if "M0" in words:
                    self.force_rpm = True

    def close(self):
        w, job = self.w, self.job
        self.retract()
        self.ending = True
        self.set_coolant("off")
        if job.park:
            w.block("o<park_after_job> call")
        w.block("M30")
        w.raw("%")


class Heights:
    def __init__(self, rng: random.Random):
        self.rng = rng
        self.top = float(rng.choice([0, 0, 5, 12.5, -2, 15.9]))
        self.depth = self.top - rng.choice([1, 3, 4.5, 10])
        self.feed = self.top + rng.choice([0.5, 1.27, 2, 5])
        self.retract = self.feed + rng.choice([0, 3, 5, 15])
        self.clearance = self.retract + rng.choice([0, 0, 10, 25])

    def start_xy(self):
        return (self.point(), self.point())

    def point(self):
        return float(self.rng.randrange(-60, 61)) + self.rng.choice([0, 0, 0.5, 0.264])


class Body:
    """One toolpath, in the order the kernel would hand it to the post."""

    def __init__(self, post: Post, section: Section, heights: Heights):
        self.p, self.w, self.s, self.h = post, post.w, section, heights
        self.rng = random.Random(section.seed * 7 + 1)
        r = self.rng
        self.f_rapid = float(r.choice([5060, 3000, 6980, 1000]))
        self.f_cut = float(r.choice([1000, 800, 3733.5, 485, self.f_rapid]))
        self.f_plunge = float(r.choice([333.3333, 200, self.f_cut, self.f_rapid]))
        self.f_lead = float(r.choice([self.f_cut, 1524, self.f_plunge]))

    def linear(self, x=None, y=None, z=None, f=None):
        self.w.linear(x, y, z, f)
        for a, v in zip("XYZ", (x, y, z)):
            if v is not None:
                self.p.pos[a] = v

    def rapid(self, x=None, y=None, z=None):
        self.w.rapid(x, y, z)
        for a, v in zip("XYZ", (x, y, z)):
            if v is not None:
                self.p.pos[a] = v

    def arc(self, code, plane, dx=0.0, dy=0.0, dz=0.0, centre=(0.0, 0.0, 0.0), f=None):
        start = dict(self.p.pos)
        end = {"X": start["X"] + dx, "Y": start["Y"] + dy, "Z": start["Z"] + dz}
        mid = {a: start[a] + c for a, c in zip("XYZ", centre)}
        self.w.arc(code, plane, end, mid, start, f or self.f_cut)
        self.p.pos = end

    def write(self):
        kind = self.s.kind
        if kind == "drill":
            return self.drill()
        r, h = self.rng, self.h
        self.entry()
        for region in range(r.randrange(1, 5)):
            if kind == "bore":
                self.bore()
            else:
                self.cuts()
            if region and r.random() < 0.2:
                self.stay_down()
            elif r.random() < 0.75:
                self.link()
        if r.random() < 0.3:
            self.linear(x=self.p.pos["X"] + 0.6, f=self.f_lead)
        self.linear(z=h.clearance, f=r.choice([None, self.f_rapid, self.f_cut]))

    def entry(self):
        r, h = self.rng, self.h
        if r.random() < 0.85 and h.clearance > h.retract:
            self.linear(z=h.retract, f=self.f_rapid)
        self.linear(z=h.feed, f=self.f_rapid)
        style = r.choice(["plunge", "plunge", "ramp", "two", "flat"])
        if style == "plunge":
            self.linear(z=h.depth, f=self.f_plunge)
        elif style == "two":
            self.linear(z=(h.top + h.feed) / 2, f=self.f_plunge)
            self.linear(z=h.depth, f=r.choice([self.f_plunge, 100.0]))
        elif style == "flat":
            self.linear(z=h.depth, f=self.f_rapid)
        else:
            steps = r.randrange(2, 6)
            z0 = h.feed
            for i in range(1, steps + 1):
                z = z0 + (h.depth - z0) * i / steps
                self.linear(x=self.p.pos["X"] + r.choice([-0.5, 0.5, 1]), y=h.point(),
                            z=z, f=self.f_plunge)

    def cuts(self):
        r, h = self.rng, self.h
        for _ in range(r.randrange(1, 6)):
            what = r.random()
            if what < 0.55:
                axis = r.choice(["x", "y", "xy"])
                self.linear(x=h.point() if "x" in axis else None, y=h.point() if "y" in axis else None,
                            f=self.f_cut)
            elif what < 0.8:
                radius = float(r.choice([0.6, 3.5, 15]))
                self.arc(r.choice([2, 3]), 17, dx=radius, dy=radius, centre=(radius, 0, 0))
            elif what < 0.9:
                radius = float(r.choice([2, 15]))
                self.arc(r.choice([2, 3]), 17, centre=(-radius, 0, 0))
            else:
                # vertical lead arcs, as in the real files
                plane = r.choice([18, 19])
                radius = 0.6
                if plane == 18:
                    self.arc(r.choice([2, 3]), 18, dx=-radius, dz=radius, centre=(0, 0, radius))
                else:
                    self.arc(r.choice([2, 3]), 19, dy=radius, dz=radius, centre=(0, 0, radius))
                if r.random() < 0.5:
                    self.linear(z=h.clearance, f=r.choice([None, self.f_rapid]))
                    self.linear(x=h.point(), y=h.point(), f=r.choice([self.f_rapid, None]))
                    self.linear(z=h.feed, f=self.f_rapid)
                self.linear(z=h.depth, f=self.f_plunge)

    def bore(self):
        r, h = self.rng, self.h
        radius = float(r.choice([2.5, 8, 15]))
        cx = self.p.pos["X"]
        self.linear(x=cx + radius, f=self.f_lead)
        z = self.p.pos["Z"]
        for i in range(r.randrange(2, 7)):
            step = -r.choice([0.25, 0.5])
            sign = 1 if i % 2 == 0 else -1
            self.arc(3, 17, dx=-2 * radius * sign, dz=step, centre=(-radius * sign, 0, 0))
        self.arc(3, 17, dx=-(self.p.pos["X"] - cx), centre=(-(self.p.pos["X"] - cx) / 2, 0, 0))
        self.linear(x=cx, f=self.f_lead)
        if r.random() < 0.5:
            self.linear(z=z, f=self.f_rapid)
            self.linear(z=h.depth, f=self.f_plunge)

    def stay_down(self):
        """A short lift inside the pocket: must stay at feed."""
        r, h = self.rng, self.h
        lift = h.depth + r.choice([0.3, 0.6, 1.0])
        self.linear(z=lift, f=r.choice([None, self.f_rapid]))
        self.linear(x=h.point(), y=h.point(), f=self.f_rapid)
        self.linear(z=h.depth, f=r.choice([self.f_plunge, 100.0]))

    def link(self):
        r, h = self.rng, self.h
        up = r.choice([h.retract, h.retract, h.clearance])
        if up <= self.p.pos["Z"]:
            return
        self.linear(z=up, f=r.choice([None, self.f_rapid, self.f_lead]))
        for i in range(r.randrange(1, 5)):
            self.linear(x=h.point() if i != 1 else None, y=h.point(),
                        f=self.f_rapid if i == 0 and r.random() < 0.8 else None)
        if r.random() < 0.8:
            if h.feed < up:
                self.linear(z=h.feed, f=r.choice([None, self.f_rapid]))
            self.linear(z=h.depth, f=r.choice([self.f_plunge, self.f_plunge, 100.0, None]))
        else:
            self.linear(z=h.depth, f=r.choice([None, self.f_plunge]))

    def drill(self):
        r, h, w = self.rng, self.h, self.w
        w.block(w.g("plane", 17))
        if h.clearance > h.retract:
            self.rapid(z=h.retract)
        cycle = r.choice([81, 82, 83, 83, 85, 89])
        retract_mode = r.choice([98, 98, 99])
        w.force("XYZ")
        x, y = self.p.pos["X"], self.p.pos["Y"]
        w.modal.pop("cycle", None)
        w.modal.pop("retract", None)
        words = [w.g("feedmode", 94), w.g("retract", retract_mode), w.g("abs", 90), w.g("cycle", cycle),
                 w.var("X", x), w.var("Y", y), w.var("Z", h.depth), "R" + num(h.feed)]
        if cycle == 83:
            words.append("Q1.5")
        if cycle in (82, 89):
            words.append("P0.500")
        words.append(w.var("F", self.f_cut))
        w.block(*words)
        for _ in range(r.randrange(0, 4)):
            parts = [w.var("X", h.point()) if r.random() < 0.7 else "", w.var("Y", h.point())]
            if not any(parts):
                w.force("X")
                parts = [w.var("X", x)]
            w.block(*parts)
        w.block("G80")
        w.modal.pop("motion", None)
        w.modal.pop("cycle", None)
        self.rapid(z=h.clearance)


def post(sections: list, job: Job, program_name: str):
    """The posted file for these operations, and section tag -> stock top."""
    emulator = Post(job)
    cutting = [s for s in sections if s.kind != "manual"]
    emulator.open(cutting, program_name)
    previous = None
    for s in sections:
        if s.kind == "manual":
            emulator.manual(s)
            continue
        emulator.section(s, previous, None)
        previous = s
    emulator.close()
    return "\n".join(emulator.w.out) + "\n", emulator.tops


def random_job(rng: random.Random) -> Job:
    job = Job(numbers=rng.random() < 0.6, spaces=rng.random() < 0.75, mql=rng.random() < 0.5,
              change=rng.choice(["M600"] * 4 + ["M6", "T_ONLY"]), park=rng.random() < 0.8,
              four_axis=rng.random() < 0.25, g28=rng.random() < 0.05)
    tools = []
    for i in range(rng.randrange(1, 4)):
        note = rng.choice(["", "", rng.choice(ODD_NOTES)])
        tools.append(Tool(i * 3 + 1, rng.choice(["FLAT END MILL", "DRILL", "ball (R3)"]), note,
                          rng.choice(["flood", "flood", "mist", "off"])))
    ident = 0
    for _ in range(rng.choice([1, 1, 2, 3])):
        wcs = rng.choice([54, 54, 55, 56, 57, 58, 59, 591])
        sections = []
        for _ in range(rng.randrange(1, 5)):
            if rng.random() < 0.12:
                ident += 1
                sections.append(Section(ident, f"Manual NC {ident}", "manual", lines=rng.choice(MANUAL)))
            ident += 1
            sections.append(Section(ident, f"{rng.choice(ODD_NAMES)} {ident}",
                                    rng.choice(["rough", "rough", "contour", "bore", "drill"]),
                                    wcs=wcs, tool=rng.choice(tools), rpm=rng.choice([9702, 12000, 24000]),
                                    seed=rng.randrange(1 << 30)))
        if rng.random() < 0.08:
            ident += 1
            sections.append(Section(ident, f"Manual NC {ident}", "manual", lines=rng.choice(MANUAL)))
        job.setups.append(sections)
    return job
