"""控制台动作 API 路由（POST）与少量写操作辅助。

只读路由在 ``ui_get``，预览解析在 ``ui_preview``；这里保留 ``handle_get``
的再导出，调用方与既有测试无需改动导入路径。
"""
import hashlib
import os
import re
import signal
import threading
import time

from . import jobs, runtime
from .agents import (AGENT_GUIDE, core_agent_connect, core_agent_disconnect,
                     skill_source_dir)
from .browser import open_browser
from .commands import parse_command
from .diagnostics import core_report
from .domain import (core_domain_bind, core_domain_login,
                     core_domain_setup, core_domain_teardown)
from .entries import core_compat, core_remove, core_stop
from .healthcheck import core_check
from .hosting import core_host, core_host_redeploy
from .installer import core_install_cf
from .licensing import activate_license, deactivate_license
from .menubar import core_install_menubar
from .models import entry_share_url
from .publish import (core_pages, core_publish, core_run, core_set_pin,
                      load_publish_defaults, normalize_desc)
from .publish_support import risk_gate
from .share import new_share_token
from .store import (json_lock, load_domain, load_meta, load_state,
                    log_activity, save_meta, save_state, state_lock)
from .supervisor import recover_failing
from .system import core_pack
from .term import (core_terminal_close, core_terminal_input,
                   core_terminal_open, core_terminal_resize)
from .ui_get import handle_get  # noqa: F401 - 调用方沿用 ui_actions.handle_get
from .update import core_update_apply


def _job_target(kind, body):
    if kind == "publish":
        port = body.get("port")
        return "port:{}".format(port) if port else "auto-port"
    if kind == "host-upload":
        files = body.get("files") or []
        signatures = []
        for item in files:
            if not isinstance(item, dict):
                continue
            content = item.get("content_b64") or ""
            digest = hashlib.sha256(content.encode("ascii", "replace")).hexdigest()[:12]
            signatures.append("%s:%d:%s" % (item.get("path") or "",
                                            len(content), digest))
        return "upload:%s:%s" % (body.get("name") or "",
                                 ",".join(sorted(signatures)))
    if kind in ("host", "host-redeploy"):
        return body.get("name") or _canonical_folder(body.get("path"))
    return _canonical_folder(body.get("folder"))


def _canonical_folder(folder):
    if not folder:
        return None
    return os.path.normcase(os.path.realpath(os.path.abspath(
        os.path.expanduser(str(folder)))))


