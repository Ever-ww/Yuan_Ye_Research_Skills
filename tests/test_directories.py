"""Public directory discovery uses a bounded mock GitHub API, never a live token."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from directories import MAX_README, SOURCES, read_directory


class Directories(unittest.TestCase):
    def test_directory_formats_use_only_one_api_call(self):
        samples = {
            "neverbiasu/awesome-research-skills": (
                "- [Archora](https://github.com/richard-kim-79/archora-skills/tree/HEAD/skills/hypothesis)",
                "richard-kim-79/archora-skills"),
            "Jason-Mar1/awesome-academic-research-skills": (
                "| Figures | [Academic Figure Skill](https://github.com/TingxiYu/academic-figure-skill) |",
                "TingxiYu/academic-figure-skill"),
            "O0000-code/awesome-academic-skills": (
                "- [scholar-kit](https://github.com/lottshin/scholar-kit) - by [author](https://github.com/lottshin)",
                "lottshin/scholar-kit"),
            "fengmo11/awesome-paper-research-skills": (
                "| [Writing](https://github.com/nousresearch/hermes-agent/blob/main/skills/writing/SKILL.md) |",
                "nousresearch/hermes-agent"),
            "InternScience/Awesome-Scientific-Skills": (
                "| [yorkeccak/scientific-skills](https://github.com/yorkeccak/scientific-skills) |",
                "yorkeccak/scientific-skills"),
        }
        self.assertEqual(set(SOURCES), set(samples))
        for source, (row, expected) in samples.items():
            with self.subTest(source=source):
                api = Mock()
                api.get.return_value = row.encode("utf-8-sig")
                self.assertEqual(read_directory(api, source), [expected])
                api.get.assert_called_once_with(f"repos/{source}/readme",
                                                accept="application/vnd.github.raw+json", limit=MAX_README)

    def test_deduplicates_and_ignores_non_entries(self):
        api = Mock()
        api.get.return_value = f"""
| [Academic Skill](https://github.com/One/pack/) | [license](https://github.com/two/other) |
- [SKILL](https://GitHub.com/one/Pack/tree/main/scripts)
- [Skill directory](https://github.com/{SOURCES[1]})
- [Another skill directory](https://github.com/{SOURCES[0]})
![Skill badge](https://github.com/two/image)
| [Paper search](https://github.com/two/mcp) | Search MCP |
<!--
- [Skill](https://github.com/two/comment)
-->
~~~sh
- [Skill](https://github.com/two/snippet)
~~~
    - [Skill](https://github.com/two/indented)
1. [技能](https://github.com/Two/reader_tool)
""".encode()
        self.assertEqual(read_directory(api, SOURCES[1]), ["One/pack", "Two/reader_tool"])

    def test_rejects_unsafe_or_irrelevant_links(self):
        urls = ["http://github.com/a/b", "https://github.com.evil.invalid/a/b",
                "https://github.com@evil.invalid/a/b", "https://foo@github.com/a/b",
                "https://github.com:443/a/b", "https://elsewhere.invalid/?url=https://github.com/a/b",
                "javascript:alert(1)", "file:///tmp/notes", "//github.com/a/b"]
        urls += ["https://github.com/" + path for path in
                 ("a", "a/..", "a/.", "a//b", "../b", "a/_bad.git", "a/b#readme", "topics/skills",
                  "a/b/issues", "a/b/releases", "a/b/discussions", "a/b/wiki", "a/b/tree/../private",
                  "a/b/tree/%2E%2E/skills", "a/b?x=1", "a/b/blob/main/README.md", "a/b/tree/main//skills",
                  "a/b/commit/42", "a/b\\path", "-a/b", "a-/b", "a/b%2Frepo", "a/" + "b"*101)]
        api = Mock()
        api.get.return_value = "\n".join(f"- [Skill]({url})" for url in urls).encode()
        self.assertEqual(read_directory(api, SOURCES[0]), [])

    def test_mixed_directory_ignores_generic_registries(self):
        api = Mock()
        api.get.return_value = b"""
| [marketing skills](https://github.com/demo/marketing-skills) | SEO tools |
| [scientific skills](https://github.com/demo/figures) | Data analysis |
| [research](https://github.com/demo/datasets) | Raw data |
"""
        self.assertEqual(read_directory(api, "InternScience/Awesome-Scientific-Skills"), ["demo/figures"])

    def test_strict_source_limit_and_budget_propagation(self):
        api = Mock()
        with self.assertRaises(ValueError):
            read_directory(api, "owner/newly-discovered")
        api.get.assert_not_called()
        for value in (b"x" * (MAX_README + 1), b"\xff", {"unexpected": True}):
            api.get.return_value = value
            with self.assertRaises(ValueError):
                read_directory(api, SOURCES[0])
        api.get.side_effect = RuntimeError("quota reached")
        with self.assertRaisesRegex(RuntimeError, "quota reached"):
            read_directory(api, SOURCES[0])


if __name__ == "__main__":
    unittest.main()
