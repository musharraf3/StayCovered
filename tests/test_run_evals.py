"""evals/run_evals.py --check is what CI runs. It must never reach the API, and it
must fail when a recorded run it expects is missing instead of scoring fewer cases.
"""

from __future__ import annotations

import importlib.util
import io
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("run_evals", ROOT / "evals" / "run_evals.py")
run_evals = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run_evals)


def _no_live_calls(*_a, **_k):
    raise AssertionError("a live model call was started")


class TestCheckStaysOffline(unittest.TestCase):
    def main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.argv", ["run_evals.py", *argv]), \
                mock.patch("staycovered.pipeline.run_review", _no_live_calls), \
                redirect_stdout(out), redirect_stderr(err):
            code = run_evals.main()
        return code, out.getvalue(), err.getvalue()

    def test_check_without_offline_makes_no_live_call(self):
        # Before: --check alone left skip_cached off, so every case went to
        # run_review and the paid API before the comparison ran.
        before = (ROOT / "evals" / "results.md").read_text(encoding="utf-8")
        code, out, _ = self.main("--check")
        self.assertEqual(code, 0, out)
        self.assertEqual((ROOT / "evals" / "results.md").read_text(encoding="utf-8"), before)

    def test_offline_check_passes_on_the_committed_recordings(self):
        code, out, _ = self.main("--offline", "--check")
        self.assertEqual(code, 0, out)

    def test_missing_recording_fails_closed(self):
        # Before: a deleted recording was silently dropped from the arm, and the
        # check could pass on fewer cases than results.md describes.
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "outputs"
            shutil.copytree(run_evals.OUT, out_dir)
            (out_dir / "case_04__worker_skill.json").unlink()
            with mock.patch.object(run_evals, "OUT", out_dir):
                code, _, err = self.main("--offline", "--check")
        self.assertEqual(code, 1)
        self.assertIn("case_04__worker_skill.json", err)

    def test_missing_worker_case_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            cases = Path(tmp) / "cases"
            shutil.copytree(run_evals.REQS, cases)
            (cases / "case_04.json").unlink()
            with mock.patch.object(run_evals, "REQS", cases):
                code, _, err = self.main("--offline", "--check")
        self.assertEqual(code, 1)
        self.assertIn("case files", err)

    def test_missing_teacher_recording_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "outputs"
            shutil.copytree(run_evals.OUT, out_dir)
            (out_dir / "case_05__teacher_skill.json").unlink()
            with mock.patch.object(run_evals, "OUT", out_dir):
                code, _, err = self.main("--offline", "--check")
        self.assertEqual(code, 1)
        self.assertIn("case_05__teacher_skill.json", err)


if __name__ == "__main__":
    unittest.main()
