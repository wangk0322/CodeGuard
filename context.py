"""Generate bounded, line-numbered evidence without exposing a checkout to an agent."""
from pathlib import PurePosixPath
from itertools import islice
import json
import re

from providers import run

FILE_TYPES = ('java kt vue ts tsx js jsx mjs cjs py html xml sql json yml yaml '
              'properties scss css less gradle groovy sh bat cmd ps1 toml conf go'
              ).split()
FILTERS = ['*.' + s for s in FILE_TYPES] + ['*Dockerfile', '*pom.xml']
EXCLUDED = ['node_modules', 'dist', 'build', 'target', 'vendor', '.git', '.codex',
            '.agents', '.pnpm-store', 'coverage']
SKIP = ['*.min.js', '*.min.css', '*-lock.json', 'pnpm-lock.yaml', '*credentials*',
        '*secret*', '*keystore*', '*service-account*', '*.pem', '*.key', '*.p12', '*.jks', '.env*']
OMIT = [':(exclude,icase,glob)**/' + d + '/**' for d in EXCLUDED]
OMIT += [':(exclude,icase,glob)**/' + d for d in SKIP]
REDACTIONS = [
    (re.compile(r'(?i)(?:password|passwd|secret|api[-_]?key|token|private[-_]?key|authorization)["\x27]?\s*[:=]'), None),
    (re.compile(r'(?i)https?://[^/\s]+:[^/\s]+@'), 'https://[隐藏]@'),
    (re.compile(r'(?i)(?:sk-|ghp_|github_pat_|AKIA)[\w-]{12,}'), '[隐藏]'),
]
COMMON = set(('return public private protected import static class export default const function '
              'await async boolean string number String Integer Double Object List Array Long void '
              'this null true false data result value name type text style template script setup '
              'className index label table button from undefined props params query selected '
              'Mapping GetMapping PostMapping RequestMapping Override Service Component '
              'getId getStatus isEmpty reqVO selectById convertMap deleteByIds selectByIds '
              'deleteById updateById insertBatch selectList selectPage selectOne getList getPage '
              'isNotEmpty isBlank isNotBlank getCode getName getValue getData getResult getUserId '
              'getLoginUserId getTenantId createTime updateTime pageNo pageSize pageNum userId '
              'tenantId status createBy updateBy request response saveReqVO pageReqVO respVO '
              'baseMapper mapper BeanUtils CollUtil StrUtil ObjectUtil CommonResult PageResult '
              'Valid Schema Param ServiceImpl RestController RequestBody RequestParam PathVariable '
              'NotNull NotBlank DateTimeFormat PreAuthorize LocalDateTime BigDecimal ArrayList '
              'HashMap ResponseEntity HttpServletRequest HttpServletResponse formData formRef '
              'queryParams handleSubmit handleDelete handleCreate handleUpdate resetForm '
              'defineProps defineEmits onMounted modelValue isLoading computed reactive loading '
              'onClick elButton url path params options formatDate toString equals hashCode '
              'serialVersionUID size list message items code content remark description '
              'reqItem respItem pageResult responseBody requestBody requestParams resultList '
              'enabled disabled combined included revision direction required visible checked '
              'current currentUser currentPage source target options children createdAt updatedAt '
              'success failure deleted record element callback attributes instance context').lower().split())


def redact(text):
    if 'PRIVATE KEY-----' in text:
        return '[已略去含私钥的内容]'
    lines = []
    for line in text.splitlines():
        if REDACTIONS[0][0].search(line):
            lines.append(line[:1] + '[敏感配置行已隐藏]')
            continue
        for regex, replacement in REDACTIONS[1:]:
            line = regex.sub(replacement, line)
        lines.append(line)
    return '\n'.join(lines)


def git(repo, *args, **kwargs):
    return run(['git', '-c', 'core.quotePath=false', '-c', 'core.hooksPath=NUL',
                '-c', 'gc.auto=0', '-C', str(repo), *args], **kwargs)


def difference(repo, old, new):
    if old == new:
        return '', []
    base = (['diff', old, new] if old else
            ['show', '--format=', '--root', new])
    flags = ['--no-ext-diff', '--no-textconv', '--no-renames']
    paths = git(repo, *base, *flags, '--name-only', '-z').strip('\0').split('\0')
    if paths == ['']:
        return '', []
    if len(paths) > 1200:
        raise ValueError('变更超过 1200 个文件，请按较小范围手动审查后重新建立基线。')
    stats = git(repo, *base, *flags, '--numstat', '--', *FILTERS, *OMIT)
    lines = sum(int(n) for row in stats.splitlines() for n in row.split('\t')[:2] if n.isdecimal())
    if lines > 50000:
        raise ValueError('单仓变动超过 5 万行，未发送。请分段手动审查后重设基线。')
    # Keep all edits, but use Git's standard three context lines for bulk changes.
    diff = git(repo, *base, *flags, '-U3' if lines > 1200 else '-U6',
               '--', *FILTERS, *OMIT, exact=True)
    if 'PRIVATE KEY-----' in diff:
        raise ValueError('变更中疑似包含私钥，本批未发送，请在本地检查并处理。')
    return redact(diff), paths


