"""IFF images of the Amiga and DOS paint programs as PNG: ILBM (bit planes) and PBM (one byte a pixel). All
input is untrusted.

Up to eight planes with a colour map, including extra half-brite, and 24 planes of true colour; plain or
ByteRun1 packed. Hold-and-modify images are not converted. Missing data stays black.
"""

import struct
from dataclasses import dataclass

from .png import MAX_PIXELS, write_png

HAM, HALF_BRITE = 0x800, 0x80  # bits of the Amiga view mode (chunk CAMG)
MASK_PLANE = 1


@dataclass
class _Image:
    chunky: bool
    width: int
    height: int
    planes: int
    mask: bool
    packed: bool
    mode: int
    colours: bytes
    body: bytes


def _chunks(data: bytes) -> dict[bytes, bytes]:
    """The first chunk of each kind. A chunk that claims more than there is takes what there is."""
    found, pos = {}, 12
    while pos + 8 <= len(data):
        name, size = data[pos:pos + 4], struct.unpack_from(">I", data, pos + 4)[0]
        found.setdefault(name, data[pos + 8:pos + 8 + size])
        pos += 8 + size + size % 2
    return found


def _image(data: bytes) -> _Image | None:
    if data[:4] != b"FORM" or data[8:12] not in (b"ILBM", b"PBM "):
        return None
    chunks = _chunks(data)
    head, body = chunks.get(b"BMHD", b""), chunks.get(b"BODY")
    if len(head) < 11 or body is None:
        return None
    width, height = struct.unpack_from(">HH", head)
    planes, masking, compression = head[8], head[9], head[10]
    mode = int.from_bytes(chunks.get(b"CAMG", b"")[:4], "big")
    chunky = data[8:12] == b"PBM "
    supported = planes == 8 if chunky else 1 <= planes <= 8 or planes == 24
    if not supported or compression not in (0, 1) or mode & HAM:
        return None
    if not width or not height or width * height > MAX_PIXELS:
        return None
    return _Image(chunky, width, height, planes, masking == MASK_PLANE, compression == 1, mode,
                  chunks.get(b"CMAP", b""), body)


def is_ilbm(data: bytes) -> bool:
    return _image(data) is not None


def _byte_run(data: bytes, size: int) -> bytes:
    """ByteRun1: n from 0 to 127 copies n+1 bytes, from 129 repeats the next byte 257-n times, 128 does nothing."""
    output, pos = bytearray(), 0
    while pos < len(data) and len(output) < size:
        code = data[pos]
        pos += 1
        if code < 128:
            output += data[pos:pos + code + 1]
            pos += code + 1
        elif code > 128:
            output += data[pos:pos + 1] * (257 - code)
            pos += 1
    return bytes(output[:size])


def _palette(image: _Image) -> list[bytes]:
    """A colour for every value a pixel can have. Without a colour map the values are shown as grey."""
    count = 1 << image.planes
    if image.colours:
        colours = [image.colours[i * 3:i * 3 + 3] for i in range(min(len(image.colours) // 3, count))]
    else:
        colours = [bytes((v, v, v)) for v in (i * 255 // (count - 1) for i in range(count))]
    if image.mode & HALF_BRITE and image.planes == 6:
        colours = (colours + [b"\0\0\0"] * 32)[:32]
        colours += [bytes(part // 2 for part in colour) for colour in colours]
    return colours + [b"\0\0\0"] * (count - len(colours))


def _joined(line: bytes, width: int, planes: int, plane_bytes: int) -> list[int]:
    """The pixel values of one row stored as bit planes, the lowest plane first."""
    values = [0] * width
    for plane in range(planes):
        bits = line[plane * plane_bytes:(plane + 1) * plane_bytes]
        for x in range(min(width, len(bits) * 8)):
            if bits[x // 8] & (0x80 >> x % 8):
                values[x] |= 1 << plane
    return values


def ilbm_to_png(data: bytes) -> bytes | None:
    image = _image(data)
    if image is None:
        return None
    width = image.width
    plane_bytes = (width + 15) // 16 * 2
    if image.chunky:
        stride = width + width % 2
    else:
        stride = plane_bytes * (image.planes + image.mask)
    size = stride * image.height
    raster = _byte_run(image.body, size) if image.packed else image.body[:size]
    palette = _palette(image) if image.planes <= 8 else None
    rows = []
    for y in range(image.height):
        line = raster[y * stride:(y + 1) * stride]
        if not line:
            rows.append(bytes(width * 3))
            continue
        if image.chunky:
            values = list(line[:width])
        else:
            values = _joined(line, width, image.planes, plane_bytes)
        if palette is None:  # 24 planes: eight of red, then green, then blue, each lowest bit first
            row = [bytes((v & 255, v >> 8 & 255, v >> 16 & 255)) for v in values]
        else:
            row = [palette[v] for v in values]
        row += [b"\0\0\0"] * (width - len(row))
        rows.append(b"".join(row))
    return write_png(width, image.height, rows)
