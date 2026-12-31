"""
Shared G-code helpers used by parsing and tests.

Kept free of Fusion imports so unit tests can exercise matching logic
without Autodesk Fusion installed.
"""
from __future__ import annotations
import re
import time
from pathlib import Path


def parse_code_list(raw: str | None) -> set[str]:
    """
    Split a newline-separated G/M code setting into exact tokens.

    Settings are stored as multi-line strings such as ``\"M5\\nM9\\nM30\"``.
    Matching with ``\"M3\" in raw`` is unsafe because ``M30`` contains ``M3``.
    """
    if not raw:
        return set()
    # One per line, but spaces, commas and leading zeros (M05) are accepted too.
    return {re.sub(r"^([GM])0+(?=\d)", r"\1", token)
            for token in re.split(r"[\s,;]+", str(raw).upper()) if token}


def code_in_list(code: str, raw: str | None) -> bool:
    """Return True if ``code`` (e.g. ``M3`` or ``G21``) is an exact entry in ``raw``."""
    return code.strip().upper() in parse_code_list(raw)


def is_percent_line(line: str) -> bool:
    """True when the line is only a LinuxCNC percent delimiter (``%`` / ``%%``)."""
    stripped = line.strip()
    return stripped in ("%", "%%")


def is_tail_gap_line(line: str) -> bool:
    """
    True for blanks, ``%`` / ``%%``, and full-line comments.

    These may appear inside an ending sequence (or after ``M30``) and must
    not cancel a trailing end-code run.
    """
    return is_percent_line(line) or not strip_inline_comments(line).strip()


# Comments LinuxCNC acts on; they must not be lost with the dropped header.
_ACTIVE_COMMENT_RE = re.compile(
    r"\(\s*(?:MSG|DEBUG|PRINT|LOG|LOGOPEN|LOGAPPEND|LOGCLOSE|PROBEOPEN|PROBECLOSE|ABORT)\b", re.IGNORECASE)


def is_body_content(line: str) -> bool:
    """True for code, or a comment that does something (``(MSG, ...)``)."""
    if is_percent_line(line):
        return False
    return bool(strip_inline_comments(line).strip() or _ACTIVE_COMMENT_RE.search(line))


_O_CALL_RE = re.compile(r"^\s*(?:N\s*\d+\s*)?O\s*(?:<[^>]*>|\d+)\s*CALL\b", re.IGNORECASE)


def is_o_call_line(line: str) -> bool:
    """True for a LinuxCNC subroutine call, e.g. ``o<park_after_job> call``."""
    return bool(_O_CALL_RE.match(strip_inline_comments(line)))


_PARK_CALL_RE = re.compile(r"^\s*(?:N\s*\d+\s*)?O\s*<[^>]*PARK[^>]*>\s*CALL\b", re.IGNORECASE)


def is_park_call_line(line: str) -> bool:
    """True for ``o<park_after_job> call``: part of the ending even without M9."""
    return bool(_PARK_CALL_RE.match(strip_inline_comments(line)))


_PROGRAM_END_RE = re.compile(r"M\s*0*(?:2|30)(?![0-9.])", re.IGNORECASE)


def is_program_end_line(line: str) -> bool:
    """True when the line holds M2 or M30."""
    return bool(_PROGRAM_END_RE.search(strip_inline_comments(line)))


def sanitize_comment_text(text: str) -> str:
    """
    Make arbitrary text safe inside a LinuxCNC ``(...)`` comment.

    Parentheses cannot be nested in RS-274 comments; replace them so operation
    names and other injected text cannot break parsing.
    """
    return str(text).replace("(", "[").replace(")", "]")


def format_comment(text: str) -> str:
    """Format sanitized text as a full-line LinuxCNC comment."""
    return f"({sanitize_comment_text(text)})"


