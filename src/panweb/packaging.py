"""构建 macOS App（内置 relocatable Python、包、UI、技能与 cloudflared）。"""
import json
import os
import platform
import shutil
import subprocess
import sys
import time

from . import codesign, runtime
from .errors import PanwebError
from .processes import find_cloudflared
from .system import dir_size


def _copy_tree(src, dst):
    if os.path.isdir(dst):
        shutil.rmtree(dst)
    # AppleDouble（._*）与 .DS_Store 是文件系统伴生垃圾，不能进 App
    shutil.copytree(src, dst,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc",
                                                  "._*", ".DS_Store"))


def _python_root(path):
    root = os.path.realpath(os.path.abspath(os.path.expanduser(path)))
    exe = os.path.realpath(os.path.join(root, "bin", "python3.11"))
    if os.path.commonpath((root, exe)) != root or not os.path.isfile(exe):
        raise PanwebError(3, "invalid_runtime",
                          "无效的内置 Python runtime",
                          "--python-runtime 要指向含 bin/python3.11 的 standalone 目录")
    if not os.access(exe, os.X_OK):
        raise PanwebError(3, "invalid_runtime",
                          "内置 Python 主程序不可执行")
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTHONHOME", "PYTHONPATH")}
    env.update({"PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1"})
    try:
        proc = subprocess.run(
            [exe, "-I", "-B", "-c",
             "import json,platform,sys; import ssl,ctypes,sqlite3,zlib,hashlib; "
             "print(json.dumps({'version':list(sys.version_info[:3]),"
             "'arch':platform.machine(),'prefix':sys.prefix}))"],
            env=env, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise PanwebError(3, "invalid_runtime", "内置 Python 无法运行", str(e))
    if proc.returncode:
        raise PanwebError(3, "invalid_runtime", "内置 Python 自检失败",
                          proc.stderr[-500:])
    try:
        data = json.loads(proc.stdout)
        prefix = os.path.realpath(data["prefix"])
    except (ValueError, KeyError, TypeError) as e:
        raise PanwebError(3, "invalid_runtime", "内置 Python 自检结果无效", str(e))
    machine = platform.machine().lower()
    machine_aliases = {"aarch64": ("arm64", "aarch64"),
                       "amd64": ("x86_64", "amd64")}
    expected = machine_aliases.get(machine, (machine,))
    actual = str(data.get("arch", "")).lower()
    if (data.get("version") != [3, 11, 18] or prefix != root
            or actual not in expected):
        raise PanwebError(3, "invalid_runtime",
                          "内置 Python 版本、架构或 prefix 不匹配",
                          "需要 tools/build_python_runtime.py 生成的 CPython 3.11.18 runtime")
    return root


def app_launcher_script():
    """App 启动器只使用随包解释器，并从极简 PATH 启动子进程。"""
    return """#!/bin/bash
DIR="$(cd "$(dirname "$0")/../Resources" && pwd)"
export PANWEB_CLOUDFLARED="$DIR/cloudflared"
export PANWEB_RESOURCE_ROOT="$DIR"
export PANWEB_ENTRYPOINT="$DIR/panweb"
export PYTHONNOUSERSITE=1
export PYTHONDONTWRITEBYTECODE=1
unset PYTHONHOME PYTHONPATH
LOG="$HOME/.panweb/app.log"
mkdir -p "$HOME/.panweb"

if curl -s -o /dev/null --max-time 2 http://127.0.0.1:7788; then
  open "http://127.0.0.1:7788"
  exit 0
fi

PY="$DIR/python/bin/python3.11"
if [ ! -x "$PY" ]; then
  osascript -e 'display dialog "panweb 的内置 Python 不完整，请重新安装应用。" with title "panweb" buttons {"好的"} default button 1' >/dev/null 2>&1
  exit 1
fi

nohup "$PY" -B "$DIR/panweb" ui --no-open --port 7788 >> "$LOG" 2>&1 &
for i in $(seq 1 40); do
  curl -s -o /dev/null --max-time 1 http://127.0.0.1:7788 && break
  sleep 0.5
done
open "http://127.0.0.1:7788"
"""


def cmd_install_app(args):
    if runtime.is_zipapp():
        raise PanwebError(9, "unsupported",
                          "zipapp 内不能构建 macOS App",
                          "从源码仓库运行 panweb install-app")
    if sys.platform != "darwin":
        raise PanwebError(9, "unsupported",
                          "install-app 只能在 macOS 上构建")
    if not args.python_runtime:
        raise PanwebError(3, "dependency_missing",
                          "构建自包含 App 需要内置 Python runtime",
                          "先运行 tools/build_python_runtime.py --out <目录>，"
                          "再用 --python-runtime 指定该目录")
    app = args.out or os.path.expanduser("~/Applications/panweb.app")
    app = os.path.realpath(os.path.abspath(os.path.expanduser(app)))
    python_root = _python_root(args.python_runtime)
    if os.path.commonpath((app, python_root)) == app:
        raise PanwebError(3, "invalid_runtime",
                          "runtime 不能位于待覆盖的 App 目录内")
    cf = find_cloudflared()
    if not cf:
        raise PanwebError(3, "dependency_missing",
                          "本机没有 cloudflared 可打包",
                          "先 brew install cloudflared，再重新构建")
    root = runtime.resource_root()
    pkg_dir = os.path.dirname(os.path.realpath(__file__))
    macos = os.path.join(app, "Contents", "MacOS")
    res = os.path.join(app, "Contents", "Resources")
    # 结束正在运行的本 App 实例（内置 cloudflared 被占用时无法覆盖）
    subprocess.run(["pkill", "-f",
                    os.path.join(app, "Contents", "Resources")],
                   capture_output=True)
    time.sleep(0.6)
    if os.path.isdir(app):
        subprocess.run(["chmod", "-R", "u+w", app], capture_output=True)
        shutil.rmtree(app)
    os.makedirs(macos, exist_ok=True)
    os.makedirs(res, exist_ok=True)
    for d in ("ui", "skill"):
        src_dir = os.path.join(root, d)
        if os.path.isdir(src_dir):
            _copy_tree(src_dir, os.path.join(res, d))
    notices = os.path.join(root, "THIRD_PARTY_NOTICES.md")
    if os.path.isfile(notices):
        shutil.copy2(notices, os.path.join(res, "THIRD_PARTY_NOTICES.md"))
    project_license = os.path.join(root, "LICENSE")
    if os.path.isfile(project_license):
        shutil.copy2(project_license, os.path.join(res, "LICENSE"))
    license_key = os.path.join(root, "assets", "license_public_key.pem")
    if os.path.isfile(license_key):
        os.makedirs(os.path.join(res, "assets"), exist_ok=True)
        shutil.copy2(license_key,
                     os.path.join(res, "assets", "license_public_key.pem"))
    third_party = os.path.join(root, "assets", "third_party")
    if os.path.isdir(third_party):
        _copy_tree(third_party, os.path.join(res, "third_party"))
    _copy_tree(pkg_dir, os.path.join(res, "src", "panweb"))
    _copy_tree(python_root, os.path.join(res, "python"))
    launcher_py = os.path.join(root, "panweb")
    if not os.path.isfile(launcher_py):
        raise PanwebError(9, "build_failed", "找不到 panweb 启动器")
    shutil.copy2(launcher_py, os.path.join(res, "panweb"))
    shutil.copy2(cf, os.path.join(res, "cloudflared"))
    os.chmod(os.path.join(res, "cloudflared"), 0o755)
    launcher = os.path.join(macos, "panweb-launcher")
    with open(launcher, "w", encoding="utf-8") as f:
        f.write(app_launcher_script())
    os.chmod(launcher, 0o755)
    with open(os.path.join(app, "Contents", "Info.plist"), "w",
              encoding="utf-8") as f:
        f.write("""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>panweb</string>
  <key>CFBundleDisplayName</key><string>panweb 发布台</string>
  <key>CFBundleIdentifier</key><string>com.panweb.console</string>
  <key>CFBundleExecutable</key><string>panweb-launcher</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleIconFile</key><string>panweb</string>
  <key>CFBundleShortVersionString</key><string>%s</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
  <key>NSHighResolutionCapable</key><true/>
</dict></plist>""" % runtime.PANWEB_VERSION)
    icns = os.path.join(root, "assets", "icon.icns")
    if os.path.isfile(icns):
        shutil.copy2(icns, os.path.join(res, "panweb.icns"))
    signed = codesign.sign(app)
    if identity := codesign.identity():
        if not signed.get("signed"):
            raise PanwebError(9, "sign_failed", "Developer ID 签名失败，停止构建",
                              signed.get("message") or codesign.describe(signed))
    size = dir_size(app)
    if args.json:
        print(json.dumps({"ok": True, "data": {"app": app, "size": size,
                                               "signed": signed,
                                               "python": os.path.join(res, "python")}},
                         ensure_ascii=False))
    else:
        print("✅ macOS 应用已构建：%s（%.0f MB）" % (app, size / 1048576))
        print("   双击即可使用 —— Python 3.11.18、cloudflared、UI 均已内置")
        print("   控制台已有实例运行时会直接打开浏览器（幂等）")
        print("   %s" % codesign.describe(signed))
