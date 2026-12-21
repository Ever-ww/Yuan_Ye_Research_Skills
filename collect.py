"""Build a portable, metadata-only catalog of publicly visible research skills.

Only api.github.com is contacted. Nothing is checked out, unpacked or executed.
Requires Python 3.10+, no packages. An optional GITHUB_TOKEN raises API quotas.
"""
import argparse
import copy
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
import signal
import tempfile
import time
from urllib.parse import quote, urlencode

from directories import SOURCES, read_directory
from license_check import check_repository, evidence_name, summaries_allowed
from skill_licenses import canonical_license
from research_scope import select_skills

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
# Search has a separate quota. Rotate the window for each topic at most
# once in a pass. There is no fixed repository cap in scheduled runs.
MAX_PAGES = len(TERMS)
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


class SearchExhausted(Exception):
    """The independent search allowance is empty. The queue can still run."""


def spendable(limit, remaining):
    if type(limit) is not int or type(remaining) is not int or not 0 <= remaining <= limit:
        raise ValueError("Invalid GitHub allowance")
    return max(0, remaining - (limit + 9) // 10)


class GitHub:
    def __init__(self, token):
        self.anonymous = not token
        self.headers = {"User-Agent": "YY-Research-Skills", "Accept-Encoding": "identity"}
        if token:
            self.headers["Authorization"] = "Bearer " + token
        self.remaining = self.search_remaining = None
        self.deadline = time.monotonic() + 30 * 60
        self.stopping = False

    def probe(self):
        resources = self.get("rate_limit")["resources"]
        for key, field in (("core", "remaining"), ("search", "search_remaining")):
            row = resources[key]
            available = spendable(row["limit"], row["remaining"])
            prior = getattr(self, field)
            setattr(self, field, available if prior is None else min(available, prior))
        print(f"Spendable after reserve: core {self.remaining}, search {self.search_remaining}.", flush=True)

    def get(self, path, *, accept="application/vnd.github+json", limit=2 * MIB):
        if self.stopping or time.monotonic() >= self.deadline:
            raise Pause("Time limit or stop requested")
        search = path.startswith("search/")
        if path != "rate_limit":
            if search and self.search_remaining is not None:
                if not self.search_remaining:
                    raise SearchExhausted
                self.search_remaining -= 1
            elif self.remaining is not None:
                if not self.remaining:
                    raise Pause("API reserve reached")
                self.remaining -= 1
        connection = http.client.HTTPSConnection("api.github.com", timeout=18)
        try:
            connection.request("GET", "/" + path, headers={**self.headers, "Accept": accept})
            res = connection.getresponse()
            remaining = res.getheader("X-RateLimit-Remaining")
            ceiling = res.getheader("X-RateLimit-Limit")
            resource = res.getheader("X-RateLimit-Resource")
            if (resource in ("core", "search") and isinstance(remaining, str) and remaining.isdecimal()
                    and isinstance(ceiling, str) and ceiling.isdecimal()):
                field = "remaining" if resource == "core" else "search_remaining"
                left = spendable(int(ceiling), int(remaining))
                previous = getattr(self, field)
                setattr(self, field, left if previous is None else min(left, previous))
            if res.status == 403 and search and remaining == "0" and not res.getheader("Retry-After"):
                raise SearchExhausted
            if (res.status == 403 and path.startswith("repos/") and not res.getheader("Retry-After")
                    and isinstance(remaining, str) and remaining.isdecimal() and int(remaining) > 0):
                # A single restricted repository must not continually pause
                # the entire queue. Unknown 403s, including abuse limits, stop.
                try:
                    body = json.loads(res.read(4096))
                except (ValueError, UnicodeError):
                    body = {}
                if isinstance(body, dict) and body.get("message") in (
                        "Repository access blocked", "Resource not accessible by integration"):
                    raise Unavailable("Repository not available to this token")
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


def identified(record):
    return bool(canonical_license(record.get("license")) and record.get("licenseStatus", "identified") == "identified")


def public_record(record):
    """Keep the license and facts even if publishing descriptive text is inappropriate."""
    if summaries_allowed(record):
        return record
    skills = [dict(path=s["path"], name=s["name"], description="") for s in record["skills"]]
    code = canonical_license(record.get("license")) if identified(record) else ""
    return dict(record, license=code, description="", skills=skills)


def resolve_tree(api, repo, data):
    if data.get("truncated") is not False or not isinstance(data.get("tree"), list):
        raise Unavailable("Incomplete tree")
    files = {}
    for item in data["tree"]:
        path = item.get("path")
        if evidence_name(path) and item.get("type") == "blob":
            if path in files:
                raise Unavailable("Duplicate license path")
            files[path] = item

    def read(path):
        item = files[path]
        size, sha = item.get("size"), item.get("sha")
        if (item.get("mode") not in ("100644", "100755") or type(size) is not int
                or not 0 < size <= 192 * 1024 or not isinstance(sha, str) or not SHA.fullmatch(sha)):
            return None
        blob = api.get(f"repos/{repo}/git/blobs/{sha}", accept="application/vnd.github.raw+json", limit=size)
        if len(blob) != size or hashlib.sha1(f"blob {size}\0".encode() + blob).hexdigest() != sha:
            raise Unavailable("License blob verification failed")
        try:
            return blob.decode("utf-8-sig") if b"\0" not in blob else None
        except UnicodeDecodeError:
            return None

    return check_repository(files, read)


def excluded_repositories():
    names = set()
    for line in (ROOT / "excluded-repositories.txt").read_text("utf-8").splitlines():
        repo = line.partition("#")[0].strip()
        if repo:
            if not REPO.fullmatch(repo):
                raise ValueError("Expected owner/repo in excluded-repositories.txt")
            names.add(repo.casefold())
    return names


def scan(api, repo, previous, enrich, progress=None, *, metadata=None, deferred=None, inflight=None,
         recommended=(), recheck=False):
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
                  license=canonical_license(license_info.get("spdx_id")))
    saved = (inflight or {}).get(repo.lower(), {})
    if previous and previous["updatedAt"] == pushed and previous["branch"] == branch:
        rev = previous["commit"]
    elif saved.get("pushed") == pushed and saved.get("branch") == branch:
        rev = saved["commit"]
    else:
        rev = api.get(f"repos/{repo}/commits/{quote(branch, safe='')}",
                      accept="application/vnd.github.sha", limit=128).decode("ascii", "replace").strip()
    if not SHA.fullmatch(rev):
        raise Unavailable("Invalid revision")
    if inflight is not None:
        inflight[repo.lower()] = dict(commit=rev, pushed=pushed, branch=branch)
    same = previous and previous["commit"] == rev
    key = repo.lower()
    # Evidence belongs to an immutable revision. A missing GitHub SPDX field
    # on the next metadata request must not erase it or resurrect a former ID.
    if same and previous.get("licenseStatus") and (previous.get("licensePath") or not result["license"]):
        if result["license"] and previous["license"] != result["license"]:
            result.update(license="", licenseStatus="review", licensePath=previous["licensePath"])
        else:
            result.update({k: previous[k] for k in ("license", "licenseStatus", "licensePath")})
    if previous and summaries_allowed(previous) != summaries_allowed(result):
        recheck = True
    if same and previous.get("licenseStatus") and not result.get("licenseStatus"):
        result.update(licenseStatus="identified", licensePath="")
    if not summaries_allowed(result):
        enrich = 0
        if progress is not None:
            progress.pop(key, None)
    cursor = (progress or {}).get(key, {})
    inspected = cursor.get("inspected", {})
    old = {s["path"]: s for s in previous["skills"]} if previous else {}
    if same and not recheck and "scope" in previous and (
            not enrich or "todo" in cursor or all(s["description"] or p in inspected for p, s in old.items())):
        if enrich and cursor.get("todo"):
            queue_saved(api, repo, cursor, old, enrich, deferred)
        return public_record({**previous, **result})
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
    result["scope"], skills = select_skills(result, skills, recommended)
    if skills and not result["license"] and "licenseStatus" not in result:
        try:
            result.update(resolve_tree(api, repo, data))
        except Unavailable:
            pass  # Retry with the bounded background queue, never guess.
    allowed = {s["path"] for s in skills}
    completed = {p: sha for p, sha in completed.items() if p in allowed}
    pending = [(item, row) for item, row in pending if item["path"] in allowed]
    # Rotate past unreadable files. Successful reads without front matter are
    # also remembered, until the contents of that SKILL.md actually change.
    after = cursor.get("after", "")
    if after:
        pending.sort(key=lambda pair: (pair[0]["path"] <= after, pair[0]["path"]))
    cursor = {"inspected": completed, "after": after,
              "todo": {r["path"]: [r["sha"], r["size"]] for _, r in pending}}
    if progress is not None:
        if skills and summaries_allowed(result):
            progress[key] = cursor
        else:
            progress.pop(key, None)
    if pending and enrich:
        schedule_headers(api, repo, cursor, pending, enrich, deferred)
    return public_record(dict(result, commit=rev, skills=sorted(skills, key=lambda s: s["path"])))


