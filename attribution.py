"""Associate findings with local Git evidence without sending authors to a model."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
import re

from context import git
from history import OID, REPOS, STATUS
from tasks import check_cancelled


# Parse locations only. Paths and revisions passed to Git come from the scan.
_LOCATION = re.compile(
    r'(?<![\w./@-])(?:(frontend\.git|backend\.git|前端|后端)\s*[/：:]\s*)?'
    r'(?:\./)?("[^"\n]+"|[\w@.$+/-]+\.[a-zA-Z0-9]+)(?![\w./-])')
_RANGE = re.compile(r'\s*[Ll]?(\d{1,8})(?:\s*[-~–—至]\s*[Ll]?(\d{1,8}))?')
_BLAME = re.compile(r'^([a-f0-9]{40,64}) \d+ (\d+) (\d+)$', re.M)
NOTICE = '关联依据为本批 Git 记录。命中改动行表示该行的最后修改，不能单独证明问题原因。'


def _ranges(intervals):
    result = []
    for start, end in sorted(set(intervals)):
        if result and start <= result[-1][1] + 1:
            result[-1] = (result[-1][0], max(end, result[-1][1]))
        else:
            result.append((start, end))
    return result


def _locations(text, files):
    text = text.replace('\\', '/').replace(chr(96), '')
    found = {}
    for match in _LOCATION.finditer(text):
        prefix, path = match.groups()
        path = path.strip('"')
        repo = {'前端': 'frontend.git', '后端': 'backend.git'}.get(prefix, prefix)
        choices = [key for key in files if not repo or key[0] == repo]
        candidates = [key for key in choices if key[1] == path]
        if not candidates and '/' not in path:
            candidates = [key for key in choices if key[1].endswith('/' + path)]
        if len(candidates) != 1:
            continue
        intervals = found.setdefault(candidates[0], [])
        rest = text[match.end():].lstrip()
        if rest.startswith((':', '：', '#')):
            rest = rest[1:]
            while (span := _RANGE.match(rest)):
                start, end = int(span[1]), int(span[2] or span[1])
                if 0 < start <= end:
                    intervals.append((start, end))
                rest = rest[span.end():].lstrip()
                if not rest.startswith(('、', ',', '，')):
                    break
                rest = rest[1:]
    return found


def _blame(repos, change, path, ranges):
    """Query all cited ranges of one file together, without returning raw source."""
    old, new = change.get('before'), change.get('after')
    if (not isinstance(old, str) or not isinstance(new, str) or old == new
            or not OID.fullmatch(new) or (old and not OID.fullmatch(old))):
        return []
    args = []
    grouped = _ranges(ranges)
    if len(grouped) > 128:
        grouped = [(grouped[0][0], grouped[-1][1])]
    for start, end in grouped:
        args.extend(['-L', f'{start},{end}'])
    for repo in repos:
        check_cancelled()
        try:
            raw = git(repo, '--literal-pathspecs', 'blame', '--incremental', '--no-textconv',
                      *args, old + '..' + new if old else new, '--', path, timeout=15)
        except (RuntimeError, OSError, ValueError):
            continue
        return [(sha, int(line), int(line)+int(count)-1) for sha, line, count in _BLAME.findall(raw)]
    return []


def link_findings(report, mirrors, workspace=None):
    """Only associate authors with files they touched in this review."""
    changes = {c['repo']: c for c in report.get('changes', []) if c.get('repo') in REPOS}
    files = {(repo, path) for repo, paths in report.get('files', {}).items()
             if repo in REPOS for path in paths}
    edits = defaultdict(dict)
    for c in report.get('commits', []):
        if c.get('merge'):
            continue
        for status, path in c.get('paths') or []:
            key = (c['repo'], path)
            if key in files:
                edits[key][c['sha']] = status

    locations = [_locations(item['location'], files) for item in report['findings']]
    requested = defaultdict(list)
    for targets in locations:
        for key, ranges in targets.items():
            if ranges and key[0] in changes and any(s != 'D' for s in edits[key].values()):
                requested[key].extend(ranges)

    blame = {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = {}
        for key, ranges in requested.items():
            check_cancelled()
            repo, path = key
            roots = [workspace / repo] if workspace else list(mirrors.glob('*/' + repo))
            jobs[key] = pool.submit(copy_context().run, _blame, roots, changes[repo], path, ranges)
        for key, job in jobs.items():
            blame[key] = job.result()

    linked = []
    for item, targets in zip(report['findings'], locations):
        links = []
        for key, ranges in targets.items():
            hits = defaultdict(list)
            for sha, first, last in blame.get(key, []):
                if sha not in edits[key] or edits[key][sha] == 'D':
                    continue
                for a, b in ranges:
                    if first <= b and a <= last:
                        hits[sha].append((max(a, first), min(b, last)))
            for sha in hits or edits[key]:
                lines = '、'.join(str(a) if a == b else f'{a}-{b}' for a, b in _ranges(hits.get(sha, [])))
                links.append(dict(repo=key[0], path=key[1], sha=sha, lines=lines,
                                  action=STATUS.get(edits[key][sha], '变更')))
        linked.append(dict(item, git_links=links))
    return linked


def link_descriptions(issue, index):
    details = []
    for link in issue.get('git_links', []):
        commit = index.get((link['repo'], link['sha']))
        if not commit:
            continue
        lines = link['lines']
        kind = '命中改动行' if lines else '仅同文件 · 待核实'
        location = f"{link.get('action', '变更')}  {REPOS[link['repo']]} / {link['path']}"
        if lines:
            location += f' 第 {lines} 行'
        details.append(f"{kind}  ·  {commit['author']}  ·  {link['sha'][:9]}  ·  {commit['subject']}\n{location}")
    return details or ['未定位到可核实的本批提交。']


def linked_risks(findings):
    links = defaultdict(list)
    for number, issue in enumerate(findings, 1):
        per_commit = {}
        for link in issue.get('git_links', []):
            key = (link['repo'], link['sha'])
            per_commit[key] = per_commit.get(key, False) or bool(link['lines'])
        for key, exact in per_commit.items():
            match = '命中改动行' if exact else '仅同文件 · 待核实'
            links[key].append(f"风险 {number:02} · {issue['level']}风险 · {issue['feature']}（{match}）")
    return links
