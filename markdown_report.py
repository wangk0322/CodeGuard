"""Render an existing CodeGuard report without fetching code or contacting an AI."""
from html import escape
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from attribution import NOTICE, link_descriptions
from history import changed_paths, commit_title, duration, grouped_commits
from providers import model_label


def prose(value):
    # Treat generated text as prose, not embedded HTML, images or Markdown links.
    lines = []
    for raw in str(value).splitlines():
        line = escape(raw.strip(), quote=False)
        line = re.sub(r'([\\\x60*_\[\]~|])', r'\\\1', line)
        line = re.sub(r'^([#=+-])', r'\\\1', line)
        lines.append(re.sub(r'^(\d+)([.)])', r'\1\\\2', line))
    return '  \n'.join(lines)


def literal(rows):
    # Indented blocks preserve paths and Git subjects, even if they contain fences.
    return '\n'.join('    ' + line for row in rows for line in str(row).splitlines())


def render(report):
    provider = report.get('provider', 'Codex')
    model = report.get('model')
    tool = provider
    if model:
        tool += ' · ' + model_label(provider.lower(), model)
    issues = report['findings']
    status = {'未发现': '未发现风险', '未完成': '审查未完成', '已跳过': '已跳过审查'}.get(
        report['result'], report['result'])
    lines = ['# CodeGuard 代码审查报告', '',
             f"- **审查时间**　{prose(report['time'])}",
             f"- **审查类型**　{prose(report['kind'])}",
             f'- **审查工具**　{prose(tool)}',
             f'- **审查结果**　{prose(status)}', '']
    if 'elapsed' in report:
        lines.insert(-1, f"- **检测耗时（分秒）**　{duration(report['elapsed'])}")
    if issues:
        counts = [f"{level}风险 {sum(i['level'] == level for i in issues)} 项"
                  for level in ('高', '中', '低')]
        lines.extend(['　·　'.join(counts), ''])

    lines.extend(['## 审查摘要', '', prose(report['summary']), ''])
    index_by_sha = {(c['repo'], c['sha']): c for c in report.get('commits', [])}
    if issues:
        lines.extend(['## 风险详情', '', NOTICE, ''])
    for index, issue in enumerate(issues, 1):
        lines.extend([f"### {index}. {prose(issue['level'])}风险 · {prose(issue['feature'])}", ''])
        lines.extend(['**关联提交**', '', literal(link_descriptions(issue, index_by_sha)), ''])
        for label, key in [('证据强度', 'confidence'), ('代码位置', 'location'), ('触发条件', 'trigger'),
                           ('判断依据', 'evidence'), ('修复建议', 'fix'), ('复验步骤', 'verify')]:
            lines.extend([f"**{label}**　{prose(issue[key])}", ''])

    lines.extend(['## 审查范围与局限', ''])
    if report.get('limitations'):
        lines.extend([prose(report['limitations']), ''])
    lines.extend(['本报告基于静态审查，关联代码按关键词抽取。未执行编译或测试。', '',
                  '## 版本与提交', '', literal(report['log']) or '无提交记录。', ''])
    if report.get('commits'):
        lines.extend(['## 按提交人查看', '', '按 Git 作者归组。合并提交不重复计算分支文件，风险结论针对整批变更。', ''])
        for group in grouped_commits(report['commits']):
            lines.extend([f"### {prose(group[0]['author'])}（{len(group)} 条提交）", ''])
            for commit in group:
                lines.extend([f"**{prose(commit['subject'] or '无提交说明')}**", '',
                              prose(commit_title(commit)), ''])
                if commit.get('paths'):
                    lines.extend([literal(changed_paths(commit)), ''])
    lines.extend(['## 变更文件', '', '以下为全部变更路径，包含未参与审查的非源码文件和排除项。', ''])
    for repo, paths in report['files'].items():
        label = {'frontend.git': '前端', 'backend.git': '后端'}.get(repo, '仓库')
        lines.extend([f'### {label} · {prose(repo)}（{len(paths)} 个文件）', '',
                      literal(paths) if paths else '未变更，仅作为关联参考。', ''])
    return '\n'.join(lines)


def save_markdown(report, path):
    """Never truncate an existing report if writing the new content fails."""
    path = Path(path)
    if path.suffix.lower() != '.md':
        raise ValueError('请使用 .md 扩展名保存审查报告。')
    text = render(report)
    temp = None
    try:
        with NamedTemporaryFile(mode='w', dir=path.parent, suffix='.tmp', delete=False,
                                encoding='utf-8', newline='\n') as output:
            temp = Path(output.name)
            output.write(text)
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)

