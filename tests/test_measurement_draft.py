"""The authoring agent writes a draft but never executes it."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from research_factory.measurement_draft import draft_measurement


class MeasurementDraftTests(unittest.TestCase):
    def test_codex_output_is_drafted_for_review(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "research-factory.toml").write_text("[project]\n")
            (root / "directions.md").write_text("Measure y=x*x for one x.")
            (root / "measurement.py").write_text("raise NotImplementedError\n")
            script = ('import json, sys\nfrom pathlib import Path\n'
                      'request = json.loads(Path(sys.argv[1]).read_text())\n'
                      'Path(sys.argv[2]).write_text(json.dumps({"measurement_id": request["measurement_id"], '
                      '"observations": {"y": request["inputs"]["x"] ** 2}}))\n')

            def fake_codex(argv, **kwargs):
                self.assertEqual(argv[0:3], ["codex", "exec", "--skip-git-repo-check"])
                self.assertIn("Measure y=x*x", kwargs["input"])
                output = Path(argv[argv.index("-o") + 1])
                output.write_text(json.dumps({"script": script, "rationale": "Direct square.",
                                              "assumptions": []}))
                return subprocess.CompletedProcess(argv, 0, "", "")

            with patch("research_factory.model_roles.subprocess.run", side_effect=fake_codex):
                output = draft_measurement(root, root / "directions.md", [])
            self.assertEqual(output.read_text(), script)
            record = json.loads((root / "measurement.draft.json").read_text())
            self.assertEqual(record["status"], "draft_requires_review")
            self.assertEqual(record["role"]["id"], "measurement_integrator")
            with self.assertRaisesRegex(ValueError, "already contains"):
                draft_measurement(root, root / "directions.md", [])


if __name__ == "__main__":
    unittest.main()
