"""One independent pair of remote branches per monitoring profile."""
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

import providers
from tasks import check_cancelled
from context import collect_batches, add_references, git, redact

DATA = Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'CodeGuard'
LABELS = {'frontend': '前端', 'backend': '后端'}
DEFAULT = dict(frontend='', backend='', frontend_branch='', backend_branch='',
               identity='', ignore_self=False, minutes='5', focus='', provider='codex',
               codex_model='', cursor_model='', agy_model=providers.DEFAULT_MODEL,
               alerts_only=True, active=False, startup=False)


def load(path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding='utf-8-sig'))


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
    if old == new:
        return [], False, False
    scope = [old + '..' + new] if old else ['-1', new]
    log = git(repo, 'log', '--no-show-signature', '--format=%h%x00%ae%x00%an%x00%s', *scope)
    rewind = bool(old and git(repo, 'rev-list', '-1', new + '..' + old))
    own = bool(log and self_ids and not rewind)
    entries = []
    for row in log.splitlines():
        parts = row.split('\0', 3)
        if len(parts) != 4:
            own = False
            continue
        sha, email, author, subject = parts
        own = own and email.casefold() in self_ids
        if len(entries) < 100:
            entries.append(f'{sha}  {author} · {redact(subject)[:200]}')
    if len(log.splitlines()) > 100:
        entries.append('仅展示前 100 条提交')
    return entries, own, rewind


# Only completed parts of a failed multi-part scan are retained, never raw source.
# A change in scope, code, provider or instructions invalidates the reuse key.
_pending = {}


def review_batches(config, workspace, batches, status, manual, preview=None):
    tool = config['provider']
    model = providers.selected_model(config)
    name = providers.model_label(tool, model) if model else providers.PROVIDERS[tool].name
    total = len(batches)
    reports = []
    for i, batch in enumerate(batches, 1):
        check_cancelled()
        label = f'第 {i}/{total} 批' if total > 1 else '变更分析'
        focus = config['focus']
        key = None
        if total > 1:
            focus += (f'\n本次分批审查，{label}。changed 是总清单。只检查本批 diff，'
                      '其他文件另批审查，无需因分批而标记未完成。')
            if any(x.get('segmented') for x in batch):
                focus += '标注 segmented 的文件只提供本批局部差异，不能因其他段未出现判定功能被删除。'
            if not manual:
                payload = json.dumps([tool, model, focus, batch], ensure_ascii=False).encode()
                key = hashlib.sha256((providers.SKILL.parent/'automatic.txt').read_bytes() + payload).digest()
                if key in _pending:
                    reports.append(_pending[key])
                    continue
        status(f'{label}，正在提取关联代码')
        evidence = add_references(workspace, batch)
        sizes = ' / '.join(f"{LABELS[Path(item['repo']).stem]} {item['diff'].count('diff --git ')} 文件"
                           for item in evidence if item['diff'])
        refs = sum(len(x.get('related_after', {})) for x in evidence)
        if preview is not None:
            preview.append((f'第 {i}/{total} 批 · {sizes} / 关联 {refs} 文件',
                            providers.make_task(tool, evidence, focus)))
            continue
        status(f"{name} 审查中 · {label + ' · ' if total > 1 else ''}{sizes} / 关联 {refs} 文件")
        check_cancelled()
        part = providers.review(tool, workspace, evidence, focus, model)
        if total == 1:
            return part
        reports.append(part)
        if not part['complete']:
            break
        if key:
            if len(_pending) >= 32:
                _pending.pop(next(iter(_pending)))
            _pending[key] = part

    if preview is not None:
        return
    complete = len(reports) == total and all(r['complete'] for r in reports)
    if complete and not manual:
        _pending.clear()
    return dict(complete=complete,
                summary='\n'.join(f"第 {i}/{total} 批 · {r['summary']}" for i, r in enumerate(reports, 1)),
                limitations='\n'.join(dict.fromkeys(r['limitations'] for r in reports)),
                findings=[item for r in reports for item in r['findings']])


def scan(config, mode='poll', status=lambda msg: None, root=DATA, confirm=None):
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
    changes, log = [], []
    mine = bool(config['ignore_self'] and not manual)
    for key, new in current.items():
        repo = workspace / (key + '.git')
        if manual:
            parents = git(repo, 'rev-list', '--parents', '-1', new).split()
            old = parents[1] if len(parents) > 1 else ''
        else:
            old = previous[key]
        entries, own, rewind = describe(repo, old, new, identities(config))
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
        if len(batches) > 8 or any(x.get('segmented') for batch in batches for x in batch):
            if not confirm:
                raise ValueError(f'本次变更较大，共 {len(batches)} 批，未发送。请用「发送预览」查看，再点「立即检测」确认。')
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
                  changes=changes, files={x['repo']: x['changed'] for x in batches[0]})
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
    model = providers.model_label(report.get('provider', 'Codex').lower(), report.get('model')) if report.get('model') else ''
    lines = [f"{report['time']}    {report['kind']}    {report.get('provider', 'Codex')} {model}    {report['result']}",
             '', report['summary'], '']
    for index, item in enumerate(report['findings'], 1):
        lines.append(f"{index}. {item['level']}风险 · {item['feature']}    {item['confidence']}")
        for label, field in [('定位', 'location'), ('触发', 'trigger'), ('证据', 'evidence'),
                             ('修复', 'fix'), ('复验', 'verify')]:
            lines.append(f"{label}    {item[field]}")
        lines.append('')
    lines.extend(['审查范围与局限', report['limitations'], '仅静态审查。关联代码为按关键词检索的片段，未执行编译或测试。',
                  '', '版本及提交', *report['log'], '', '全部变更路径（含未审查的非源码和排除项）'])
    for repo, paths in report['files'].items():
        lines.extend(f'{repo} / {p}' for p in paths)
    return '\n'.join(lines)

