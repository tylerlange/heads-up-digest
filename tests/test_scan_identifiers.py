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


def _png(*extra):
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)
    idat = zlib.compress(b"\x00\x00")
    return (scan_identifiers.PNG_SIGNATURE + _chunk(b"IHDR", ihdr) + b"".join(extra)
            + _chunk(b"IDAT", idat) + _chunk(b"IEND"))


class TestPngScan(unittest.TestCase):
    def scan(self, name, data):
        with tempfile.TemporaryDirectory() as root:
            Path(root, name).write_bytes(data)
            return [(h[2], h[3]) for h in scan_identifiers.scan(root)]

    def test_image_only_png_is_clean(self):
        self.assertEqual(self.scan("a.png", _png(_chunk(b"pHYs", b"\x00" * 9))), [])

    def test_text_chunk_is_a_hit(self):
        hits = self.scan("a.png", _png(_chunk(b"tEXt", b"Author\x00someone")))
        self.assertEqual(hits, [("png-metadata", "tEXt")])

    def test_exif_and_private_chunks_are_hits(self):
        hits = self.scan("a.png", _png(_chunk(b"eXIf", b"MM"), _chunk(b"prVt", b"x")))
        self.assertEqual(hits, [("png-metadata", "eXIf, prVt")])

    def test_bytes_after_iend_are_a_hit(self):
        hits = self.scan("a.png", _png() + b"hidden")
        self.assertEqual(hits, [("png-metadata", "trailing-bytes")])

    def test_truncated_or_fake_png_is_unreadable(self):
        self.assertEqual(self.scan("a.png", _png()[:-6]), [("binary-or-unreadable", "")])
        self.assertEqual(self.scan("b.png", b"not a png"), [("binary-or-unreadable", "")])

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
