"""macOS 签名与公证：配了身份就真签，没配就退回 ad-hoc 并说清楚差别。

买断分发要过 Gatekeeper，只有 Developer ID 签名 + 苹果公证（notarization）才做得到；
ad-hoc 签名只是少弹一次窗。凭据全部走环境变量，绝不写进仓库或产物：

  PANWEB_SIGN_IDENTITY      Developer ID Application: 名字 (TEAMID)
  PANWEB_NOTARY_PROFILE     xcrun notarytool store-credentials 存的 profile 名
  或用 App Store Connect API 密钥三件套：
  PANWEB_APPLE_KEY_ID / PANWEB_APPLE_ISSUER_ID / PANWEB_APPLE_P8（.p8 路径）
"""
import os
import subprocess
import sys
import tempfile

ENTITLEMENTS = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <!-- 我们要 exec 第三方 cloudflared 二进制，也要跑 Python 脚本：
       开了 hardened runtime 就必须放宽库校验，否则子进程起不来 -->
  <key>com.apple.security.cs.disable-library-validation</key><true/>
  <key>com.apple.security.cs.allow-unsigned-executable-memory</key><true/>
</dict></plist>
"""


def identity():
    return (os.environ.get("PANWEB_SIGN_IDENTITY") or "").strip()


def notary_args():
    """公证凭据：优先 keychain profile，其次 API 密钥三件套；都没有返回 None。"""
    profile = (os.environ.get("PANWEB_NOTARY_PROFILE") or "").strip()
    if profile:
        return ["--keychain-profile", profile]
    keys = [os.environ.get(k, "").strip() for k in
            ("PANWEB_APPLE_KEY_ID", "PANWEB_APPLE_ISSUER_ID", "PANWEB_APPLE_P8")]
    if all(keys) and os.path.isfile(keys[2]):
        return ["--key", keys[2], "--key-id", keys[0], "--issuer", keys[1]]
    return None


def _run(argv, timeout=600):
    try:
        proc = subprocess.run(argv, capture_output=True, text=True,
                              timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    return proc.returncode == 0, (proc.stderr or proc.stdout or "").strip()


def _entitlements_file():
    fd, path = tempfile.mkstemp(prefix="panweb-ent-", suffix=".plist")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(ENTITLEMENTS)
    return path


MACHO_MAGIC = {
    b"\xfe\xed\xfa\xce": 4, b"\xce\xfa\xed\xfe": 4,
    b"\xfe\xed\xfa\xcf": 4, b"\xcf\xfa\xed\xfe": 4,
    b"\xca\xfe\xba\xbe": 4, b"\xbe\xba\xfe\xca": 4,
    b"\xca\xfe\xba\xbf": 4, b"\xbf\xba\xfe\xca": 4,
}


def is_macho(path):
    try:
        with open(path, "rb") as f:
            return f.read(4) in MACHO_MAGIC
    except OSError:
        return False


def signable_files(app):
    """从里到外列出 Mach-O 与脚本；不依赖已废弃的 codesign --deep。"""
    res = os.path.join(app, "Contents", "Resources")
    files = []
    for base in (os.path.join(res, "python", "lib"),
                 os.path.join(res, "third_party")):
        for current, dirs, names in os.walk(base):
            dirs[:] = sorted(d for d in dirs if not d.startswith("._"))
            for name in sorted(names):
                if name.startswith("._"):
                    continue
                path = os.path.join(current, name)
                if not os.path.islink(path) and is_macho(path):
                    files.append(path)
    binaries = [os.path.join(res, "python", "bin", "python3.11"),
                os.path.join(app, "Contents", "MacOS", "panweb-launcher"),
                os.path.join(res, "cloudflared")]
    files.extend(p for p in binaries if os.path.isfile(p))
    return files


def _sign_step(who, path, adhoc, steps, hardened=False, label=None):
    argv = ["codesign", "--force", "--timestamp", "-s", who]
    ent = None
    if not adhoc:
        argv += ["--options", "runtime"]
        if hardened:
            ent = _entitlements_file()
            argv += ["--entitlements", ent]
    argv.append(path)
    ok, err = _run(argv)
    if ent:
        try:
            os.remove(ent)
        except OSError:
            pass
    steps.append({"target": label or os.path.basename(path), "ok": ok,
                  "error": None if ok else (err or None)})
    return ok, err


def sign(target, sign_id=None):
    """签名一个 .app 或 .dmg。没配身份时用 ad-hoc（-），并如实回报。"""
    sign_id = sign_id or identity()
    adhoc = not sign_id
    who = "-" if adhoc else sign_id
    steps = []
    if target.endswith(".app"):
        for path in signable_files(target):
            hardened = path.endswith(("panweb-launcher", "python3.11", "cloudflared"))
            ok, err = _sign_step(who, path, adhoc, steps, hardened)
            if not ok:
                return {"signed": False, "identity": who, "ad_hoc": adhoc,
                        "steps": steps,
                        "message": "内层签名失败：%s" % err[-400:]}
    ok, err = _sign_step(who, target, adhoc, steps, True)
    if not ok:
        return {"signed": False, "identity": who, "ad_hoc": adhoc,
                "steps": steps, "message": err[-400:]}
    verify, error = _run(["codesign", "--verify", "--strict", target])
    if not verify:
        return {"signed": False, "identity": who, "ad_hoc": adhoc,
                "steps": steps, "message": "签名验证失败：%s" % error[-400:]}
    return {"signed": True, "identity": who, "ad_hoc": adhoc, "steps": steps,
            "message": None}


def describe(result):
    if result.get("signed") and not result.get("ad_hoc"):
        return "已用 Developer ID 签名"
    if result.get("signed"):
        return "ad-hoc 签名（未走苹果公证，用户首次打开需右键→打开）"
    return "签名失败：%s" % result.get("message")


def notarize(target):
    """提交公证并等待结果，成功后 staple 装订。没配凭据就跳过并说明。"""
    args = notary_args()
    if not args:
        return {"notarized": False,
                "message": "未配置 PANWEB_NOTARY_PROFILE / PANWEB_APPLE_*，跳过公证"}
    if sys.platform != "darwin":
        return {"notarized": False, "message": "公证只能在 macOS 上做"}
    ok, out = _run(["xcrun", "notarytool", "submit", target, "--wait",
                    "--output-format", "json"] + args, timeout=1800)
    if not ok:
        return {"notarized": False, "message": "公证提交失败：%s" % out[-400:]}
    ok, out = _run(["xcrun", "spctl", "--assess", "-vvv", "--type", "open",
                    target], timeout=120)
    verdict = out[-400:]
    if not ok:
        return {"notarized": False, "assess": verdict,
                "message": "公证后安全评估失败：%s" % verdict}
    ok2, out2 = _run(["xcrun", "stapler", "staple", target], timeout=120)
    return {"notarized": ok2, "assess": verdict,
            "message": None if ok2 else "装订失败：%s" % out2[-400:]}
