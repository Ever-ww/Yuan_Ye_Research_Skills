"""Regression tests for mixed applications, exact links and migration."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from test_collect import Service, c, repo
from test_hourly import Metered
from directories import SOURCES, read_directory


class ScopeTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)
        self.app = "NousResearch/hermes-agent"
        self.api = Service()
        self.api.paths = ["skills/research/rss-feeds/SKILL.md", "skills/research/arxiv/SKILL.md",
                          "optional-skills/mlops/saelens/SKILL.md", "tools/finance/SKILL.md",
                          "tests/fixtures/academic/SKILL.md", "tools/special/SKILL.md"]
        self.meta = dict(repo(self.app), description="The agent that grows with you", topics=["ai","llm"])

    def test_preserves_only_eligible_headers_and_full_academic_collection(self):
        progress = {}
        result = c.scan(self.api, self.app, None, 0, progress, metadata=self.meta)
        paths = [s["path"] for s in result["skills"]]
        self.assertEqual(result["scope"], "research")
        self.assertCountEqual(paths, self.api.paths[1:3])
        self.assertCountEqual(paths, progress[self.app.lower()]["todo"])
        self.api.paths.remove("tests/fixtures/academic/SKILL.md")
        suite = "demo/academic-research-skills"
        library = c.scan(self.api, suite, None, 0, metadata=dict(self.meta, full_name=suite))
        self.assertEqual((library["scope"], len(library["skills"])), ("full", len(self.api.paths)))

    def test_directory_preserves_only_the_specific_skill_on_repeat_visits(self):
        links = {}
        stub = Mock()
        stub.get.return_value = b"""- [Tool](https://github.com/org/app/tree/HEAD/tools/one)
- [Tool two](https://github.com/org/app/blob/main/tools/two/SKILL.md)
- [Entire app](https://github.com/org/app)
"""
        self.assertEqual(read_directory(stub, SOURCES[0], links), ["org/app"])
        self.assertEqual(links, {"org/app":{"tools/one/SKILL.md", "tools/two/SKILL.md"}})
        api = Metered(30)
        api.paths = self.api.paths
        api.links = b"- [Tool](https://github.com/NousResearch/hermes-agent/tree/HEAD/tools/special)"
        batch = c.Batch(api, self.folder)
        batch.pending.clear()
        batch.metadata[self.app.lower()] = self.meta
        batch.inspect(self.app)
        batch.navigation()
        self.assertIn(self.app.lower(), batch.recheck)
        batch.save(partial=False)
        restarted = c.Batch(api, self.folder)
        restarted.metadata[self.app.lower()] = self.meta
        restarted.inspect(self.app)
        self.assertNotIn(self.app.lower(), restarted.recheck)
        self.assertCountEqual([s["path"] for s in restarted.rows[self.app.lower()]["skills"]],
                              self.api.paths[1:3]+self.api.paths[-1:])

    def test_unmodified_old_snapshot_migrates_without_spending_api_calls(self):
        row = c.scan(self.api, self.app, None, 0, metadata=self.meta)
        row.pop("scope")
        row["skills"] = [dict(path=p, name=p.split("/")[-2], description="") for p in self.api.paths]
        obsolete = dict(row, repo="org/optional", skills=[row["skills"][0]])
        key = self.app.lower()
        c.publish(self.folder, {key:row, "org/optional":obsolete})
        cursor = {"todo": {path:["1"*40,42] for path in self.api.paths}, "inspected":{}}
        state = dict(pending=[], windows={}, turn=0, refresh=0, enrichment={key:cursor, "org/optional":cursor})
        (self.folder/"state.json").write_bytes(c.encoded(state))
        api = Metered(0)
        self.assertEqual(c.collect(api, self.folder, allow_checkpoint=True),0)
        self.assertFalse(api.calls)
        next_batch = c.Batch(api, self.folder)
        self.assertEqual(set(next_batch.rows), {key})
        self.assertEqual(next_batch.count, 2)
        self.assertNotIn("org/optional", next_batch.progress)
        self.assertCountEqual(next_batch.progress[key]["todo"], self.api.paths[1:3])
        self.assertFalse(next_batch.migrated)
        self.assertEqual(json.loads((self.folder/"manifest.json").read_bytes())["count"],2)
