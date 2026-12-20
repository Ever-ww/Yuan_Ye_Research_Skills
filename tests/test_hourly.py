"""Offline tests for the hourly frontier, resource split and resume guarantees."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_collect import c, Service, repo


class Metered(Service):
    def __init__(self, core, search=12):
        super().__init__()
        self.remaining = core
        self.search_remaining = search
        self.seed = 0
        self.interrupt = ""
        self.links = b"- [example](https://github.com/curated/paper-skills)"

    def get(self, path, **options):
        if self.interrupt and self.interrupt in path:
            raise c.Pause("Simulated interruption")
        if path.startswith("search/"):
            if not self.search_remaining:
                raise c.SearchExhausted()
            self.search_remaining -= 1
            self.calls.append(path)
            self.seed += 1
            return dict(total_count=50, incomplete_results=False,
                        items=[repo(f"research{self.seed}/skill-{i}") for i in range(50)])
        if self.remaining <= 0:
            raise c.Pause("Protected reserve")
        self.remaining -= 1
        if path.endswith("/readme"):
            self.calls.append(path)
            return self.links
        return super().get(path, **options)


class Hourly(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def data(self, name="state"):
        return json.loads((self.folder / (name + ".json")).read_bytes())

    def test_independent_quota_probe_honours_headers_and_reserve(self):
        self.assertEqual(c.spendable(1000, 966), 866)
        self.assertEqual(c.spendable(60, 59), 53)
        self.assertEqual(c.spendable(11, 1), 0)
        with patch.object(c.http.client, "HTTPSConnection") as connect:
            res = connect.return_value.getresponse.return_value
            h = {"X-RateLimit-Resource": "core", "X-RateLimit-Limit": "1000", "X-RateLimit-Remaining": "866"}
            res.getheader.side_effect = h.get
            res.status = 200
            res.read.return_value = json.dumps({"resources": {
                "core": {"limit": 1000, "remaining": 900}, "search": {"limit": 30, "remaining": 12}}}).encode()
            api = c.GitHub("offline")
            api.probe()
            self.assertEqual((api.remaining, api.search_remaining), (766, 9))
            h.update({"X-RateLimit-Resource": "search", "X-RateLimit-Limit": "30", "X-RateLimit-Remaining": "3"})
            api.get("search/repositories?q=skill")
            with self.assertRaises(c.SearchExhausted):
                api.get("search/repositories?q=more")
            self.assertEqual(api.remaining, 766)
            h.update({"X-RateLimit-Resource": "core", "X-RateLimit-Limit": "1000", "X-RateLimit-Remaining": "99"})
            api.get("repos/sample/name")
            with self.assertRaises(c.Pause):
                api.get("repos/example/tools")
            self.assertEqual(connect.call_count, 3)

    def test_default_has_no_300_cap_and_keeps_private_bodies_out(self):
        api = Metered(1800, 25)
        with patch.object(c, "GitHub", return_value=api), patch.object(
                sys, "argv", ["collect.py", "--data-dir", str(self.folder)]):
            self.assertEqual(c.main(), 0)
        rows = c.load(self.folder)
        meta = self.data("manifest")
        self.assertGreater(len(rows), 300)
        self.assertEqual(len(rows), meta["packages"])
        self.assertEqual(len(self.data()["pending"]), meta["pending"])
        self.assertEqual(sum(bool(s["description"]) for r in rows.values() for s in r["skills"]), meta["described"])
        self.assertIn("curated/paper-skills", rows)
        self.assertEqual(sum(path.endswith("/readme") for path in api.calls), 1)
        self.assertNotIn("SECRET_BODY", json.dumps(self.data()))
        self.assertNotIn("SECRET_BODY", json.dumps(rows))
        self.assertNotIn("default_branch", json.dumps(self.data()))
        self.assertGreaterEqual(api.remaining, 0)

    def test_shares_are_based_on_calls_not_repository_counts(self):
        api = Metered(350)
        self.assertEqual(c.collect(api, self.folder, 80), 0)
        api = Metered(100)
        batch = c.Batch(api, self.folder)
        costs = []
        original = batch.enrich
        def watch(floor):
            costs.append(api.remaining)
            original(floor)
            costs.append(api.remaining)
        with patch.object(batch, "enrich", side_effect=watch):
            batch.hourly()
        self.assertIn(costs[0], range(38, 41))
        self.assertIn(costs[0]-costs[1], range(23, 28))
        self.assertGreaterEqual(batch.state["refresh"], 12)
        self.assertLessEqual(api.remaining, 2)

    def test_migration_from_238_packages_and_201_queued_candidates(self):
        api = Metered(2000, 23)
        api.paths = [f"{i}/SKILL.md" for i in range(12)]
        self.assertEqual(c.collect(api, self.folder, 238), 0)
        before = c.load(self.folder)
        state = self.data()
        for cursor in state["enrichment"].values():
            cursor.pop("todo", None)
        state.update(pending=[f"legacy/skill-{n}" for n in range(201)], refresh=50)
        (self.folder / "state.json").write_bytes(c.encoded(state))
        api = Metered(900, 27)
        api.paths = [f"{i}/SKILL.md" for i in range(12)]
        self.assertEqual(c.collect(api, self.folder), 0)
        rows = c.load(self.folder)
        progress = self.data()
        self.assertTrue(before.keys() <= rows.keys())
        self.assertGreater(len(rows), 238)
        self.assertGreater(progress["refresh"], 50)
        self.assertTrue(any("todo" in progress["enrichment"][k] for k in before))
        self.assertTrue(all(k in rows or k in progress["pending"] for k in state["pending"]))
        self.assertLessEqual(len(api.calls), 927)

    def test_exhausted_search_continues_prior_queue_and_navigates(self):
        api = Metered(90, 0)
        api.links = b"- [duplicate](https://github.com/EXAMPLE/Public)\n- [skill](https://github.com/other/skills)"
        state = dict(pending=["example/public"], windows={}, turn=4, refresh=0)
        (self.folder / "state.json").write_bytes(c.encoded(state))
        self.assertEqual(c.collect(api, self.folder), 0)
        self.assertEqual(set(c.load(self.folder)), {"example/public", "other/skills"})
        self.assertFalse(any(p.startswith("search/") for p in api.calls))

    def test_resumes_interrupted_tree_after_public_recheck(self):
        c.collect(Service(), self.folder, 6, True)
        api = Metered(60, 0)
        api.interrupt = "git/trees"
        self.assertEqual(c.collect(api, self.folder, allow_checkpoint=True), 0)
        state = self.data()
        self.assertIn("curated/paper-skills", state["pending"])
        self.assertEqual(state["inflight"]["curated/paper-skills"]["commit"], api.revision)
        self.assertEqual(self.data("manifest")["runStatus"], "partial")
        api = Metered(60, 0)
        self.assertEqual(c.collect(api, self.folder), 0)
        self.assertIn("repos/curated/paper-skills", api.calls)
        self.assertNotIn("repos/curated/paper-skills/commits/main", api.calls)
        self.assertNotIn("curated/paper-skills", self.data()["pending"])
        self.assertNotIn("curated/paper-skills", self.data()["inflight"])

    def test_resume_description_without_repeating_tree_and_keep_same_snapshot(self):
        c.collect(Service(), self.folder, 6, True)
        api = Metered(75, 0)
        api.links = b""
        api.interrupt = "git/blobs"
        self.assertEqual(c.collect(api, self.folder, allow_checkpoint=True), 0)
        self.assertEqual(self.data("manifest")["runStatus"], "partial")
        self.assertEqual(sum(len(m["todo"]) for m in self.data()["enrichment"].values()), 12)
        api = Metered(75, 0)
        api.links = b""
        c.collect(api, self.folder)
        self.assertFalse(any("git/trees" in path or "/commits/" in path for path in api.calls))
        self.assertEqual(self.data("manifest")["described"], 12)
        old = self.data("manifest")
        api = Metered(75, 0)
        api.links = b""
        c.collect(api, self.folder)
        self.assertFalse(any("git/" in path or "/commits/" in path for path in api.calls))
        self.assertEqual(self.data("manifest")["sha256"], old["sha256"])

    def test_reserve_only_keeps_last_catalog_and_next_hour_rolls_over(self):
        c.collect(Service(), self.folder, 6, True)
        old = self.data("manifest")
        api = Metered(0)
        self.assertEqual(c.collect(api, self.folder, allow_checkpoint=True), 0)
        self.assertFalse(api.calls)
        self.assertEqual(self.data("manifest")["sha256"], old["sha256"])
        self.assertEqual(self.data("manifest")["runStatus"], "partial")
        when = datetime(2026, 12, 31, 23, 17, tzinfo=timezone.utc)
        self.assertEqual(c.next_run(when.timestamp()), "2027-01-01T00:17:00Z")

    def test_oversized_candidate_cannot_block_existing_descriptions(self):
        c.collect(Service(), self.folder, 6, True)
        api = Metered(60, 0)
        with patch.object(c, "MAX_SKILLS", 13):
            self.assertEqual(c.collect(api, self.folder, allow_checkpoint=True), 0)
        self.assertEqual(self.data("manifest")["described"], 12)
        self.assertIn("curated/paper-skills", self.data()["pending"])
        self.assertEqual(self.data("manifest")["runStatus"], "partial")

    def test_ordinary_access_error_is_not_confused_with_secondary_limit(self):
        with patch.object(c.http.client, "HTTPSConnection") as connect:
            api = c.GitHub("testing")
            res = connect.return_value.getresponse.return_value
            res.status = 403
            res.getheader.side_effect = {"X-RateLimit-Remaining": "400"}.get
            res.read.return_value = b'{"message":"Repository access blocked"}'
            with self.assertRaises(c.Unavailable):
                api.get("repos/blocked/example")
            res.read.return_value = b'{"message":"secondary rate limit"}'
            with self.assertRaises(c.Pause):
                api.get("repos/blocked/example")

    def test_time_limit_and_soft_stop_prevent_new_requests(self):
        with patch.object(c.time, "monotonic", return_value=100):
            api = c.GitHub(None)
            self.assertEqual(api.deadline, 1900)
            api.stopping = True
            with self.assertRaises(c.Pause):
                api.get("rate_limit")
        api.stopping = False
        with patch.object(c.time, "monotonic", return_value=1901), self.assertRaises(c.Pause):
            api.get("rate_limit")


if __name__ == "__main__":
    unittest.main()