MODULE = re.compile(r'(?:^|/)((?:[\w.-]+-)?module-[\w.-]+)(?:/|$)')
ROUTE = re.compile(r"""["'\x60](/[\w-]+(?:/[\w{}.-]+)*)""")
FIELD = re.compile(
    r'(?:\b(?:private|protected|public)\s+(?:final\s+)?[\w<>,.?\[\]]+\s+'
    r'|\b(?:String|Integer|Long|Boolean|Double|BigDecimal|LocalDateTime)\s+'
    r'|\.|["\x27]?(?=\b[a-z]\w*["\x27]?\??\s*:)|(?:prop|dataIndex|JsonProperty|JsonAlias)\s*[=(]\s*["\x27])'
    r'([a-z]\w{3,})\b(?!\s*[\(.])')


def module(path):
    match = MODULE.search(path)
    return re.sub(r'-(?:api|biz|server)$', '', match[1]) if match else ''


def symbols(diff, external=False):
    scores = {}
    def add(word, score):
        if word.lower() not in COMMON and 4 <= len(word) < 100:
            scores[word] = max(scores.get(word, 0), score)

    for block in re.split(r'(?=^diff --git )', diff, flags=re.M):
        bases = set()
        for line in block.splitlines():
            if line.startswith('diff --git '):
                stem = PurePosixPath(line).stem
                if not external and re.fullmatch(r'[A-Z]\w{4,}', stem):
                    add(stem, 9)
                continue
            if not line.startswith(('+', '-', ' ')) or line.startswith(('+++', '---')):
                continue
            if re.match(r'\s*(?:import |package |//|/\*|\*)', line[1:]):
                continue
            for path in ROUTE.findall(line):
                if '@RequestMapping' in line:
                    bases.add(path.rstrip('/'))
                if path.count('/') >= 2 and not path.startswith(('/src/', '/assets/')):
                    add(path, 14)
                if 'Mapping' in line and '@RequestMapping' not in line:
                    for base in sorted(bases):
                        add(base + path, 15)
            if line.startswith(' '):
                continue
            for word in FIELD.findall(line):
                if external and word.endswith(('Service','Mapper','Repository','Controller','Utils','DAO','DTO','VO')):
                    continue
                if re.search(r'[A-Z_]', word) or len(word) >= 7:
                    add(word, 11 + int(line.startswith('-')))
            for suffix in re.findall(r'\.(?:get|set)([A-Z]\w{4,})\s*\(', line):
                add(suffix[0].lower() + suffix[1:], 10)
            if not external:
                for word in re.findall(r'\b[A-Z][a-z]\w*[A-Z]\w*\b', line):
                    add(word, 8)
    return sorted(scores, key=scores.get, reverse=True)[:20]


def read_blobs(repo, rev, paths):
    if not paths:
        return
    # -z separates input paths even if they contain newlines. Output sizes count
    # bytes, so decode only after extracting an entire blob, including CRLF.
    queries = ''.join(rev + ':' + path + '\0' for path in paths)
    data = git(repo, 'cat-file', '--batch', '-z', prompt=queries, binary=True)
    offset = 0
    for path in paths:
        start = data.index(b'\n', offset) + 1
        header = data[offset:start].split()
        if len(header) != 3 or header[1] != b'blob':
            raise ValueError('无法读取关联文件，进度未更新。')
        end = start + int(header[2])
        if data[end:end+1] != b'\n':
            raise ValueError('Git 返回的文件内容不完整，进度未更新。')
        offset = end + 1
        yield path, data[start:end].decode('utf8', 'replace')


def references(repo, rev, words, changed, budget, modules, domains):
    if not words or not budget:
        return {}
    # Restrict the Git search itself when the changed backend module is known.
    filters = FILTERS
    if modules:
        filters = [f':(glob)**/{m}*/**' for m in sorted(modules)]
    def matching(terms):
        matches = git(repo, 'grep', '--no-textconv', '-l', '-z', '-I', '-F', '-f', '-', rev,
                      '--', *filters, *OMIT, prompt='\n'.join(terms) + '\n', no_match=True)
        candidates = (s[len(rev)+1:] for s in matches.split('\0') if s.startswith(rev + ':'))
        return {p for p in candidates if p not in changed and (not modules or
                (module(p) in modules and p.rsplit('.', 1)[-1] in FILE_TYPES))}

    paths = {p for p in matching(words) if '.config.' not in p and not p.endswith('.d.ts')}
    routes = [s for s in words if '/' in s]
    direct = matching(routes) & paths if routes and routes != words else paths if routes else set()
    # Routes can span modules. For field-only matches prefer the business area
    # (e.g. demo-module-order -> src/views/.../order/) over unrelated pages.
    nearby = {p for p in paths if any(domain in p.lower() for domain in domains)}
    if nearby:
        paths = direct | nearby
    specific = [s for s in words if len(s) >= 11 and re.search('[A-Z_]', s)]
    priority = matching(specific) if len(paths) > 8 and specific else set()
    paths = sorted(paths, key=lambda p: (p not in direct, p not in priority,
                   not p.endswith(('.vue', '.ts', '.js', '.java')), len(p), p))
    snippets = {}
    patterns = [re.compile(re.escape(w) if '/' in w else r'\b' + re.escape(w) + r'\b') for w in words]
    for path, data in read_blobs(repo, rev, paths[:12]):
        if budget <= 0:
            break
        if len(data) > 600000:
            continue
        lines = redact(data).splitlines()
        hits = (j for pattern in patterns for j, line in enumerate(lines) if pattern.search(line))
        indices = sorted({k for j in islice(hits, 4) for k in range(max(0, j-2), min(len(lines), j+3))})
        excerpt = '\n'.join(f'{i+1} {lines[i][:300]}' for i in indices)[:min(1800, budget)]
        if excerpt:
            snippets[path] = excerpt
            budget -= len(excerpt)
            if len(snippets) == 8:
                break
    return snippets


