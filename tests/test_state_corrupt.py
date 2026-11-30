"""状态文件损坏不能当空态：留证、告警，并让 CLI 看得见。"""
import glob
import io
import json
import os
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest import mock

import helpers  # noqa: F401
from helpers import temp_home
from panweb import cli_commands, runtime, store


class CorruptStateTests(unittest.TestCase):
    def test_corrupt_state_is_quarantined_and_reported(self):
        with temp_home("panweb-corrupt-"):
            with open(runtime.STATE_FILE, "w", encoding="utf-8") as f:
                f.write("{not json")
            self.assertEqual(store.load_state(), [])
            backups = glob.glob(runtime.STATE_FILE + ".corrupt-*")
            self.assertEqual(len(backups), 1, "损坏文件要改名留证")
            issue = store.state_issue()
            self.assertTrue(issue)
            self.assertIn("状态文件", issue["message"])
            self.assertEqual(store.load_state(), [])
            self.assertEqual(len(glob.glob(runtime.STATE_FILE + ".corrupt-*")), 1,
                             "第二次读取不应重复制造备份")

    def test_invalid_state_shape_is_quarantined_and_reported(self):
        invalid = [
            {"schema_version": 2, "entries": {}},
            {"schema_version": 2},
            "not-a-state",
            None,
        ]
        for raw in invalid:
            with self.subTest(raw=raw), temp_home("panweb-corrupt-shape-"):
                store.save_json(runtime.STATE_FILE, raw)
                self.assertEqual(store.load_state(), [])
                backups = glob.glob(runtime.STATE_FILE + ".corrupt-*")
                self.assertEqual(len(backups), 1)
                with open(backups[0], encoding="utf-8") as f:
                    self.assertEqual(json.load(f), raw)
                self.assertIn("结构不合法", store.state_issue()["message"])

    def test_save_quarantines_invalid_json_before_writing(self):
        with temp_home("panweb-corrupt-save-"):
            with open(runtime.STATE_FILE, "w", encoding="utf-8") as f:
                f.write("broken")
            store.save_state([])
            backups = glob.glob(runtime.STATE_FILE + ".corrupt-*")
            self.assertEqual(len(backups), 1)
            with open(backups[0], encoding="utf-8") as f:
                self.assertEqual(f.read(), "broken")
            with open(runtime.STATE_FILE, encoding="utf-8") as f:
                self.assertEqual(json.load(f)["entries"], [])

    def test_save_refuses_to_overwrite_when_quarantine_fails(self):
        with temp_home("panweb-corrupt-locked-"):
            raw = {"schema_version": 2, "entries": {}}
            store.save_json(runtime.STATE_FILE, raw)
            with mock.patch.object(store.os, "replace", side_effect=OSError("locked")):
                with self.assertRaisesRegex(OSError, "已取消覆盖"):
                    store.save_state([])
            with open(runtime.STATE_FILE, encoding="utf-8") as f:
                self.assertEqual(json.load(f), raw)

    def test_missing_state_is_normal_empty(self):
        with temp_home("panweb-corrupt-"):
            self.assertEqual(store.load_state(), [])
            self.assertIsNone(store.state_issue())

    def test_cli_list_prints_recovery_hint(self):
        with temp_home("panweb-corrupt-"):
            with open(runtime.STATE_FILE, "w", encoding="utf-8") as f:
                f.write("broken")
            out = io.StringIO()
            with redirect_stdout(out):
                cli_commands.cmd_list(SimpleNamespace(json=False))
            text = out.getvalue()
            self.assertIn("状态文件损坏", text)
            self.assertIn("panweb stop", text)


if __name__ == "__main__":
    unittest.main()
