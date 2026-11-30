#!/usr/bin/env python3
"""构建 macOS 安装包 dist/panweb-<版本>-<架构>.dmg。

安装包里的 App 由 ``panweb install-app`` 生成（内置 standalone Python、UI、
Agent 技能与 cloudflared），本脚本负责校验固定 runtime 并打成可拖拽安装的磁盘映像。
只能在 macOS 上运行（依赖 hdiutil）。

用法：
  python3 tools/build_dmg.py [--out dist/panweb-1.6.0-arm64.dmg]
"""
import argparse
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from panweb import codesign, runtime  # noqa: E402
from build_python_runtime import VERSION, fetch  # noqa: E402


def _run(argv, **kw):
    proc = subprocess.run(argv, capture_output=True, text=True, **kw)
    if proc.returncode:
        raise SystemExit("命令失败：%s\n%s" % (" ".join(argv),
                                              (proc.stderr or proc.stdout)[-800:]))
    return proc.stdout


def build_app(stage, python_runtime):
    """用项目自己的构建命令造 App，避免这里和 packaging.py 各写一套。"""
    app = os.path.join(stage, "panweb.app")
    out = _run([sys.executable, str(ROOT / "panweb"), "install-app",
                "--out", app, "--python-runtime", str(python_runtime), "--json"],
               cwd=str(ROOT))
    return json.loads(out.strip().splitlines()[-1])["data"]


def write_readme(stage, signed):
    """拖拽安装的说明；签名与公证状态照实写，不做做不到的承诺。"""
    adhoc = not signed or signed.get("ad_hoc") or not signed.get("signed")
    first_open = (
        "2. 第一次打开：右键点图标 →「打开」→ 再点「打开」。\n"
        "   （本 App 用 ad-hoc 签名、未走苹果公证，Gatekeeper 会先拦一次，属正常。）\n"
        if adhoc else
        "2. 双击图标即可打开 —— 本 App 已用 Developer ID 签名；公证结果见构建日志。\n")
    body = """panweb 发布台 — 安装

1. 把 panweb.app 拖到「应用程序」文件夹（或直接拖到桌面上用）。
""" + first_open + """3. 双击图标即启动本机控制台并打开浏览器 http://127.0.0.1:7788。

无需 brew、无需终端、无需系统 Python：CPython 3.11.18 与 cloudflared 均已内置。
状态与口令存在 ~/.panweb；命令行版仍在终端里用 ./panweb 或 install.sh。

签名：%s
""" % (signed or {}).get("identity", "未签名")
    (pathlib.Path(stage) / "安装说明.txt").write_text(body, encoding="utf-8")


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _target(out, arch):
    """``--out dist`` 落到 dist/panweb-<版本>-<架构>.dmg；给 .dmg 路径就照用。"""
    if out.suffix == ".dmg":
        out.parent.mkdir(parents=True, exist_ok=True)
        return out
    out.mkdir(parents=True, exist_ok=True)
    return out / ("panweb-%s-%s.dmg" % (runtime.PANWEB_VERSION, arch))


def build(out, python_runtime=None):
    if sys.platform != "darwin":
        raise SystemExit("构建 .dmg 需要在 macOS 上运行（依赖 hdiutil）")
    arch = os.uname().machine
    target = _target(out, arch)
    python_runtime = pathlib.Path(python_runtime or (
        ROOT / ".cache" / ("python-%s-%s" % (VERSION, arch)))).resolve()
    fetch(python_runtime)
    with tempfile.TemporaryDirectory(prefix="panweb-dmg-") as stage:
        app_data = build_app(stage, python_runtime)
        write_readme(stage, app_data.get("signed"))
        # 拖进去就装到 /Applications：Mac 安装盘的通用做法
        os.symlink("/Applications", os.path.join(stage, "Applications"))
        if target.exists():
            target.unlink()
        _run(["hdiutil", "create", "-volname", "panweb %s" % runtime.PANWEB_VERSION,
              "-srcfolder", stage, "-ov", "-format", "UDZO",
              "-imagekey", "zlib-level=9", "-quiet", str(target)])
    signed = codesign.sign(str(target))
    if not signed.get("signed"):
        raise SystemExit("安装包签名失败：%s" % codesign.describe(signed))
    notarized = codesign.notarize(str(target)) if not signed.get("ad_hoc") \
        else {"notarized": False, "message": "ad-hoc 开发构建，跳过公证"}
    if not signed.get("ad_hoc") and not codesign.notary_args():
        raise SystemExit("正式构建必须配置 PANWEB_NOTARY_PROFILE 或 PANWEB_APPLE_* 公证凭据")
    if not notarized.get("notarized") and codesign.notary_args():
        raise SystemExit("正式构建公证失败：%s" % notarized.get("message"))
    return target, arch, signed, notarized


def main():
    parser = argparse.ArgumentParser(description="构建 panweb macOS 安装包")
    parser.add_argument("--out", default=str(ROOT / "dist"))
    parser.add_argument("--python-runtime", help="复用已校验的 standalone Python 目录")
    args = parser.parse_args()
    target, arch, signed, notarized = build(pathlib.Path(args.out).resolve(),
                                            args.python_runtime)
    print("已生成 %s（%.1f MB，%s）" % (target, target.stat().st_size / 1048576, arch))
    print("SHA-256：%s" % sha256(target))
    print("安装包签名：%s" % codesign.describe(signed))
    print("公证：%s" % (notarized.get("message") or "已提交并通过，装订完成"))
    if signed.get("ad_hoc"):
        print("提示：设 PANWEB_SIGN_IDENTITY 才会用 Developer ID 签名并公证")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
