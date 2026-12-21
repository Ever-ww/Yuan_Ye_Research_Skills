"""Metadata-only fallback and maintainer takedown rules."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_collect import c, Service, repo


class Rights(unittest.TestCase):
    def test_unknown_license_and_revocation_do_not_store_descriptions(self):
        api = Service()
        name = "example/tools"
        original = c.scan(api, name, None, 2, metadata=repo(name))
        self.assertTrue(original["skills"][0]["description"])
        for license in (None, {"spdx_id": "NOASSERTION"}, {"spdx_id": "OTHER"}):
            with patch.object(c, "header", side_effect=AssertionError("no header fetch")):
                row = c.scan(api, name, original, 2, metadata=dict(repo(name), license=license))
            self.assertTrue(row["skills"])
            self.assertEqual(row["description"], "")
            self.assertTrue(all(not item["description"] for item in row["skills"]))

    def test_existing_data_and_exclusions(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            one = c.scan(Service(), "example/tools", None, 2, metadata=repo("example/tools"))
            c.publish(folder, {"example/tools": one, "example/writing": dict(one, repo="example/writing")})
            with patch.object(c, "excluded_repositories", return_value={"example/tools"}):
                batch = c.Batch(Service(), folder)
                batch.pending.append("Example/Tools")
                batch.inspect("Example/Tools")
                batch.save(partial=False)
                self.assertNotIn("Example/Tools", batch.pending)
                self.assertEqual(set(c.load(folder)), {"example/writing"})
            one["license"] = ""
            c.publish(folder, {"example/tools": one})
            c.write_status(folder, {"example/tools": one}, [], False)
            self.assertEqual(json.loads((folder / "manifest.json").read_bytes())["described"], 0)
            self.assertFalse(c.load(folder)["example/tools"]["description"])
