"""控制台只读 API 路由（GET）：状态、日志、历史、预览与终端流。"""
import os
import urllib.parse

from . import deployment, events, jobs, last_deploy, runtime, ui_context
from .agents import core_agents, core_terminal_agents
from .discovery import core_discover, core_doctor
from .domain import core_domain_status
from .entries import core_compat, core_list, core_stats
from .folders import core_folders
from .hosting import load_hosted
from .installer import core_install_cf_status
from .licensing import license_status
from .publish import core_detect, load_publish_defaults
from .store import (load_activity, load_domain, load_meta, load_state,
                    state_issue)
from .system import core_system
from .term import core_terminal_sessions, core_terminal_stream
from .ui_preview import preview_payload
from .update import core_update_status
from .visits import aggregate_visits


def query(handler):
    return urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)


def first(q, key, default=""):
    return (q.get(key) or [default])[0]


def handle_get(handler, path):
    if path == "/api/state":
        apps = core_list()
        for e in apps:
            e["pv"] = aggregate_visits(e["id"])
        return handler.send_json({"ok": True, "data": {
            "doctor": core_doctor(),
            "apps": apps,
            "last_deployments": last_deploy.load_snapshots(apps),
            "state_issue": state_issue(),
            "hosted": load_hosted(),
            "stats": core_stats(),
            "activity": list(reversed(load_activity()))[:20],
            "visits_recent": (ui_context.VISIT_NOTIFIER.snapshot()
                              if ui_context.VISIT_NOTIFIER else []),
            "notify_visits": load_meta().get("notify_visits", True),
            "license": license_status(),
        }}) or True
    if path == "/api/discover":
        return handler.send_json({"ok": True, "data": {
            "candidates": core_discover()}}) or True
    if path == "/api/publish-defaults":
        return handler.send_json({"ok": True, "data": {
            "defaults": load_publish_defaults(),
            "candidates": core_discover()}}) or True
    if path == "/api/job":
        job = jobs.get(first(query(handler), "id"))
        if not job:
            return handler.send_json({"ok": False, "error": {
                "type": "not_found", "message": "任务不存在或控制台已重启"}}) or True
        return handler.send_json({"ok": True, "data": job}) or True
    if path == "/api/detect":
        folder = first(query(handler), "folder")
        return handler.send_json({"ok": True, "data": core_detect(folder)}) or True
    if path == "/api/visits":
        q = query(handler)
        entry_id = first(q, "id")
        try:
            hours = min(int(first(q, "hours", "24") or 24), 168)
        except ValueError:
            hours = 24
        if not any(e["id"] == entry_id for e in core_list()):
            return handler.send_json({"ok": False, "error": {
                "type": "not_found", "message": "应用不存在"}}) or True
        return handler.send_json({"ok": True, "data": aggregate_visits(
            entry_id, hours)}) or True
    if path == "/api/log":
        q = query(handler)
        entry_id = first(q, "id")
        try:
            lines = min(int(first(q, "lines", "80") or 80), 300)
        except ValueError:
            lines = 80
        hits = [e for e in core_list() if e["id"] == entry_id]
        if not hits:
            return handler.send_json({"ok": False, "error": {
                "type": "not_found", "message": "应用不存在"}}) or True
        entry = hits[0]
        log_file = entry.get("app_log") or os.path.join(
            runtime.LOG_DIR, "%s.log" % entry_id)
        if not os.path.isfile(log_file):
            log_file = os.path.join(runtime.LOG_DIR, "%s-proxy.log" % entry_id)
        try:
            with open(log_file, "rb") as f:
                data = f.read()[-16000:].decode("utf-8", "replace")
            tail = data.splitlines()[-lines:]
        except OSError:
            tail = []
        return handler.send_json({"ok": True, "data": {
            "log": tail, "file": log_file}}) or True
    if path == "/api/history":
        q = query(handler)
        entry_id = first(q, "id") or None
        try:
            limit = min(max(int(first(q, "limit", "30") or 30), 1),
                        events.MAX_LIMIT)
        except ValueError:
            limit = 30
        rows = events.read_events(entry_id, limit)
        data = {"events": rows}
        if entry_id:
            entry = next((e for e in load_state()
                          if e.get("id") == entry_id), None)
            snap = None if entry else last_deploy.find_snapshot(entry_id)
            entry = entry or snap
            if entry:
                stats = (snap.get("pv") if snap
                         else aggregate_visits(entry_id))
                detail = deployment.build_detail(
                    entry, events.read_events(entry_id, events.MAX_LIMIT),
                    load_domain(), stats)
                if snap and detail:
                    detail["from_snapshot"] = True
                    detail["stopped_at"] = snap.get("stopped_at")
                    detail["stop_reason"] = snap.get("stop_reason")
                    detail["expires_text"] = (snap.get("expires_text")
                                              or detail.get("expires_text"))
                data["detail"] = detail
        return handler.send_json({"ok": True, "data": data}) or True
    if path == "/api/preview":
        data, error = preview_payload(first(query(handler), "id"))
        if error:
            return handler.send_json({"ok": False, "error": error}) or True
        return handler.send_json({"ok": True, "data": data}) or True
    if path == "/api/agents":
        return handler.send_json({"ok": True, "data": {
            "agents": core_agents()}}) or True
    if path == "/api/term/agents":
        return handler.send_json({"ok": True, "data": {
            "agents": core_terminal_agents()}}) or True
    if path == "/api/term/sessions":
        return handler.send_json({"ok": True, "data": {
            "sessions": core_terminal_sessions()}}) or True
    if path == "/api/term/output":
        q = query(handler)
        core_terminal_stream(handler, first(q, "id"),
                             first(q, "after") or 0)
        return True
    if path == "/api/folders":
        return handler.send_json({"ok": True, "data": core_folders(
            first(query(handler), "path"))}) or True
    if path == "/api/compat":
        return handler.send_json({"ok": True, "data": core_compat(
            first(query(handler), "id"))}) or True
    if path == "/api/system":
        return handler.send_json({"ok": True, "data": core_system()}) or True
    if path == "/api/domain":
        return handler.send_json({"ok": True, "data": core_domain_status()}) or True
    if path == "/api/install-cf/status":
        return handler.send_json({"ok": True, "data": core_install_cf_status()}) or True
    if path == "/api/doctor":
        return handler.send_json({"ok": True, "data": core_doctor()}) or True
    if path == "/api/license":
        return handler.send_json({"ok": True, "data": license_status()}) or True
    if path == "/api/update":
        return handler.send_json({"ok": True, "data": core_update_status()}) or True
    return False
