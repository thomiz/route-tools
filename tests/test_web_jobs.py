import sys
import threading
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from web import jobs


class JobRunnerTests(unittest.TestCase):
    def test_runs_work_and_reports_progress_and_result(self):
        runner = jobs.JobRunner()

        def work(progress):
            progress(1, 2, "first")
            return "done"

        self.assertTrue(runner.start("fetch", "Fetching from Strava", work))
        runner.join()
        status = runner.take_finished()
        self.assertEqual((status.done, status.total, status.label, status.result), (1, 2, "first", "done"))
        self.assertIsNone(runner.status)

    def test_second_job_is_refused(self):
        runner = jobs.JobRunner()
        gate = threading.Event()
        runner.start("wheel", "Making wheel", lambda progress: gate.wait(5))
        self.assertTrue(runner.busy())
        self.assertFalse(runner.start("fetch", "Fetching from Strava", lambda progress: None))
        gate.set()
        runner.join()
        self.assertFalse(runner.busy())

    def test_error_is_kept_and_frees_the_runner(self):
        runner = jobs.JobRunner()

        def work(progress):
            raise ValueError("boom")

        with self.assertLogs(level="ERROR"):
            runner.start("wheel", "Making wheel", work)
            runner.join()
        status = runner.take_finished()
        self.assertIsInstance(status.error, ValueError)
        self.assertTrue(runner.start("wheel", "Making wheel", lambda progress: None))

    def test_cancel_stops_the_work_at_its_next_progress_call(self):
        runner = jobs.JobRunner()
        gate = threading.Event()
        reached = []

        def work(progress):
            progress(1, 3, "first")
            gate.wait(5)
            progress(2, 3, "second")
            reached.append("after second")
            return "done"

        runner.start("fetch", "Fetching from Strava", work)
        self.assertTrue(runner.cancel("fetch"))
        self.assertTrue(runner.status.stopping)
        gate.set()
        runner.join()
        status = runner.take_finished()
        self.assertTrue(status.cancelled)
        self.assertIsNone(status.error)
        self.assertIsNone(status.result)
        self.assertEqual(reached, [])

    def test_cancel_only_stops_a_running_job_of_that_kind(self):
        runner = jobs.JobRunner()
        self.assertFalse(runner.cancel("fetch"))
        gate = threading.Event()
        runner.start("wheel", "Making wheel", lambda progress: gate.wait(5))
        self.assertFalse(runner.cancel("fetch"))
        self.assertFalse(runner.status.stopping)
        gate.set()
        runner.join()


if __name__ == "__main__":
    unittest.main()
