"""A result that declares no GPU gets the one nvidia-smi shows, but only on the server's own machine and never silently as a health warning."""
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from runtime_bench import core  # noqa: E402

SMI = "0, NVIDIA GeForce RTX 5090, 32607\n1, NVIDIA GeForce RTX 5090, 32607\n"


def fake(out=SMI, fail=False):
    def run(*a, **k):
        if fail:
            raise FileNotFoundError("nvidia-smi")
        return subprocess.CompletedProcess(a, 0, stdout=out)
    return mock.patch.object(core.subprocess, "run", run)


class DetectGpus(unittest.TestCase):
    def test_parses_every_card_or_the_one_asked_for(self):
        with fake():
            self.assertEqual(core.detect_gpus(), [{"name": "RTX 5090", "vram_gb": 32}] * 2)
            self.assertEqual(core.detect_gpus("1"), [{"name": "RTX 5090", "vram_gb": 32}])
            self.assertEqual(core.detect_gpus("7"), [])

    def test_no_tool_or_garbage_gives_nothing(self):
        with fake(fail=True):
            self.assertEqual(core.detect_gpus(), [])
        with fake(out="not csv\n"):
            self.assertEqual(core.detect_gpus(), [])

    def test_machine_block(self):
        cfg = {"args": ["--gpu", "1"]}
        logs, warns = [], []
        with fake():
            m = core.machine_block({}, cfg, "same-host", warns, logs.append)
            self.assertEqual(m["gpus"], [{"name": "RTX 5090", "vram_gb": 32}])
            self.assertEqual(warns, [])                                                  # a missing declaration is not a health warning
            self.assertIn("read from nvidia-smi", logs[0])
            self.assertEqual(core.machine_block({}, cfg, "lan", [], logs.append), {})     # the server is elsewhere: nothing is guessed
            self.assertIn("no GPU in this result", logs[-1])
            declared = {"machine": {"gpus": [{"name": "RTX 4090", "vram_gb": 24}]}}
            self.assertEqual(core.machine_block(declared, cfg, "same-host", [], logs.append)["gpus"][0]["name"], "RTX 4090")   # declared wins


if __name__ == "__main__":
    unittest.main()
