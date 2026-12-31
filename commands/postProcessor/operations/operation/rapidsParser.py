"""
Restore the rapids Fusion Personal posts as feed moves.

Turning a move that cuts into a G0 crashes the machine, so every rule here
fails closed: if a line or the machine state around it isn't understood,
nothing is converted.
"""
import math
import re
from dataclasses import dataclass
from pathlib import Path

from ...gcode_helpers import strip_inline_comments


class RapidsParser:
    # Regex
    WORD_RE = re.compile(r'([A-Za-z])\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))')

    # G/M words (letters)
    class WORD:
        G = "G"
        X = "X"
        Y = "Y"
        Z = "Z"
        F = "F"
    
    # Motions (modal values)
    class MOTION:
            G0 = "G0"
            G1 = "G1"
            G2 = "G2"
            G3 = "G3"
            SUPPORTED = (G0, G1, G2, G3)

    # perLine dict keys
    K_IDX = "idx"
    K_LINENO = "lineno"
    K_ORIGINAL = "original"
    K_WORDS = "words"
    K_SAW_X = "sawX"
    K_SAW_Y = "sawY"
    K_SAW_Z = "sawZ"
    K_PREV_X = "prevX"
    K_PREV_Y = "prevY"
    K_PREV_Z = "prevZ"
    K_X = "x"
    K_Y = "y"
    K_Z = "z"
    K_EFFECTIVE_MOTION = "effectiveMotion"
    K_LOCAL_FEED = "localFeed"          # F value written on this line (None if absent)
    K_MACHINE_MOVE = "machineMove"      # line has G53 / G28 / G30
    K_FEED_BEFORE = "feedBefore"        # modal F before this line
    K_BLOCKED = "blocked"               # line may never be converted
    K_OPAQUE = "opaque"                 # line has something we can't read
    K_ARC = "arcWords"                  # line has I / J / K / R
    K_APPROACH = "approach"             # approach height of the last G0, or None
    K_CUT_Z = "cutZ"                    # highest Z of an XY feed move on this line
    K_UNITS = "units"                   # 20 (inch) or 21 (mm)

    # Words that move an axis we don't track.
    BLOCKED_WORDS = frozenset("ABCUVW")
    OTHER_MOTION = "OTHER"              # splines, threading, probing, canned cycles
    _LINE_NUMBER_RE = re.compile(r'^\s*N\s*\d+\s*', re.IGNORECASE)
    _O_WORD_RE = re.compile(r'^O\s*[<\d\[#]')
    _O_FLOW_RE = re.compile(r'\b(SUB|ENDSUB|IF|ELSEIF|ENDIF|WHILE|ENDWHILE|REPEAT|ENDREPEAT|DO|RETURN)\b')

    # Segment output keys
    O_SEGMENTS = "segments"
    O_START_LINE = "startLine"
    O_START = "start"
    O_END_LINE = "endLine"
    O_END = "end"
    O_MIDDLE_LINES = "middleLines"
    O_MIDDLE = "middle"
    O_MIDDLE_STEPS_COUNT = "middleStepsCount"
    O_DZ_UP = "dZUp"
    O_DZ_DOWN = "dZDown"
    O_XY_STEPS = "xySteps"
    O_TOTAL_DX = "totaldX"
    O_TOTAL_DY = "totaldY"
    O_TOTAL_XY_DIST = "totalXYDist"
    O_NET_DX = "netdX"
    O_NET_DY = "netdY"
    O_NET_XY_DIST = "netXYDist"

    # XY step detail keys
    S_LINE = "line"
    S_TEXT = "text"
    S_DX = "dX"
    S_DY = "dY"
    S_DIST = "dist"
    S_HAS_Z = "hasZ"
    S_PREV_X = "prevX"
    S_PREV_Y = "prevY"
    S_X = "x"
    S_Y = "y"

    @classmethod
    def _motionOk(cls, effectiveMotion: str | None, requireG1: bool) -> bool:
        if not requireG1:
            return True
        return effectiveMotion == cls.MOTION.G1

    @classmethod
    def _isZOnly(cls, row, requireG1: bool) -> bool:
        if row[cls.K_BLOCKED] or not cls._motionOk(row[cls.K_EFFECTIVE_MOTION], requireG1):
            return False
        if not row[cls.K_SAW_Z] or row[cls.K_SAW_X] or row[cls.K_SAW_Y] or row[cls.K_ARC]:
            return False
        return row[cls.K_PREV_Z] is not None and row[cls.K_Z] is not None

    @classmethod
    def _isZOnlyUp(cls, row, requireG1: bool) -> bool:
        return cls._isZOnly(row, requireG1) and row[cls.K_Z] > row[cls.K_PREV_Z]

    @classmethod
    def _isZOnlyDown(cls, row, requireG1: bool) -> bool:
        return cls._isZOnly(row, requireG1) and row[cls.K_Z] < row[cls.K_PREV_Z]

    @classmethod
    def _isXY(cls, row, requireG1: bool) -> bool:
        """An XY move that may be part of a link (Z words are checked by the caller)."""
        if row[cls.K_BLOCKED] or not cls._motionOk(row[cls.K_EFFECTIVE_MOTION], requireG1):
            return False
        return bool(row[cls.K_SAW_X] or row[cls.K_SAW_Y]) and not row[cls.K_ARC]

    @dataclass
    class ModalState:
        motion: str | None = None
        x: float | None = None
        y: float | None = None
        z: float | None = None
        feed: float | None = None
        relative: bool = False          # G91
        arcAbsolute: bool = False       # G90.1
        inverseTime: bool = False       # G93
        units: int = 21
        plane: int = 17
        wcs: int | None = None
        toolOffset: float | None = None # H of the active G43
        approach: float | None = None   # see _trackApproach
        approachPending: bool = False
        approachFirst: float | None = None

        def forgetPosition(self) -> None:
            self.x = self.y = self.z = None
            self.approach = None
            self.approachPending = False

    # G words times ten, so G38.2 and G91.1 stay distinct.
    _MOTION_WORDS = {0: "G0", 10: "G1", 20: "G2", 30: "G3"}
    _OTHER_MOTION_WORDS = frozenset(
        {50, 51, 52, 53, 330, 331, 382, 383, 384, 385, 730, 740, 760,
         810, 820, 830, 840, 850, 860, 870, 880, 890})
    _MACHINE_WORDS = frozenset({280, 281, 300, 301, 530})
    _OFFSET_WORDS = frozenset({100, 520, 920, 921, 922, 923})

    @classmethod
    def _arcTop(cls, state, values: dict, z0: float, z1: float) -> float:
        """Upper bound of Z along an arc. Only G18/G19 arcs can bulge past the ends."""
        top = max(z0, z1)
        if state.plane == 17:
            return top
        if "R" in values:
            return top + 2 * abs(values["R"])
        if state.arcAbsolute:
            return math.inf
        other = values.get("I" if state.plane == 18 else "J", 0.0)
        k = values.get("K", 0.0)
        return max(top, z0 + k + math.hypot(other, k))

    @classmethod
    def _applyLine(cls, state, line: str) -> dict:
        """Update the modal state with one source line and describe the line."""
        clean = strip_inline_comments(line).strip().upper()
        code = cls._LINE_NUMBER_RE.sub("", clean)
        if code.startswith("%"):
            code = ""

        words = [(letter.upper(), float(value)) for letter, value in cls.WORD_RE.findall(code)]
        oWord = bool(cls._O_WORD_RE.match(code))
        opaque = bool(code) and (oWord or bool(cls.WORD_RE.sub("", code).strip()))
        if opaque and not words:
            words = [("?", 0.0)]
        values = dict(words)
        gWords = {int(round(v * 10)) for letter, v in words if letter == "G"}
        mWords = {int(v) for letter, v in words if letter == "M"}

        feedBefore = state.feed
        unitsBefore, wcsBefore = state.units, state.wcs

        # modes
        if 900 in gWords: state.relative = False
        if 910 in gWords: state.relative = True
        if 901 in gWords: state.arcAbsolute = True
        if 911 in gWords: state.arcAbsolute = False
        if 930 in gWords: state.inverseTime = True; state.feed = None
        if gWords & {940, 950}:
            if state.inverseTime: state.feed = None
            state.inverseTime = False
        if 200 in gWords: state.units = 20
        if 210 in gWords: state.units = 21
        for plane in (17, 18, 19):
            if plane * 10 in gWords: state.plane = plane
        for wcs in gWords & {540, 550, 560, 570, 580, 590, 591, 592, 593}:
            state.wcs = wcs

        localMotion = None
        for g in gWords:
            if g in cls._MOTION_WORDS:
                localMotion = cls._MOTION_WORDS[g]
            elif g in cls._OTHER_MOTION_WORDS:
                localMotion = cls.OTHER_MOTION
        if localMotion is not None:
            state.motion = localMotion
        elif 800 in gWords:
            state.motion = None
        motion = state.motion

        machineMove = bool(gWords & cls._MACHINE_WORDS)

        # Anything that changes what a coordinate means: forget the position.
        if unitsBefore != state.units or (wcsBefore is not None and wcsBefore != state.wcs):
            state.forgetPosition()
        if mWords & {6, 600} or gWords & cls._OFFSET_WORDS or 490 in gWords:
            state.forgetPosition()
        if gWords & {430, 431, 432}:
            offset = values.get("H")
            if offset != state.toolOffset and "Z" not in values:
                state.z = None
            state.toolOffset = offset

        prevX, prevY, prevZ = state.x, state.y, state.z
        sawX, sawY, sawZ = "X" in values, "Y" in values, "Z" in values
        arcWords = any(letter in values for letter in "IJKR") and motion in ("G2", "G3")

        if machineMove:
            if gWords & {280, 281, 300, 301}:
                state.forgetPosition()
            else:  # G53 moves the named axes to machine coordinates
                if sawX: state.x = None
                if sawY: state.y = None
                if sawZ: state.z = None
                state.approach = None
                state.approachPending = False
        elif not gWords & cls._OFFSET_WORDS:
            if sawX: state.x = None if state.relative else values["X"]
            if sawY: state.y = None if state.relative else values["Y"]
            if sawZ: state.z = None if state.relative else values["Z"]
            if motion == cls.OTHER_MOTION:
                state.z = None
                state.approach = None
                state.approachPending = False
        if state.relative:
            state.approach = None
            state.approachPending = False

        if "F" in values:
            state.feed = values["F"]
        if opaque:
            state.forgetPosition()
            if oWord:
                state.motion = None
                state.feed = None
            elif re.search(r'F\s*[#\[]', code):
                state.feed = None

        # Highest Z of a feed move that travels in XY.
        cutZ = None
        feedMotion = motion in (cls.MOTION.G1, cls.MOTION.G2, cls.MOTION.G3)
        probing = localMotion == cls.OTHER_MOTION and gWords & {330, 331, 382, 383, 384, 385}
        movesXY = sawX or sawY or arcWords
        if (feedMotion or probing) and movesXY and not oWord:
            z1 = values["Z"] if probing and sawZ else state.z
            if opaque or machineMove or prevZ is None or (z1 is None and not probing):
                cutZ = math.inf
            elif arcWords:
                cutZ = cls._arcTop(state, values, prevZ, z1)
            else:
                cutZ = max(prevZ, z1 if z1 is not None else prevZ)
        elif opaque and not oWord and feedMotion and re.search(r'[XYIJ]', code):
            cutZ = math.inf

        # A turned axis changes what the approach height refers to.
        if any(letter in cls.BLOCKED_WORDS for letter in values):
            state.approach = None
            state.approachPending = False

        blocked = (opaque or machineMove or state.relative or state.inverseTime
                   or any(letter in cls.BLOCKED_WORDS for letter in values))

        return {
            cls.K_WORDS: words,
            cls.K_SAW_X: sawX,
            cls.K_SAW_Y: sawY,
            cls.K_SAW_Z: sawZ,
            cls.K_PREV_X: prevX,
            cls.K_PREV_Y: prevY,
            cls.K_PREV_Z: prevZ,
            cls.K_X: state.x,
            cls.K_Y: state.y,
            cls.K_Z: state.z,
            cls.K_EFFECTIVE_MOTION: motion,
            cls.K_LOCAL_FEED: values.get("F"),
            cls.K_FEED_BEFORE: feedBefore,
            cls.K_MACHINE_MOVE: machineMove,
            cls.K_BLOCKED: blocked,
            cls.K_OPAQUE: opaque,
            cls.K_ARC: arcWords,
            cls.K_CUT_Z: cutZ,
            cls.K_UNITS: state.units,
        }

    @classmethod
    def _trackApproach(cls, state, row) -> None:
        """
        Follow the approach height of the last G0 that set Z. If the first G1
        descent after it is followed by another descent, that first level is
        a clearance/feed height and not the cut; otherwise the G0 level is all
        that's known to be clear.
        """
        if not row[cls.K_WORDS]:
            return
        motion = row[cls.K_EFFECTIVE_MOTION]
        if (motion == cls.MOTION.G0 and row[cls.K_SAW_Z] and not row[cls.K_BLOCKED]
                and row[cls.K_Z] is not None):
            state.approach = row[cls.K_Z]
            state.approachPending = True
            state.approachFirst = None
            return
        if (motion == cls.MOTION.G0 and not state.approachPending and not row[cls.K_SAW_Z]
                and (row[cls.K_SAW_X] or row[cls.K_SAW_Y]) and not row[cls.K_BLOCKED]):
            # The next toolpath of a combined post starts with no retract: the
            # height of the one before says nothing about its own heights.
            state.approach = row[cls.K_Z]
            state.approachPending = row[cls.K_Z] is not None
            state.approachFirst = None
            return
        if not state.approachPending or not (cls._hasAxis(row) or row[cls.K_OPAQUE]):
            return
        if cls._isZOnlyDown(row, True):
            if state.approachFirst is None:
                state.approachFirst = row[cls.K_Z]
                return
            state.approach = state.approachFirst
        elif state.approachFirst is None and motion == cls.MOTION.G0 and not row[cls.K_SAW_Z]:
            return  # a rapid traverse on the way down
        state.approachPending = False

    @classmethod
    def _iterPerLine(cls, path: Path):
        state = cls.ModalState()

        with path.open("r", encoding="utf-8", errors="replace") as f:
            for i, original in enumerate(f):
                row = cls._applyLine(state, original)
                row[cls.K_IDX] = i
                row[cls.K_LINENO] = i + 1
                row[cls.K_ORIGINAL] = original.rstrip("\n")
                cls._trackApproach(state, row)
                row[cls.K_APPROACH] = state.approach
                yield row

    @classmethod
    def _hasFlowControl(cls, rows: list) -> bool:
        """O-word loops and branches mean the file doesn't run top to bottom."""
        for row in rows:
            if row[cls.K_OPAQUE]:
                code = cls._LINE_NUMBER_RE.sub("", strip_inline_comments(row[cls.K_ORIGINAL]).strip()).upper()
                if cls._O_WORD_RE.match(code) and cls._O_FLOW_RE.search(code):
                    return True
        return False

    @classmethod
    def parseFile(
        cls,
        path: Path,
        *,
        allowBlankBetween: bool = True,
        requireG1: bool = True,
        roundDecimals: int = 6,
        maxStepsInbetween: int = 3,
    ):
        """
        Find link candidates: G1 Z-only up, 1 to 3 level XY moves, Z-only down.

        The reasons a candidate must not be converted are recorded on the
        segment; ``analyze`` turns them into ``isValid``. The final descent is
        only part of the segment when a slower (different F) descent follows.
        """
        if maxStepsInbetween < 0:
            raise ValueError("maxStepsInbetween must be >= 0")

        rows = list(cls._iterPerLine(path))
        if cls._hasFlowControl(rows):
            return []

        def _nextNonEmpty(index: int) -> int | None:
            index += 1
            while index < len(rows):
                if rows[index][cls.K_WORDS]:
                    return index
                if not allowBlankBetween:
                    return None
                index += 1
            return None

        def _nextMotion(index: int):
            for row in rows[index + 1:]:
                if cls._hasAxis(row) or row[cls.K_OPAQUE] or row[cls.K_MACHINE_MOVE]:
                    return row
            return None

        def _differentFeed(row) -> bool:
            feed, before = row[cls.K_LOCAL_FEED], row[cls.K_FEED_BEFORE]
            return feed is not None and before is not None and feed != before

        def _slower(row) -> bool:
            return _differentFeed(row) and row[cls.K_LOCAL_FEED] < row[cls.K_FEED_BEFORE]

        segments = []
        protected = set()   # middle lines of candidates that pass the level and approach rules
        i = 0
        while i < len(rows):
            start = rows[i]
            if not start[cls.K_WORDS] or not cls._isZOnlyUp(start, requireG1):
                i += 1
                continue
            travelZ = start[cls.K_Z]

            middle: list = []
            end = None
            index = _nextNonEmpty(i)
            while index is not None:
                row = rows[index]
                if cls._isZOnlyDown(row, requireG1):
                    end = row
                    break
                level = not row[cls.K_SAW_Z] or (row[cls.K_PREV_Z] == travelZ and row[cls.K_Z] == travelZ)
                if not (level and cls._isXY(row, requireG1)) or len(middle) >= maxStepsInbetween:
                    break
                middle.append(row)
                index = _nextNonEmpty(index)

            if end is None or not middle:
                i += 1
                continue

            reasons = []
            approach = start[cls.K_APPROACH]
            if approach is None or travelZ < approach:
                reasons.append(cls.REASON_BELOW_APPROACH)
            else:
                protected.update(row[cls.K_IDX] for row in middle)

            following = _nextMotion(end[cls.K_IDX])
            endIsRapid = (following is not None
                          and cls._isZOnlyDown(following, True)
                          and _slower(following)
                          and not _differentFeed(end))
            segments.append(cls._linkSegment(
                start, middle, end, endIsRapid, travelZ, reasons, roundDecimals))
            i = end[cls.K_IDX] + 1

        cuts = [r[cls.K_CUT_Z] for r in rows
                if r[cls.K_CUT_Z] is not None and r[cls.K_IDX] not in protected]
        highestCut = max(cuts, default=-math.inf)
        for segment in segments:
            if segment[cls.KEY_TRAVEL_Z] <= highestCut:
                segment[cls.KEY_PRE_REASONS].append(cls.REASON_NOT_ABOVE_CUTS)

        return segments

    @classmethod
    def _linkSegment(cls, start, middle: list, end, endIsRapid: bool, travelZ: float,
                     reasons: list, roundDecimals: int) -> dict:
        xySteps = []
        totalX = totalY = totalDist = 0.0
        for row in middle:
            dx = (row[cls.K_X] - row[cls.K_PREV_X]) if None not in (row[cls.K_X], row[cls.K_PREV_X]) else 0.0
            dy = (row[cls.K_Y] - row[cls.K_PREV_Y]) if None not in (row[cls.K_Y], row[cls.K_PREV_Y]) else 0.0
            totalX += dx
            totalY += dy
            totalDist += math.hypot(dx, dy)
            xySteps.append({
                cls.S_LINE: row[cls.K_LINENO],
                cls.S_TEXT: row[cls.K_ORIGINAL],
                cls.S_DX: round(dx, roundDecimals),
                cls.S_DY: round(dy, roundDecimals),
                cls.S_DIST: round(math.hypot(dx, dy), roundDecimals),
                cls.S_HAS_Z: bool(row[cls.K_SAW_Z]),
            })

        first, last = middle[0], middle[-1]
        netX = netY = netDist = None
        if None not in (first[cls.K_PREV_X], last[cls.K_X]):
            netX = round(last[cls.K_X] - first[cls.K_PREV_X], roundDecimals)
        if None not in (first[cls.K_PREV_Y], last[cls.K_Y]):
            netY = round(last[cls.K_Y] - first[cls.K_PREV_Y], roundDecimals)
        if netX is not None or netY is not None:
            netDist = round(math.hypot(netX or 0.0, netY or 0.0), roundDecimals)

        final = end if endIsRapid else last
        kept = middle if endIsRapid else middle[:-1]
        return {
            cls.O_START_LINE: start[cls.K_LINENO],
            cls.O_START: start[cls.K_ORIGINAL],
            cls.O_END_LINE: final[cls.K_LINENO],
            cls.O_END: final[cls.K_ORIGINAL],
            cls.O_MIDDLE_LINES: [r[cls.K_LINENO] for r in kept],
            cls.O_MIDDLE: [r[cls.K_ORIGINAL] for r in kept],
            cls.O_MIDDLE_STEPS_COUNT: len(kept),
            cls.O_DZ_UP: round(travelZ - start[cls.K_PREV_Z], roundDecimals),
            cls.O_DZ_DOWN: round(end[cls.K_PREV_Z] - end[cls.K_Z], roundDecimals),
            cls.O_XY_STEPS: xySteps,
            cls.O_TOTAL_DX: round(totalX, roundDecimals),
            cls.O_TOTAL_DY: round(totalY, roundDecimals),
            cls.O_TOTAL_XY_DIST: round(totalDist, roundDecimals),
            cls.O_NET_DX: netX,
            cls.O_NET_DY: netY,
            cls.O_NET_XY_DIST: netDist,
            cls.KEY_TRAVEL_Z: travelZ,
            cls.KEY_UNITS: start[cls.K_UNITS],
            cls.KEY_PRE_REASONS: reasons,
        }


    # Entry / exit segments (issue #5) -----------------------------------
    O_KIND = "kind"
    KIND_LINK = "link"
    KIND_ENTRY = "entry"
    KIND_EXIT = "exit"

    @classmethod
    def _hasAxis(cls, row) -> bool:
        return bool(row[cls.K_SAW_X] or row[cls.K_SAW_Y] or row[cls.K_SAW_Z] or row[cls.K_ARC])

    @classmethod
    def _segment(cls, kind: str, rows: list) -> dict:
        first, last = rows[0], rows[-1]
        return {
            cls.O_KIND: kind,
            cls.O_START_LINE: first[cls.K_LINENO],
            cls.O_START: first[cls.K_ORIGINAL],
            cls.O_END_LINE: last[cls.K_LINENO],
            cls.O_END: last[cls.K_ORIGINAL],
            cls.O_MIDDLE_LINES: [r[cls.K_LINENO] for r in rows[1:-1]],
            cls.O_MIDDLE: [r[cls.K_ORIGINAL] for r in rows[1:-1]],
            cls.KEY_IS_VALID: True,
            cls.KEY_REASONS: [],
        }

    @classmethod
    def parseEntriesAndExits(cls, path: Path) -> list:
        """
        Find the rapids Fusion Personal posts as feed moves at the start and
        end of an operation, which the link rule (Z up -> XY -> Z down)
        cannot see.

        Entry: right after a G0 move, a run of Z-only G1 descents. The first
        one carries the stand-in "rapid" feed. The run is a rapid up to the
        last line before a line that sets a *slower* F (the real plunge),
        and only if the tool then moves in XY (or along an arc) before it
        rises or rapids away. Otherwise it may be a hole whose feed changes
        part-way, and nothing is converted.

        Exit: a Z-only G1 rise that is the last motion before a G0 move, a
        G53/G28/G30 machine move, or the end of the file.

        Single pass. Distances are not checked: entries and exits are
        typically shorter than the link minimum distance.
        """
        segments = []
        lastMotion = None   # effective motion of the last line with axis words
        entryRun = None     # rows of a candidate entry
        entryFeed = None
        pendingEntry = None # an entry waiting for XY motion after its plunge
        exitRun = []        # consecutive Z-only rises: candidate exit

        rows = list(cls._iterPerLine(path))
        if cls._hasFlowControl(rows):
            return []

        for row in rows:
            if not row[cls.K_WORDS]:
                continue
            hasAxis = cls._hasAxis(row)
            motion = row[cls.K_EFFECTIVE_MOTION]
            moves = hasAxis or row[cls.K_MACHINE_MOVE] or row[cls.K_OPAQUE]

            # --- exit: resolve a pending candidate at the next non-rise motion
            if exitRun and moves and not cls._isZOnlyUp(row, True):
                if not row[cls.K_OPAQUE] and (row[cls.K_MACHINE_MOVE] or motion == cls.MOTION.G0):
                    segments.append(cls._segment(cls.KIND_EXIT, exitRun))
                exitRun = []

            # A tool change or a turned axis ends any entry: what follows
            # doesn't show that this plunge led into a cut.
            interrupted = (any(letter == "M" and value in (6.0, 600.0) for letter, value in row[cls.K_WORDS])
                           or any(letter in cls.BLOCKED_WORDS for letter, _ in row[cls.K_WORDS]))
            if interrupted:
                entryRun = pendingEntry = None

            # --- entry: the plunge must lead into XY motion
            if pendingEntry is not None and moves and not cls._isZOnlyDown(row, True):
                cutting = motion in (cls.MOTION.G1, cls.MOTION.G2, cls.MOTION.G3)
                movesXY = row[cls.K_SAW_X] or row[cls.K_SAW_Y] or row[cls.K_ARC]
                if cutting and movesXY and not row[cls.K_OPAQUE] and not row[cls.K_MACHINE_MOVE]:
                    segments.append(cls._segment(cls.KIND_ENTRY, pendingEntry))
                pendingEntry = None

            # --- entry: extend, commit or abort a pending run
            if entryRun is not None:
                if cls._isZOnlyDown(row, True):
                    feed = row[cls.K_LOCAL_FEED]
                    if feed is not None and feed != entryFeed:
                        # The real plunge is slower, so everything before it
                        # was rapid. A faster one means the first was a feed.
                        pendingEntry = entryRun if feed < entryFeed else None
                        entryRun = None
                    else:
                        entryRun.append(row)
                elif moves or row[cls.K_LOCAL_FEED] is not None:
                    entryRun = None  # no feed change seen: leave it alone
                # lines without motion (M-codes etc.) inside a run: abort to be safe
                elif any(letter != cls.WORD.G for letter, _ in row[cls.K_WORDS]):
                    entryRun = None

            # --- start new candidates
            if (entryRun is None and pendingEntry is None and lastMotion == cls.MOTION.G0
                    and cls._isZOnlyDown(row, True) and row[cls.K_LOCAL_FEED] is not None):
                entryRun = [row]
                entryFeed = row[cls.K_LOCAL_FEED]

            if cls._isZOnlyUp(row, True):
                exitRun.append(row)

            if hasAxis:
                lastMotion = motion

        if exitRun:
            segments.append(cls._segment(cls.KIND_EXIT, exitRun))
        return sorted(segments, key=lambda s: s[cls.O_START_LINE])

    @classmethod
    def mergeSegments(cls, links: list, extras: list) -> dict:
        """start line -> end line for all valid segments; links win overlaps."""
        ranges = []
        out = {}
        for seg in list(links) + list(extras):
            if not seg.get(cls.KEY_IS_VALID):
                continue
            start, end = seg[cls.O_START_LINE], seg[cls.O_END_LINE]
            if any(start <= e and s <= end for s, e in ranges):
                continue
            ranges.append((start, end))
            out[start] = end
        return out

    KEY_IS_VALID = "isValid"
    KEY_REASONS = "reasons"
    KEY_PRE_REASONS = "preReasons"
    KEY_TRAVEL_Z = "travelZ"
    KEY_UNITS = "units"
    KEY_DZ_UP = "dZUp"
    KEY_DZ_DOWN = "dZDown"
    KEY_TOTAL_XY_DIST = "totalXYDist"
    KEY_MIDDLE = "middle"
    KEY_Z_DIST = "zDist"
    KEY_EFFECTIVE_DIST = "effectiveDist"
    REASON_ARC_IN_MIDDLE = "arc_in_middle"
    REASON_BELOW_APPROACH = "below_approach_height"
    REASON_NOT_ABOVE_CUTS = "not_above_feed_moves"
    REASON_TOO_SHORT_EFFECTIVE_DIST = "too_short_effectiveDist"

    @classmethod
    def analyze(cls, segments, minDist: float = 20.0):
        """
        Mutates the segment list (from parseFile) by setting:
        - isValid: bool
        - reasons: list[str]
        - zDist: float
        - effectiveDist: float

        Rules:
        - Keep the reasons parseFile found (height of the traverse).
        - Reject if effectiveDist < minDist, where:
                zDist = abs(dZUp) + abs(dZDown)
                effectiveDist = max(totalXYDist, zDist)
          minDist is in mm and converted for a G20 program.
        """
        for segment in segments:
            reasons = list(segment.get(cls.KEY_PRE_REASONS, []))

            # parseFile never puts an arc in a segment; guard it anyway.
            for line in segment.get(cls.KEY_MIDDLE, []) or []:
                words = cls.WORD_RE.findall(strip_inline_comments(line))
                if any(w.upper() == cls.WORD.G and float(v) in (2.0, 3.0) for w, v in words):
                    reasons.append(cls.REASON_ARC_IN_MIDDLE)

            # Rule: calculate effective distance and disqualify if too short
            dZUp = float(segment.get(cls.KEY_DZ_UP, 0.0) or 0.0)
            dZDown = float(segment.get(cls.KEY_DZ_DOWN, 0.0) or 0.0)
            totalXYDist = float(segment.get(cls.KEY_TOTAL_XY_DIST, 0.0) or 0.0)

            zDist = abs(dZUp) + abs(dZDown)
            # Use max (not sum) so moderate XY+Z retracts are not over-rejected.
            effectiveDist = max(totalXYDist, zDist)

            segment[cls.KEY_Z_DIST] = zDist
            segment[cls.KEY_EFFECTIVE_DIST] = effectiveDist

            limit = float(minDist)
            if segment.get(cls.KEY_UNITS) == 20:
                limit /= 25.4
            if effectiveDist < limit:
                reasons.append(cls.REASON_TOO_SHORT_EFFECTIVE_DIST)

            segment[cls.KEY_REASONS] = reasons
            segment[cls.KEY_IS_VALID] = not reasons

        return segments
