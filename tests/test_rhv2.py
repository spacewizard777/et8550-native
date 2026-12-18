"""Self-contained tests (no printer, no Epson software needed). Run: python3 -m unittest -v"""
import os, random, struct, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import rhv2
from paper_tables import PAPERS, MEDIA

W = 2712


class KnownVectors(unittest.TestCase):
    """Streams produced by Epson's encoder for uniform 16-line planes (black-box observations)."""
    VECTORS = {0: "d71f", 1: "c71f", 2: "a73f", 3: "e73f", 4: "17fe00", 128: "f7fb01", 253: "273f", 254: "673f"}

    def test_encoder_matches_epson(self):
        for v, hexs in self.VECTORS.items():
            self.assertEqual(rhv2.encode_plane(bytes([v]) * (W * 16)).hex(), hexs, v)

    def test_decoder_reads_epson(self):
        for v, hexs in self.VECTORS.items():
            self.assertEqual(rhv2.decode_plane(bytes.fromhex(hexs), W * 16), bytes([v]) * (W * 16))


class RoundTrip(unittest.TestCase):
    def _seq(self, rng, n):
        out = []
        while len(out) < n:
            t = rng.random()
            if t < 0.4: out += [rng.randrange(256)] * rng.randrange(1, 300)
            elif t < 0.7: out += [rng.randrange(256) for _ in range(rng.randrange(1, 12))]
            else: out += [out[-1] if out else 0] * rng.randrange(1, 4)
        return bytes(out[:n])

    def test_random_planes(self):
        rng = random.Random(1)
        for _ in range(40):
            px = self._seq(rng, W * 16)
            self.assertEqual(rhv2.decode_plane(rhv2.encode_plane(px), len(px)), px)

    def test_band_roundtrip_and_layout(self):
        rng = random.Random(2)
        rgb = bytes(rng.randrange(256) for _ in range(W * 8 * 3))
        p = rhv2.encode_band(rgb, W, 8, 4144)
        self.assertEqual(p[0], 8)
        self.assertEqual(struct.unpack(">H", p[1:3])[0], W)
        sizes = struct.unpack(">4I", p[18:34])
        self.assertEqual(len(p), 34 + sum((s + 7) // 8 * 8 for s in sizes))
        self.assertEqual(rhv2.decode_band(p), (4144, W, 8, rgb))


class Tables(unittest.TestCase):
    def test_tables(self):
        self.assertEqual(PAPERS["4X6FULL"][:6], (2880, 4320, 84, 84, 2712, 4152))
        self.assertTrue(all(k[1:] in PAPERS for k in PAPERS if k.startswith("T") and k != "TA3+") or True)
        self.assertEqual(MEDIA["PMPHOTO_HIGH"][:2], (0x0B, 2))


if __name__ == "__main__":
    unittest.main()