def queue_saved(api, repo, cursor, items, enrich, deferred):
    tasks = [(items[p], dict(path=p, sha=sha, size=size))
             for p, (sha, size) in cursor.get("todo", {}).items()
             if p in items and SHA.fullmatch(sha) and type(size) is int and 0 < size <= 128 * 1024]
    if tasks:
        tasks.sort(key=lambda t: (t[0]["path"] <= cursor.get("after", ""), t[0]["path"]))
        schedule_headers(api, repo, cursor, tasks, enrich, deferred)


def schedule_headers(api, repo, cursor, pending, enrich, deferred):
    tasks = deque(pending[:enrich])
    if deferred is not None:
        deferred.append((repo, cursor, tasks))
    else:
        while tasks:
            enrich_one(api, repo, cursor, tasks.popleft())


def enrich_one(api, repo, cursor, pair):
    item, row = pair
    try:
        item.update(header(api, repo, row))
        cursor["inspected"][item["path"]] = row["sha"]
        cursor.get("todo", {}).pop(item["path"], None)
    except Unavailable:
        pass
    cursor["after"] = item["path"]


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
    excluded = excluded_repositories()
    rows = [public_record(repos[key]) for key in sorted(repos) if repos[key]["repo"].casefold() not in excluded]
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
    page_budget = getattr(api, "search_remaining", None)
    if page_budget is None:
        page_budget = MAX_PAGES
    try:
        for _ in range(min(len(TERMS), page_budget)):
            if len(pending) + sum(map(len, batches)) >= target:
                break
            term = TERMS[state["turn"] % len(TERMS)]
            try:
                names, cursor = page(api, term, state["windows"].get(term), metadata)
            except SearchExhausted:
                break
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


