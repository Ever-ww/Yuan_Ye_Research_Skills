"""Network-free tests for the independent Python collector."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import collect as c


def repo(name):
    return {"full_name": name, "private": False, "visibility": "public", "default_branch": "main",
            "pushed_at": "2026-10-01T01:02:03Z", "stargazers_count": 9, "forks_count": 1,
            "description": "Research tools", "topics": ["research", "academic", "science"],
            "license": {"spdx_id": "MIT"}}


class Service:
    def probe(self):
        pass

    def __init__(self):
        self.calls = []
        self.names = ["example/tools", "example/writing"]
        self.fail = {}
        self.stars = 9
        self.truncated = False
        self.when = "2026-10-01T01:02:03Z"
        self.revision = "1" * 40
        self.text = b"---\nname: papers\ndescription: Academic paper search\n---\nSECRET_BODY_MUST_NOT_SHIP"
        self.digest = hashlib.sha1(f"blob {len(self.text)}\0".encode() + self.text).hexdigest()
        self.paths = ["skills/A/SKILL.md", "skills/B/SKILL.md"]

    def get(self, path, **opts):
        self.calls.append(path)
        if path.startswith("search/repositories?"):
            rows = [repo(name) for name in self.names] + [dict(repo("p/test"), private=True)]
            return dict(total_count=len(rows), items=rows, incomplete_results=False)
        _, user, name, *segments = path.split("/")
        label = user + "/" + name
        if label in self.fail:
            raise self.fail[label]
        if segments == []:
            return dict(repo(label), stargazers_count=self.stars, pushed_at=self.when)
        if segments == ["commits", "main"]:
            return self.revision.encode("ascii")
        if segments == ["git", "trees", self.revision + "?recursive=1"]:
            files = [dict(type="blob", mode="100644", path=p, size=len(self.text), sha=self.digest)
                     for p in self.paths]
            files.append(dict(type="blob", mode="120000", path="link/SKILL.md"))
            return {"tree": files, "truncated": self.truncated}
        if segments == ["git", "blobs", self.digest]:
            return self.text
        raise AssertionError(path)


class CatalogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.api = Service()

    def files(self):
        return {p.name: p.read_bytes() for p in self.folder.iterdir()}

    def test_anonymous_seed_only_and_manifest(self):
        with patch.object(sys, "argv", ["collect.py", "--seed-only", "--limit", "6", "--anonymous",
                                        "--data-dir", str(self.folder)]), \
                patch.dict(os.environ, {"GITHUB_TOKEN": "must-not-be-read"}), \
                patch.object(c, "GitHub", return_value=self.api) as init:
            self.assertEqual(c.main(), 0)
        init.assert_called_once_with(None)
        self.assertEqual(len(self.api.calls), 18)
        self.assertFalse(any(p.startswith("search") for p in self.api.calls))
        self.assertEqual(set(c.load(self.folder)), {name.lower() for name in c.SEEDS})
        files = self.files()
        manifest = json.loads(files["manifest.json"])
        self.assertEqual(set(manifest), {"schema", "generatedAt", "sha256", "bytes", "count",
                                         "packages", "pending", "described", "checkedAt", "nextRunAt", "runStatus"})
        self.assertEqual(manifest["packages"], 6)
        self.assertEqual(manifest["pending"], 0)
        self.assertEqual(manifest["runStatus"], "ok")
        self.assertEqual(manifest["count"], 12)
        self.assertEqual(manifest["bytes"], len(files["catalog.json.gz"]))
        self.assertEqual(manifest["sha256"], hashlib.sha256(files["catalog.json.gz"]).hexdigest())
        for data in files.values():
            self.assertNotIn(b"must-not-be-read", data)
        self.api.calls.clear()
        self.api.stars += 1
        self.assertEqual(c.collect(self.api, self.folder, 6, True), 0)
        self.assertEqual(len(self.api.calls), 6)
        self.assertTrue(all(row["stars"] == 10 for row in c.load(self.folder).values()))

    def test_public_only_unsafe_paths_duplicates_and_description(self):
        self.api.paths.extend([".agents/skills/view/SKILL.md", "../SKILL.md", "bad//SKILL.md",
                               "danger\\SKILL.md", "docs/CON.log/SKILL.md", "hidden/.git/SKILL.md",
                               ".github/workflows/SKILL.md", "docs/README.md", "h:drive/SKILL.md"])
        record = c.scan(self.api, "example/tools", None, 1)
        self.assertEqual([item["path"] for item in record["skills"]],
                         [".agents/skills/view/SKILL.md", "skills/A/SKILL.md", "skills/B/SKILL.md"])
        self.assertEqual(record["skills"][1]["name"], "papers")
        self.assertEqual(record["skills"][1]["description"], "Academic paper search")
        self.assertNotIn("SECRET_BODY", json.dumps(record))
        self.assertNotIn(self.api.digest, json.dumps(record))
        self.api.paths.append("skills/a/SKILL.md")
        with self.assertRaises(c.Unavailable):
            c.scan(self.api, "example/tools", None, 0)
        with self.assertRaises(c.Unavailable):
            c.scan(self.api, "not.a.url/../../bad", None, 0)

    def test_failed_refresh_preserves_previous_snapshot(self):
        self.assertEqual(c.collect(self.api, self.folder, 6, True), 0)
        old = self.files()
        self.api.truncated = True
        self.api.revision = "a" * 40
        self.api.when = "2026-10-02T01:02:03Z"
        self.assertEqual(c.collect(self.api, self.folder, 6, True), 1)
        self.assertEqual(self.files(), old)
        self.api.fail[list(c.SEEDS)[0]] = c.Pause("rate limited")
        self.assertEqual(c.collect(self.api, self.folder, 6, True), 1)
        self.assertEqual(self.files(), old)
        self.api.truncated = False
        self.api.fail[list(c.SEEDS)[0]] = c.Unavailable("temporary error")
        self.assertEqual(c.collect(self.api, self.folder, 6, True), 0)
        new = c.load(self.folder)
        self.assertEqual(new[list(c.SEEDS)[0].lower()]["commit"], "1" * 40)
        self.assertEqual(new[list(c.SEEDS)[1].lower()]["commit"], "a" * 40)

    def test_cursor_covers_higher_and_lower_ranges(self):
        class Search:
            def get(self, path):
                self.query = parse_qs(urlsplit(path).query)
                return dict(items=[repo("example/papers")], total_count=self.count, incomplete_results=False)
        api = Search()
        api.count = 1001
        names, windows = c.page(api, c.TERMS[0], [[0, 99, 1]])
        self.assertEqual(windows, [[0, 49, 1], [50, 99, 1]])
        self.assertEqual(names, [])
        api.count = 72
        names, windows = c.page(api, c.TERMS[0], windows)
        self.assertIn("is:public", api.query["q"][0])
        self.assertEqual(windows, [[0, 49, 1], [50, 99, 2]])
        self.assertEqual(names, ["example/papers"])
        _, windows = c.page(api, c.TERMS[0], windows)
        self.assertEqual(windows, [[0, 49, 1]])

    def test_discovery_dedup_resume_after_rate_limit(self):
        self.assertEqual(c.collect(self.api, self.folder, 6, True), 0)
        self.api.fail[self.api.names[1]] = c.Pause("rate limit")
        self.assertEqual(c.collect(self.api, self.folder, 3), 0)
        rows = c.load(self.folder)
        self.assertIn(self.api.names[0], rows)
        self.assertNotIn(self.api.names[1], rows)
        self.assertNotIn("p/test", rows)
        self.assertEqual(json.loads(self.files()["state.json"])["pending"], [self.api.names[1]])
        self.api.fail.clear()
        self.assertEqual(c.collect(self.api, self.folder, 1), 0)
        self.assertIn(self.api.names[1], c.load(self.folder))

    def test_detect_corrupt_catalog_before_updating(self):
        c.collect(self.api, self.folder, 1, True)
        (self.folder / "catalog.json.gz").write_bytes(b"untrusted")
        before = self.files()
        with self.assertRaises(ValueError):
            c.collect(self.api, self.folder, 1, True)
        self.assertEqual(self.files(), before)

    def test_enrich_unchanged_repositories_across_batches(self):
        self.api.paths = [f"item-{n:02}/SKILL.md" for n in range(24)]
        c.collect(self.api, self.folder, 6, True)
        self.api.names = []
        self.assertEqual(c.collect(self.api, self.folder, 30), 0)
        state = json.loads(self.files()["state.json"])
        self.assertEqual(len(state["enrichment"]), 6)
        for expected in (10, 20, 24):
            if expected > 10:
                self.assertEqual(c.collect(self.api, self.folder, 30), 0)
            for row in c.load(self.folder).values():
                self.assertEqual(sum(bool(item["description"]) for item in row["skills"]), expected)
                self.assertEqual(set(row["skills"][0]), {"path", "name", "description"})
        # A new commit touching only unrelated files keeps all learned metadata.
        self.api.calls.clear()
        self.api.revision = "a" * 40
        self.api.when = "2026-10-03T01:02:03Z"
        self.assertEqual(c.collect(self.api, self.folder, 30), 0)
        self.assertFalse(any("/git/blobs/" in p for p in self.api.calls))
        self.assertTrue(all(s["description"] for row in c.load(self.folder).values() for s in row["skills"]))

    def test_skip_missing_header_and_retry_temporary_failure_after_later_paths(self):
        progress = {}
        self.api.paths.append("skills/C/SKILL.md")
        repo_name = "example/test"
        row = c.scan(self.api, repo_name, None, 0)
        with patch.object(c, "header", side_effect=[c.Unavailable(), {}, {"description": "third"},
                                                   {"description": "first"}]) as read:
            for _ in range(4):
                row = c.scan(self.api, repo_name, row, 1, progress)
            self.assertEqual([call.args[2]["path"] for call in read.call_args_list],
                             self.api.paths + [self.api.paths[0]])
        self.assertEqual([s["description"] for s in row["skills"]], ["first", "", "third"])
        self.api.calls.clear()
        c.scan(self.api, repo_name, row, 1, progress)
        self.assertEqual(self.api.calls, ["repos/example/test"])

    def test_scalar_only_folded_description(self):
        raw = b"---\nname: !untrusted tag\ndescription: >-\n  first\n  second\nother: thing\n---\nbody"
        self.api.text = raw
        self.api.digest = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
        row = c.scan(self.api, "example/test", None, 1)
        self.assertEqual(row["skills"][0], dict(path="skills/A/SKILL.md", name="A", description="first second"))

    def test_unavailable_candidates_dont_block_later_batches(self):
        c.collect(self.api, self.folder, 6, True)
        state = json.loads(self.files()["state.json"])
        state["pending"] = ["bad/unavailable", "example/working"]
        (self.folder / "state.json").write_bytes(c.encoded(state))
        self.api.fail["bad/unavailable"] = c.Unavailable("unable to fetch")
        before = self.files()["catalog.json.gz"]
        self.assertEqual(c.collect(self.api, self.folder, 1), 1)
        self.assertEqual(self.files()["catalog.json.gz"], before)
        self.assertEqual(c.collect(self.api, self.folder, 1), 0)
        self.assertIn("example/working", c.load(self.folder))

    def test_reject_invalid_metadata(self):
        for bad in ("../repo", "name/.", "-owner/repo", "owner/repo.git", "https://github.com/o/n"):
            with self.assertRaises(c.Unavailable):
                c.scan(self.api, bad, None, 0)
        self.assertFalse(self.api.calls)
        self.api.stars = -5
        with self.assertRaises(c.Unavailable):
            c.scan(self.api, "owner/repo", None, 0)

    def test_fixed_host_no_redirect_and_throttle(self):
        with patch.object(c.http.client, "HTTPSConnection") as factory:
            api = c.GitHub("testing")
            res = factory.return_value.getresponse.return_value
            res.status = 302
            with self.assertRaises(c.Unavailable):
                api.get("repos/owner/project")
            factory.assert_called_once_with("api.github.com", timeout=18)
            self.assertEqual(factory.return_value.request.call_count, 1)
            res.status = 429
            with self.assertRaises(c.Pause):
                api.get("repos/owner/project")
            api = c.GitHub(None)
            res.status = 200
            res.read.return_value = b'{"valid":true}'
            self.assertEqual(api.get("rate_limit"), {"valid": True})
            self.assertNotIn("Authorization", factory.return_value.request.call_args.kwargs["headers"])


if __name__ == "__main__":
    unittest.main()
