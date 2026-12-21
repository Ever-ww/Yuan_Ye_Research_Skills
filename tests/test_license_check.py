"""License resolution is commit-bound, network bounded and fail closed."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from test_collect import c, Service, repo


class LicenseService(Service):
    def __init__(self):
        super().__init__()
        self.body = b"This work is licensed under the Creative Commons\nAttribution-NonCommercial 4.0 International License."
        self.blob = hashlib.sha1(f"blob {len(self.body)}\0".encode() + self.body).hexdigest()
        self.remaining = 100

    def get(self, path, **options):
        self.remaining -= 1
        if path.endswith("/git/blobs/" + self.blob):
            self.calls.append(path)
            return self.body
        if "/git/trees/" in path:
            tree = super().get(path.split("?")[0] + "?recursive=1", **options)
            tree["tree"].append(dict(type="blob", mode="100644", sha=self.blob, size=len(self.body), path="LICENSE"))
            return tree
        return super().get(path, **options)


class LicenseTests(unittest.TestCase):
    def test_scans_pinned_blob_ignores_repeated_other_rechecks_revision(self):
        api = LicenseService()
        name = "example/tools"
        metadata = dict(repo(name), license={"spdx_id": "NOASSERTION"})
        row = c.scan(api, name, None, 2, metadata=metadata)
        self.assertEqual((row["license"], row["licenseStatus"], row["licensePath"]), ("CC-BY-NC-4.0", "identified", "LICENSE"))
        self.assertFalse(row["description"] or any(s["description"] for s in row["skills"]))
        api.calls.clear()
        self.assertEqual(c.scan(api, name, row, 2, metadata=metadata), row)
        self.assertFalse(api.calls)
        changed = c.scan(api, name, row, 0, metadata=repo(name))
        self.assertEqual(changed["licenseStatus"], "review")
        api.revision = "2" * 40
        api.body = b"Custom license"
        api.blob = hashlib.sha1(f"blob {len(api.body)}\0".encode() + api.body).hexdigest()
        new = c.scan(api, name, row, 0, metadata=dict(metadata, pushed_at="2026-12-03T01:02:03Z"))
        self.assertEqual((new["license"], new["licenseStatus"]), ("", "review"))

    def test_historical_budget_and_mismatch_is_retryable(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = LicenseService()
            folder = Path(tmp)
            name = "example/tools"
            row = c.scan(Service(), name, None, 0, metadata=repo(name))
            c.publish(folder, {name: dict(row, license="")})
            batch = c.Batch(api, folder)
            batch.review_licenses(97)
            self.assertFalse(api.calls)
            api.body = api.body.swapcase()
            batch.review_licenses(92)
            self.assertFalse(batch.rows[name].get("licenseStatus"))
            api.body = api.body.swapcase()
            batch.review_licenses(92)
            self.assertEqual(batch.rows[name]["license"], "CC-BY-NC-4.0")
            api.calls.clear()
            batch.review_licenses(80)
            self.assertFalse(api.calls)

    def test_ambiguous_untrusted_or_nested_files(self):
        api = Service()
        row = dict(type="blob", mode="120000", size=len(api.text), sha=api.digest, path="COPYING")
        def check(item):
            return c.resolve_tree(api, "example/tools", dict(truncated=False, tree=[item]))
        self.assertEqual(check(row)["licenseStatus"], "review")
        self.assertEqual(check(dict(row, path="child/LICENSE"))["licenseStatus"], "unknown")
        self.assertFalse(api.calls)
