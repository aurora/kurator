"""Old image formats that the browser cannot show, turned into PNG: TGA and IFF (ILBM, PBM)."""

import struct
import sys
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.ilbm import ilbm_to_png, is_ilbm
from kurator.preview import converted_image, is_convertible, is_previewable_image
from kurator.tga import is_tga, tga_to_png

RED, GREEN, BLUE, WHITE, BLACK = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255), (0, 0, 0)


def pixels(png):
    """The rows of an RGB PNG written without filters, as lists of triples."""
    width, height = struct.unpack(">II", png[16:24])
    body, pos = b"", 8
    while pos < len(png):
        size = struct.unpack(">I", png[pos:pos + 4])[0]
        if png[pos + 4:pos + 8] == b"IDAT":
            body += png[pos + 8:pos + 8 + size]
        pos += 12 + size
    raw = zlib.decompress(body)
    stride = 1 + width * 3
    return [[tuple(raw[y * stride + 1 + x * 3:y * stride + 4 + x * 3]) for x in range(width)] for y in range(height)]


def tga(kind, width, height, bits, body, colormap=b"", map_bits=0, first=0, descriptor=0, ident=b""):
    entries = len(colormap) // ((map_bits + 7) // 8) if map_bits else 0
    header = struct.pack(
        "<BBBHHBHHHHBB", len(ident), 1 if map_bits else 0, kind, first, entries, map_bits, 0, 0, width, height, bits,
        descriptor,
    )
    return header + ident + colormap + body


def bgr(*colours):
    return b"".join(bytes((c[2], c[1], c[0])) for c in colours)


class Tga(unittest.TestCase):
    def test_true_colour_is_stored_bottom_row_first_unless_the_header_says_top(self):
        body = bgr(RED, GREEN, BLUE, WHITE)
        self.assertEqual(pixels(tga_to_png(tga(2, 2, 2, 24, body, ident=b"made here"))), [[BLUE, WHITE], [RED, GREEN]])
        self.assertEqual(pixels(tga_to_png(tga(2, 2, 2, 24, body, descriptor=0x20))), [[RED, GREEN], [BLUE, WHITE]])
        self.assertEqual(pixels(tga_to_png(tga(2, 2, 2, 24, body, descriptor=0x30))), [[GREEN, RED], [WHITE, BLUE]])

    def test_sixteen_and_thirty_two_bits(self):
        words = struct.pack("<HHH", 31 << 10, 31 << 5, 0x8000 | 31)
        self.assertEqual(pixels(tga_to_png(tga(2, 3, 1, 16, words))), [[RED, GREEN, BLUE]])
        self.assertEqual(pixels(tga_to_png(tga(2, 1, 1, 32, bgr(GREEN) + b"\x00"))), [[GREEN]])

    def test_a_colour_map_and_grey(self):
        data = tga(1, 3, 1, 8, bytes([5, 6, 99]), colormap=bgr(RED, BLUE), map_bits=24, first=5)
        self.assertEqual(pixels(tga_to_png(data)), [[RED, BLUE, BLACK]])  # an index outside the map stays black
        self.assertEqual(pixels(tga_to_png(tga(3, 2, 1, 8, bytes([0, 128])))), [[BLACK, (128, 128, 128)]])

    def test_run_length_packets(self):
        body = bytes([0x81]) + bgr(RED) + bytes([0x01]) + bgr(GREEN, BLUE)
        self.assertEqual(pixels(tga_to_png(tga(10, 4, 1, 24, body))), [[RED, RED, GREEN, BLUE]])
        indexed = bytes([0x82, 1])
        data = tga(9, 3, 1, 8, indexed, colormap=bgr(RED, BLUE), map_bits=24)
        self.assertEqual(pixels(tga_to_png(data)), [[BLUE, BLUE, BLUE]])

    def test_missing_data_stays_black(self):
        self.assertEqual(pixels(tga_to_png(tga(2, 2, 1, 24, bgr(RED)))), [[RED, BLACK]])
        self.assertEqual(pixels(tga_to_png(tga(10, 3, 1, 24, bytes([0x81])))), [[BLACK, BLACK, BLACK]])

    def test_what_is_not_supported_is_refused(self):
        for data in (
            tga(2, 60000, 60000, 24, b""),  # absurd size
            tga(2, 0, 1, 24, b""),
            tga(2, 1, 1, 8, b"x"),  # true colour with 8 bits
            tga(1, 1, 1, 8, b"x"),  # mapped without a map
            tga(7, 1, 1, 24, b"xxx"),
            b"\0\0\2\0\1\0" + bytes(30),  # a cursor file starts like a TGA
            b"\0\0\2",
            b"",
        ):
            self.assertFalse(is_tga(data), data[:12])
            self.assertIsNone(tga_to_png(data))


def chunk(name, body):
    return name + struct.pack(">I", len(body)) + body + (b"\0" if len(body) % 2 else b"")


def iff(width, height, planes, body, form=b"ILBM", cmap=None, compression=0, masking=0, camg=None):
    header = struct.pack(">HHhhBBBBHBBHH", width, height, 0, 0, planes, masking, compression, 0, 0, 1, 1, width, height)
    parts = chunk(b"BMHD", header) + chunk(b"ANNO", b"odd")
    if camg is not None:
        parts += chunk(b"CAMG", struct.pack(">I", camg))
    if cmap is not None:
        parts += chunk(b"CMAP", b"".join(bytes(c) for c in cmap))
    parts += chunk(b"BODY", body)
    return b"FORM" + struct.pack(">I", 4 + len(parts)) + form + parts


