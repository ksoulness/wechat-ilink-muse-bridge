"""Tests for examples/production-graft (keepalive prefilter + send shim).

Run from the repo root: python3 -m unittest tests.test_production_graft
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GRAFT = os.path.join(ROOT, "examples", "production-graft")

spec = importlib.util.spec_from_file_location(
    "keepalive_prefilter", os.path.join(GRAFT, "keepalive_prefilter.py")
)
prefilter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prefilter)


def _write(path, data):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)


class PrefilterTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_exact_keepalive_filtered_and_window_reset(self):
        queue = self.dir / "ilink-pending.json"
        state = self.dir / "keepalive-window.json"
        _write(queue, {"msgs": [{"text": "保活"}, {"text": "在吗"}], "extra": 1})
        _write(state, {"proactive_used": 7, "other": "kept"})

        self.assertEqual(
            prefilter.filter_queue(str(queue), str(state), now=123.0), 1)
        self.assertEqual(json.loads(queue.read_text(encoding="utf-8")),
                         {"msgs": [{"text": "在吗"}], "extra": 1})
        self.assertEqual(json.loads(state.read_text(encoding="utf-8")),
                         {"proactive_used": 0, "other": "kept",
                          "last_keepalive_ts": 123.0})

    def test_near_miss_text_is_a_real_message(self):
        queue = self.dir / "ilink-pending.json"
        state = self.dir / "keepalive-window.json"
        _write(queue, {"msgs": [{"text": "保活。"}, {"text": "保活一下"}]})
        self.assertEqual(prefilter.filter_queue(str(queue), str(state)), 0)
        self.assertFalse(state.exists())

    def test_corrupt_queue_is_left_alone(self):
        queue = self.dir / "ilink-pending.json"
        queue.write_text("{not json", encoding="utf-8")
        self.assertEqual(
            prefilter.filter_queue(str(queue), str(self.dir / "w.json")), 0)
        self.assertEqual(queue.read_text(encoding="utf-8"), "{not json")


class ShimTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _run_shim(self, used, limit="10", stub_rc=0):
        home = self.dir / "home"
        data = self.dir / "data"
        home.mkdir(exist_ok=True)
        data.mkdir(exist_ok=True)
        (home / "ilink.py").write_text(
            "import sys; sys.stdin.read(); print('stub'); sys.exit(%d)\n"
            % stub_rc)
        _write(data / "keepalive-window.json", {"proactive_used": used})
        env = dict(os.environ, ILINK_HOME=str(home), ILINK_DATA_DIR=str(data),
                   ILINK_PYTHON=sys.executable, ILINK_PROACTIVE_LIMIT=limit)
        proc = subprocess.run(
            ["bash", os.path.join(GRAFT, "wx-send-shim.sh"),
             "send", "--binding", "muse", "--to", "user-1", "--text", "-"],
            input="hello", capture_output=True, text=True, env=env)
        return proc, data

    def test_shim_sends_and_increments_ledger(self):
        proc, data = self._run_shim(used=2)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), "sent")
        self.assertEqual(
            json.loads((data / "keepalive-window.json").read_text())["proactive_used"], 3)

    def test_shim_refuses_at_quota_without_sending(self):
        proc, data = self._run_shim(used=10)
        self.assertEqual(proc.returncode, 3)
        self.assertIn("quota-exhausted", proc.stderr)
        self.assertEqual(
            json.loads((data / "keepalive-window.json").read_text())["proactive_used"], 10)
        self.assertIn("quota-exhausted", (data / "failure.log").read_text())

    def test_shim_failure_does_not_burn_quota(self):
        proc, data = self._run_shim(used=2, stub_rc=5)
        self.assertEqual(proc.returncode, 5)
        self.assertEqual(
            json.loads((data / "keepalive-window.json").read_text())["proactive_used"], 2)
        self.assertIn("send-failed", (data / "failure.log").read_text())


if __name__ == "__main__":
    unittest.main()
