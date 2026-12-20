"""Offline regression tests for the daily collector's actual batching limits."""
from collections import Counter
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_collect import c, repo, Service


class Many(Service):
    def __init__(self, requests=930):
        super().__init__()
        self.remaining = requests
        self.queries = 0

    def get(self, path, **options):
        if not self.remaining:
            raise c.Pause("Test API budget reached")
        self.remaining -= 1
        if path.startswith("search/"):
            self.calls.append(path)
            self.queries += 1
            rows = [repo(f"topic{self.queries}/paper-{idx}") for idx in range(c.PER_PAGE)]
            return dict(items=rows, total_count=100, incomplete_results=False)
        return super().get(path, **options)


class Discovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def state(self):
        return json.loads((self.folder / "state.json").read_bytes())

    def test_candidate_priority_preserves_fifo_share_and_stable_order(self):
        pending = ["old/first", "old/other", "demo/skills", "demo/latex-skills", "demo/extra"]
        meta = {"demo/extra": {"topics": ["agent-skills", "academic-writing"]}}
        self.assertEqual(c.candidate_batch(pending, meta, 4),
                         ["demo/latex-skills", "demo/extra", "demo/skills", "old/first"])
        self.assertEqual(pending[:2], ["old/first", "old/other"])
        self.assertCountEqual(c.candidate_batch(pending, meta, 5), pending)
        self.assertEqual(c.candidate_batch(pending, meta, 1), ["old/first"])

    def test_container_paths_fit_the_clients_normalized_length(self):
        for root in (".github", ".agents", ".claude", ".codex"):
            boundary = f"{root}/skills/" + "a" * (300 - len("skills-container/skills//SKILL.md")) + "/SKILL.md"
            self.assertTrue(c.skill_path(boundary))
            self.assertFalse(c.skill_path(boundary.replace("/SKILL.md", "a/SKILL.md")))

    def test_upgrade_progress_and_explicit_diagnostic_limit_under_request_budget(self):
        # Model a deployed v1 queue. Old candidates are freshly checked. New
        # search hits may reuse the API's in-memory public metadata.
        old_pending = [f"existing/paper-{i}" for i in range(107)]
        state = dict(pending=old_pending, turn=4, refresh=6, windows={c.TERMS[0]: [[0, 25, 2]]})
        (self.folder / "state.json").write_bytes(c.encoded(state))
        api = Many()
        with patch.object(c, "GitHub", return_value=api), patch.object(
                sys, "argv", ["collect.py", "--limit", "300", "--data-dir", str(self.folder)]):
            self.assertEqual(c.main(), 0)
        rows = c.load(self.folder)
        self.assertEqual(len(rows), 300)
        self.assertTrue(all(name in rows for name in old_pending))
        self.assertLessEqual(len(api.calls), 930)
        self.assertLessEqual(api.queries, 18)
        self.assertGreaterEqual(len(c.TERMS), 30)
        self.assertEqual(len(c.TERMS), len(set(c.TERMS)))
        self.assertIn("repos/existing/paper-0", api.calls)
        self.assertNotIn("repos/topic1/paper-0", api.calls)
        self.assertEqual(api.queries, 7)  # 107 saved + 7 pages of 50 fill the 450 target
        self.assertTrue(all(f"topic{i}/paper-0" in rows for i in range(1, api.queries+1)))
        state = self.state()
        self.assertEqual(state["windows"][c.TERMS[0]], [[0, 25, 2]])
        self.assertEqual(len(state["pending"]) + len(rows), 107 + api.queries * c.PER_PAGE)
        self.assertEqual(set(rows).intersection(state["pending"]), set())
        self.assertNotIn("default_branch", json.dumps(state))
        self.assertNotIn("SECRET_BODY", json.dumps(rows))
        # Inventory persists even when the budget expires during enrichment.
        reads = Counter(path.split("/")[1] for path in api.calls if "/git/blobs/" in path)
        self.assertGreater(len(reads), 1)
        self.assertTrue(any(not item["description"] for row in rows.values() for item in row["skills"]))

    def test_late_search_quota_preserves_queue_without_republishing_catalog(self):
        self.assertEqual(c.collect(Service(), self.folder, 6, True), 0)
        snapshot = (self.folder / "catalog.json.gz").read_bytes()
        self.assertEqual(c.collect(Many(2), self.folder, 300, allow_checkpoint=True), 0)
        state = self.state()
        self.assertEqual(state["turn"], 2)
        self.assertEqual(len(state["pending"]), 100)
        self.assertEqual((self.folder / "catalog.json.gz").read_bytes(), snapshot)
        self.assertEqual(c.collect(Many(), self.folder, 5), 0)
        self.assertTrue(set(state["pending"][:4]).issubset(c.load(self.folder)))

    def test_previous_hits_and_empty_repos_wont_crowd_out_other_topics(self):
        api = Service()
        state = dict(turn=0, pending=[], windows={}, empty={"example/tools":api.when})
        old = {"example/writing": {}}
        c.discover(api, state, old, 300)
        self.assertEqual(state["pending"], [])
        self.assertEqual(state["turn"], c.MAX_PAGES)
        state["empty"]["example/tools"] = "2000-01-01T00:00:00Z"
        c.discover(api, state, old, 300)
        self.assertEqual(state["pending"], ["example/tools"])
        self.assertEqual(state["turn"], 2 * c.MAX_PAGES)

    def test_refreshing_old_repositories_does_not_block_discovery(self):
        api = Many()
        self.assertEqual(c.collect(api, self.folder, 30), 0)
        previous = set(c.load(self.folder))
        self.assertEqual(len(previous), 30)
        api = Many(25)
        self.assertEqual(c.collect(api, self.folder, 10), 0)
        rows = c.load(self.folder)
        self.assertEqual(len(rows.keys() - previous), 8)
        self.assertEqual(self.state()["refresh"], 1)
        self.assertTrue(previous.issubset(rows))


if __name__ == "__main__":
    unittest.main()
