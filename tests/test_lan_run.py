import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import lan_run  # noqa: E402

HOSTS = json.loads((ROOT / "hosts.example.json").read_text("utf-8"))


class Choose(unittest.TestCase):
    def choose(self, win, mac, linux, need=2, only=None):
        return lan_run.choose(HOSTS, dict(zip(HOSTS, (win, mac, linux), strict=True)), need, only)

    def test_most_room_wins(self):
        self.assertEqual(self.choose((8, 100), (6, 100), (20, 100)), "linux-box")

    def test_no_answer_is_skipped(self):
        self.assertEqual(self.choose((8, 100), (6, 100), None), "windows-pc")

    def test_full_disk_is_skipped(self):
        self.assertEqual(self.choose((8, 100), None, (20, 1)), "windows-pc")

    def test_job_larger_than_the_limit_is_not_sent(self):
        self.assertIsNone(self.choose(None, (8, 100), None, need=4))

    def test_reserve_is_kept_free(self):
        self.assertIsNone(self.choose((3, 100), None, None, need=2))

    def test_one_named_computer(self):
        self.assertEqual(self.choose((8, 100), (6, 100), (20, 100), only="old-macbook"), "old-macbook")


class Files(unittest.TestCase):
    def load(self, hosts):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "hosts.json"
            path.write_text(json.dumps(hosts), "utf-8")
            return lan_run.load_hosts(path)

    def test_example_is_valid(self):
        self.assertEqual(self.load(HOSTS), HOSTS)

    def test_bad_hosts_are_refused(self):
        good = {"os": "mac", "reserve_gb": 1, "max_need_gb": 3}
        for bad in ({}, {"-oProxyCommand=x": good}, {"a": {"os": "mac"}}, {"a": {**good, "os": "dos"}}):
            with self.assertRaises(SystemExit):
                self.load(bad)


@unittest.skipUnless(sys.platform == "win32", "needs Windows")
class WindowsExitCode(unittest.TestCase):
    def test_exit_code_survives_both_ssh_shells(self):
        command = lan_run.remote({"os": "windows", "bash": "cmd"}, "run", "x").split()[-1]
        self.assertNotIn("$", command)  # nothing for an outer PowerShell to expand
        command = lan_run.powershell("cmd /c exit 7; exit $LASTEXITCODE")
        self.assertEqual(subprocess.run(f"cmd /c {command}").returncode, 7)
        outer = ["powershell", "-NoProfile", "-Command", f"{command}; exit $LASTEXITCODE"]
        self.assertEqual(subprocess.run(outer).returncode, 7)


class Probe(unittest.TestCase):
    def test_reads_memory_and_disk(self):
        answer = mock.Mock(stdout="2097152\n10485760\n")
        with mock.patch.object(lan_run, "ssh", return_value=answer):
            self.assertEqual(lan_run.probe("a", {"os": "linux"}), (2, 10))

    def test_silent_computer(self):
        with mock.patch.object(lan_run, "ssh", return_value=mock.Mock(stdout="")):
            self.assertIsNone(lan_run.probe("a", {"os": "linux"}))


if __name__ == "__main__":
    unittest.main()
