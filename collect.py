"""Build a portable, metadata-only catalog of publicly visible research skills.

Only api.github.com is contacted. Nothing is checked out, unpacked or executed.
Requires Python 3.10+, no packages. An optional GITHUB_TOKEN raises API quotas.
"""
import argparse
from collections import deque
from datetime import datetime, timezone
import gzip
import hashlib
import http.client
import io
import json
import os
from pathlib import Path, PureWindowsPath
import re
import tempfile
import time
from urllib.parse import quote, urlencode

ROOT = Path(__file__).resolve().parent
SEEDS = {
    "Imbad0202/academic-research-skills": {
        "academic-pipeline/SKILL.md": ("Academic Research", "从文献调研到论文撰写与同行评审。"),
    },
    "PM-Shawn/tikz-scientific-figures": {
        "SKILL.md": ("TikZ Scientific Figures", "用 TikZ 和 PGFPlots 绘制可编辑的论文图表。"),
    },
    "K-Dense-AI/scientific-agent-skills": {
        "skills/scientific-writing/SKILL.md": ("Scientific Writing", "优化论文结构、学术表达与引文格式。"),
        "skills/scientific-visualization/SKILL.md": ("Scientific Visualization", "用 Python 绘制科研图表。"),
    },
    "Orchestra-Research/AI-Research-SKILLs": {
        "20-ml-paper-writing/ml-paper-writing/SKILL.md": ("ML Paper Writing", "撰写机器学习论文，整理实验与结果。"),
    },
    "Listen-Sun/ieee-latex-writer": {
        "SKILL.md": ("IEEE LaTeX 论文写作", "按 IEEE 模板排版，检查引用与格式。"),
    },
    "xu0106/latex-paper-writer-skill": {
        "latex-paper-writer/SKILL.md": ("LaTeX 模板写作", "沿用论文模板撰写章节，将 Markdown 草稿转为 LaTeX。"),
    },
}
# Keep the first five strings stable. Published date-window cursors are keyed
# by the complete query. Mix task, domain and agent-specific discovery routes.
TERMS = (
    "topic:research skill in:name,description,readme",
    "topic:academic skill in:name,description,readme",
    "topic:science skill in:name,description,readme",
    "academic skill in:name,description",
    "scientific skill in:name,description",
    "research skills in:name,description",
    '"literature review" skill in:name,description,readme',
    "latex skills in:name,description",
    "topic:scientific-writing skill in:name,description,readme",
    "topic:academic-writing skill in:name,description,readme",
    "topic:agent-skills research in:name,description,readme",
    "topic:claude-skills academic in:name,description,readme",
    "topic:codex-skills research in:name,description,readme",
    "topic:literature-review skill in:name,description,readme",
    "topic:arxiv skill in:name,description,readme",
    "topic:latex skill in:name,description,readme",
    "topic:zotero skill in:name,description,readme",
    "topic:bioinformatics skill in:name,description,readme",
    "topic:machine-learning agent skills in:name,description",
    "topic:data-analysis skill in:name,description,readme",
    "topic:data-visualization skill in:name,description,readme",
    "topic:statistics skill in:name,description,readme",
    "topic:research-tools skill in:name,description,readme",
    "topic:academic-research skill in:name,description,readme",
    "citation skill in:name,description",
    "bibtex skill in:name,description,readme",
    '"peer review" skill in:name,description,readme',
    '"scientific figures" skill in:name,description,readme',
    "tikz skill in:name,description,readme",
    '"experiment design" skill in:name,description,readme',
    "paper writing skills in:name,description",
    "科研 skill in:name,description,readme",
    "论文 skills in:name,description",
    "文献综述 skill in:name,description,readme",
    "科研绘图 skill in:name,description,readme",
)
DEFAULT_LIMIT = 300
MAX_PAGES = 18
MAX_EMPTY = 10000
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/(?!\.\.?$|.*\.git$)[A-Za-z0-9_.-]{1,100}")
SHA = re.compile(r"[a-f0-9]{40}")
MIB = 1024 * 1024
MAX_COMPRESSED = 24 * MIB
MAX_RAW = 96 * MIB
MAX_SKILLS = 100_000
PER_PAGE = 50