def _run_or_job(handler, body, kind, fn):
    """慢动作可以异步跑：返回 job id，前端轮询拿步骤与结果。"""
    if body.get("async"):
        request_id = body.get("request_id")
        if request_id is not None and (not isinstance(request_id, str) or
                                       not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", request_id)):
            return handler.send_json({"ok": False, "error": {
                "type": "invalid_argument", "message": "request_id 格式不合法"}}) or True
        job_id = jobs.start(kind, fn, key=_job_target(kind, body),
                            request_id=request_id)
        return handler.send_json({"ok": True, "data": {
            "job": job_id, "kind": kind}}) or True
    return handler.send_json({"ok": True, "data": fn(None)}) or True


def handle_post(handler, path, body):
    if path == "/api/command":
        parsed = parse_command(body.get("text") or "", load_publish_defaults())
        if not parsed.get("ok"):
            return handler.send_json({"ok": False,
                                      "error": parsed["error"]}) or True
        return handler.send_json({"ok": True, "data": parsed}) or True
    if path == "/api/publish":
        port = body.get("port")
        verdict = risk_gate(int(port)) if str(port or "").isdigit() else \
            {"blocked": False}
        if verdict.get("blocked") and (
                verdict.get("category") == "database" or
                not body.get("risk_ack")):
            return handler.send_json({"ok": False, "error": {
                "type": "risky_port", "message": verdict["reason"],
                "hint": "请在发布表单勾选「我了解风险」后再试"}}) or True
        return _run_or_job(handler, body, "publish", lambda progress: core_publish(
            body.get("port"), body.get("name"), pin=body.get("pin"),
            expires=body.get("expires"), share=bool(body.get("share")),
            progress=progress, title=body.get("title"),
            desc=body.get("desc"), ack=bool(body.get("risk_ack")))) or True
    if path == "/api/pages":
        return _run_or_job(handler, body, "pages", lambda progress: core_pages(
            body.get("folder"), body.get("name"), pin=body.get("pin"),
            expires=body.get("expires"), progress=progress,
            title=body.get("title"), desc=body.get("desc"))) or True
    if path == "/api/run":
        return _run_or_job(handler, body, "run", lambda progress: core_run(
            body.get("folder"), body.get("name"),
            share=bool(body.get("share")), pin=body.get("pin"),
            expires=body.get("expires"), progress=progress,
            title=body.get("title"), desc=body.get("desc"),
            ack=bool(body.get("risk_ack")))) or True
    if path == "/api/stop":
        stopped = core_stop(body.get("target") or "all")
        return handler.send_json({"ok": True, "data": {
            "stopped": stopped}}) or True
    if path == "/api/remove":
        result = core_remove(body.get("target") or "all")
        return handler.send_json({"ok": True, "data": result}) or True
    if path == "/api/rename":
        return _rename(handler, body) or True
    if path == "/api/pin":
        return _set_pin(handler, body) or True
    if path == "/api/check":
        return handler.send_json({"ok": True, "data": core_check(
            body.get("id") or "", auto_fix=not body.get("no_fix"))}) or True
    if path == "/api/compat":
        return handler.send_json({"ok": True, "data": core_compat(
            body.get("id") or "", host_mode=body.get("host_mode"),
            auth_kind=body.get("auth_kind"), token=body.get("token") or "",
            user=body.get("user") or "", password=body.get("password") or "",
            header_name=body.get("header_name") or "",
            header_value=body.get("header_value") or "",
            clear_auth=bool(body.get("clear_auth")))}) or True
    if path == "/api/share":
        return _share(handler, body) or True
    if path == "/api/notify-visits":
        enabled = bool(body.get("enabled"))
        with json_lock(runtime.META_FILE):
            meta = load_meta()
            meta["notify_visits"] = enabled
            save_meta(meta)
        log_activity("ui", "访客提醒已%s" % ("开启" if enabled else "关闭"))
        return handler.send_json({"ok": True, "data": {
            "enabled": enabled}}) or True
    if path == "/api/owner-open":
        entry_id = body.get("id")
        if not entry_id:
            return handler.send_json({"ok": True, "data": {
                "owner": False}}) or True
        now = time.time()
        with json_lock(runtime.META_FILE):
            meta = load_meta()
            grace = {k: v for k, v in (meta.get("owner_grace") or {}).items()
                     if v > now}
            grace[entry_id] = now + 15
            meta["owner_grace"] = grace
            save_meta(meta)
        return handler.send_json({"ok": True, "data": {
            "owner": True}}) or True
    if path == "/api/term/open":
        return handler.send_json({"ok": True, "data": core_terminal_open(
            body.get("agent"), cwd=body.get("cwd") or "",
            cols=body.get("cols") or 0, rows=body.get("rows") or 0)}) or True
    if path == "/api/term/input":
        return handler.send_json({"ok": True, "data": core_terminal_input(
            body.get("id"), body.get("data"))}) or True
    if path == "/api/term/resize":
        return handler.send_json({"ok": True, "data": core_terminal_resize(
            body.get("id"), body.get("cols"), body.get("rows"))}) or True
    if path == "/api/term/close":
        return handler.send_json({"ok": True, "data": core_terminal_close(
            body.get("id"))}) or True
    if path == "/api/agents/connect":
        return handler.send_json({"ok": True, "data": core_agent_connect(
            body.get("id"))}) or True
    if path == "/api/agents/disconnect":
        return handler.send_json({"ok": True, "data": core_agent_disconnect(
            body.get("id"))}) or True
    if path == "/api/agents/guide":
        src = skill_source_dir()
        return handler.send_json({"ok": True, "data": {
            "guide": AGENT_GUIDE.format(
                src=src or "(未找到技能源，请先运行 install.sh)")}}) or True
    if path == "/api/report":
        return handler.send_json({"ok": True, "data": core_report(
            body.get("out"))}) or True
    if path == "/api/pack":
        return handler.send_json({"ok": True, "data": core_pack(
            body.get("folder"))}) or True
    if path == "/api/domain/login":
        return handler.send_json({"ok": True, "data": core_domain_login()}) or True
    if path == "/api/domain/setup":
        return handler.send_json({"ok": True, "data": core_domain_setup(
            body.get("domain"), body.get("name"))}) or True
    if path == "/api/domain/bind":
        return handler.send_json({"ok": True, "data": core_domain_bind(
            body.get("id"))}) or True
    if path == "/api/domain/teardown":
        return handler.send_json({"ok": True, "data": core_domain_teardown()}) or True
    if path == "/api/install-cf":
        return handler.send_json({"ok": True, "data": core_install_cf()}) or True
    if path == "/api/install-menubar":
        return handler.send_json({"ok": True, "data": core_install_menubar()}) or True
    if path == "/api/license/activate":
        status = activate_license((body.get("key") or "").strip())
        log_activity("ui", "许可已激活")
        return handler.send_json({"ok": True, "data": status}) or True
    if path == "/api/license/deactivate":
        result = deactivate_license()
        log_activity("ui", "已解除本机许可绑定")
        return handler.send_json({"ok": True, "data": result}) or True
    if path == "/api/update/apply":
        return handler.send_json({"ok": True, "data": core_update_apply()}) or True
    if path == "/api/open-dir":
        return _open_dir(handler, body) or True
    if path == "/api/recover":
        return _recover(handler) or True
    if path == "/api/host":
        return _run_or_job(handler, body, "host", lambda progress: core_host(
            body.get("path"), body.get("name"))) or True
    if path == "/api/host-upload":
        return _run_or_job(handler, body, "host-upload", lambda progress: core_host(
            None, body.get("name"), files=body.get("files"))) or True
    if path == "/api/host-redeploy":
        return _run_or_job(handler, body, "host-redeploy", lambda progress: core_host_redeploy(
            body.get("name"))) or True
    if path == "/api/shutdown":
        log_activity("ui", "控制台已停止（页面操作）")
        threading.Timer(0.6, lambda: os.kill(os.getpid(), signal.SIGTERM)).start()
        return handler.send_json({"ok": True, "data": {
            "stopping": True}}) or True
    return False


def _rename(handler, body):
    entry_id, name = body.get("id"), (body.get("name") or "").strip()
    if not entry_id or not name:
        handler.send_json({"ok": False, "error": {
            "type": "invalid_argument", "message": "缺少 id 或新名称"}})
        return True
    if len(name) > 80:
        handler.send_json({"ok": False, "error": {
            "type": "invalid_argument", "message": "名称过长（≤80）"}})
        return True
    with state_lock():
        entries = load_state()
        for e in entries:
            if e.get("id") == entry_id:
                old = e.get("name")
                e["name"] = name
                save_state(entries)
                log_activity("ui", "「%s」改名为「%s」" % (old, name))
                handler.send_json({"ok": True, "data": {
                    "id": entry_id, "name": name}})
                return True
    handler.send_json({"ok": False, "error": {
        "type": "not_found", "message": "应用不存在"}})
    return True


def _set_pin(handler, body):
    data = core_set_pin(body.get("id"), (body.get("pin") or "").strip())
    handler.send_json({"ok": True, "data": data})
    return True


def _share(handler, body):
    entry_id = body.get("id")
    desc = normalize_desc(body.get("desc")) or ""
    with state_lock():
        entries = load_state()
        for e in entries:
            if e.get("id") != entry_id:
                continue
            if not e.get("proxy_port"):
                handler.send_json({"ok": False, "error": {
                    "type": "not_supported",
                    "message": "直连发布不支持分享页；重新发布时勾选「分享页 + 访问统计」"}})
                return True
            if not e.get("share_token"):
                e["share_token"] = new_share_token()
            if desc:
                e["desc"] = desc
            else:
                e.pop("desc", None)
            save_state(entries)
            log_activity("ui", "更新了「%s」的分享页说明" % e.get("name"))
            handler.send_json({"ok": True, "data": {
                "id": entry_id, "desc": desc,
                "share_url": entry_share_url(e, load_domain() or {})}})
            return True
    handler.send_json({"ok": False, "error": {
        "type": "not_found", "message": "应用不存在"}})
    return True


def _open_dir(handler, body):
    p = os.path.realpath(os.path.abspath(
        os.path.expanduser(body.get("dir") or "")))
    home_real = os.path.realpath(runtime.HOME_DIR)
    try:
        inside = os.path.commonpath([home_real, p]) == home_real
    except ValueError:
        inside = False
    if not inside or not os.path.isdir(p):
        handler.send_json({"ok": False, "error": {
            "type": "invalid_argument", "message": "目录不在数据目录内"}})
        return True
    open_browser(p)
    handler.send_json({"ok": True, "data": {"opened": p}})
    return True


def _recover(handler):
    """恢复可能耗时数分钟，放后台 job，避免阻塞控制台请求线程。"""
    job = jobs.start("recover", recover_failing)
    handler.send_json({"ok": True, "data": {"job": job, "kind": "recover"}})
    return True
