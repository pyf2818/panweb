"""高危端口硬门禁：CLI/MCP/UI/指令四路统一，进程名兜底与数据库拒绝。"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import helpers  # noqa: F401  顺带把 src/ 放进 sys.path
from panweb import (cli, cli_commands, commands, mcp_server, publish,
                    publish_support, ui_actions)
from panweb.errors import PanwebError

SCRIPT = helpers.ROOT / "panweb"


class _Handler:
    def __init__(self):
        self.payload = None

    def send_json(self, payload):
        self.payload = payload
        return True


class GateUnitTests(unittest.TestCase):
    def test_known_database_ports_are_never_allowed(self):
        for port in (3306, 5432, 6379, 27017):
            for ack in (False, True):
                verdict = publish_support.risk_gate(port, ack=ack)
                self.assertTrue(verdict["blocked"], port)
                self.assertEqual(verdict["category"], "database")

    def test_known_confirm_ports_require_ack(self):
        for port in (11434, 8188, 12393, 7860):
            self.assertTrue(publish_support.risk_gate(port)["blocked"], port)
            allowed = publish_support.risk_gate(port, ack=True)
            self.assertFalse(allowed["blocked"], port)
            self.assertEqual(allowed["category"], "confirm")

    def test_process_name_fallback_for_changed_port(self):
        verdict = publish_support.risk_gate(
            18080, process="/usr/local/bin/mysqld", ack=True)
        self.assertEqual(verdict["category"], "database")
        self.assertTrue(verdict["blocked"])
        self.assertIn("mysqld", verdict["label"])
        verdict = publish_support.risk_gate(
            18081, process="/usr/bin/redis-server", ack=True)
        self.assertEqual(verdict["category"], "database")
        self.assertTrue(verdict["blocked"])

    def test_ollama_process_name_on_custom_port(self):
        self.assertTrue(publish_support.risk_gate(
            22333, process="ollama")["blocked"])
        self.assertFalse(publish_support.risk_gate(
            22333, process="ollama", ack=True)["blocked"])

    def test_process_name_resolved_from_pid(self):
        with mock.patch.object(publish_support, "process_name",
                               return_value="postgres") as lookup:
            verdict = publish_support.risk_gate(5555, pid=4242, ack=True)
        lookup.assert_called_once_with(4242)
        self.assertEqual(verdict["category"], "database")
        self.assertTrue(verdict["blocked"])

    def test_listening_ports_fallback_when_pid_unknown(self):
        with mock.patch.object(publish_support, "process_name",
                               return_value="mongod"), \
                mock.patch("panweb.processes.listening_ports",
                           return_value=[(45678, 99)]):
            verdict = publish_support.risk_gate(45678, ack=True)
        self.assertEqual(verdict["category"], "database")
        self.assertTrue(verdict["blocked"])

    def test_normal_port_stays_allowed(self):
        self.assertFalse(publish_support.risk_gate(3000)["blocked"])

    def test_core_publish_rejects_before_side_effects(self):
        with mock.patch.object(publish, "port_listening") as listening:
            with self.assertRaises(PanwebError) as caught:
                publish.core_publish(11434)
        self.assertEqual(caught.exception.err_type, "risky_port")
        listening.assert_not_called()

    def test_core_publish_ack_allows_confirm_port(self):
        entry = {"id": "abc", "name": "port-11434", "url": "https://x.example"}
        with mock.patch.object(publish, "port_listening", return_value=True), \
                mock.patch.object(publish, "_publish_port",
                                  return_value=entry), \
                mock.patch.object(publish, "remember_publish"), \
                mock.patch.object(publish, "log_activity"):
            got = publish.core_publish(11434, ack=True)
        self.assertEqual(got, entry)

    def test_core_publish_database_ack_still_rejected(self):
        with mock.patch.object(publish, "port_listening") as listening:
            with self.assertRaises(PanwebError) as caught:
                publish.core_publish(5432, ack=True)
        self.assertEqual(caught.exception.err_type, "risky_port")
        listening.assert_not_called()


class CliGateTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="panweb-risk-cli-")
        self.env = os.environ.copy()
        self.env.pop("PANWEB_HOME", None)
        self.env["HOME"] = self.home
        self.env["PANWEB_CLOUDFLARED"] = shutil.which("false") or "/bin/false"
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args],
                              capture_output=True, text=True, env=self.env,
                              timeout=30)

    def _bound_port(self):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        return port

    def test_publish_risky_port_fails_without_ack(self):
        out = self.run_cli("publish", "11434", "--json")
        self.assertEqual(out.returncode, 2, out.stderr)
        payload = json.loads(out.stderr.strip().splitlines()[-1])
        self.assertEqual(payload["error"]["type"], "risky_port")
        self.assertIn("--i-know-the-risk", payload["error"]["hint"])

    def test_database_port_cannot_be_acked(self):
        out = self.run_cli("publish", "3306", "--json",
                           "--i-know-the-risk")
        self.assertEqual(out.returncode, 2, out.stderr)
        payload = json.loads(out.stderr.strip().splitlines()[-1])
        self.assertEqual(payload["error"]["type"], "risky_port")

    def test_ack_reaches_core_publish(self):
        args = cli.build_parser().parse_args(
            ["publish", "11434", "--i-know-the-risk"])
        self.assertTrue(args.i_know_the_risk)
        with mock.patch.object(cli_commands, "core_publish") as core:
            core.return_value = {
                "id": "abc", "name": "x", "url": "https://x.example",
                "reachable": True, "dns_slow": False, "share_url": None,
                "port": 11434,
            }
            with mock.patch.object(cli_commands, "_entry_for_json",
                                   return_value={}):
                cli_commands.cmd_publish(args)
        self.assertTrue(core.call_args.kwargs["ack"])

    def test_parser_exposes_flag_for_run_too(self):
        args = cli.build_parser().parse_args(
            ["run", ".", "--i-know-the-risk"])
        self.assertTrue(args.i_know_the_risk)


class McpGateTests(unittest.TestCase):
    def test_schema_exposes_ack_risk(self):
        tools = {t["name"]: t for t in mcp_server.MCP_TOOLS}
        for name in ("publish_port", "run_project"):
            ack = tools[name]["inputSchema"]["properties"]["ack_risk"]
            self.assertEqual(ack["type"], "boolean")
            self.assertFalse(ack["default"])

    def test_publish_port_passes_ack_to_core(self):
        with mock.patch.object(mcp_server, "core_publish") as core:
            mcp_server._invoke("publish_port", {
                "port": 8188, "ack_risk": True}, lambda _msg: None)
        self.assertTrue(core.call_args.kwargs["ack"])

    def test_publish_port_without_ack_is_rejected_by_core(self):
        with mock.patch.object(publish, "port_listening") as listening:
            receipt = mcp_server._mcp_call("publish_port", {
                "port": 11434, "wait": True})
        self.assertFalse(receipt["ok"])
        self.assertEqual(receipt["error"]["type"], "risky_port")
        listening.assert_not_called()

    def test_database_ack_risk_still_rejected(self):
        with mock.patch.object(publish, "port_listening") as listening:
            receipt = mcp_server._mcp_call("publish_port", {
                "port": 5432, "ack_risk": True, "wait": True})
        self.assertFalse(receipt["ok"])
        self.assertEqual(receipt["error"]["type"], "risky_port")
        listening.assert_not_called()

    def test_run_project_passes_ack_to_core(self):
        with mock.patch.object(mcp_server, "core_run") as core:
            mcp_server._invoke("run_project", {
                "folder": ".", "ack_risk": True}, lambda _msg: None)
        self.assertTrue(core.call_args.kwargs["ack"])


class UiActionGateTests(unittest.TestCase):
    def test_publish_requires_risk_ack_for_confirm_port(self):
        handler = _Handler()
        with mock.patch.object(ui_actions, "core_publish") as core:
            ui_actions.handle_post(handler, "/api/publish", {"port": 11434})
        self.assertFalse(handler.payload["ok"])
        self.assertEqual(handler.payload["error"]["type"], "risky_port")
        core.assert_not_called()

    def test_risk_ack_is_forwarded_to_core(self):
        handler = _Handler()
        with mock.patch.object(ui_actions, "core_publish") as core:
            core.return_value = {"id": "x"}
            ui_actions.handle_post(handler, "/api/publish", {
                "port": 8188, "risk_ack": True})
        self.assertTrue(handler.payload["ok"])
        self.assertTrue(core.call_args.kwargs["ack"])

    def test_database_cannot_be_acked_by_ui(self):
        handler = _Handler()
        with mock.patch.object(ui_actions, "core_publish") as core:
            ui_actions.handle_post(handler, "/api/publish", {
                "port": 6379, "risk_ack": True})
        self.assertFalse(handler.payload["ok"])
        self.assertEqual(handler.payload["error"]["type"], "risky_port")
        core.assert_not_called()

    def test_async_publish_gate_blocks_before_job_start(self):
        handler = _Handler()
        with mock.patch.object(ui_actions, "core_publish") as core:
            ui_actions.handle_post(handler, "/api/publish", {
                "async": True, "port": 11434,
                "request_id": "request-risk-port"})
        self.assertFalse(handler.payload["ok"])
        core.assert_not_called()

    def test_normal_port_unaffected(self):
        handler = _Handler()
        with mock.patch.object(ui_actions, "core_publish") as core:
            core.return_value = {"id": "x"}
            ui_actions.handle_post(handler, "/api/publish", {"port": 3000})
        self.assertTrue(handler.payload["ok"])
        self.assertFalse(core.call_args.kwargs["ack"])

    def test_frontend_sends_risk_ack(self):
        js = (helpers.ROOT / "ui" / "src" / "js" /
              "publish_form.js").read_text(encoding="utf-8")
        self.assertEqual(js.count('risk_ack: document.getElementById('
                                  '"risk-ack").checked'), 2)


class CommandGateTests(unittest.TestCase):
    def test_natural_language_still_rejects_risky_port(self):
        result = commands.parse_command("发布 5432")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["type"], "risky_port")

    def test_natural_language_uses_shared_gate(self):
        with mock.patch.object(commands, "risk_gate",
                               return_value={"blocked": True,
                                             "label": "自定义服务"}):
            result = commands.parse_command("发布 3000")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["type"], "risky_port")
        self.assertIn("自定义服务", result["error"]["message"])


if __name__ == "__main__":
    unittest.main()
