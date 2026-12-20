"""Discover candidate repository names from curated public README files.

README text is untrusted input. Never follow links or promote a candidate
to a directory source. The collector must separately validate public access
and inspect the default branch for eligible SKILL.md files.
"""
import re


SOURCES = (
    "neverbiasu/awesome-research-skills",
    "Jason-Mar1/awesome-academic-research-skills",
    "O0000-code/awesome-academic-skills",
    "fengmo11/awesome-paper-research-skills",
    "InternScience/Awesome-Scientific-Skills",
)
MAX_README = 1024 * 1024
_SKIP = {name.lower() for name in SOURCES}
_RESERVED = frozenset("about accounts actions apps collections enterprise enterprises events explore "
                      "features issues login marketplace notifications orgs search settings site "
                      "sponsors topics trending users".split())
_LINK = re.compile(r"(?<!!)\[([^\[\]\n]{1,240})\]\(((?i:https://github\.com)/[^\s()]{1,800})\)", re.ASCII)
_ADDRESS = re.compile(
    r"(?i:https://github\.com)/"
    r"(?P<owner>[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?)/"
    r"(?P<name>[A-Za-z0-9_.-]{1,100})(?:/(?P<rest>[A-Za-z0-9._/-]*))?", re.ASCII)
_ROW = re.compile(r"^(?:\||[-*+] +|\d+[.)] +)")
_FENCE = re.compile(r"^(?:`{3,}|~{3,})")
_RESEARCH = re.compile(r"scien|academic|research|scholar|literature|arxiv|pubmed|citation|latex|科研|论文|文献", re.I)


def _candidate(url, row, source):
    match = _ADDRESS.fullmatch(url)
    if not match:
        return None
    owner, name, rest = match.groups()
    if (owner.lower() in _RESERVED or "--" in owner or name in (".", "..")
            or name.lower().endswith(".git")):
        return None
    if rest:
        parts = rest.removesuffix("/").split("/")
        if len(parts) < 2 or any(part in ("", ".", "..") for part in parts):
            return None
        if parts[0] != "tree" and not (
                parts[0] == "blob" and len(parts) >= 3 and parts[-1] == "SKILL.md"):
            return None
    # These two bullet lists index exact skills, including packages whose
    # names don't contain "skill". Mixed tables also list tools and MCPs.
    dedicated = (source in ("neverbiasu/awesome-research-skills", "O0000-code/awesome-academic-skills")
                 and row.startswith(("- ", "* ")))
    if not dedicated and not re.search(r"skill|技能", row, re.I):
        return None
    # InternScience lists general community registries alongside scientific
    # sources. Do not import marketing, design and product links wholesale.
    if source == "InternScience/Awesome-Scientific-Skills" and not _RESEARCH.search(row):
        return None
    return f"{owner}/{name}"


def read_directory(api, repo: str, recommendations=None) -> list[str]:
    """Read one whitelisted directory using the collector's shared API budget."""
    if repo not in SOURCES:
        raise ValueError("Unexpected directory source")
    raw = api.get(f"repos/{repo}/readme", accept="application/vnd.github.raw+json", limit=MAX_README)
    if not isinstance(raw, bytes) or len(raw) > MAX_README:
        raise ValueError("Invalid directory README")
    names = {}
    fence = ""
    comment = False
    for line in raw.decode("utf-8-sig").splitlines():
        if line.startswith(("    ", "\t")):
            continue
        row = line.strip()
        if fence:
            if row.startswith(fence) and not row.strip(fence[0]):
                fence = ""
            continue
        if comment or "<!--" in row:
            comment = "-->" not in row or row.rfind("<!--") > row.rfind("-->")
            continue
        marker = _FENCE.match(row)
        if marker:
            fence = marker[0]
            continue
        if not _ROW.match(row):
            continue
        # Only the primary project link, not author profiles, badges,
        # documents or projects mentioned in the description.
        link = _LINK.search(row)
        if link:
            name = _candidate(link[2], row, repo)
            if name and name.lower() not in _SKIP:
                names.setdefault(name.lower(), name)
                if recommendations is not None:
                    # A deep link recommends one skill, never a whole subtree.
                    parts = (_ADDRESS.fullmatch(link[2])["rest"] or "").rstrip("/").split("/")
                    if len(parts) < 3:
                        continue
                    path = "/".join(parts[2:])
                    if parts[0] == "tree":
                        path += "/SKILL.md"
                    if len(path) <= 300:
                        recommendations.setdefault(name.lower(), set()).add(path)
    return list(names.values())
