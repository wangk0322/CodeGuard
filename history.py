"""Local Git provenance and compact review history. Never included in AI requests."""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
import re

from context import git, redact

REPOS = {'frontend.git': '前端', 'backend.git': '后端'}
STATUS = {'A': '新增', 'M': '修改', 'D': '删除', 'T': '类型变更'}
LEGACY_ENTRY = re.compile(r'^([0-9a-fA-F]{4,64})  (.+?) · (.*)$')
OID = re.compile(r'(?:[a-f0-9]{40}|[a-f0-9]{64})')


def read_commits(repo, old, new, self_ids=()):
    """One NUL-delimited Git walk per branch. Keep email only for the local skip check."""
    if old == new:
        return [], False
    if not OID.fullmatch(new) or (old and not OID.fullmatch(old)):
        raise ValueError('无效的 Git 版本号。')
    scope = [old + '..' + new] if old else ['-1', new]
    raw = git(repo, 'log', '--no-show-signature', '--no-notes', '--no-color', '--no-ext-diff', '--no-textconv',
              '--no-renames', '--name-status', '--diff-merges=off', '--root', '-z',
              '--date=format-local:%Y-%m-%d %H:%M:%S',
              '--format=%x00%H%x00%P%x00%ad%x00%an%x00%ae%x00%s', *scope, exact=True)
    boundary = repo / 'shallow'
    shallow = set(boundary.read_text(encoding='ascii').splitlines()) if boundary.exists() else set()
    fields = raw.split('\0')
    own = bool(raw and self_ids)
    commits = []
    i = 0
    while i < len(fields)-1:
        if fields[i] or i+6 >= len(fields):
            raise ValueError('无法解析 Git 提交记录。')
        sha, parents, when, author, email, subject = fields[i+1:i+7]
        own = own and bool(email) and email.casefold() in self_ids
        i += 7
        paths = []
        while i < len(fields)-1 and fields[i]:
            status = fields[i].strip()
            if status not in STATUS or not fields[i+1]:
                raise ValueError('无法解析 Git 变更路径。')
            paths.append([status, fields[i+1]])
            i += 2
        merge = len(parents.split()) > 1
        # A shallow boundary looks like an initial commit. Its entire tree is not an edit.
        commits.append(dict(repo=repo.name, sha=sha, time=when, author=author.strip() or '未知作者',
                            subject=redact(subject)[:200], merge=merge,
                            paths=None if merge or sha in shallow else paths))
    return commits, own


def legacy_commits(report):
    entries = []
    repo = ''
    for line in report.get('log', []):
        match = LEGACY_ENTRY.match(line)
        if match:
            sha, name, subject = match.groups()
            entries.append(dict(repo=repo, sha=sha, author=name, subject=subject, paths=None))
        elif ' → ' in line:
            repo = next((k for k, v in REPOS.items() if line.startswith(v + ' · ')), '')
    return entries


def recover_commits(report, mirrors):
    """Read historical endpoints from local mirrors only. Never use today's branch tip."""
    original = legacy_commits(report)
    recovered = {}
    for change in report.get('changes', []):
        name = change.get('repo')
        old, new = change.get('before'), change.get('after')
        if name not in REPOS or not isinstance(old, str) or not isinstance(new, str) or old == new:
            continue
        for repo in mirrors.glob('*/' + name):
            try:
                commits, _ = read_commits(repo, old, new)
            except (OSError, ValueError, RuntimeError):
                continue
            if commits:
                recovered[name] = commits
                break
    if not recovered:
        return original
    return [c for group in recovered.values() for c in group] + [
        c for c in original if c['repo'] not in recovered]


def unique_authors(names):
    unique = {}
    for name in names:
        if isinstance(name, str) and name.strip():
            unique.setdefault(name.strip().casefold(), name.strip())
    return list(unique.values())


def report_authors(report):
    if 'authors' in report:
        return unique_authors(report['authors'])
    commits = report['commits'] if 'commits' in report else legacy_commits(report)
    return unique_authors(c['author'] for c in commits)


def grouped_commits(commits):
    by_name = {}
    for commit in commits:
        by_name.setdefault(commit['author'].casefold(), []).append(commit)
    return list(by_name.values())


def commit_title(commit):
    parts = [REPOS.get(commit['repo'], ''), commit.get('time', ''), commit['sha'][:9]]
    if commit.get('merge'):
        parts.append('合并提交')
    elif commit.get('paths') is None:
        parts.append('文件明细不可用')
    else:
        parts.append(f"{len(commit['paths'])} 个文件")
    return '  ·  '.join(part for part in parts if part)


def changed_paths(commit):
    for status, path in commit.get('paths') or []:
        yield f'{STATUS.get(status, status)}  {path}'


def duration(seconds):
    if seconds is None:
        return '—'
    minutes, seconds = divmod(round(seconds), 60)
    return f'{minutes:02d}:{seconds:02d}'


@dataclass
class Record:
    filename: str
    when: datetime
    result: str
    provider: str
    authors: list
    scope: str
    file_count: int
    risks: Counter
    elapsed: str

    @classmethod
    def from_report(cls, filename, report):
        files = report.get('files', {})
        sides = [label for name, label in REPOS.items() if files.get(name)]
        scope = '前后端' if len(sides) == 2 else sides[0] if sides else '—'
        return cls(filename, datetime.fromisoformat(report['time']), report['result'],
                   report.get('provider', 'Codex'), report_authors(report), scope,
                   sum(len(paths) for paths in files.values()),
                   Counter(issue['level'] for issue in report.get('findings', [])),
                   duration(report.get('elapsed')))

    def values(self, selected_author=''):
        names = self.authors
        if len(names) > 1:
            author = f'{selected_author} 等 {len(names)} 人' if selected_author else f'{len(names)} 人 · 查看明细'
        else:
            author = names[0] if names else '—'
        risks = '  '.join(f'{level}{self.risks[level]}' for level in '高中低' if self.risks[level])
        if not risks:
            risks = '—' if self.result in ('已跳过', '未完成') else '0'
        return (self.when.strftime('%m-%d %H:%M:%S'), author, self.scope, self.file_count,
                risks, self.provider, self.elapsed)