MAX_DIFF = 115000
MAX_BATCHES = 32


def split_file(block):
    """Split oversized diffs on lines, retaining file headers and both line counters."""
    header, *hunks = re.split(r'(?=^@@ -)', block, flags=re.M)
    if not hunks or len(header) > 4000:
        raise ValueError('无法定位超大文件的差异行，未发送。')
    fragment = header
    used = 0
    for hunk in hunks:
        title, _, body = hunk.partition('\n')
        match = re.match(r'@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@', title)
        if not match:
            raise ValueError('无法定位变更行号，未发送。')
        old = int(match[1]) + int(match[2]=='0')
        new = int(match[3]) + int(match[4]=='0')
        lines = []
        left = right = 0
        def section():
            return (f'@@ -{old - int(not left)},{left} +{new - int(not right)},{right} @@\n'
                    + ''.join(lines))
        for line in body.splitlines(keepends=True):
            size = len(json.dumps(line, ensure_ascii=False))
            if size > 100000:
                raise ValueError('单行内容超出审查上限，未发送。')
            if used + size > 100000 and not line.startswith('\\'):
                yield fragment + (section() if lines else '')
                old += left
                new += right
                fragment, lines = header, []
                used = left = right = 0
            lines.append(line)
            used += size
            left += line.startswith((' ', '-'))
            right += line.startswith((' ', '+'))
        fragment += section()
        used += 56
    if fragment != header:
        yield fragment


def collect_batches(workspace, revisions):
    items = []
    for info in revisions:
        patch, paths = difference(workspace / info['repo'], info['before'], info['after'])
        items.append(dict(**info, diff=patch, changed=paths))
    # The complete path list is kept locally for reports and reference filtering.
    def empty():
        return [dict(item, diff='') for item in items]

    batches = [empty()]
    used = [0]
    for index, item in enumerate(items):
        for block in re.split(r'(?=^diff --git )', item['diff'], flags=re.M):
            if not block:
                continue
            block_size = len(json.dumps(block, ensure_ascii=False))
            large = block_size > MAX_DIFF
            for piece in split_file(block) if large else [block]:
                size = len(json.dumps(piece, ensure_ascii=False)) if large else block_size
                # Backfill spare room with whole files. Keep segments in source order.
                slot = len(used) - 1 if large else next(
                    (i for i, n in enumerate(used) if n + size <= MAX_DIFF), len(used))
                if slot == len(used) or used[slot] + size > MAX_DIFF:
                    if len(batches) >= MAX_BATCHES:
                        raise ValueError(f'变更超过 {MAX_BATCHES} 批，未发送。请分段手动审查。')
                    batches.append(empty())
                    slot = len(used)
                    used.append(0)
                if large:
                    batches[slot][index]['segmented'] = True
                batches[slot][index]['diff'] += piece
                used[slot] += size
    return batches


def add_references(workspace, items, *, compact=False):
    full = '\n'.join(x['diff'] for x in items)
    if not full.strip():
        return items
    # Leave room for JSON escaping and the review instructions.
    evidence = [item.copy() for item in items]
    if compact:
        for item in evidence:
            item['changed_count'] = len(item.pop('changed'))
    budget = min(9000, max(0, (164000 - len(json.dumps(evidence, ensure_ascii=False))) // len(items)))
    domains = {module(path).split('module-')[-1].lower() for item in items if item['repo']=='backend.git'
               for path in item['changed'] if module(path)}
    for item, output in zip(items, evidence):
        other = '\n'.join(x['diff'] for x in items if x is not item)
        terms = list(dict.fromkeys(symbols(other, external=True) + symbols(item['diff'])))
        modules = {module(path) for path in item['changed']} - {''} if item['repo']=='backend.git' else set()
        output['related_after'] = references(workspace / item['repo'], item['after'],
                                           terms, set(item['changed']), budget, modules,
                                           domains if item['repo'] == 'frontend.git' and not item['diff'] else set())
    return evidence

