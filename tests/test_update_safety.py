import os
import tempfile
import unittest
from unittest import mock

from panweb import update
from panweb.errors import PanwebError


class Resp:
    def __init__(self, data, url="https://dl.test/update.dmg"):
        self.data = data
        self.url = url

    def read(self, size=-1):
        chunk = self.data[:size]
        self.data = self.data[size:]
        return chunk

    def geturl(self):
        return self.url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def asset(name, size=10, url="https://dl.test/update"):
    return {"name": name, "size": size, "browser_download_url": url}


class UpdateSafetyTests(unittest.TestCase):
    def test_arch_aliases_select_the_native_package(self):
        cases = (("aarch64", "panweb-arm64.dmg"),
                 ("amd64", "panweb-x86_64.dmg"))
        for machine, name in cases:
            with self.subTest(machine=machine), mock.patch.object(
                    update.platform, "machine", return_value=machine):
                got = update.pick_asset({"assets": [asset(name)]})
            self.assertEqual(got["name"], name)

    def test_cross_platform_pyz_is_the_only_fallback(self):
        with mock.patch.object(update.platform, "machine", return_value="arm64"):
            got = update.pick_asset({"assets": [asset("panweb-x86_64.dmg"),
                                                asset("panweb.pyz")]})
        self.assertEqual(got["kind"], "pyz")

    def test_unsafe_or_oversized_assets_are_ignored(self):
        items = [asset("../panweb-arm64.dmg"), asset("panweb-arm64.dmg", 0),
                 asset("panweb-arm64.dmg", update.MAX_UPDATE_BYTES + 1),
                 asset("panweb-arm64.dmg", url="http://dl.test/a")]
        with mock.patch.object(update.platform, "machine", return_value="arm64"):
            self.assertIsNone(update.pick_asset({"assets": items}))

    def test_stream_is_stopped_before_exceeding_declared_size(self):
        with tempfile.TemporaryDirectory() as home:
            target = os.path.join(home, "update.dmg")
            with mock.patch("urllib.request.urlopen", return_value=Resp(b"x" * 5000)):
                with self.assertRaises(PanwebError) as caught:
                    update._download("https://dl.test/update.dmg", target, 4)
            self.assertEqual(caught.exception.err_type, "checksum")
            self.assertFalse(os.path.exists(target))
            self.assertFalse(os.path.exists(target + ".part"))

    def test_non_https_redirect_is_rejected_and_cleaned(self):
        with tempfile.TemporaryDirectory() as home:
            target = os.path.join(home, "update.dmg")
            resp = Resp(b"x", url="http://dl.test/update.dmg")
            with mock.patch("urllib.request.urlopen", return_value=resp):
                with self.assertRaises(PanwebError) as caught:
                    update._download("https://dl.test/update.dmg", target, 1)
            self.assertEqual(caught.exception.err_type, "network")
            self.assertFalse(os.path.exists(target + ".part"))

    def test_total_download_deadline_is_enforced(self):
        with tempfile.TemporaryDirectory() as home:
            target = os.path.join(home, "update.dmg")
            with mock.patch("urllib.request.urlopen", return_value=Resp(b"x")), \
                    mock.patch.object(update.time, "monotonic", side_effect=[0, 301]):
                with self.assertRaises(PanwebError) as caught:
                    update._download("https://dl.test/update.dmg", target, 1)
            self.assertEqual(caught.exception.err_type, "network")
            self.assertFalse(os.path.exists(target + ".part"))


if __name__ == "__main__":
    unittest.main()
