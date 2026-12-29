#!/usr/bin/env python3
"""The moved scripts through the `library` command, on the toolkit's own fixtures (no archive checkout needed):
the validator's bad fixtures, the invented ghost topic (cross-topic IDs), the partition rule, and the toolkit's own
files against the privacy patterns.

    python -m unittest discover -s tests      (with the toolkit installed, or src/ on PYTHONPATH)
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
try:
    import xenograph_library  # the installed toolkit
except ImportError:
    sys.path.insert(0, os.path.join(ROOT, "src"))
    import xenograph_library  # noqa: E402
from xenograph_library import scripts  # noqa: E402

GHOSTS = os.path.join(HERE, "split", "ghosts-data")
CORE = os.path.dirname(xenograph_library.__file__)


def run(argv):
    """`library <argv>` in its own process, as a user runs it (each run reads its data repository at start)."""
    env = dict(os.environ, PYTHONPATH=os.path.dirname(CORE) + os.pathsep + os.environ.get("PYTHONPATH", ""),
               PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, "-m", "xenograph_library", *argv], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env, cwd=ROOT)
    return r.returncode, r.stdout + r.stderr


class Validator(unittest.TestCase):
    def test_every_bad_fixture_fails(self):
        code, out = run(["--repo", ROOT, "validate", "--data", os.path.join(HERE, "fixtures", "bad"),
                         "--expect-errors", "-q", "-j", "1"])
        self.assertEqual(code, 0, out[-2000:])

    def test_ghost_topic_needs_the_other_topics_ids(self):
        code, out = run(["--repo", ROOT, "validate", "--data", GHOSTS, "-q", "-j", "1"])
        self.assertEqual(code, 1)
        self.assertIn("11 files checked", out)
        self.assertIn("6 errors", out)
        code, out = run(["--repo", ROOT, "validate", "--data", GHOSTS, "-q", "-j", "1",
                         "--known-ids", os.path.join(HERE, "split", "known-ids.json")])
        self.assertEqual(code, 0, out[-2000:])
        self.assertIn("0 errors", out)


class Partition(unittest.TestCase):
    def test_assign_places_every_ghost_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = run(["--repo", ROOT, "split", "partition", "assign", "--scheme",
                             os.path.join(CORE, "split", "parts.yaml"), "--data", f"ghosts={GHOSTS}",
                             "--data", f"ufo={os.path.join(tmp, 'none')}", "--out", tmp])
            self.assertEqual(code, 0, out)
            with open(os.path.join(tmp, "index.json"), encoding="utf-8") as fh:
                idx = json.load(fh)
            self.assertEqual(len(idx["records"]), 11)
            ghosts = [i for i, p in enumerate(idx["parts"]) if p["name"] == "ghosts"]
            self.assertEqual(set(idx["records"].values()), set(ghosts))


class OwnFiles(unittest.TestCase):
    """Nothing in the toolkit names the people or machines behind the project (the archive's privacy patterns)."""

    SKIP = {"privacy_patterns.yaml", "privacy_allowlist.yaml",   # the patterns and the allowed wording themselves
            "test_privacy.py"}                                   # samples built from pieces

    def test_privacy_patterns_find_nothing(self):
        privacy = scripts.load("validate/privacy.py")
        checker = privacy.Checker()
        found = {}
        for d, dirs, files in os.walk(ROOT):
            dirs[:] = [x for x in dirs if x not in (".git", "__pycache__", "build", "dist", ".venv")
                       and not x.endswith(".egg-info")
                       and os.path.join(d, x) != os.path.join(HERE, "fixtures", "bad")]   # must fail, on purpose
            for f in files:
                if f in self.SKIP or not f.endswith((".py", ".md", ".yaml", ".yml", ".json", ".jsonl", ".html",
                                                     ".js", ".mjs", ".css", ".txt", ".toml", ".svg")):
                    continue
                p = os.path.join(d, f)
                old = privacy.REPO
                privacy.REPO = ROOT
                try:
                    msgs = checker.file(p, record=f.endswith(".yaml") and "ghosts-data" in p)
                finally:
                    privacy.REPO = old
                if msgs:
                    found[os.path.relpath(p, ROOT)] = msgs
        self.assertEqual(found, {})


if __name__ == "__main__":
    unittest.main()
