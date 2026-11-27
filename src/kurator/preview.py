"""Makes legacy file formats visible in the browser. All input is untrusted."""

import html
import re
import struct
from collections import Counter

from .ilbm import ilbm_to_png, is_ilbm
from .png import MAX_PIXELS, write_png
from .tga import is_tga, tga_to_png
from .textcodec import DEFAULT_ENCODING, reading_text

MAX_TEXT_BYTES = 1_000_000
_ANSI_MAX_ROWS = 2000
_ANSI_COLS = 80
_ANSI_SEQ = re.compile(r"\x1b\[([0-9;?]*)([A-Za-z])")
_EGA_PALETTE = bytes.fromhex(
    "000000 0000aa 00aa00 00aaaa aa0000 aa00aa aa5500 aaaaaa"
    "555555 5555ff 55ff55 55ffff ff5555 ff55ff ffff55 ffffff".replace(" ", "")
)
_ANSI_TO_VGA = (0, 4, 2, 6, 1, 5, 3, 7)
_SCREEN_ROW_BYTES = _ANSI_COLS * 2
_SCREEN_MIN_PRINTABLE = 0.8
_SCREEN_MIN_DOMINANT_ATTRIBUTE = 0.3
# Python's CP437 maps the low codes to control characters, but DOS screens show these glyphs.
_CP437_SCREEN = dict(enumerate(" ☺☻♥♦♣♠•◘○◙♂♀♪♫☼►◄↕‼¶§▬↨↑↓→←∟↔▲▼"))
_CP437_SCREEN[0x7F] = "⌂"
# In an ANSI stream, tab, line breaks and escape keep their control meaning.
_CP437_GLYPHS = {code: glyph for code, glyph in _CP437_SCREEN.items() if code not in (9, 10, 13, 27)}


def image_type(data: bytes) -> str | None:
    """Only formats on this list are ever served to the browser as images. SVG is not one of them."""
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:2] == b"BM" and len(data) > 54:
        return "image/bmp"
    return None


def is_pcx(data: bytes) -> bool:
    return len(data) > 128 and data[0] == 10 and data[1] in (0, 2, 3, 4, 5) and data[2] == 1


def _pcx_unpack(data: bytes, needed: int) -> bytes:
    output = bytearray()
    pos = 128
    size = len(data)
    while pos < size and len(output) < needed:
        byte = data[pos]
        pos += 1
        if byte >= 0xC0 and pos < size:
            output.extend(data[pos:pos + 1] * (byte & 0x3F))
            pos += 1
        else:
            output.append(byte)
    output.extend(b"\0" * (needed - len(output)))
    return bytes(output)


