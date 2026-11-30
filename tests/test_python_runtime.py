"""固定 standalone Python 的下载边界与归档路径安全。"""
import hashlib
import importlib.util
import io
import json
import os
import pathlib
import tarfile
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "build_python_runtime", ROOT / "tools" / "build_python_runtime.py")
build_runtime = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(build_runtime)


class Response(io.BytesIO):
    def __init__(self, data, url):
        super().__init__(data)
        self.url = url


class RuntimeTests(unittest.TestCase):
    def test_arch_aliases(self):
        for machine, expected in (("aarch64", "arm64"), ("arm64", "arm64"),
                                  ("amd64", "x86_64"), ("x86_64", "x86_64")):
            with mock.patch.object(build_runtime.platform, "machine",
                                   return_value=machine):
                self.assertEqual(build_runtime.arch(), expected)

    def test_assets_are_fixed_https_and_arch_specific(self):
        arm, x86 = build_runtime.asset("arm64"), build_runtime.asset("x86_64")
        self.assertNotEqual(arm[0], x86[0])
        self.assertNotEqual(arm[3], x86[3])
        self.assertTrue(arm[1].startswith("https://github.com/astral-sh/"))
        self.assertIn("20261123", arm[1])
        self.assertEqual(len(arm[3]), 64)

    def test_rejects_absolute_traversal_device_and_links(self):
        bad = ["/etc/passwd", "python/../../etc/passwd", "pythonx/file",
               "python/link"]
        for index, name in enumerate(bad):
            archive = io.BytesIO()
            with tarfile.open(fileobj=archive, mode="w:gz") as tar:
                member = tarfile.TarInfo(name)
                if index == 3:
                    member.type = tarfile.SYMTYPE
                    member.linkname = "../../etc/passwd"
                    tar.addfile(member)
                else:
                    member.size = 1
                    tar.addfile(member, io.BytesIO(b"x"))
            archive.seek(0)
            with tempfile.TemporaryDirectory() as tmp, \
                    mock.patch.object(build_runtime.tarfile, "open",
                                      return_value=tarfile.open(fileobj=archive)):
                with self.assertRaises(SystemExit):
                    build_runtime.extract(archive, os.path.join(tmp, "python"))

    def test_fetch_checks_size_digest_and_allows_redirect(self):
        name, url, size, digest = build_runtime.asset("arm64")
        payload = b"verified-runtime"
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(build_runtime, "arch", return_value="arm64"), \
                mock.patch.object(build_runtime, "asset", return_value=(
                    name, url, len(payload), hashlib.sha256(payload).hexdigest())), \
                mock.patch.object(build_runtime, "extract",
                                   side_effect=lambda archive, dest: (
                                       pathlib.Path(dest).mkdir(parents=True,
                                                                exist_ok=True)
                                       or pathlib.Path(dest).resolve())) as extract:
            response = Response(payload, url)
            with mock.patch.object(build_runtime.urllib.request, "urlopen",
                                   return_value=response):
                build_runtime.fetch(os.path.join(tmp, "python"))
            extract.assert_called_once()
            # GitHub release 必然重定向到 release-assets.githubusercontent.com；
            # 下载内容通过 SHA-256 校验即可，不能因为 URL 变化拒绝。
            with tempfile.TemporaryDirectory() as tmp2:
                response = Response(payload, "https://release-assets.githubusercontent.com/runtime")
                with mock.patch.object(build_runtime.urllib.request, "urlopen",
                                       return_value=response):
                    build_runtime.fetch(os.path.join(tmp2, "python"))
            self.assertEqual(extract.call_count, 2)

    def test_partial_cache_without_digest_marker_is_redownloaded(self):
        name, url, size, digest = build_runtime.asset("arm64")
        payload = b"verified-runtime"
        digest = hashlib.sha256(payload).hexdigest()
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(build_runtime, "arch", return_value="arm64"), \
                mock.patch.object(build_runtime, "asset", return_value=(
                    name, url, len(payload), hashlib.sha256(payload).hexdigest())), \
                mock.patch.object(build_runtime, "extract",
                                   side_effect=lambda archive, dest: (
                                       pathlib.Path(dest).mkdir(parents=True,
                                                                exist_ok=True)
                                       or pathlib.Path(dest).resolve())) as extract:
            out = pathlib.Path(tmp) / "python"
            (out / "bin").mkdir(parents=True)
            (out / "bin" / "python3.11").write_bytes(b"incomplete")
            response = io.BytesIO(payload)
            response.url = url
            with mock.patch.object(build_runtime.urllib.request, "urlopen",
                                   return_value=response) as urlopen, \
                    mock.patch.object(build_runtime, "validate",
                                      return_value=out):
                build_runtime.fetch(out)
            urlopen.assert_called_once()
            self.assertEqual((out / build_runtime.DIGEST_MARKER).read_text().strip(),
                             digest)

    def test_verified_cache_with_matching_marker_skips_download(self):
        name, url, size, digest = build_runtime.asset("arm64")
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(build_runtime, "arch", return_value="arm64"), \
                mock.patch.object(build_runtime, "asset", return_value=(
                    name, url, size, digest)):
            out = pathlib.Path(tmp) / "python"
            (out / "bin").mkdir(parents=True)
            (out / "bin" / "python3.11").write_bytes(b"ok")
            (out / build_runtime.DIGEST_MARKER).write_text(digest + "\n")
            with mock.patch.object(build_runtime.urllib.request, "urlopen") as urlopen, \
                    mock.patch.object(build_runtime, "validate",
                                      return_value=out.resolve()) as validate:
                self.assertEqual(build_runtime.fetch(out), out.resolve())
            urlopen.assert_not_called()
            validate.assert_called_once_with(out.resolve())

    def test_validate_rejects_prefix_or_version_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = pathlib.Path(tmp) / "bin" / "python3.11"
            exe.parent.mkdir()
            exe.write_text("#!/bin/sh\n")
            exe.chmod(0o755)
            data = {"version": [3, 11, 17], "arch": "arm64", "prefix": tmp}
            result = mock.Mock(returncode=0, stdout=json.dumps(data), stderr="")
            with mock.patch.object(build_runtime.subprocess, "run",
                                   return_value=result):
                with self.assertRaises(SystemExit):
                    build_runtime.validate(tmp)

    def test_validate_checks_key_stdlib_imports(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = pathlib.Path(tmp) / "bin" / "python3.11"
            exe.parent.mkdir()
            exe.write_text("#!/bin/sh\n")
            exe.chmod(0o755)
            data = {"version": [3, 11, 18], "arch": "arm64", "prefix": tmp}
            result = mock.Mock(returncode=0, stdout=json.dumps(data), stderr="")
            with mock.patch.object(build_runtime.subprocess, "run",
                                   return_value=result) as run, \
                    mock.patch.object(build_runtime, "arch", return_value="arm64"):
                build_runtime.validate(tmp)
            code = run.call_args.args[0][-1]
            for module in ("asyncio", "http.client", "sqlite3", "urllib.request"):
                self.assertIn(module, code)

    def test_validate_clears_inherited_python_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = pathlib.Path(tmp) / "bin" / "python3.11"
            exe.parent.mkdir()
            exe.write_text("#!/bin/sh\n")
            exe.chmod(0o755)
            data = {"version": [3, 11, 18], "arch": "arm64", "prefix": tmp}
            result = mock.Mock(returncode=0, stdout=json.dumps(data), stderr="")
            with mock.patch.object(build_runtime.subprocess, "run",
                                   return_value=result) as run, \
                    mock.patch.object(build_runtime, "arch", return_value="arm64"), \
                    mock.patch.dict(os.environ, {"PYTHONHOME": "/bad",
                                                 "PYTHONPATH": "/bad"}):
                self.assertEqual(build_runtime.validate(tmp), pathlib.Path(tmp).resolve())
                env = run.call_args.kwargs["env"]
                self.assertNotIn("PYTHONHOME", env)
                self.assertNotIn("PYTHONPATH", env)
                self.assertEqual(env["PYTHONNOUSERSITE"], "1")


if __name__ == "__main__":
    unittest.main()
