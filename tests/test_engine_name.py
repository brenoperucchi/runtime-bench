"""The engine's name (Strata, DACAN, llama.cpp...) is read from build_info in two places, the site builder and the browser, and both must agree."""
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import build_site  # noqa: E402

NODE = shutil.which("node")
CASES = ["Strata 0.1.44", "DACAN 0.1.42", "Strata strata-inkling-0.1.69", "llama.cpp b4567", "version: 4567 (abc123)", "", None, "  ", "0.1.3", "<img src=x>", "build 12"]


class EngineName(unittest.TestCase):
    def test_python_names(self):
        self.assertEqual([build_site.engine_name(c) for c in CASES],
                         ["Strata", "DACAN", "Strata", "llama.cpp", "Unknown", "Unknown", "Unknown", "Unknown", "Unknown", "Unknown", "Unknown"])

    @unittest.skipUnless(NODE, "node is not installed")
    def test_browser_rule_matches_the_builder(self):
        js = "const E=require(%s);console.log(JSON.stringify(%s.map(c=>E.nameOf(c))))" % (json.dumps(str(ROOT / "docs" / "engine.js")), json.dumps(CASES))
        out = json.loads(subprocess.run([NODE, "-e", js], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(out, [build_site.engine_name(c) for c in CASES])

    def test_label_and_rows(self):
        doc = {"engine": {"version": "0.1.42", "build_info": "DACAN 0.1.42"}}
        self.assertEqual(build_site.engine_label(doc["engine"], doc), "DACAN 0.1.42")
        self.assertEqual(build_site.engine_label({"build_info": "Strata 0.1.44"}, {}), "Strata 0.1.44")
        rows = json.loads((ROOT / "docs" / "data.json").read_text())["results"]
        self.assertTrue(all(r.get("engine_name") and r.get("engine_label") for r in rows))
        self.assertEqual({r["engine_name"] for r in rows}, {"Strata", "basalt"})        # DACAN was a mislabelled Strata build, fixed at the source

    @unittest.skipUnless(NODE, "node is not installed")
    def test_document_label(self):
        js = ("const E=require(%s);console.log(JSON.stringify([E.ofDoc({engine:{version:'0.1.9',build_info:'Basalt 0.1.9'}}),E.ofDoc({build_info:'Strata 0.1.44',engine:{}}),E.ofDoc({engine:{name:'Maya',version:'2'}})]))"
              % json.dumps(str(ROOT / "docs" / "engine.js")))
        out = json.loads(subprocess.run([NODE, "-e", js], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(out, ["Basalt 0.1.9", "Strata 0.1.44", "Maya 2"])


if __name__ == "__main__":
    unittest.main()
