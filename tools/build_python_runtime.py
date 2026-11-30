#!/usr/bin/env python3
"""下载并校验固定版 macOS standalone Python，输出可复制进 App 的目录。"""
import argparse
import hashlib
import json
import os
import pathlib
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request

RELEASE = "20261123"
VERSION = "3.11.18"
SIZE = 128 * 1024 * 1024
BUILDS = {
    "arm64": ("aarch64", 27139797,
              "e1b27b6f634cf9c01722ebae87be0b08c98a21e5b123edbdf3a0e7bf4b57e0ee"),
    "x86_64": ("x86_64", 27030958,
               "c55a43ea4ca3fb290053f13dd5052929235a99d77ad88992fe10796a17302909"),
}
DIGEST_MARKER = ".panweb-runtime-digest"


def arch():
    machine = platform.machine().lower()
    return {"aarch64": "arm64", "amd64": "x86_64"}.get(machine, machine)


def asset(arch_name):
    pkg, size, digest = BUILDS[arch_name]
    name = "cpython-%s+%s-%s-apple-darwin-install_only.tar.gz" % (VERSION, RELEASE, pkg)
    url = "https://github.com/astral-sh/python-build-standalone/releases/download/%s/%s" % (
        RELEASE, urllib.parse.quote(name))
    return name, url, size, digest


def validate(root):
    root = pathlib.Path(root).resolve()
    exe = (root / "bin" / "python3.11").resolve()
    if root not in exe.parents or not exe.is_file() or not os.access(exe, os.X_OK):
        raise SystemExit("runtime 缺少 bin/python3.11，或链接逃出 runtime")
    code = ("import json,platform,sys; "
            "import ssl,ctypes,sqlite3,zlib,hashlib; "
            "import asyncio,email,http.client,logging,pathlib,re,threading,unittest,urllib.request; "
            "print(json.dumps({'version':list(sys.version_info[:3]),'arch':platform.machine(),"
            "'prefix':sys.prefix,'exe':sys.executable}))")
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH")}
    env["PYTHONNOUSERSITE"] = "1"
    try:
        proc = subprocess.run([str(exe), "-I", "-B", "-c", code], env=env,
                              capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise SystemExit("runtime 无法执行：%s" % e)
    if proc.returncode:
        raise SystemExit("runtime 自检失败：%s" % proc.stderr[-500:])
    data = json.loads(proc.stdout)
    if data["version"] != [3, 11, 18] or pathlib.Path(data["prefix"]).resolve() != root:
        raise SystemExit("runtime 版本或 prefix 不符合预期：%s" % data)
    if data["arch"].lower() not in ({"arm64": ("arm64", "aarch64"),
                                     "x86_64": ("x86_64", "amd64")}[arch()]):
        raise SystemExit("runtime 架构不匹配：%s" % data["arch"])
    return root


def extract(archive, dest):
    dest = pathlib.Path(dest)
    with tempfile.TemporaryDirectory(prefix="panweb-python-") as tmp:
        with tarfile.open(archive, "r:gz") as tar:
            members = tar.getmembers()
            for m in members:
                parts = pathlib.PurePosixPath(m.name).parts
                if (m.name != "python" and not m.name.startswith("python/")) \
                        or ".." in parts or m.isdev():
                    raise SystemExit("runtime 归档含非法路径：%s" % m.name)
                if m.issym() or m.islnk():
                    target = pathlib.PurePosixPath(m.linkname)
                    combined = target if target.is_absolute() else pathlib.PurePosixPath(m.name).parent / target
                    if ".." in combined.parts or not combined.parts or combined.parts[0] != "python":
                        raise SystemExit("runtime 归档含逃逸链接：%s" % m.name)
            tar.extractall(tmp)
        src = pathlib.Path(tmp).resolve() / "python"
        for current, dirs, names in os.walk(tmp):
            for name in dirs + names:
                path = pathlib.Path(current) / name
                if path.is_symlink():
                    try:
                        path.resolve(strict=True).relative_to(src)
                    except (OSError, ValueError):
                        raise SystemExit("runtime 归档含逃逸链接：%s" % path.name)
        if dest.exists():
            shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
    return validate(dest)


def fetch(out):
    out = pathlib.Path(out).resolve()
    name, url, size, digest = asset(arch())
    marker = out / DIGEST_MARKER
    if (out / "bin" / "python3.11").exists():
        try:
            cached = marker.read_text(encoding="ascii").strip()
        except (OSError, UnicodeError):
            cached = None
        if cached == digest:
            return validate(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="panweb-python-download-") as tmp:
        archive = pathlib.Path(tmp) / name
        hasher = hashlib.sha256()
        total = 0
        deadline = time.monotonic() + 300
        req = urllib.request.Request(url, headers={"User-Agent": "panweb-build"})
        with urllib.request.urlopen(req, timeout=60) as response, open(archive, "wb") as fh:
            while True:
                if time.monotonic() > deadline:
                    raise SystemExit("runtime 下载超时")
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > size or total > SIZE:
                    raise SystemExit("runtime 下载超出预期大小")
                hasher.update(chunk)
                fh.write(chunk)
        if total != size or hasher.hexdigest() != digest:
            raise SystemExit("runtime 大小或 SHA-256 校验失败")
        root = extract(archive, out)
        marker.write_text(digest + "\n", encoding="ascii")
        return root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, help="解压后的 python 目录")
    args = parser.parse_args()
    if sys.platform != "darwin":
        raise SystemExit("standalone Python 当前固定为 macOS 包")
    root = fetch(args.out)
    print(json.dumps({"ok": True, "path": str(root), "version": VERSION,
                      "release": RELEASE, "arch": arch()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