def strip_inline_comments(line: str) -> str:
    """
    Remove parenthetical and semicolon comments from a G-code line.

    LinuxCNC does not support nested ``(...)`` comments. Stripping before
    appending our own markers avoids invalid multi-comment lines such as
    ``G1 Z5. (retract) (Rapid movement start)``.
    """
    result: list[str] = []
    i = 0
    while i < len(line):
        ch = line[i]
        if ch == "(":
            depth = 1
            i += 1
            while i < len(line) and depth > 0:
                if line[i] == "(":
                    depth += 1
                elif line[i] == ")":
                    depth -= 1
                i += 1
            continue
        if ch == ";":
            break
        result.append(ch)
        i += 1
    return re.sub(r"[ \t]+", " ", "".join(result)).rstrip()


def format_a_axis_angle(angle: float) -> str:
    """Format an A-axis angle, stripping trailing zeros (``90.000`` → ``90``)."""
    text = f"{float(angle):.3f}".rstrip("0").rstrip(".")
    return text if text not in ("", "-", "-0") else "0"


def should_inject_synthetic_a_axis(*, has_native_rotation: bool, rotation_angle: float | None) -> bool:
    """
    True when this add-in must write A-axis motion itself.

    Fusion only posts ``G0 A0`` when the NC Program's machine has a 4th axis.
    Without a machine definition the posted op has no A-word, so indexed
    rotation between setups would otherwise be silently dropped. A rotation
    angle of ``0`` is valid (first setup / A home).
    """
    return (not has_native_rotation) and rotation_angle is not None


def format_a_axis_rotation_block(
    angle: float,
    *,
    retract_y: bool = False,
    y_coordinate: float | int = 0,
    include_retract: bool = True,
    inch: bool = False,
) -> list[str]:
    """
    Lines that retract Z and rotate A to ``angle``.

    Z is always retracted before A moves. ``include_retract`` is False for the
    first setup, which gets the Z retract only: no Y move and no "between
    setups" comment. ``inch`` is True for a G20 program (3 mm = 0.12 in).
    """
    z = "-0.12" if inch else "-3"
    lines: list[str] = []
    if include_retract:
        lines.append(format_comment("Rotating A-axis between setups"))
    if include_retract and retract_y:
        lines.append(f"G90 G53 G0 Z{z} Y{y_coordinate}")
    else:
        lines.append(f"G90 G53 G0 Z{z}")
    lines.append(f"G90 G54 G0 A{format_a_axis_angle(angle)}")
    return lines


def filter_merged_source_line(line: str) -> str | None:
    """
    Return ``None`` to drop a line when stitching posted operation files.

    Percent delimiters are stripped from merged output. LinuxCNC only allows
    ``%`` as the first and last non-blank lines of a file; djr_batchpost injects
    its own header comments before the post-processor header, which would leave
    a stray ``%`` in the body. ``M30`` / ``M2`` make percent wrapping optional.
    """
    if is_percent_line(line):
        return None
    return line


def line_matches_end_codes(line: str, end_codes: str | None) -> bool:
    """
    True if the first G/M word on the line is an exact ``END_CODES`` entry.

    Leading ``N`` words and ``(...)`` comments are ignored. ``T15 M600`` does
    not match because the first word is ``T``, not an end code.
    """
    clean = strip_inline_comments(line)
    clean = re.sub(r"^\s*N\d+\s*", "", clean, flags=re.IGNORECASE)
    match = re.match(r"\s*([GM])0*(\d+)", clean, flags=re.IGNORECASE)
    if not match:
        return False
    token = f"{match.group(1).upper()}{int(match.group(2))}"
    return code_in_list(token, end_codes)


def update_trailing_end_sequence(
    current_tail: int,
    *,
    is_end_code: bool,
    is_significant: bool,
    line_number: int,
) -> int:
    """
    Track the start of a trailing M5/M9/M30 (or custom) ending sequence.

    Fusion LinuxCNC posts ``M9`` at the *start* of an operation (coolant off
    before the tool change) as well as using ``M30`` at the end. The first
    matching end code is therefore not the program tail.

    Rules:
    - An end-code line starts a candidate if none is open, otherwise keeps it.
    - A significant body line (motion, tool change, etc.) clears the candidate.
    - Gap lines (blank / comment / ``%``) leave the candidate unchanged.
    """
    if is_end_code:
        return current_tail if current_tail != -1 else line_number
    if is_significant:
        return -1
    return current_tail


