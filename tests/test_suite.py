"""Tests for the psomod suite.

Format-only tests always run. Tests that need the game's own files (which are
copyrighted and not in this repo) look for a disc "root" folder and skip if it
is absent: set PSO_ROOT, or drop the files in ./root, ~/Downloads/root, etc.

    python -m unittest discover tests
"""
import os
import random
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from psomod import ItemPMT, Pr2Text, mod, prs_compress, prs_decompress
from psomod.crypto import decrypt, encrypt
from psomod.pr2 import _decode_relocs, _encode_relocs


def find_root():
    candidates = [os.environ.get("PSO_ROOT"), "root",
                  os.path.expanduser("~/Downloads/root"), os.path.expanduser("~/Desktop/root")]
    for path in candidates:
        if path and os.path.exists(os.path.join(path, "ItemPMT.prs")):
            return path
    return None


ROOT = find_root()
needs_root = unittest.skipUnless(ROOT, "no PSO disc files found (set PSO_ROOT)")


class FormatTests(unittest.TestCase):
    def test_prs_round_trip(self):
        rng = random.Random(1)
        for _ in range(20):
            data = bytes(rng.getrandbits(8) for _ in range(rng.randint(0, 4000)))
            self.assertEqual(prs_decompress(prs_compress(data)), data)

    def test_prs_repeats(self):
        data = b"ABCABCABC" * 500 + bytes(1000)
        self.assertEqual(prs_decompress(prs_compress(data)), data)

    def test_crypto_inverse(self):
        rng = random.Random(2)
        for seed in (0, 1, 0x00010000, 0xDEADBEEF):
            body = bytes(rng.getrandbits(8) for _ in range(400))
            raw = encrypt(12345, body, seed)
            size, out = decrypt(raw)
            self.assertEqual(size, 12345)
            self.assertEqual(out[: len(body)], body)

    def test_reloc_inverse(self):
        locations = [8, 12, 20, 0x1000, 0x1004, 0x20000]
        d3 = _encode_relocs(locations, 0x20008)
        self.assertEqual(_decode_relocs(d3), locations)
        self.assertEqual(struct.unpack_from(">I", d3, 0x10)[0], 0x20008 - 8)


@needs_root
class TextTests(unittest.TestCase):
    def setUp(self):
        self.pr2 = open(os.path.join(ROOT, "TextEnglish.pr2"), "rb").read()
        self.pr3 = open(os.path.join(ROOT, "TextEnglish.pr3"), "rb").read()
        self.names = Pr2Text.load(self.pr2).names()

    def reload(self, text):
        a, b = text.save()
        return Pr2Text.load(a, b)

    def test_read(self):
        self.assertGreater(len(self.names), 700)
        self.assertEqual(self.names[148], "Saber")

    def test_round_trip(self):
        again = self.reload(Pr2Text.load(self.pr2, self.pr3))
        self.assertEqual(again.names(), self.names)

    def test_set_name(self):
        text = Pr2Text.load(self.pr2, self.pr3)
        text.set_name(148, "Edited Saber")
        out = self.reload(text).names()
        self.assertEqual(out[148], "Edited Saber")
        self.assertEqual(len(out), len(self.names))
        self.assertEqual([n for i, n in enumerate(out) if i != 148],
                         [n for i, n in enumerate(self.names) if i != 148])

    def test_add_name(self):
        text = Pr2Text.load(self.pr2, self.pr3)
        index = text.add_name("Invented Item")
        out = self.reload(text).names()
        self.assertEqual(index, len(self.names))
        self.assertEqual(out[index], "Invented Item")
        self.assertEqual(out[: len(self.names)], self.names)

    def test_read_needs_no_pr3(self):
        text = Pr2Text.load(self.pr2)  # no .pr3
        self.assertEqual(text.names()[148], "Saber")
        with self.assertRaises(ValueError):
            text.save()  # writing does need it

    def test_read_descriptions(self):
        descs = Pr2Text.load(self.pr2).descriptions()
        self.assertGreater(len(descs), 700)
        self.assertIn("Photon blade", descs[148])  # Saber's description

    def test_set_description(self):
        text = Pr2Text.load(self.pr2, self.pr3)
        before = text.descriptions()
        text.set_description(148, "A line.\nAnother line.")
        out = self.reload(text)
        self.assertEqual(out.get_description(148), "A line.\nAnother line.")
        self.assertEqual(out.names(), self.names)  # names table untouched
        self.assertEqual([d for i, d in enumerate(out.descriptions()) if i != 148],
                         [d for i, d in enumerate(before) if i != 148])

    def test_grow_description_for_new_id(self):
        text = Pr2Text.load(self.pr2, self.pr3)
        new_id = text.add_name("Brand New")  # id past the description table's end
        self.assertGreater(new_id, text.description_count)
        while text.description_count <= new_id:
            text.add_description("")
        text.set_description(new_id, "Fresh description.")
        out = self.reload(text)
        self.assertEqual(out.names()[new_id], "Brand New")
        self.assertEqual(out.get_description(new_id), "Fresh description.")


@needs_root
class ModTests(unittest.TestCase):
    SPEC = {"items": [{"code": "000108", "name": "Test Blade",
                       "names": {"French": "Lame Test"},
                       "description": "A blade for testing.\nAttacks 1 enemy.",
                       "descriptions": {"French": "Une lame de test."},
                       "fields": {"ATP min": 999, "Max grind": 50}}]}

    def test_apply_to_root(self):
        with tempfile.TemporaryDirectory() as work:
            for name in ("ItemPMT.prs", "TextEnglish.pr2", "TextEnglish.pr3",
                         "TextFrench.pr2", "TextFrench.pr3"):
                src = os.path.join(ROOT, name)
                if os.path.exists(src):
                    open(os.path.join(work, name), "wb").write(open(src, "rb").read())
            mod.apply_to_root(work, self.SPEC)

            pmt = ItemPMT(open(os.path.join(work, "ItemPMT.prs"), "rb").read())
            row = next(r for t in pmt.tables() for r in t.rows if r.code == "000108")
            new_id = pmt.u32(row.offset)
            dur = next(r for t in pmt.tables() for r in t.rows if r.code == "000107")
            self.assertNotEqual(new_id, pmt.u32(dur.offset))  # no ID collision
            fields = {n: pmt.read(row.offset + o, k) for n, o, k in row.fields}
            self.assertEqual(fields["ATP min"], "999")

            en = Pr2Text.load(open(os.path.join(work, "TextEnglish.pr2"), "rb").read())
            self.assertEqual(en.names()[new_id], "Test Blade")
            self.assertEqual(en.get_description(new_id), "A blade for testing.\nAttacks 1 enemy.")
            fr = Pr2Text.load(open(os.path.join(work, "TextFrench.pr2"), "rb").read())
            self.assertEqual(fr.names()[new_id], "Lame Test")
            self.assertEqual(fr.get_description(new_id), "Une lame de test.")


if __name__ == "__main__":
    unittest.main(verbosity=2)