def pcx_to_png(data: bytes) -> bytes | None:
    """Decodes the PCX variants of the DOS era. Missing data stays black."""
    if not is_pcx(data):
        return None
    bits, xmin, ymin, xmax, ymax = struct.unpack_from("<BHHHH", data, 3)
    planes, per_line = data[65], struct.unpack_from("<H", data, 66)[0]
    width, height = xmax - xmin + 1, ymax - ymin + 1
    if width <= 0 or height <= 0 or width * height > MAX_PIXELS or not per_line or not planes:
        return None
    if per_line * planes * height > MAX_PIXELS * 4:
        return None
    if bits == 8 and planes == 1:
        palette = data[-768:] if len(data) > 769 and data[-769] == 12 else bytes(i for g in range(256) for i in (g, g, g))
        raster = _pcx_unpack(data, per_line * height)
        rows = []
        for y in range(height):
            line = raster[y * per_line:y * per_line + width]
            rows.append(b"".join(palette[v * 3:v * 3 + 3] for v in line))
        return write_png(width, height, rows)
    if bits == 8 and planes == 3:
        raster = _pcx_unpack(data, per_line * 3 * height)
        rows = []
        for y in range(height):
            base = y * per_line * 3
            red = raster[base:base + width]
            green = raster[base + per_line:base + per_line + width]
            blue = raster[base + 2 * per_line:base + 2 * per_line + width]
            rows.append(bytes(c for triple in zip(red, green, blue) for c in triple))
        return write_png(width, height, rows)
    if bits == 1 and 1 <= planes <= 4:
        palette = data[16:64] if planes > 1 else b"\0\0\0\xff\xff\xff" + b"\0" * 42
        raster = _pcx_unpack(data, per_line * planes * height)
        rows = []
        for y in range(height):
            base = y * per_line * planes
            row = bytearray()
            for x in range(width):
                value = 0
                for plane in range(planes):
                    packed = raster[base + plane * per_line + x // 8]
                    value |= ((packed >> (7 - x % 8)) & 1) << plane
                row += palette[value * 3:value * 3 + 3]
            rows.append(bytes(row))
        return write_png(width, height, rows)
    return None


# Formats the browser cannot show, each as (recognise, convert to PNG). A new one goes into a module of its own.
# TGA stands last: it has no signature.
_CONVERTERS = ((is_pcx, pcx_to_png), (is_ilbm, ilbm_to_png), (is_tga, tga_to_png))


def is_convertible(data: bytes) -> bool:
    return any(recognise(data) for recognise, _ in _CONVERTERS)


def converted_image(data: bytes) -> bytes | None:
    """The image as PNG, or None if it is none of these formats or a variant that is not supported."""
    for recognise, convert in _CONVERTERS:
        if recognise(data):
            return convert(data)
    return None


def is_previewable_image(data: bytes, names: list[str]) -> bool:
    """True if the review shows these bytes as a picture. A TGA header can occur by chance, so one of the names
    must call the content a TGA."""
    if image_type(data) is not None or is_pcx(data) or is_ilbm(data):
        return True
    return is_tga(data) and any(name.upper().endswith(".TGA") for name in names)


def ansi_mode(data: bytes, name: str) -> str | None:
    """Tells how to show text-mode art: "ansi", "textmode" (raw screen memory) or None.

    NUL bytes do not rule out ANSI art: SAUCE metadata and many editors produce them.
    """
    has_codes = b"\x1b[" in data
    if name.upper().endswith(".ANS"):
        if has_codes or looks_like_text(data):
            return "ansi"
        return "textmode" if data and len(data) % _SCREEN_ROW_BYTES == 0 and any(data) else None
    if name.upper().endswith(".BIN") and not looks_like_text(data) and _looks_like_screen(data):
        return "textmode"
    return "ansi" if looks_like_text(data) and b"\x1b[" in data[:4096] else None


def _looks_like_screen(data: bytes) -> bool:
    """.BIN says little about a file, so its content must show the pattern of screen memory:
    whole rows, mostly printable characters, and a few attributes dominating."""
    if not data or len(data) % _SCREEN_ROW_BYTES or len(data) > MAX_TEXT_BYTES:
        return False
    characters, attributes = data[0::2], data[1::2]
    printable = sum(1 for code in characters if code >= 32) / len(characters)
    dominant = max(Counter(attributes).values()) / len(attributes)
    return printable >= _SCREEN_MIN_PRINTABLE and dominant >= _SCREEN_MIN_DOMINANT_ATTRIBUTE


def _cells_to_html(cells: dict[tuple[int, int], tuple[str, int, int]]) -> str:
    last_row = max((r for r, _ in cells), default=0)
    columns_by_row: dict[int, int] = {}
    for y, x in cells:
        columns_by_row[y] = max(columns_by_row.get(y, 0), x + 1)
    lines = []
    for y in range(last_row + 1):
        parts = []
        current = None
        for x in range(columns_by_row.get(y, 0)):
            char, cell_fg, cell_bg = cells.get((y, x), (" ", 7, 0))
            style = (cell_fg, cell_bg)
            if style != current:
                if current is not None:
                    parts.append("</span>")
                parts.append(f'<span class="f{cell_fg} b{cell_bg}">')
                current = style
            parts.append(html.escape(char))
        if current is not None:
            parts.append("</span>")
        lines.append("".join(parts))
    return "\n".join(lines)


def render_textmode(data: bytes) -> str:
    """Shows raw VGA screen memory: 80 columns of character and attribute byte pairs."""
    cells = {}
    size = min(len(data), MAX_TEXT_BYTES)
    for offset in range(0, size - 1, 2):
        row, column = divmod(offset // 2, _ANSI_COLS)
        if row >= _ANSI_MAX_ROWS:
            break
        char = bytes([data[offset]]).decode("cp437").translate(_CP437_SCREEN)
        attribute = data[offset + 1]
        cells[(row, column)] = (char, attribute & 15, (attribute >> 4) & 7)
    return _cells_to_html(cells)


def render_ansi(data: bytes) -> str:
    """Plays back ANSI art on an 80-column grid and returns safe HTML."""
    text = data[:MAX_TEXT_BYTES].split(b"\x1a", 1)[0].decode("cp437").translate(_CP437_GLYPHS)
    cells: dict[tuple[int, int], tuple[str, int, int]] = {}
    row = col = 0
    saved = (0, 0)
    fg, bg, bold = 7, 0, False
    pos = 0

    def put(char: str) -> None:
        nonlocal row, col
        if char == "\n":
            row, col = row + 1, 0
        elif char == "\r":
            col = 0
        elif char == "\t":
            col = min(col + 8 - col % 8, _ANSI_COLS - 1)
        elif row < _ANSI_MAX_ROWS:
            cells[(row, col)] = (char, fg + 8 if bold else fg, bg)
            col += 1
            if col >= _ANSI_COLS:
                row, col = row + 1, 0

    while pos < len(text):
        match = _ANSI_SEQ.search(text, pos)
        for char in text[pos:match.start() if match else len(text)]:
            put(char)
        if not match:
            break
        pos = match.end()
        args = [int(a) if a.isdigit() else 0 for a in match.group(1).replace("?", "").split(";")]
        first = args[0] if args else 0
        command = match.group(2)
        if command == "m":
            for code in args:
                if code == 0:
                    fg, bg, bold = 7, 0, False
                elif code == 1:
                    bold = True
                elif 30 <= code <= 37:
                    fg = _ANSI_TO_VGA[code - 30]
                elif 40 <= code <= 47:
                    bg = _ANSI_TO_VGA[code - 40]
        elif command in "Hf":
            row = min(max(first, 1) - 1, _ANSI_MAX_ROWS)
            col = min(max(args[1] if len(args) > 1 else 1, 1) - 1, _ANSI_COLS - 1)
        elif command == "A":
            row = max(row - max(first, 1), 0)
        elif command == "B":
            row = min(row + max(first, 1), _ANSI_MAX_ROWS)
        elif command == "C":
            col = min(col + max(first, 1), _ANSI_COLS - 1)
        elif command == "D":
            col = max(col - max(first, 1), 0)
        elif command == "J" and first == 2:
            cells.clear()
            row = col = 0
        elif command == "s":
            saved = (row, col)
        elif command == "u":
            row, col = saved

    return _cells_to_html(cells)


def decode_text(data: bytes, encoding: str = DEFAULT_ENCODING) -> str:
    """The text as the owner reads and marks it (ADR-0022). Control characters are not passed through."""
    return reading_text(data, encoding)


def looks_like_text(data: bytes) -> bool:
    sample = data[:8192]
    if not sample or b"\0" in sample:
        return False
    printable = sum(1 for b in sample if b >= 32 or b in (9, 10, 12, 13, 26, 27))
    return printable / len(sample) > 0.9


def hex_dump(data: bytes, limit: int = 1024) -> str:
    lines = []
    for start in range(0, min(len(data), limit), 16):
        chunk = data[start:start + 16]
        hexed = " ".join(f"{b:02x}" for b in chunk)
        chars = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        lines.append(f"{start:08x}  {hexed:<47}  {chars}")
    return "\n".join(lines)