def next_run(stamp):
    scheduled = int(stamp) // 3600 * 3600 + 17 * 60
    return utc(scheduled if scheduled > stamp else scheduled + 3600)


def write_status(folder, rows, pending, partial):
    """A heartbeat can advance while the content-addressed catalog stays unchanged."""
    manifest = folder / "manifest.json"
    info = json.loads(manifest.read_bytes())
    stamp = time.time()
    described = sum(bool(s.get("description")) for r in rows.values() if summaries_allowed(r) for s in r["skills"])
    info.update(packages=len(rows), pending=len(pending), described=described, checkedAt=utc(stamp),
                nextRunAt=next_run(stamp), runStatus="partial" if partial else "ok")
    replace(manifest, encoded(info))


class Batch:
    """Run discovery, enrichment and refresh against one durable frontier."""

    def __init__(self, api, folder):
        self.api = api
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.old = load(folder)
        self.state_path = folder / "state.json"
        self.state = json.loads(self.state_path.read_bytes()) if self.state_path.exists() else {
            "pending": list(SEEDS), "windows": {}, "turn": 0, "refresh": 0}
        self.pending = self.state["pending"]
        self.empty = self.state.setdefault("empty", {})
        self.attempts = self.state.setdefault("attempts", {})
        self.progress = self.state.setdefault("enrichment", {})
        self.inflight = self.state.setdefault("inflight", {})
        self.recommended = self.state.setdefault("recommended", {})
        self.recheck = self.state.setdefault("recheck", {})
        # Upgrade pre-filter catalogs even if a repository never changes again.
        self.migrated = False
        self.excluded = excluded_repositories()
        self.pending[:] = [name for name in self.pending if name.casefold() not in self.excluded]
        for key in self.excluded:
            if self.old.pop(key, None) is not None:
                self.migrated = True
            for mapping in (self.progress, self.inflight, self.recommended, self.attempts, self.empty, self.recheck):
                mapping.pop(key, None)
        for key, row in list(self.old.items()):
            if "scope" in row:
                continue
            self.migrated = True
            row["scope"], row["skills"] = select_skills(row, row["skills"], self.recommended.get(key, ()))
            paths = {item["path"] for item in row["skills"]}
            if not paths:
                del self.old[key]
                self.empty[key] = row["updatedAt"]
                self.progress.pop(key, None)
                self.inflight.pop(key, None)
                continue
            cursor = self.progress.get(key, {})
            for group in ("todo", "inspected"):
                if group in cursor:
                    cursor[group] = {p: v for p, v in cursor[group].items() if p in paths}
        self.rows = {key: copy.deepcopy(public_record(row)) for key, row in self.old.items()}
        for key, row in self.rows.items():
            if not summaries_allowed(row):
                self.progress.pop(key, None)
        self.count = sum(len(x["skills"]) for x in self.rows.values())
        self.metadata = {}
        self.headers = deque()
        self.visited = set()
        self.unavailable = set()
        self.partial = False
        self.checked = self.failed = self.missing = self.inspected = 0
        self.next_checkpoint = time.monotonic() + 90

    def save(self, *, partial):
        if not self.rows:
            return
        self.pending[:] = [name for name in self.pending if name.casefold() not in self.excluded]
        if self.migrated or self.rows != self.old:
            publish(self.folder, self.rows)
        write_status(self.folder, self.rows, self.pending, partial)
        replace(self.state_path, encoded(self.state))

    def checkpoint(self):
        if time.monotonic() >= self.next_checkpoint:
            self.save(partial=True)
            self.next_checkpoint = time.monotonic() + 90

    def navigation(self):
        pos = self.state.get("source", 0)
        source = SOURCES[pos % len(SOURCES)]
        try:
            links = {}
            names = read_directory(self.api, source, links)
        except (ValueError, Unavailable):
            print(f"Directory {source} unavailable; rotating to the next source.")
        else:
            for key, paths in links.items():
                prior = set(self.recommended.get(key, []))
                updated = prior | {path for path in paths if skill_path(path)}
                if updated != prior:
                    self.recommended[key] = sorted(updated)
                    self.empty.pop(key, None)
                    if key in self.rows and updated.difference(prior).difference(
                            s["path"] for s in self.rows[key]["skills"]):
                        self.recheck[key] = True
            seen = set(self.rows) | set(self.empty) | {r.lower() for r in self.pending}
            added = 0
            for name in names:
                key = name.lower()
                if REPO.fullmatch(name) and key not in seen:
                    self.pending.append(name)
                    seen.add(key)
                    added += 1
            print(f"Directory {source}: {len(names)} links, {added} new candidates.")
        self.state["source"] = (pos + 1) % len(SOURCES)

    def inspect(self, repo, *, headers=0, manual=False):
        key = repo.lower()
        if key in self.excluded:
            if repo in self.pending:
                self.pending.remove(repo)
            return
        previous = self.rows.get(key)
        previous_cursor = self.progress.get(key)
        queued = deque()
        if not REPO.fullmatch(repo):
            raise ValueError("Invalid queued repository")
        try:
            if key not in self.metadata:
                self.metadata[key] = self.api.get("repos/" + repo)
            row = scan(self.api, repo, previous, headers, self.progress, metadata=self.metadata[key],
                       deferred=queued, inflight=self.inflight,
                       recommended=self.recommended.get(key, ()), recheck=key in self.recheck)
        except (Unavailable, KeyError, TypeError, ValueError):
            self.failed += 1
            self.unavailable.add(key)
            if not manual and repo in self.pending:
                self.pending.remove(repo)
                tries = self.attempts.pop(key, 0) + 1
                if tries < 3:
                    self.attempts[key] = tries
                    self.pending.append(repo)
            self.inflight.pop(key, None)
            self.visited.add(key)
            return
        prior_size = len(previous["skills"]) if previous else 0
        size = len(row["skills"])
        if (self.count + size - prior_size > MAX_SKILLS or
                (not previous and size and len(self.rows) >= 25_000)):
            # YY rejects an oversized snapshot as a whole. Retain this source
            # in the queue instead of publishing something no client can open.
            if previous_cursor is None:
                self.progress.pop(key, None)
            else:
                self.progress[key] = previous_cursor
            if repo in self.pending:
                self.pending.remove(repo)
                self.pending.append(repo)
            self.visited.add(key)
            self.unavailable.add(key)
            self.partial = True
            print("Client snapshot safety limit reached. Retaining prior entries.")
            return
        self.headers.extend(queued)
        self.recheck.pop(key, None)
        self.count += size - prior_size
        if size:
            self.rows[key] = row
            self.empty.pop(key, None)
        else:
            self.rows.pop(key, None)
            self.empty[key] = row["updatedAt"]
            self.missing += 1
        self.checked += 1
        self.attempts.pop(key, None)
        self.inflight.pop(key, None)
        if repo in self.pending:
            self.pending.remove(repo)
        self.visited.add(key)
        self.checkpoint()

    def read_headers(self, floor=None):
        # Rotate repositories instead of consuming all the allowance on the
        # first large package. A Pause leaves the unprocessed blob in todo.
        while self.headers and (floor is None or self.api.remaining > floor):
            repo, cursor, tasks = self.headers.popleft()
            enrich_one(self.api, repo, cursor, tasks.popleft())
            self.inspected += 1
            if tasks:
                self.headers.append((repo, cursor, tasks))
            self.checkpoint()

    def refresh_order(self):
        keys = sorted(self.old)
        after = self.state.get("refreshAfter")
        if not after:
            start = self.state["refresh"] % max(len(keys), 1)
        else:
            start = next((i for i, key in enumerate(keys) if key > after), 0)
        return keys[start:] + keys[:start]

    def check_existing(self, key, **options):
        self.inspect(self.old[key]["repo"], **options)
        self.state["refresh"] += 1
        self.state["refreshAfter"] = key

    def bounded(self, limit, seed_only):
        """An explicit local --limit is for diagnostics and reproducible tests."""
        if seed_only:
            for name in list(SEEDS)[:limit]:
                self.inspect(name, manual=True)
            return
        if len(self.pending) < limit:
            self.metadata = discover(self.api, self.state, self.old, limit)
        existing = self.refresh_order()
        size = min(len(self.pending), limit - min(len(existing), limit // 5))
        budget = 2 if getattr(self.api, "anonymous", False) else 10
        for repo in candidate_batch(self.pending, self.metadata, size):
            self.inspect(repo, headers=budget)
        for key in existing[:limit - size]:
            self.check_existing(key, headers=budget)
        self.read_headers()

    def discover_new(self, floor):
        available = self.api.remaining - floor
        if available <= 0 or self.full():
            return
        target = max(1, available // 2)
        # Enqueue the rotating directory before filling the rest of the queue
        # with search pages so its links have a fair turn in this very run.
        if len(self.pending) <= 2 * target:
            self.navigation()
        if len(self.pending) < target:
            self.metadata.update(discover(self.api, self.state, self.rows, target))
        # One queue pass can contain any number of repositories. Stop on
        # actual calls, not an estimated number of successful repositories.
        order = candidate_batch(self.pending, self.metadata, len(self.pending))
        for repo in order:
            if self.api.remaining <= floor or self.full():
                break
            if repo.lower() not in self.visited:
                self.inspect(repo)

    def full(self):
        if self.count >= MAX_SKILLS or len(self.rows) >= 25_000:
            self.partial = True
            return True
        return False

    def enrich(self, floor):
        keys = sorted(self.rows)
        marker = self.state.get("enrichAfter", "")
        keys = [k for k in keys if k > marker] + [k for k in keys if k <= marker]
        # A rotating slice per repository amortizes the public revision check.
        # Bootstrap pre-upgrade rows by reading their tree once. Later passes
        # resume directly from the recorded, verified blob ids.
        for key in keys:
            if self.api.remaining <= floor:
                return
            row = self.rows[key]
            if not summaries_allowed(row):
                continue
            cursor = self.progress.get(key, {})
            if not cursor.get("todo") and ("todo" in cursor or all(
                    s["description"] or s["path"] in cursor.get("inspected", {}) for s in row["skills"])):
                continue
            if key in self.unavailable:
                continue
            repo = row["repo"]
            if key in self.visited:
                queue_saved(self.api, repo, cursor, {s["path"]: s for s in row["skills"]},
                            8, self.headers)
            else:
                self.inspect(repo, headers=8)
            self.read_headers(floor)
            self.state["enrichAfter"] = key

    def review_licenses(self, floor):
        # Migrate legacy rows with no SPDX id, including dormant repositories.
        # At most one tree plus three blobs per revision. A failed read is retried
        # on a later rotation. Never cache transient failures as missing licenses.
        keys = sorted((key for key, row in self.rows.items()
                       if not identified(row) and not row.get("licenseStatus")),
                      key=lambda k: (-self.rows[k]["stars"], k))
        last = self.state.get("licenseAfter")
        if last in keys:
            pos = keys.index(last) + 1
            keys = keys[pos:] + keys[:pos]
        for key in keys:
            if self.api.remaining - floor < 4:
                break
            row = self.rows[key]
            repo, rev = row["repo"], row["commit"]
            if not REPO.fullmatch(repo) or not SHA.fullmatch(rev):
                continue
            try:
                tree = self.api.get(f"repos/{repo}/git/trees/{rev}")
                evidence = resolve_tree(self.api, repo, tree)
            except Unavailable:
                self.state["licenseAfter"] = key
                continue
            self.rows[key] = public_record({**row, **evidence})
            self.checked += 1
            self.checkpoint()

    def hourly(self):
        api = self.api
        start = api.remaining
        if start <= 0:
            raise Pause("No requests available above the reserve")
        refresh = start * 15 // 100
        fill = start * 25 // 100
        if start >= 40:
            self.review_licenses(start - start // 10)
        self.discover_new(refresh + fill)
        after_new = api.remaining
        self.enrich(max(refresh, after_new - fill))
        after_fill = api.remaining
        for key in self.refresh_order():
            if api.remaining <= max(0, after_fill - refresh):
                break
            if key not in self.visited:
                self.check_existing(key)
        print(f"Core usage: discovery {start - after_new}, descriptions {after_new - after_fill}, "
              f"refresh {after_fill - api.remaining}; spare {api.remaining}.", flush=True)
        # Spend idle shares only after all three phases have had an opportunity.
        if api.remaining and self.pending:
            for repo in candidate_batch(self.pending, self.metadata, len(self.pending)):
                if api.remaining <= 0 or self.full():
                    break
                if repo.lower() not in self.visited:
                    self.inspect(repo)
        if api.remaining:
            self.read_headers(0)
            self.enrich(0)


def collect(api, folder, limit=None, seed_only=False, *, allow_checkpoint=False):
    batch = Batch(api, folder)
    before = encoded(batch.state)
    if not seed_only:
        batch.pending[:] = [r for r in batch.pending if r.lower() not in batch.old]
    try:
        if seed_only or limit is not None:
            batch.bounded(limit or len(SEEDS), seed_only)
        else:
            batch.hourly()
    except Pause as exc:
        batch.partial = True
        print(exc)
    if len(batch.empty) > MAX_EMPTY:
        batch.state["empty"] = dict(sorted(batch.empty.items(), key=lambda item: item[1])[-MAX_EMPTY:])
    print(f"Checked {batch.checked} repositories, {batch.failed} unavailable, "
          f"{len(batch.rows)} indexed, {batch.count} skills.")
    print(f"Added {len(batch.rows.keys() - batch.old.keys())} packages, "
          f"removed {len(batch.old.keys() - batch.rows.keys())}, "
          f"{batch.missing} repositories without eligible skills.")
    print(f"Inspected {batch.inspected} skill headers, {len(batch.pending)} repositories pending.")
    if not batch.checked or not batch.rows:
        if not seed_only:
            if before != encoded(batch.state) and batch.rows:
                replace(batch.state_path, encoded(batch.state))
            if allow_checkpoint and batch.rows:
                batch.save(partial=True)
                print("Saved discovery progress. Keeping previous snapshot.")
                return 0
        print("No usable update. Keeping previous snapshot.")
        return 1
    batch.save(partial=batch.partial)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default=ROOT / "data", type=Path)
    parser.add_argument("--anonymous", action="store_true", help="Ignore GITHUB_TOKEN")
    parser.add_argument("--seed-only", action="store_true", help="Only inspect the curated public repositories")
    parser.add_argument("--limit", type=int, help="Optional local diagnostic cap. Default: follow live API budgets.")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    api = GitHub(None if args.anonymous else os.environ.get("GITHUB_TOKEN"))

    def stop(*_):
        api.stopping = True

    previous = {sig: signal.signal(sig, stop) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        api.probe()
        return collect(api, args.data_dir, args.limit, args.seed_only, allow_checkpoint=True)
    except (Unavailable, Pause):
        print("Cannot verify GitHub allowance. Leaving catalog intact.")
        return 1
    except (OSError, EOFError, ValueError, KeyError, TypeError, RecursionError):
        print("Catalog or local state invalid. Refusing to publish.")
        return 1
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


if __name__ == "__main__":
    raise SystemExit(main())
