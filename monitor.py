"""One independent pair of remote branches per monitoring profile."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextvars import copy_context
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

import providers
from attribution import link_findings, link_descriptions
from tasks import check_cancelled
from context import MAX_BATCHES, collect_batches, add_references, git
from history import read_commits, report_authors, unique_authors
from storage import DATA

LABELS = {'frontend': '前端', 'backend': '后端'}
REVIEW_WORKERS = 2
DEFAULT = dict(frontend='', backend='', frontend_branch='', backend_branch='',
               identity='', ignore_self=False, minutes='15', auto_batches='16', focus='', provider='codex',
               codex_model='', cursor_model='', agy_model=providers.DEFAULT_MODEL,
               alerts_only=True, active=False, startup=False)


def load(path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding='utf-8-sig'))


def load_config(path):
    saved = load(path, {})
    # Once saved with the new controls, even a manually selected 5 stays at 5.
    if 'auto_batches' not in saved and saved.get('minutes') == '5':
        saved['minutes'] = DEFAULT['minutes']
    return {**DEFAULT, **saved}


def save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    with tmp.open('w', encoding='utf8') as fp:
        json.dump(obj, fp, ensure_ascii=False, indent=2)
        fp.flush()
        os.fsync(fp.fileno())
    tmp.replace(path)


def validate(config):
    if config['provider'] not in providers.PROVIDERS:
        raise ValueError('请选择已接入的审查工具。')
    providers.selected_model(config)
    if not any(config[x] for x in LABELS):
        raise ValueError('请至少选择一个有 origin 的 Git 项目目录。')
    if not config['minutes'].isascii() or not config['minutes'].isdigit() or not 1 <= int(config['minutes']) <= 1440:
        raise ValueError('检测间隔应为 1 至 1440 分钟。')
    batch_limit = config.get('auto_batches', DEFAULT['auto_batches'])
    if not batch_limit.isascii() or not batch_limit.isdigit() or not 1 <= int(batch_limit) <= MAX_BATCHES:
        raise ValueError(f'免确认上限应为 1 至 {MAX_BATCHES} 批。')
    if config['ignore_self'] and not identities(config):
        raise ValueError('忽略本人提交时，请填写你的 Git 邮箱。')
    if len(config['focus']) > 2000:
        raise ValueError('关注规则不能超过 2000 字。')
    for key, label in LABELS.items():
        if not config[key]:
            continue
        if not Path(config[key]).is_dir():
            raise ValueError(label + '目录不存在，请选择本地 Git 仓库。')
        branch = config[key + '_branch']
        if not branch or branch.startswith('-'):
            raise ValueError('请填写' + label + '远程分支名，例如 develop。')
        try:
            git(config[key], 'check-ref-format', 'refs/heads/' + branch)
        except RuntimeError:
            raise ValueError(label + '分支名称无效。') from None


def identities(config):
    return set(re.findall(r'[^;；,，\s]+', config['identity'].casefold()))


def resolve(config):
    result = {}
    for key, label in LABELS.items():
        if not config[key]:
            continue
        try:
            remote = git(config[key], 'remote', 'get-url', 'origin')
        except RuntimeError:
            raise ValueError(f'{label}目录不是 Git 仓库或未设置 origin。') from None
        if re.search(r'[\x00-\x20]', remote) and not Path(remote).is_absolute():
            raise ValueError(label + '远程地址格式异常。')
        if remote.lower().startswith(('https://', 'ssh://')):
            parsed = urlsplit(remote)
            if not parsed.hostname or parsed.password or parsed.query or parsed.fragment or (
                    parsed.scheme == 'https' and parsed.username):
                raise ValueError('请从 origin 地址中移除凭据或参数，使用 Git 凭据管理器或 SSH。')
        elif not (re.fullmatch(r'[\w.-]+@[\w.-]+:[\w./-]+', remote)
                  or Path(remote).is_absolute() and Path(remote).is_dir()):
            raise ValueError(label + '仅支持 HTTPS、SSH 或本地绝对路径 origin。')
        result[key] = (remote, config[key + '_branch'])
    return result


def fetch(repo, remote, branch):
    if not (repo / 'HEAD').exists():
        repo.mkdir(parents=True, exist_ok=True)
        git(repo, 'init', '--bare', '--template=')
    initial = not (repo / 'refs' / 'heads' / 'tracked').is_file() and not git(
        repo, 'for-each-ref', '--format=%(objectname)', 'refs/heads/tracked')
    args = ['fetch', '--quiet', '--no-tags', '--no-recurse-submodules', '--no-write-fetch-head']
    if initial:
        args.append('--depth=32')
    git(repo, *args, '--', remote, '+refs/heads/' + branch + ':refs/heads/tracked', timeout=600)
    return git(repo, 'rev-parse', '--verify', 'refs/heads/tracked^{commit}')


def describe(repo, old, new, self_ids):
    commits, own = read_commits(repo, old, new, self_ids)
    rewind = bool(old and old != new and git(repo, 'rev-list', '-1', new + '..' + old))
    entries = [f"{c['sha'][:9]}  {c['author']} · {c['subject']}" for c in commits[:100]]
    if len(commits) > 100:
        entries.append('仅展示前 100 条提交')
    return entries, commits, own and not rewind, rewind


class ConfirmationRequired(ValueError):
    """The change is valid but exceeds the configured unattended review budget."""


# Only completed parts of a failed multi-part scan are retained, never raw source.
# A change in scope, code, provider or instructions invalidates the reuse key.
_pending = {}


def review_batches(config, workspace, batches, status, manual, preview=None):
    tool = config['provider']
    model = providers.selected_model(config)
    name = providers.model_label(tool, model) if model else providers.PROVIDERS[tool].name
    total = len(batches)

    def prepare(i):
        check_cancelled()
        batch = batches[i]
        label = f'第 {i+1}/{total} 批' if total > 1 else '变更分析'
        focus = config['focus']
        if total > 1:
            focus += (f'\n本次分批审查，{label}。changed_count 是仓库变更文件总数。'
                      '以本批 diff 文件头为准，其他文件另批审查，无需因分批而标记未完成。')
            if any(x.get('segmented') for x in batch):
                focus += '标注 segmented 的文件只提供本批局部差异，不能因其他段未出现判定功能被删除。'
        status(f'{label}，正在提取关联代码')
        evidence = add_references(workspace, batch, compact=total > 1)
        sizes = ' / '.join(f"{LABELS[Path(item['repo']).stem]} {item['diff'].count('diff --git ')} 文件"
                           for item in evidence if item['diff'])
        refs = sum(len(x.get('related_after', {})) for x in evidence)
        return f'{label} · {sizes} / 关联 {refs} 文件', evidence, focus

    if preview is not None:
        for i in range(total):
            title, evidence, focus = prepare(i)
            preview.append((title, providers.make_task(tool, evidence, focus)))
        return

    def review_one(i):
        title, evidence, focus = prepare(i)
        status(f'{name} 审查中 · {title}')
        check_cancelled()
        return providers.review(tool, workspace, evidence, focus, model)

    if total == 1:
        return review_one(0)

    # Only the coordinating thread touches the cache and schedules more work.
    instructions = (providers.SKILL.parent / 'automatic.txt').read_bytes()
    reports = {}
    todo = []
    for i, batch in enumerate(batches):
        check_cancelled()
        payload = json.dumps([tool, model, config['focus'], total, i, batch], ensure_ascii=False).encode()
        key = hashlib.sha256(instructions + payload).digest()
        if not manual and key in _pending:
            reports[i] = _pending[key]
        else:
            todo.append((i, key))

    running = {}
    failure = None
    stopped = False
    with ThreadPoolExecutor(max_workers=REVIEW_WORKERS) as pool:
        while running or (todo and not stopped):
            while todo and not stopped and len(running) < REVIEW_WORKERS:
                check_cancelled()
                i, key = todo.pop(0)
                task = pool.submit(copy_context().run, review_one, i)
                running[task] = (i, key)
            done, _ = wait(running, return_when=FIRST_COMPLETED)
            for task in done:
                check_cancelled()
                i, key = running.pop(task)
                if (error := task.exception()) is not None:
                    failure = failure or error
                    stopped = True
                    continue
                part = task.result()
                reports[i] = part
                if not part['complete']:
                    stopped = True
                elif not manual:
                    if len(_pending) >= MAX_BATCHES:
                        _pending.pop(next(iter(_pending)))
                    _pending[key] = part
            if running:
                status(f'{name} 审查中 · 已返回 {len(reports)}/{total} 批，等待其余任务')
    check_cancelled()
    if failure:
        raise failure
    complete = not stopped and len(reports) == total
    if complete and not manual:
        _pending.clear()
    ordered = sorted(reports.items())
    return dict(complete=complete,
                summary='\n'.join(f"第 {i+1}/{total} 批 · {r['summary']}" for i, r in ordered),
                limitations='\n'.join(dict.fromkeys(r['limitations'] for _, r in ordered)),
                findings=[item for _, r in ordered for item in r['findings']])


def scan(config, mode='poll', status=lambda msg: None, root=DATA, confirm=None):
    started = time.monotonic()
    validate(config)
    sources = resolve(config)
    profile = hashlib.sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest()[:24]
    workspace = root / 'mirrors' / profile
    checkpoint = workspace / 'state.json'
    previous = load(checkpoint, {})
    # Independent bare stores can fetch concurrently. Checkpoint only after both succeed.
    def update(key):
        remote, branch = sources[key]
        return key, fetch(workspace / (key + '.git'), remote, branch)

    names = '、'.join(LABELS[key] for key in sources)
    status(f'正在同步{names}分支' if previous else f'首次同步{names}，需下载仓库副本')
    with ThreadPoolExecutor(max_workers=len(sources)) as pool:
        jobs = [pool.submit(copy_context().run, update, key) for key in sources]
        current = dict(job.result() for job in jobs)
    check_cancelled()

    manual = mode == 'latest'
    preview = mode == 'preview'
    if preview and not previous:
        return '首次增量检测只记录版本，不会向 AI 发送代码。', None
    if mode == 'reset' or (not previous and not manual):
        save(checkpoint, current)
        return '已记录当前远程版本，下次起检查新增提交。', None
    if not manual and previous == current:
        return '远程分支没有新增提交。', None

    status('正在核对提交记录')
    changes, log, commits = [], [], []
    mine = bool(config['ignore_self'] and not manual)
    for key, new in current.items():
        repo = workspace / (key + '.git')
        if manual:
            parents = git(repo, 'rev-list', '--parents', '-1', new).split()
            old = parents[1] if len(parents) > 1 else ''
        else:
            old = previous[key]
        entries, branch_commits, own, rewind = describe(repo, old, new, identities(config))
        commits.extend(branch_commits)
        if new != old:
            mine = mine and own
        title = f'{LABELS[key]} · {sources[key][1]}   {old[:9] or "首次"} → {new[:9]}'
        if old == new:
            title += '（关联参考）'
        if rewind:
            title += '（检测到回退或改写历史）'
        log.extend([title, *entries])
        changes.append(dict(repo=repo.name, before=old, after=new, rewritten=rewind))
    if mine:
        if preview:
            return '本批仅有本人提交，按设置不会发送给 AI。', None
        check_cancelled()
        save(checkpoint, current)
        return '本批仅有本人提交，已按设置跳过。', None

    status('正在提取代码差异')
    batches = collect_batches(workspace, changes)
    reviewed = any(x['diff'] for x in batches[0])
    if preview:
        if not reviewed:
            return '没有匹配的源码差异，不会发送给 AI。', None
        prompts = []
        review_batches(config, workspace, batches, status, False, preview=prompts)
        return f'预计发送 {len(prompts)} 批，本次预览未调用 AI。', prompts
    if reviewed:
        limit = int(config.get('auto_batches', DEFAULT['auto_batches']))
        if len(batches) > limit:
            if not confirm:
                raise ConfirmationRequired(f'共 {len(batches)} 批，超过免确认上限 {limit} 批。'
                                           '请点「立即检测」确认，或在「监控偏好」调整上限。')
            if not confirm(len(batches)):
                return '已取消发送，检测进度未更新。', None
            check_cancelled()
        report = review_batches(config, workspace, batches, status, manual)
    else:
        report = dict(summary='没有匹配的源码差异，未调用审查工具。', complete=True,
                      findings=[], limitations='本次只有非源码、排除项或没有净变化。')
    level = max((i['level'] for i in report['findings']), key=providers.LEVELS.index, default='')
    result = ('未完成' if not report['complete'] else level + '风险' if level else
              '未发现' if reviewed else '已跳过')
    now = datetime.now()
    report.update(time=now.strftime('%Y-%m-%d %H:%M:%S'), result=result,
                  model=providers.selected_model(config) if reviewed else '',
                  provider=providers.PROVIDERS[config['provider']].name if reviewed else '未调用',
                  kind='最近提交' if manual else '增量审查', log=log,
                  authors=unique_authors(c['author'] for c in commits), commits=commits,
                  changes=changes, files={x['repo']: x['changed'] for x in batches[0]})
    if report['findings']:
        status('正在从本地 Git 关联风险、改动行和提交人')
        report['findings'] = link_findings(report, root / 'mirrors', workspace)
    report['elapsed'] = round(time.monotonic() - started, 2)
    check_cancelled()
    save(root / 'reports' / (now.strftime('%Y%m%d-%H%M%S-%f') + '.json'), report)
    # Never acknowledge a partially reviewed pair, or move the cursor on manual rechecks.
    if report['complete'] and not manual:
        save(checkpoint, current)
    message = result + ' · ' + report['summary']
    if not report['complete']:
        message = '未完成，进度未更新 · ' + (report['limitations'] or report['summary'])
    return message, report


def details(report):
    index_by_sha = {(c['repo'], c['sha']): c for c in report.get('commits', [])}
    model = providers.model_label(report.get('provider', 'Codex').lower(), report.get('model')) if report.get('model') else ''
    lines = [f"{report['time']}    {report['kind']}    {report.get('provider', 'Codex')} {model}    {report['result']}",
             '', report['summary'], '']
    for index, item in enumerate(report['findings'], 1):
        lines.append(f"{index}. {item['level']}风险 · {item['feature']}    {item['confidence']}")
        lines.extend(link_descriptions(item, index_by_sha))
        for label, field in [('定位', 'location'), ('触发', 'trigger'), ('证据', 'evidence'),
                             ('修复', 'fix'), ('复验', 'verify')]:
            lines.append(f"{label}    {item[field]}")
        lines.append('')
    lines.extend(['审查范围与局限', report['limitations'], '仅静态审查。关联代码为按关键词检索的片段，未执行编译或测试。',
                  '', '版本及提交', *report['log'], '', '全部变更路径（含未审查的非源码和排除项）'])
    for repo, paths in report['files'].items():
        lines.extend(f'{repo} / {p}' for p in paths)
    return '\n'.join(lines)