class Unavailable(Exception):
    """One repository or page is unreadable. Keep the previous version."""


class Pause(Exception):
    """Stop making requests and preserve progress until the next run."""


class GitHub:
    def __init__(self, token):
        self.anonymous = not token
        self.headers = {"User-Agent": "YY-Research-Skills", "Accept-Encoding": "identity"}
        if token:
            self.headers["Authorization"] = "Bearer " + token
        # Leave headroom for the workflow's checkout, tests and publication.
        self.remaining = 930 if token else 48
        self.deadline = time.monotonic() + 12 * 60

    def get(self, path, *, accept="application/vnd.github+json", limit=2 * MIB):
        if self.remaining <= 0 or time.monotonic() >= self.deadline:
            raise Pause("Batch budget reached")
        self.remaining -= 1
        connection = http.client.HTTPSConnection("api.github.com", timeout=18)
        try:
            connection.request("GET", "/" + path, headers={**self.headers, "Accept": accept})
            res = connection.getresponse()
            remaining = res.getheader("X-RateLimit-Remaining")
            if (res.getheader("X-RateLimit-Resource") == "core" and
                    isinstance(remaining, str) and remaining.isdecimal()):
                self.remaining = min(self.remaining, max(0, int(remaining) - (5 if self.anonymous else 25)))
            if res.status in (401, 403, 429):
                raise Pause(f"GitHub HTTP {res.status}")
            if res.status != 200:  # Do not follow redirects with credentials.
                raise Unavailable(f"GitHub HTTP {res.status}")
            payload = res.read(limit + 1)
            if len(payload) > limit:
                raise Unavailable("Response too large")
            if accept == "application/vnd.github+json":
                data = json.loads(payload)
                if not isinstance(data, dict):
                    raise Unavailable("Invalid API response")
                return data
            return payload
        except (OSError, http.client.HTTPException, ValueError, RecursionError):
            raise Unavailable("Request failed") from None
        finally:
            connection.close()