def coalesce_min_distance(value, default: float = 20.0) -> float:
    """
    Resolve the rapid-move minimum distance setting.

    Uses a truthy fallback (``or``), not bitwise OR. Bitwise ``|`` turns
    user values such as ``15`` into ``31`` (``15 | 20``).
    """
    if value is None:
        return float(default)
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return float(default)
    return numeric if numeric != 0 else float(default)


def normalize_nc_extension(ext: str | None) -> str:
    """Return a leading-dot extension, defaulting to ``.nc``."""
    text = str(ext or "").strip()
    if not text:
        return ".nc"
    return text if text.startswith(".") else f".{text}"


def snapshot_files(folder: Path) -> set[Path]:
    """File paths currently in ``folder`` (empty set if it does not exist)."""
    try:
        return {p for p in folder.iterdir() if p.is_file()}
    except OSError:
        return set()


class PostFailedError(Exception):
    """The post processor left a ``.failed`` file instead of a program."""


# Files a post leaves next to (or instead of) its output; never a program.
_NOT_OUTPUT_SUFFIXES = (".failed", ".log")


def _raise_if_failed(expected: Path, files: list[Path], before: set[Path] | None) -> None:
    for path in files:
        if path.suffix.lower() != ".failed":
            continue
        if path.stem == expected.stem or (before is not None and path not in before):
            try:
                detail = path.read_text(encoding="utf-8", errors="replace").strip()[:500]
            except OSError:
                detail = ""
            raise PostFailedError(f"the post processor reported a failure ({path.name}). {detail}".strip())


def find_posted_output(expected: Path, *, before: set[Path] | None = None) -> Path | None:
    """
    Locate the file Fusion actually wrote.

    Fusion may use ``nc_program_nc_extension`` instead of the CPS extension,
    omit a leading dot, or ignore the uuid filename we requested. ``.failed``
    and ``.log`` files are never returned; a ``.failed`` file for this post
    raises ``PostFailedError``, even if partial output exists.
    """
    folder = expected.parent
    try:
        files = [p for p in folder.iterdir() if p.is_file()]
    except OSError:
        return None
    _raise_if_failed(expected, files, before)
    files = [p for p in files if p.suffix.lower() not in _NOT_OUTPUT_SUFFIXES]

    if expected.exists() and expected.is_file() and expected.stat().st_size > 0:
        return expected

    stem_matches = [p for p in files if p.stem == expected.stem and p.stat().st_size > 0]
    if len(stem_matches) == 1:
        return stem_matches[0]
    if stem_matches:
        return max(stem_matches, key=lambda p: p.stat().st_mtime)

    if before is not None:
        new_files = [p for p in files if p not in before and p.stat().st_size > 0]
        if len(new_files) == 1:
            return new_files[0]
        if new_files:
            return max(new_files, key=lambda p: p.stat().st_mtime)
    return None


def normalize_encoding(path: Path) -> None:
    """
    Rewrite a posted file as UTF-8 if it isn't already.

    Comments may hold characters such as a degree or diameter sign. Everything
    after this step reads and writes UTF-8, whatever Windows' own code page is.
    """
    data = path.read_bytes()
    try:
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = data.decode("utf-16")
        else:
            text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    encoded = text.encode("utf-8")
    if encoded != data:
        path.write_bytes(encoded)


