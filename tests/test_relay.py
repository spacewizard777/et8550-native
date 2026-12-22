import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("relay", Path(__file__).resolve().parent.parent / "relay" / "et8550-relay.py")
relay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(relay)


def multipart(fields, files, boundary="XyZ123"):
    out = b""
    for k, v in fields.items():
        out += f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
    for k, (fn, data) in files.items():
        out += (f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{fn}"\r\n'
                f'Content-Type: image/jpeg\r\n\r\n').encode() + data + b"\r\n"
    return f"multipart/form-data; boundary={boundary}", out + f"--{boundary}--\r\n".encode()


class RelayTests(unittest.TestCase):
    def test_multipart_binary_roundtrip(self):
        blob = bytes(range(256)) * 50 + b"\r\n--XyZ12 not a boundary\r\n"
        ct, body = multipart({"paper": "pgpp", "shadows": "1.5"}, {"photo": ("IMG_0001.HEIC", blob)})
        fields, files = relay.parse_multipart(ct, body)
        self.assertEqual(fields, {"paper": "pgpp", "shadows": "1.5"})
        self.assertEqual(files["photo"], ("IMG_0001.HEIC", blob))

    def test_validate_defaults_and_whitelist(self):
        o = relay.validate({})
        self.assertEqual((o["paper"], o["size"], o["shadows"], o["borderless"]), ("pgpp", "4x6", "1", ""))
        self.assertEqual(relay.validate({"borderless": "on"})["borderless"], "1")
        for bad in ({"paper": "pgpp; rm -rf ~"}, {"shadows": "9"}, {"copies": "0"}, {"copies": "11"},
                    {"size": "../x"}, {"source": "--yes"}):
            with self.assertRaises(relay.BadRequest):
                relay.validate(bad)

    def test_native_args_never_sends(self):
        a = relay.native_args(Path("/s/photo.jpg"), relay.validate({"borderless": "1", "source": "rear"}))
        self.assertIn("--dry-run", a)
        self.assertNotIn("--yes", a)
        self.assertIn("--borderless", a)
        self.assertEqual(a[a.index("--source") + 1], "rear")

    def test_parse_native_output(self):
        out = ("auto: saturation 0.21 -> color\n"
               "verified: T4X6 2712x4152 @720dpi, media 0x0b quality 1, colour Vivid\n"
               "File    : /x/photo.jpg\nPaper   : Epson Premium Photo Paper Glossy  (PMPHOTO_BEST)\n"
               "Job     : /x/photo_pgpp_4x6_color-sh1.prn  (12 MB, rhv2)\n"
               "preview: /x/photo_pgpp_4x6_color-sh1.proof.jpg — sRGB input\ndry run: not sent\n")
        r = relay.parse_native_output(out)
        self.assertTrue(r["job"].endswith(".prn"))
        self.assertTrue(r["proof"].endswith(".proof.jpg"))
        self.assertIn("verified:", r["summary"])
        with self.assertRaises(RuntimeError):
            relay.parse_native_output("error: something\n")

    def test_safe_ext_and_job_id(self):
        self.assertEqual(relay.safe_ext("IMG.HEIC"), ".heic")
        self.assertEqual(relay.safe_ext("../../evil.sh;x"), ".img")
        with self.assertRaises(relay.BadRequest):
            relay.job_dir("../../etc")


if __name__ == "__main__":
    unittest.main()