def utc(timestamp=None):
    dt = datetime.fromtimestamp(time.time() if timestamp is None else timestamp, timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def public(row):
    return (isinstance(row, dict) and row.get("private") is False
            and row.get("visibility", "public") == "public"
            and isinstance(row.get("full_name"), str) and REPO.fullmatch(row["full_name"]))


def page(api, term, cursor, metadata=None):
    """Store a stack of creation-date windows to stay within GitHub's 1,000 result cap."""
    windows = list(cursor) if cursor else [[1167609600, int(time.time()), 1]]
    low, high, number = windows.pop()
    params = urlencode({"q": f"{term} is:public created:{utc(low)}..{utc(high)}",
                        "sort": "stars", "page": number, "per_page": PER_PAGE})
    data = api.get("search/repositories?" + params)
    total, items = data.get("total_count"), data.get("items")
    if type(total) is not int or not isinstance(items, list) or len(items) > PER_PAGE:
        raise Unavailable("Invalid search page")
    if total > 1000 or data.get("incomplete_results"):
        if low < high:
            mid = (low + high) // 2
            windows.extend([[low, mid, 1], [mid + 1, high, 1]])
            if cursor:
                return [], windows
        else:
            print("Search window incomplete at one-second precision.")
    elif number * PER_PAGE < total:
        windows.append([low, high, number + 1])
    names = []
    for row in items:
        if public(row):
            name = row["full_name"]
            names.append(name)
            if metadata is not None and all(field in row for field in (
                    "pushed_at", "default_branch", "stargazers_count", "forks_count")):
                metadata[name.lower()] = row
    return names, windows


def skill_path(path):
    """Mirror YY's Windows-safe source_path policy, including known skill containers."""
    if not isinstance(path, str) or len(path) > 300 or re.search(r'[\\:*?"<>|]', path):
        return False
    parts = path.split("/")
    if parts[-1] != "SKILL.md":
        return False
    for i, name in enumerate(parts[:-1]):
        if name in (".claude", ".agents", ".codex", ".github") and parts[i + 1] == "skills":
            parts[i] = "skills-container"
            continue
        stem = name.split(".", 1)[0].rstrip().casefold()
        if (not name or not name.isprintable() or name.startswith(".") or name.endswith((" ", "."))
                or stem in ("conin$", "conout$") or PureWindowsPath(stem).is_reserved()):
            return False
    return len("/".join(parts)) <= 300


def clean(value, size=400):
    if not isinstance(value, str):
        return ""
    return " ".join("".join(c if c.isprintable() else " " for c in value).split())[:size]


def header(api, repo, row):
    """Only two scalar fields, no YAML evaluation or document body in the index."""
    raw = api.get(f"repos/{repo}/git/blobs/{row['sha']}",
                  accept="application/vnd.github.raw+json", limit=row["size"])
    if len(raw) != row["size"] or hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest() != row["sha"]:
        raise Unavailable("Unexpected blob")
    lines = raw[:8192].decode("utf-8-sig", "replace").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    info = {}
    for i, line in enumerate(lines[1:], 1):
        if line.strip() == "---":
            return info
        key, _, value = line.partition(":")
        if key in ("name", "description"):
            if key == "description" and re.fullmatch(r"[>|][+-]?", value.strip()):
                # YAML folded/literal strings are common in skill metadata.
                # Only collect indented text, never evaluate YAML tags.
                parts = []
                for extra in lines[i + 1:]:
                    if extra and not extra[0].isspace():
                        break
                    parts.append(extra.strip())
                value = " ".join(parts)
            if value.strip().startswith(("[", "{", "!", "*", "&")):
                continue
            text = clean(value.strip(" \t'\"|>-"), 120 if key == "name" else 400)
            if text:
                info[key] = text
    return {}


def scan(api, repo, previous, enrich, progress=None, *, metadata=None, deferred=None):
    if not REPO.fullmatch(repo):
        raise Unavailable("Invalid repository")
    # Only reuse GitHub's public repository metadata from the current search.
    # Candidates queued on an earlier run are checked again.
    meta = metadata or api.get("repos/" + repo)
    if not public(meta) or meta["full_name"].lower() != repo.lower():
        raise Unavailable("Not a public repository")
    branch = meta.get("default_branch")
    pushed = meta.get("pushed_at")
    if (not isinstance(branch, str) or not branch.strip() or len(branch) > 120 or not branch.isprintable()
            or branch in (".", "..") or not isinstance(pushed, str)
            or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", pushed)):
        raise Unavailable("Invalid repository metadata")
    datetime.strptime(pushed, "%Y-%m-%dT%H:%M:%SZ")
    for key in ("stargazers_count", "forks_count"):
        if type(meta.get(key)) is not int or not 0 <= meta[key] < 2**31:
            raise Unavailable("Invalid repository counters")
    license_info = meta.get("license") or {}
    if not isinstance(license_info, dict) or not isinstance(meta.get("topics", []), list):
        raise Unavailable("Invalid repository metadata")
    result = dict(repo=meta["full_name"], branch=branch, updatedAt=pushed,
                  stars=meta["stargazers_count"], forks=meta["forks_count"],
                  archived=bool(meta.get("archived")), description=clean(meta.get("description")),
                  topics=[t for t in meta.get("topics", []) if isinstance(t, str)
                          and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,49}", t)][:20],
                  license=clean(license_info.get("spdx_id"), 64))
    if result["license"] in ("NOASSERTION", "OTHER"):
        result["license"] = ""
    if previous and previous["updatedAt"] == pushed and previous["branch"] == branch:
        rev = previous["commit"]
    else:
        rev = api.get(f"repos/{repo}/commits/{quote(branch, safe='')}",
                      accept="application/vnd.github.sha", limit=128).decode("ascii", "replace").strip()
    if not SHA.fullmatch(rev):
        raise Unavailable("Invalid revision")
    same = previous and previous["commit"] == rev
    key = repo.lower()
    cursor = (progress or {}).get(key, {})
    inspected = cursor.get("inspected", {})
    old = {s["path"]: s for s in previous["skills"]} if previous else {}
    if same and (not enrich or all(s["description"] or p in inspected for p, s in old.items())):
        return {**previous, **result}
    data = api.get(f"repos/{repo}/git/trees/{rev}?recursive=1", limit=9 * MIB)
    if data.get("truncated") is not False or not isinstance(data.get("tree"), list):
        raise Unavailable("Incomplete tree")
    skills = []
    completed = {}
    pending = []
    seen = set()
    hints = SEEDS.get(repo, {})
    for row in data["tree"]:
        path = row["path"]
        if (row.get("type") != "blob" or row.get("mode") not in ("100644", "100755")
                or not skill_path(path) or not SHA.fullmatch(row["sha"]) or not 0 < row["size"] <= 128 * 1024):
            continue
        if path.casefold() in seen or len(skills) >= 1024:
            raise Unavailable("Ambiguous or oversized tree")
        seen.add(path.casefold())
        parts = path.split("/")
        name = parts[-2] if len(parts) > 1 else repo.split("/")[1]
        name, description = hints.get(path, (name, ""))
        item = dict(path=path, name=clean(name, 120), description=description)
        if not description:
            # Carry learned metadata across commits only for unchanged blobs.
            if path in old and (inspected.get(path) == row["sha"] or (same and old[path]["description"])):
                item = old[path]
                completed[path] = row["sha"]
            else:
                pending.append((item, row))
        skills.append(item)
    # Rotate past unreadable files. Successful reads without front matter are
    # also remembered, until the contents of that SKILL.md actually change.
    after = cursor.get("after", "")
    if after:
        pending.sort(key=lambda pair: (pair[0]["path"] <= after, pair[0]["path"]))
    cursor = {"inspected": completed, "after": after}
    if progress is not None:
        if skills:
            progress[key] = cursor
        else:
            progress.pop(key, None)
    if pending and enrich:
        tasks = deque(pending[:enrich])
        if deferred is not None:
            deferred.append((repo, cursor, tasks))
        else:
            while tasks:
                enrich_one(api, repo, cursor, tasks.popleft())
    return dict(result, commit=rev, skills=sorted(skills, key=lambda s: s["path"]))


def enrich_one(api, repo, cursor, pair):
    item, row = pair
    cursor["after"] = item["path"]
    try:
        item.update(header(api, repo, row))
        cursor["inspected"][item["path"]] = row["sha"]
    except Unavailable:
        pass


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def replace(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        file.write(data)
    Path(file.name).replace(path)


def load(folder):
    path = folder / "catalog.json.gz"
    manifest = folder / "manifest.json"
    if not path.exists() and not manifest.exists():
        return {}
    raw = path.read_bytes()
    info = json.loads(manifest.read_bytes())
    if (info["schema"] != 1 or len(raw) != info["bytes"] or len(raw) > MAX_COMPRESSED
            or hashlib.sha256(raw).hexdigest() != info["sha256"]):
        raise ValueError("Previous snapshot is damaged")
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
        data = stream.read(MAX_RAW + 1)
    if len(data) > MAX_RAW:
        raise ValueError("Previous snapshot is too large")
    catalog = json.loads(data)
    if (catalog["schema"] != 1 or catalog["generatedAt"] != info["generatedAt"]
            or sum(len(r["skills"]) for r in catalog["repos"]) != info["count"]):
        raise ValueError("Unexpected snapshot format")
    return {r["repo"].lower(): r for r in catalog["repos"]}


def publish(folder, repos):
    rows = [repos[key] for key in sorted(repos)]
    count = sum(len(r["skills"]) for r in rows)
    generated = utc()
    raw = encoded(dict(schema=1, generatedAt=generated, repos=rows))
    if not 0 < count <= MAX_SKILLS or len(rows) > 25_000 or len(raw) > MAX_RAW:
        raise ValueError("Unexpected catalog size")
    compressed = gzip.compress(raw, compresslevel=9, mtime=0)
    if len(compressed) > MAX_COMPRESSED:
        raise ValueError("Compressed catalog is too large")
    meta = dict(schema=1, generatedAt=generated, count=count,
                sha256=hashlib.sha256(compressed).hexdigest(), bytes=len(compressed))
    replace(folder / "catalog.json.gz", compressed)
    replace(folder / "manifest.json", encoded(meta))


def discover(api, state, old, limit):
    """Rotate search windows and interleave results. Never discard a page's tail."""
    pending = state["pending"]
    seen = set(old) | {name.lower() for name in pending}
    empty = state.get("empty", {})
    metadata = {}
    batches = []
    target = limit + min(limit // 2, 150)
    page_budget = 6 if getattr(api, "anonymous", False) else MAX_PAGES
    try:
        for _ in range(min(len(TERMS), page_budget)):
            if len(pending) + sum(map(len, batches)) >= target:
                break
            term = TERMS[state["turn"] % len(TERMS)]
            try:
                names, cursor = page(api, term, state["windows"].get(term), metadata)
            except Unavailable:
                print("Skipped unavailable search page.")
            else:
                state["windows"][term] = cursor
                batch = deque()
                for name in names:
                    key = name.lower()
                    if key in seen:
                        continue
                    seen.add(key)
                    # Don't rescan popular projects with no skills on every
                    # overlapping search. A new push makes them eligible again.
                    if key in empty and empty[key] == metadata.get(key, {}).get("pushed_at"):
                        continue
                    batch.append(name)
                if batch:
                    batches.append(batch)
            state["turn"] += 1
    finally:
        # On a late rate limit the queued candidates must still match the
        # advanced search cursors. Never persist API responses or headers.
        while batches:
            pending.extend(batch.popleft() for batch in batches)
            batches = [batch for batch in batches if batch]
    return metadata


def candidate_batch(pending, metadata, count):
    """Favour likely skill packages without starving older or unusual names."""
    def priority(name):
        topics = metadata.get(name.lower(), {}).get("topics") or []
        text = name.split("/", 1)[1].lower() + " " + " ".join(t for t in topics if isinstance(t, str))
        skills = "skill" in text or "技能" in text
        research = re.search(r"research|academic|scien|paper|latex|citation|scholar|literature|科研|论文|文献", text)
        return 2 * int(skills) + int(bool(research))

    if count < 4:
        return pending[:count]
    # Recompute each run. Reserve every fourth slot for the oldest queue
    # entries, keeping the original topic order for ties and retrying later.
    oldest = pending[:count // 4]
    ranked = sorted(pending[len(oldest):], key=priority, reverse=True)
    batch = ranked[:count - len(oldest)]
    for i, name in enumerate(oldest):
        batch.insert(i * 4 + 3, name)
    return batch


def collect(api, folder, limit, seed_only=False, *, allow_checkpoint=False):
    folder.mkdir(parents=True, exist_ok=True)
    old = load(folder)
    repos = old.copy()
    state_path = folder / "state.json"
    state = json.loads(state_path.read_bytes()) if state_path.exists() else {
        "pending": list(SEEDS), "windows": {}, "turn": 0, "refresh": 0}
    before = encoded(state)
    pending = state["pending"]
    attempts = state.setdefault("attempts", {})
    progress = state.setdefault("enrichment", {})
    empty = state.setdefault("empty", {})
    metadata = {}
    paused = False
    if seed_only:
        candidates = list(SEEDS)[:limit]
    else:
        current = [old[k]["repo"] for k in sorted(old)]
        pending[:] = [name for name in pending if name.lower() not in old]
        if len(pending) < limit:
            try:
                metadata = discover(api, state, old, limit)
            except Pause as exc:
                print(exc)
                paused = True
        # At least 80% of slots are available for discovery. Use any spare
        # slots for existing sources and advance the cursor only when checked.
        new_count = min(len(pending), limit - min(len(current), limit // 5))
        start = state["refresh"] % max(1, len(current))
        size = min(len(current), limit - new_count)
        candidates = candidate_batch(pending, metadata, new_count) + (current + current)[start:start + size]

    checked = failures = no_skills = 0
    descriptions = deque()
    for repo in candidates:
        if paused:
            break
        key = repo.lower()
        try:
            budget = 2 if getattr(api, "anonymous", False) else 10
            row = scan(api, repo, old.get(key), 0 if seed_only else budget, progress,
                       metadata=metadata.get(key), deferred=descriptions)
        except Pause as exc:
            print(exc)
            paused = True
            break
        except (Unavailable, KeyError, TypeError, ValueError):
            failures += 1
            if repo in pending and not seed_only:
                pending.remove(repo)
                tries = attempts.pop(key, 0) + 1
                if tries < 3:
                    attempts[key] = tries
                    pending.append(repo)
        else:
            if row["skills"]:
                repos[key] = row
                empty.pop(key, None)
            else:
                repos.pop(key, None)
                empty[key] = row["updatedAt"]
                no_skills += 1
            checked += 1
            attempts.pop(key, None)
            pending[:] = [name for name in pending if name.lower() != key]
        if not seed_only and key in old:
            state["refresh"] += 1

    # Finish the inventory first. With the remaining budget, read one header
    # per repository per pass, resuming unfinished work on future refreshes.
    inspected = 0
    while descriptions and not paused:
        repo, cursor, tasks = descriptions.popleft()
        try:
            enrich_one(api, repo, cursor, tasks.popleft())
        except Pause as exc:
            print(exc)
            break
        inspected += 1
        if tasks:
            descriptions.append((repo, cursor, tasks))
    if len(empty) > MAX_EMPTY:
        state["empty"] = dict(sorted(empty.items(), key=lambda pair: pair[1])[-MAX_EMPTY:])

    print(f"Checked {checked} repositories, {failures} unavailable, "
          f"{len(repos)} indexed, {sum(len(r['skills']) for r in repos.values())} skills.")
    print(f"Added {len(repos.keys() - old.keys())} packages, removed {len(old.keys() - repos.keys())}, "
          f"{no_skills} repositories without eligible skills.")
    print(f"Inspected {inspected} skill headers, {len(pending)} repositories pending.")
    if not checked or not repos:
        # Do not replace the last good catalog on failure. A workflow with
        # a valid previous catalog may still publish a queue-only checkpoint.
        if not seed_only and before != encoded(state):
            replace(state_path, encoded(state))
            if allow_checkpoint and old:
                print("Saved discovery progress. Keeping previous snapshot.")
                return 0
        print("No usable update. Keeping previous snapshot.")
        return 1
    if repos != old:
        publish(folder, repos)
    replace(state_path, encoded(state))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default=ROOT / "data", type=Path)
    parser.add_argument("--anonymous", action="store_true", help="Ignore GITHUB_TOKEN")
    parser.add_argument("--seed-only", action="store_true", help="Only inspect the curated public repositories")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, choices=range(1, 501), metavar="1..500",
                        help="Maximum repositories checked per batch (default: %(default)s, subject to API budget)")
    args = parser.parse_args()
    try:
        api = GitHub(None if args.anonymous else os.environ.get("GITHUB_TOKEN"))
        return collect(api, args.data_dir, args.limit, args.seed_only, allow_checkpoint=True)
    except (OSError, EOFError, ValueError, KeyError, TypeError, RecursionError):
        print("Catalog or local state invalid. Refusing to publish.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
