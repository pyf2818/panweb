"""发布前的探测与守卫：挑选端口、拒绝内部端口、从日志嗅探端口。"""
import os
import re
import subprocess

from . import runtime
from .errors import PanwebError
from .processes import internal_ports, is_panweb_service, port_listening

NODE_DEV_PORTS = [3000, 3001, 5173, 5174, 4321, 1420, 8000, 8080, 8888]
PORT_HINT_RE = re.compile(
    r"(?:localhost|127\.0\.0\.1|0\.0\.0\.0|::1?|\[[^\]]+\]):(\d{2,5})", re.I)


def emit(progress, message):
    if progress:
        progress(message)


def pick_port(progress=None):
    """没给端口时替主人挑一个：优先上次用的，其次唯一候选。"""
    from .discovery import core_discover
    from .publish_defaults import load_publish_defaults

    emit(progress, "自动探测本机正在运行的应用…")
    candidates = core_discover()
    if not candidates:
        raise PanwebError(
            2, "invalid_argument", "没有发现可发布的应用",
            "先在本地启动应用，再运行 panweb discover 查看端口；"
            "也可以直接 panweb publish <端口>")
    last = load_publish_defaults().get("last_port")
    if last and any(c["port"] == last for c in candidates):
        return int(last)
    fresh = [c for c in candidates if not c.get("published")] or candidates
    if len(fresh) == 1:
        return int(fresh[0]["port"])
    ports = "、".join(str(c["port"]) for c in fresh[:6])
    raise PanwebError(
        2, "ambiguous_port", "发现多个可发布端口：%s" % ports,
        "指定其中一个：panweb publish %d" % fresh[0]["port"])


def is_risky_port(port):
    return runtime.RISKY_PORTS.get(port)


def process_name(pid):
    """复用 discovery 的 ps 方式取进程名；取不到时返回 None（不阻断发布）。"""
    if not pid:
        return None
    try:
        name = subprocess.run(
            ["ps", "-p", str(pid), "-o", "comm="],
            capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:  # noqa: BLE001
        return None
    return os.path.basename(name) if name else None


def _process_category(port, pid, process):
    """进程名兜底：覆盖改端口后绕开端口表的数据库与 AI 服务。"""
    name = (process or "").strip().lower()
    if not name:
        if not pid and port:
            from .processes import listening_ports
            try:
                for cand_port, cand_pid in listening_ports():
                    if cand_port == port:
                        pid = cand_pid
                        break
            except Exception:  # noqa: BLE001  探测失败不阻断发布
                pass
        name = (process_name(pid) or "").lower()
    base = os.path.basename(name)
    if base in runtime.DATABASE_PROCESSES or any(
            base.startswith(p) for p in ("mysqld", "postgres", "redis-server",
                                         "mongod")):
        return "database", name
    if base in runtime.CONFIRM_PROCESSES or any(
            base.startswith(p) for p in ("ollama", "comfyui", "gradio")):
        return "confirm", name
    return None, name


def risk_gate(port=None, pid=None, process=None, ack=False):
    """返回统一的门禁判定；调用方依据 ``blocked`` 决定是否拒绝发布。

    ``ack`` 是唯一确认入口（CLI/JSON 指令/Agent/MCP 均传 True 表示显式确认）。
    database 类无论端口表或进程名命中都不可放行；confirm 类必须 ``ack``。
    返回 ``{"blocked": bool, "category": str|None, "label": str|None,
             "reason": str|None, "ack_required": bool}``。
    """
    category = runtime.RISK_CATEGORY_BY_PORT.get(port) if port else None
    label = runtime.RISKY_PORTS.get(port) if port else None
    proc_category, proc_name = _process_category(port, pid, process) if port \
        else (None, None)
    if proc_category == "database" or category == "database":
        category = "database"
        label = label or "数据库服务"
        if proc_category == "database":
            label = "%s（进程 %s）" % (label, proc_name) if label else \
                "数据库服务（进程 %s）" % proc_name
    elif proc_category == "confirm" or category == "confirm":
        category = "confirm"
        label = label or proc_name or "高危服务"
    if not category:
        return {"blocked": False, "category": None, "label": None,
                "reason": None, "ack_required": False}
    if category == "database":
        return {"blocked": True, "category": category, "label": label,
                "reason": "%s，绝不能公开" % label, "ack_required": False}
    if ack:
        return {"blocked": False, "category": category, "label": label,
                "reason": None, "ack_required": True}
    return {"blocked": True, "category": category, "label": label,
            "reason": "%s；公开前必须显式确认" % label, "ack_required": True}


def enforce_risk_gate(port, ack=False):
    """所有端口发布路径的统一硬门禁；在一切副作用之前执行。"""
    verdict = risk_gate(port, ack=ack)
    if verdict["blocked"]:
        if verdict["category"] == "database":
            hint = "数据库不能发布到公网；请在本地访问，不要把数据库端口暴露出去"
        else:
            hint = "确认风险后重试：CLI 加 --i-know-the-risk；" \
                   "MCP 传 ack_risk=true；控制台勾选「我了解风险」"
        raise PanwebError(2, "risky_port", verdict["reason"], hint)


def ensure_publishable_port(port):
    if port in internal_ports():
        raise PanwebError(2, "internal_port",
                          "端口 %d 是 panweb 的内部服务端口" % port,
                          "控制台/代理端口不能发布；请选择你的应用端口")
    if is_panweb_service(port):
        raise PanwebError(2, "internal_port",
                          "端口 %d 是 panweb 控制台或代理" % port,
                          "发布它会把本机管理权限暴露到公网；请选择你的应用端口")


def sniff_port(log_path):
    """从项目启动日志里嗅探监听端口（必须是当前确实在监听的）。"""
    try:
        with open(log_path, "rb") as f:
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    for m in PORT_HINT_RE.finditer(text):
        try:
            p = int(m.group(1))
        except ValueError:
            continue
        if 1024 <= p <= 65535 and port_listening(p):
            return p
    return None
