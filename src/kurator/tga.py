"""Truevision TGA images as PNG. All input is untrusted.

Colour mapped, true colour and grey images, stored plain or run-length packed. An alpha channel is ignored and
missing data stays black. A TGA has no signature, so only a header that fits together is taken for one.
"""

import struct
from dataclasses import dataclass

from .png import MAX_PIXELS, write_png

HEADER = struct.Struct("<BBBHHBHHHHBB")
MAPPED, TRUE_COLOUR, GREY, PACKED = 1, 2, 3, 8


@dataclass
class _Header:
    ident: int
    kind: int  # MAPPED, TRUE_COLOUR or GREY
    packed: bool
    first: int  # the index of the first colour in the map
    entries: int
    map_bytes: int  # bytes per colour in the map
    width: int
    height: int
    pixel_bytes: int
    descriptor: int


def _header(data: bytes) -> _Header | None:
    if len(data) < HEADER.size:
        return None
    ident, has_map, kind, first, entries, map_bits, _, _, width, height, bits, descriptor = HEADER.unpack_from(data)
    packed, kind = bool(kind & PACKED), kind & ~PACKED
    if has_map not in (0, 1) or kind not in (MAPPED, TRUE_COLOUR, GREY) or descriptor & 0xC0:
        return None
    if has_map and map_bits not in (15, 16, 24, 32):
        return None
    if not has_map and (first or entries or map_bits):
        return None
    if kind == MAPPED and not (has_map and entries and bits == 8):
        return None
    if kind == TRUE_COLOUR and bits not in (15, 16, 24, 32):
        return None
    if kind == GREY and bits != 8:
        return None
    if not width or not height or width * height > MAX_PIXELS:
        return None
    return _Header(ident, kind, packed, first, entries if has_map else 0, (map_bits + 7) // 8, width, height,
                   (bits + 7) // 8, descriptor)


def is_tga(data: bytes) -> bool:
    return _header(data) is not None


def _rgb(value: bytes) -> bytes:
    """One colour of 15 or 16 bits (five each), or of 24 or 32 bits (blue, green, red)."""
    if len(value) == 2:
        word = value[0] | value[1] << 8
        return bytes((five << 3 | five >> 2) for five in (word >> 10 & 31, word >> 5 & 31, word & 31))
    return value[2::-1]


def _unpacked(data: bytes, start: int, size: int, step: int) -> bytes:
    """Run-length packets: a count byte, then one pixel to repeat (high bit set) or that many pixels."""
    output, pos = bytearray(), start
    while pos < len(data) and len(output) < size:
        count = (data[pos] & 0x7F) + 1
        if data[pos] & 0x80:
            pixel = data[pos + 1:pos + 1 + step]
            if len(pixel) == step:
                output += pixel * count
            pos += 1 + step
        else:
            output += data[pos + 1:pos + 1 + count * step]
            pos += 1 + count * step
    return bytes(output[:size])


def tga_to_png(data: bytes) -> bytes | None:
    head = _header(data)
    if head is None:
        return None
    start = HEADER.size + head.ident
    colours = {
        head.first + index: _rgb(data[start + index * head.map_bytes:start + (index + 1) * head.map_bytes])
        for index in range(head.entries)
        if start + (index + 1) * head.map_bytes <= len(data)
    }
    start += head.entries * head.map_bytes
    step = head.pixel_bytes
    size = head.width * head.height * step
    raster = _unpacked(data, start, size, step) if head.packed else data[start:start + size]
    black = b"\0\0\0"
    rows = []
    for y in range(head.height):
        line = raster[y * head.width * step:(y + 1) * head.width * step]
        line = line[:len(line) - len(line) % step]
        if head.kind == MAPPED:
            row = [colours.get(index, black) for index in line]
        elif head.kind == GREY:
            row = [bytes((value, value, value)) for value in line]
        else:
            row = [_rgb(line[x:x + step]) for x in range(0, len(line), step)]
        row += [black] * (head.width - len(row))
        if head.descriptor & 0x10:  # stored from right to left
            row.reverse()
        rows.append(b"".join(row))
    if not head.descriptor & 0x20:  # stored from the bottom up
        rows.reverse()
    return write_png(head.width, head.height, rows)
