"""The identifier scan reads a PNG's chunks, not its bytes as text."""
import importlib.util
import os
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "scan_identifiers.py"
_spec = importlib.util.spec_from_file_location("scan_identifiers", SCRIPT)
scan_identifiers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(scan_identifiers)


def _chunk(kind, data=b""):
    body = kind + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))


def _png(*extra, idat=None, ihdr=None, tail=b""):
    ihdr = ihdr or struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)
    idat = zlib.compress(b"\x00\x00") if idat is None else idat
    return (scan_identifiers.PNG_SIGNATURE + _chunk(b"IHDR", ihdr) + b"".join(extra)
            + _chunk(b"IDAT", idat) + _chunk(b"IEND") + tail)


class TestPngScan(unittest.TestCase):
    def scan(self, name, data):
        with tempfile.TemporaryDirectory() as root:
            Path(root, name).write_bytes(data)
            return [(h[2], h[3]) for h in scan_identifiers.scan(root)]

    def hit(self, detail):
        return [("png-not-image-only", detail)]

    def test_image_only_png_is_clean(self):
        self.assertEqual(self.scan("a.png", _png()), [])
        self.assertEqual(self.scan("b.PNG", _png()), [])

    def test_any_chunk_but_ihdr_idat_iend_is_a_hit(self):
        self.assertEqual(self.scan("a.png", _png(_chunk(b"tEXt", b"Author\x00someone"))),
                         self.hit("chunk tEXt"))
        self.assertEqual(self.scan("a.png", _png(_chunk(b"gAMA", b"SECRET text " * 50))),
                         self.hit("chunk gAMA"))
        self.assertEqual(self.scan("a.png", _png(_chunk(b"eXIf", b"MM"), _chunk(b"prVt", b"x"))),
                         self.hit("chunk eXIf, chunk prVt"))

    def test_text_in_idat_is_a_hit(self):
        self.assertEqual(self.scan("a.png", _png(idat=b"plain text")), self.hit("idat not zlib"))
        self.assertEqual(self.scan("a.png", _png(idat=zlib.compress(b"\x00\x00 hidden note"))),
                         self.hit("idat size"))
        stream = zlib.compress(b"\x00\x00") + b"hidden note"
        self.assertEqual(self.scan("a.png", _png(idat=stream)), self.hit("idat size"))

    def test_bad_crc_is_a_hit(self):
        data = bytearray(_png())
        data[-20] ^= 1                     # inside the IDAT chunk
        self.assertEqual(self.scan("a.png", bytes(data))[0][0], "png-not-image-only")
        self.assertIn("bad crc", self.scan("a.png", bytes(data))[0][1])

    def test_structure_problems_are_hits(self):
        self.assertEqual(self.scan("a.png", _png(tail=b"hidden")), self.hit("trailing bytes"))
        self.assertEqual(self.scan("a.png", _png()[:-6]), self.hit("truncated"))
        self.assertEqual(self.scan("a.png", b"not a png"), self.hit("not a png"))
        swapped = (scan_identifiers.PNG_SIGNATURE + _chunk(b"IDAT", zlib.compress(b"\x00\x00"))
                   + _chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)) + _chunk(b"IEND"))
        self.assertEqual(self.scan("a.png", swapped), self.hit("chunk order"))
        interlaced = struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 1)
        self.assertEqual(self.scan("a.png", _png(ihdr=interlaced)), self.hit("unsupported format"))

    def test_other_binaries_still_fail_closed(self):
        self.assertEqual(self.scan("a.bin", b"\xff\xfe\x00\x81"), [("binary-or-unreadable", "")])

    def test_denylisted_term_in_a_png_name_is_still_a_hit(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, ".identifiers.local").write_text("northwind\n")
            Path(root, "northwind.png").write_bytes(_png())
            hits = [h[2] for h in scan_identifiers.scan(root)]
        self.assertTrue(any("in file name" in h for h in hits), hits)


if __name__ == "__main__":
    unittest.main()