def wait_for_post_output(
    path: Path,
    *,
    delay: float = 0.2,
    max_loops: int = 10,
    stable_reads: int = 3,
    min_bytes: int = 32,
    require_end_marker: str | None = None,
) -> bool:
    """
    Wait until Fusion finishes writing a post-processor output file.

    ``Path.exists()`` alone is not enough: Fusion often creates an empty
    (or partial) file first, then streams the rest. Rapid analysis that
    runs against that partial file finds nothing, while the later body
    parse sees the completed file — so restore-rapids appears "on" but
    never rewrites any moves.

    Completion is a stable size of at least ``min_bytes``. Do not require
    ``M30``: MillenniumOS and other posts end with ``M0`` / ``M5.9`` / ``%``
    and would otherwise be reported as "output file was not created".
    ``require_end_marker`` is kept for callers that still want that check.
    """
    loops = 0
    last_size = -1
    stable = 0
    marker = (require_end_marker or "").strip().upper()

    while loops < max_loops:
        loops += 1
        if not path.exists() or not path.is_file():
            last_size = -1
            stable = 0
            time.sleep(delay * loops)
            continue

        try:
            size = path.stat().st_size
        except OSError:
            last_size = -1
            stable = 0
            time.sleep(delay * loops)
            continue

        if size < min_bytes:
            last_size = size
            stable = 0
            time.sleep(delay * loops)
            continue

        has_marker = True
        if marker:
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                last_size = -1
                stable = 0
                time.sleep(delay * loops)
                continue
            has_marker = marker in text.upper()

        if size == last_size and has_marker:
            stable += 1
            if stable >= stable_reads:
                return True
        else:
            last_size = size
            stable = 1 if has_marker else 0

        time.sleep(delay)

    if not (path.exists() and path.is_file()):
        return False
    try:
        if path.stat().st_size < min_bytes:
            return False
        if marker:
            return marker in path.read_text(encoding="utf-8", errors="replace").upper()
        return True
    except OSError:
        return False


_NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
_FEED_WORD_RE = re.compile(rf"\s*F\s*{_NUMBER}", re.IGNORECASE)
# G0 / G1 / G00 / G01 anywhere on the line, spaces optional (not G10, G17, G43, G1.5, ...).
_ANY_MOTION_G_RE = re.compile(r"G\s*0*[01](?:\.0*)?(?![0-9.])", re.IGNORECASE)
_LINE_NUMBER_RE = re.compile(r"^(N\s*\d+)\s*(.*)$", re.IGNORECASE)
_FEED_VALUE_RE = re.compile(rf"F\s*({_NUMBER})", re.IGNORECASE)


def last_feed_word(line: str) -> str | None:
    """The F value written on ``line`` (comments ignored), e.g. ``'3600.'``."""
    found = _FEED_VALUE_RE.findall(strip_inline_comments(line))
    return found[-1] if found else None


def rapid_end_line(feed: str | None) -> str:
    """
    Marker that switches back to feed motion after a restored rapid.

    ``feed`` is the last F removed from the rapid's lines. Writing it back
    leaves the active feed exactly as the original program had it, so a
    following cutting line without its own F doesn't run at an older feed.
    """
    return f"G1 F{feed} (Rapid movement end)\n" if feed else "G1 (Rapid movement end)\n"


def strip_feed_words(line: str) -> str:
    """Remove F-words so restored rapids are not capped at feed rate."""
    return _FEED_WORD_RE.sub("", line)


def to_rapid_line(line: str) -> str:
    """
    A line inside a restored rapid: feed words removed and any G1 turned into
    G0, without comments.
    """
    working = strip_feed_words(strip_inline_comments(line.rstrip("\r\n")))
    working = _ANY_MOTION_G_RE.sub("G0", working)
    return re.sub(r"[ \t]+", " ", working).strip()


def force_rapid_start_line(line: str) -> str:
    """
    Rewrite a retract/traverse line as ``G0`` and mark it as a restored rapid.

    Handles modal lines such as `` Z5.`` (leading spaces, no G-word) and words
    written without spaces (``N35G1Z5.``).
    """
    has_motion = _ANY_MOTION_G_RE.search(strip_inline_comments(line))
    working = to_rapid_line(line)
    if not has_motion:
        # Modal axis words (" Z5." / "X10 Y20") need an explicit G0.
        numbered = _LINE_NUMBER_RE.match(working)
        if numbered:
            working = f"{numbered.group(1)} G0 {numbered.group(2)}"
        else:
            working = "G0 " + working
    return f"{working} (Rapid movement start)\n"