FOUR = [BLACK, RED, GREEN, BLUE]
# Ten pixels of two planes: 0 1 2 3 0 0 0 0 1 3, each plane row padded to two bytes.
ROW = bytes([0b01010000, 0b11000000, 0b00110000, 0b01000000])
EXPECTED = [FOUR[i] for i in (0, 1, 2, 3, 0, 0, 0, 0, 1, 3)]


class Iff(unittest.TestCase):
    def test_bit_planes_are_joined_pixel_by_pixel(self):
        self.assertEqual(pixels(ilbm_to_png(iff(10, 2, 2, ROW * 2, cmap=FOUR))), [EXPECTED, EXPECTED])

    def test_byte_run_compression_and_a_mask_plane(self):
        literal = bytes([len(ROW) - 1]) + ROW
        self.assertEqual(pixels(ilbm_to_png(iff(10, 1, 2, literal, cmap=FOUR, compression=1))), [EXPECTED])
        run = bytes([257 - 4, 0xFF, 128])  # four bytes of ones, then the no-operation code
        self.assertEqual(pixels(ilbm_to_png(iff(10, 1, 2, run, cmap=FOUR, compression=1))), [[BLUE] * 10])
        masked = ROW + b"\xff\xff"
        self.assertEqual(pixels(ilbm_to_png(iff(10, 2, 2, masked * 2, cmap=FOUR, masking=1))), [EXPECTED, EXPECTED])

    def test_chunky_pbm_rows_are_padded_to_an_even_length(self):
        body = bytes([1, 2, 3, 99, 3, 2, 1, 99])
        self.assertEqual(pixels(ilbm_to_png(iff(3, 2, 8, body, form=b"PBM ", cmap=FOUR))), [[RED, GREEN, BLUE], [BLUE, GREEN, RED]])

    def test_extra_half_brite_darkens_the_upper_half(self):
        cmap = [(200, 100, 50)] + [BLACK] * 31
        body = b"".join(bytes([0, 0]) for _ in range(5)) + bytes([0b01000000, 0])  # pixel 1 is colour 32
        png = ilbm_to_png(iff(2, 1, 6, body, cmap=cmap, camg=0x80))
        self.assertEqual(pixels(png), [[(200, 100, 50), (100, 50, 25)]])

    def test_twenty_four_planes_hold_red_green_and_blue(self):
        planes = [0] * 24
        planes[0] = 0x80  # red bit 0 of pixel 0
        planes[15] = 0x80  # green bit 7
        planes[16] = 0x80  # blue bit 0
        body = b"".join(bytes([p, 0]) for p in planes)
        self.assertEqual(pixels(ilbm_to_png(iff(1, 1, 24, body))), [[(1, 128, 1)]])

    def test_missing_data_stays_black(self):
        self.assertEqual(pixels(ilbm_to_png(iff(10, 2, 2, ROW, cmap=FOUR))), [EXPECTED, [BLACK] * 10])
        self.assertEqual(pixels(ilbm_to_png(iff(10, 1, 2, b"\x05", cmap=FOUR, compression=1))), [[BLACK] * 10])

    def test_what_is_not_supported_is_refused(self):
        good = iff(10, 1, 2, ROW, cmap=FOUR)
        for data in (
            iff(10, 1, 6, ROW, cmap=FOUR, camg=0x800),  # hold and modify
            iff(10, 1, 0, ROW, cmap=FOUR),
            iff(10, 1, 12, ROW, cmap=FOUR),
            iff(60000, 60000, 2, ROW, cmap=FOUR),
            iff(10, 1, 2, ROW, cmap=FOUR, compression=2),
            iff(10, 1, 2, ROW, form=b"8SVX"),
            good[:20],
            b"FORM\0\0\0\4ILBM",
            b"",
        ):
            self.assertFalse(is_ilbm(data), data[:16])
            self.assertIsNone(ilbm_to_png(data))

    def test_a_chunk_that_claims_more_than_there_is_ends_the_file(self):
        data = iff(10, 1, 2, ROW, cmap=FOUR)
        cut = data[:-2]  # the second plane of the row is gone: only the lowest bit is left
        self.assertEqual(pixels(ilbm_to_png(cut))[0][:4], [BLACK, RED, BLACK, RED])
        lying = data.replace(b"CMAP" + struct.pack(">I", 12), b"CMAP" + struct.pack(">I", 2 ** 31))
        self.assertTrue(ilbm_to_png(lying) is None or ilbm_to_png(lying).startswith(b"\x89PNG"))


class Dispatch(unittest.TestCase):
    def test_every_convertible_format_gives_a_png(self):
        for data in (iff(10, 1, 2, ROW, cmap=FOUR), tga(2, 1, 1, 24, bgr(RED))):
            self.assertTrue(is_convertible(data))
            self.assertTrue(converted_image(data).startswith(b"\x89PNG"))
        self.assertFalse(is_convertible(b"hello"))
        self.assertIsNone(converted_image(b"hello"))

    def test_tga_has_no_signature_so_the_name_must_say_it_too(self):
        data = tga(2, 1, 1, 24, bgr(RED))
        self.assertTrue(is_previewable_image(data, ["PIC.TGA"]))
        self.assertTrue(is_previewable_image(data, ["copy.001", "pic.tga"]))
        self.assertFalse(is_previewable_image(data, ["DATA.BIN"]))
        self.assertTrue(is_previewable_image(iff(10, 1, 2, ROW, cmap=FOUR), ["NONAME"]))


if __name__ == "__main__":
    unittest.main()
