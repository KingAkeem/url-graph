import json
import tempfile
import unittest
from pathlib import Path

from project_map import scan_project, write_project_map


class ProjectMapTests(unittest.TestCase):
    def test_scan_project_records_files_headings_imports_and_tests(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text("# Demo\n\n## Usage\n", encoding="utf-8")
            (root / "app.py").write_text("import json\n\ndef run():\n    return json.dumps({})\n", encoding="utf-8")
            tests = root / "tests"
            tests.mkdir()
            (tests / "test_app.py").write_text("from app import run\n\ndef test_run():\n    assert run()\n", encoding="utf-8")

            project_map = scan_project(root)

            file_paths = {item["path"] for item in project_map["files"]}
            self.assertIn("README.md", file_paths)
            self.assertIn("app.py", file_paths)
            self.assertIn("tests/test_app.py", file_paths)
            self.assertIn("Python", project_map["summary"]["languages"])

            readme = next(item for item in project_map["files"] if item["path"] == "README.md")
            self.assertEqual(["Demo", "Usage"], readme["headings"])

            edges = {(edge["source"], edge["target"], edge["type"]) for edge in project_map["edges"]}
            self.assertIn(("file:app.py", "module:json", "imports"), edges)
            self.assertIn(("file:tests/test_app.py", "file:app.py", "likely_tests"), edges)

    def test_write_project_map_outputs_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "nested" / "project-map.json"
            write_project_map({"schema_version": 1, "files": []}, output)
            self.assertEqual(1, json.loads(output.read_text(encoding="utf-8"))["schema_version"])


if __name__ == "__main__":
    unittest.main()
