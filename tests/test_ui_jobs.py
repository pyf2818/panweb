import os
import threading
import time
import unittest
from unittest import mock

from helpers import temp_home

from panweb import jobs, ui_actions


class FakeHandler:
    def __init__(self):
        self.payload = None

    def send_json(self, payload):
        self.payload = payload
        return True


class UiJobTests(unittest.TestCase):
    def setUp(self):
        self.ctx = temp_home("panweb-ui-jobs-")
        self.home = self.ctx.__enter__()
        self.addCleanup(self.ctx.__exit__, None, None, None)
        self._reset()
        self.addCleanup(self._reset)

    def _reset(self):
        with jobs._LOCK:
            jobs._JOBS.clear()
            jobs._FLIGHT.clear()
            jobs._REQUEST_JOBS.clear()
            jobs._SNAPSHOTS.clear()

    def _wait(self, job_id):
        deadline = time.time() + 2
        while time.time() < deadline:
            state = jobs.get(job_id)
            if state and state["done"]:
                return state
            time.sleep(0.01)
        self.fail("任务未结束")

    def test_publish_retry_reuses_request_and_job(self):
        gate = threading.Event()
        calls = []

        def publish(*args, **kwargs):
            calls.append(1)
            gate.wait(2)
            return {"id": "published"}

        body = {"async": True, "port": 3000, "request_id": "request-one"}
        with mock.patch.object(ui_actions, "core_publish", publish):
            first = FakeHandler()
            ui_actions.handle_post(first, "/api/publish", body)
            second = FakeHandler()
            ui_actions.handle_post(second, "/api/publish", body)
            self.assertEqual(first.payload["data"]["job"],
                             second.payload["data"]["job"])
            gate.set()
            state = self._wait(first.payload["data"]["job"])
            self.assertTrue(state["ok"])
            third = FakeHandler()
            ui_actions.handle_post(third, "/api/publish", body)
            self.assertEqual(first.payload["data"]["job"],
                             third.payload["data"]["job"])
        self.assertEqual(len(calls), 1)

    def test_folder_targets_are_canonicalized(self):
        root = os.path.realpath(self.home)
        gate = threading.Event()
        body = {"async": True, "request_id": "request-one"}
        calls = []

        def pages(folder, *args, **kwargs):
            calls.append(folder)
            gate.wait(2)
            return True

        with mock.patch.object(ui_actions, "core_pages", pages):
            first = FakeHandler()
            ui_actions.handle_post(first, "/api/pages", dict(
                body, folder=os.path.join(root, "site", "..", "site")))
            again = FakeHandler()
            ui_actions.handle_post(again, "/api/pages", dict(
                body, folder=os.path.join(root, "site"), request_id="request-two"))
            gate.set()
            self.assertEqual(first.payload["data"]["job"],
                             again.payload["data"]["job"])
            self._wait(first.payload["data"]["job"])
        self.assertEqual(len(calls), 1)

    def test_host_uploads_with_different_files_do_not_share_job(self):
        gate = threading.Event()
        calls = []

        def host(path, name, files=None):
            calls.append(files)
            gate.wait(2)
            return {"url": "https://upload.example"}

        first_body = {"async": True, "files": [
            {"path": "index.html", "content_b64": "aGk="}]}
        second_body = {"async": True, "files": [
            {"path": "index.html", "content_b64": "Ynk="}]}
        with mock.patch.object(ui_actions, "core_host", host):
            first = FakeHandler()
            ui_actions.handle_post(first, "/api/host-upload", first_body)
            second = FakeHandler()
            ui_actions.handle_post(second, "/api/host-upload", second_body)
            self.assertNotEqual(first.payload["data"]["job"],
                                second.payload["data"]["job"])
            gate.set()
            self._wait(first.payload["data"]["job"])
            self._wait(second.payload["data"]["job"])
        self.assertEqual(len(calls), 2)

    def test_invalid_request_id_is_rejected_before_starting(self):
        handler = FakeHandler()
        with mock.patch.object(ui_actions, "core_publish") as publish:
            ui_actions.handle_post(handler, "/api/publish", {
                "async": True, "port": 3000, "request_id": "bad id"})
            publish.assert_not_called()
        self.assertFalse(handler.payload["ok"])
        self.assertEqual(handler.payload["error"]["type"], "invalid_argument")

    def test_host_actions_support_background_jobs(self):
        for path, target, result in (
                ("/api/host", "core_host", {"url": "https://host.example"}),
                ("/api/host-upload", "core_host", {"url": "https://upload.example"}),
                ("/api/host-redeploy", "core_host_redeploy", {"url": "https://new.example"})):
            handler = FakeHandler()
            with mock.patch.object(ui_actions, target, return_value=result) as action:
                ui_actions.handle_post(handler, path, {
                    "async": True, "name": "demo", "request_id": "request-host"})
                self.assertTrue(handler.payload["ok"], handler.payload)
                state = self._wait(handler.payload["data"]["job"])
                self.assertTrue(state["ok"], state)
                self.assertEqual(state["result"], result)
                action.assert_called_once()


if __name__ == "__main__":
    unittest.main()
