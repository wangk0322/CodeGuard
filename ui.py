"""Shared styling for CodeGuard's Windows desktop views."""
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk
from attribution import NOTICE, link_descriptions, linked_risks
from history import changed_paths, commit_title, grouped_commits

FONT = 'Microsoft YaHei UI'
INK, MUTED, BLUE = '#15263C', '#53657D', '#2159C5'
BG, PAPER, LINE = '#F3F6FA', '#FFFFFF', '#DBE3EE'
NAV, NAV_ACTIVE, NAV_TEXT, MINT = '#112138', '#223E60', '#C1D0E3', '#5BE1C0'
SOFT, DANGER, GREEN, AMBER = '#EAF1FF', '#AC303D', '#087462', '#915300'
RISKS = {'高风险': DANGER, '中风险': AMBER, '低风险': BLUE,
         '未完成': DANGER, '未发现': GREEN, '已跳过': MUTED}
_scale = 1


def px(value):
    return round(value * _scale)


def font(size=14, bold=False, family=FONT):
    return (family, -px(size), 'bold' if bold else 'normal')


def configure(root):
    global _scale
    # Cap the layout scale on small laptop screens to keep the controls reachable.
    _scale = max(0.9, min(root.winfo_fpixels('1i') / 96,
                          (root.winfo_screenwidth() - 40) / 900,
                          (root.winfo_screenheight() - 90) / 580))
    root.configure(bg=BG)
    root.option_add('*Font', font())
    root.option_add('*TCombobox*Listbox.font', font())
    size_window(root, 1120, 760)
    root.minsize(min(px(900), root.winfo_screenwidth()-40),
                 min(px(580), root.winfo_screenheight()-90))
    style = ttk.Style(root)
    style.theme_use('clam')
    style.configure('.', font=font(), background=PAPER, foreground=INK)
    style.configure('TNotebook', background=BG, borderwidth=0)
    style.configure('TNotebook.Tab', font=font(14, True), padding=(px(18), px(8)))
    style.map('TNotebook.Tab', background=[('selected', PAPER), ('!selected', BG)],
              foreground=[('selected', BLUE), ('!selected', MUTED)])
    style.configure('Treeview', rowheight=px(43), fieldbackground=PAPER, background=PAPER,
                    foreground=INK, borderwidth=0, indent=0, relief='flat')
    style.configure('Treeview.Heading', background='#F4F7FB', foreground=MUTED,
                    font=font(13, True), relief='flat', borderwidth=0, padding=(px(8), px(9)))
    style.map('Treeview', background=[('selected', '#E5EFFF')], foreground=[('selected', INK)])
    style.map('Treeview.Heading', background=[('active', '#F4F7FB')])
    style.configure('Vertical.TScrollbar', width=px(12), arrowsize=px(12), background='#CCD7E7',
                    troughcolor=PAPER, bordercolor=PAPER, lightcolor=PAPER, darkcolor=PAPER)
    for kind in ('TCombobox', 'TEntry'):
        style.configure(kind, padding=(px(9), px(7)), fieldbackground=PAPER, foreground=INK,
                        bordercolor='#B9C7DA', lightcolor=PAPER, darkcolor=PAPER,
                        background=PAPER, arrowcolor=MUTED, arrowsize=px(14))
        style.map(kind, bordercolor=[('focus', BLUE), ('active', '#869CB9')],
                  fieldbackground=[('readonly', PAPER)], foreground=[('readonly', INK)],
                  selectbackground=[('readonly', PAPER)], selectforeground=[('readonly', INK)])
    style.configure('TCheckbutton', font=font(13), background=PAPER, indicatorbackground=PAPER)
    style.map('TCheckbutton', background=[('active', PAPER)], foreground=[('active', BLUE)],
              indicatorbackground=[('selected', SOFT)])


def size_window(win, width, height):
    w = min(px(width), win.winfo_screenwidth() - 40)
    h = min(px(height), win.winfo_screenheight() - 90)
    win.geometry(f'{w}x{h}')


def label(parent, text='', size=14, color=INK, bold=False, **kw):
    return tk.Label(parent, text=text, font=font(size, bold), bg=parent['bg'], fg=color,
                    anchor='w', justify='left', borderwidth=0, padx=0, pady=0, **kw)


def fit_value(widget, value):
    """Keep both the prefix and the identifying suffix of long branch and model names."""
    face = tkfont.Font(root=widget, font=widget['font'])

    def fit(event=None):
        width = widget.winfo_width()
        if width <= 1 or face.measure(value) <= width:
            widget.configure(text=value)
            return
        low, high = 0, len(value)
        while low + 1 < high:
            n = (low + high) // 2
            part = value[:n//2] + '…' + value[-((n+1)//2):]
            if face.measure(part) <= width:
                low = n
            else:
                high = n
        widget.configure(text=value[:low//2] + '…' + value[len(value)-(low+1)//2:])

    if getattr(widget, 'fit_binding', None):
        widget.unbind('<Configure>', widget.fit_binding)
    widget.fit_binding = widget.bind('<Configure>', fit)
    fit()


def button(parent, text, command, primary=False, *, kind=None):
    colors = {
        'primary': (BLUE, PAPER, '#184AA9', '#143D8C'),
        'secondary': (SOFT, '#204E9A', '#DCE8FD', '#CADCFA'),
        'quiet': (parent['bg'], MUTED, '#EDF2F9', '#DAE4F1'),
        'cancel': ('#FDECEF', DANGER, '#FBDDE2', '#F9CBD3'),
        'nav': (NAV, NAV_TEXT, '#1C344F', NAV_ACTIVE),
        'selected': (NAV_ACTIVE, PAPER, '#294C73', '#2C547F'),
    }
    role = kind or ('primary' if primary else 'secondary')
    bg, fg, hover, pressed = colors[role]
    nav = role in ('nav', 'selected')
    btn = tk.Button(parent, text=text, command=command, font=font(14, role in ('selected', 'primary')),
                    bg=bg, fg=fg, activebackground=pressed, activeforeground=fg,
                    disabledforeground='#8392A8', relief='flat', borderwidth=0,
                    highlightthickness=1, highlightcolor=MINT if nav else INK,
                    highlightbackground=bg, anchor='w' if nav else 'center',
                    padx=px(14), pady=px(9 if nav else 7), cursor='hand2', takefocus=True)
    def select(active):
        nonlocal bg, hover
        bg, fg, hover, pressed = colors['selected' if active else 'nav']
        btn.configure(bg=bg, fg=fg, activebackground=pressed, activeforeground=fg,
                      highlightbackground=bg, font=font(14, active))
    if nav:
        btn.select_tab = select
    btn.bind('<Enter>', lambda e: btn.configure(bg=hover) if btn['state'] != 'disabled' else None)
    btn.bind('<Leave>', lambda e: btn.configure(bg=bg))
    def activate(event):
        btn.invoke()
        return 'break'

    btn.bind('<Return>', activate)
    return btn


def divider(parent):
    tk.Frame(parent, bg=LINE, height=1).pack(fill='x')


def icon(parent, name, color=BLUE, size=22):
    """Draw simple line icons at the current DPI, without an image dependency."""
    side = px(size)
    c = tk.Canvas(parent, width=side, height=side, bg=parent['bg'], highlightthickness=0, bd=0)
    def coords(points):
        return [x * side / 24 for x in points]

    def line(*points, ink=color):
        c.create_line(*coords(points), fill=ink, width=max(1.5, side / 12),
                      capstyle='round', joinstyle='round')

    if name == 'shield':
        c.create_polygon(*coords((12,1, 22,5, 21,14, 18,19, 12,23, 6,19, 3,14, 2,5)), fill=color)
        line(7,11, 11,15, 17,8, ink=NAV)
    elif name == 'branch':
        line(6,7, 6,17)
        line(6,16, 8,13, 15,12, 18,9, 18,7)
        for x, y in ((6,5), (18,5), (6,19)):
            c.create_oval(*coords((x-2.5,y-2.5,x+2.5,y+2.5)), fill=parent['bg'],
                          outline=color, width=side / 12)
    elif name == 'review':
        line(15,3, 5,3, 5,21, 19,21, 19,7, 15,3, 15,8, 19,8)
        line(9,14, 11,16, 15,12)
    elif name == 'settings':
        for x, y in ((9,5), (16,12), (7,19)):
            line(3,y, 21,y)
            c.create_oval(*coords((x-2.4,y-2.4,x+2.4,y+2.4)), fill=parent['bg'],
                          outline=color, width=side / 12)
    elif name == 'pulse':
        line(2,12, 6,12, 10,4, 14,20, 18,12, 22,12)
    return c


def panel(parent):
    return tk.Frame(parent, bg=PAPER, highlightthickness=1, highlightbackground=LINE)


def section(parent, symbol, title, hint=''):
    box = panel(parent)
    box.pack(fill='x', pady=(0, px(14)))
    body = tk.Frame(box, bg=PAPER, padx=px(18), pady=px(15))
    body.pack(fill='x')
    head = tk.Frame(body, bg=PAPER)
    head.pack(fill='x', pady=(0, px(10)))
    icon(head, symbol).pack(side='left', padx=(0, px(8)))
    label(head, title, 16, INK, True).pack(side='left')
    if hint:
        label(head, hint, 13, MUTED).pack(side='right')
    return body


def fill_commits(view, commits, name, show_paths, findings=()):
    by_commit = linked_risks(findings)
    view.configure(state='normal')
    view.delete('1.0', 'end')
    view.tag_configure('name', font=font(17, True), foreground=BLUE, spacing1=px(14))
    view.tag_configure('meta', font=font(13), foreground=MUTED, spacing1=px(7))
    view.tag_configure('path', font=font(13, family='Consolas'), foreground=INK, lmargin1=px(14),
                       lmargin2=px(52))
    view.tag_configure('subject', font=font(15, True), foreground=INK)
    view.tag_configure('risk', font=font(14), foreground=AMBER, lmargin1=px(14), lmargin2=px(14))
    if not commits:
        view.insert('end', '没有可关联的提交记录，请查看整批审查中的版本及变更路径。')
    else:
        view.insert('end', '按 Git 作者归组。合并提交单独标记，不重复计算分支文件。风险结论针对整批变更。\n', 'meta')
    for group in grouped_commits(commits):
        author = group[0]['author']
        if name and author.casefold() != name.casefold():
            continue
        merges = sum(bool(c.get('merge')) for c in group)
        title = f'{author}    {len(group)} 条提交'
        if merges:
            title += f'  ·  含 {merges} 条合并'
        view.insert('end', title + '\n', 'name')
        for commit in group:
            view.insert('end', commit_title(commit) + '\n', 'meta')
            view.insert('end', (commit['subject'] or '无提交说明') + '\n', 'subject')
            for line in by_commit.get((commit['repo'], commit['sha']), []):
                view.insert('end', line + '\n', 'risk')
            if show_paths and commit.get('paths'):
                view.insert('end', '\n'.join(changed_paths(commit)) + '\n', 'path')
    view.configure(state='disabled')
    view.yview_moveto(0)


def fill_report(view, report, authors, pending=False):
    """Keep the report selectable and grouped by section in a single text widget."""
    scroll = view.yview()[0]
    view.configure(state='normal')
    view.delete('1.0', 'end')
    index_by_sha = {(c['repo'], c['sha']): c for c in report.get('commits', [])}
    view.tag_configure('title', font=font(17, True), foreground=INK, spacing1=px(16), spacing3=px(6))
    view.tag_configure('field', font=font(14, True), foreground=MUTED)
    view.tag_configure('commit', font=font(14, True), foreground=BLUE)
    view.tag_configure('candidate', font=font(14), foreground=AMBER)
    view.tag_configure('code', font=font(14, family='Consolas'), foreground='#234C81', background=SOFT)
    for level, color in RISKS.items():
        view.tag_configure(level, foreground=color)
    if authors:
        view.insert('end', '提交人    ', 'field')
        view.insert('end', '、'.join(authors) + '\n')
    view.insert('end', '审查摘要\n', 'title')
    view.insert('end', report['summary'] + '\n')
    if report['findings']:
        view.insert('end', NOTICE + '\n', 'field')
    for index, issue in enumerate(report['findings'], 1):
        risk = issue['level'] + '风险'
        view.insert('end', f"{index:02}   {risk}  ·  {issue['feature']}\n", ('title', risk))
        if pending:
            view.insert('end', '正在从本地 Git 关联提交人…\n', 'field')
        else:
            for line in link_descriptions(issue, index_by_sha):
                view.insert('end', line + '\n', 'commit' if line.startswith('命中改动行') else 'candidate')
        for title, field in [('证据强度', 'confidence'), ('代码位置', 'location'), ('触发条件', 'trigger'),
                             ('判断依据', 'evidence'), ('修复建议', 'fix'), ('复验步骤', 'verify')]:
            view.insert('end', title + '    ', 'field')
            view.insert('end', issue[field] + '\n', 'code' if field == 'location' else '')
    view.insert('end', '审查范围与局限\n', 'title')
    if report['limitations']:
        view.insert('end', report['limitations'] + '\n')
    view.insert('end', '仅静态审查。关联代码按关键词抽取，未执行编译或测试。\n')
    view.insert('end', '版本与提交\n', 'title')
    view.insert('end', '\n'.join(report['log']) + '\n')
    view.insert('end', '全部变更路径\n', 'title')
    view.insert('end', '含未审查的非源码和排除项。\n')
    for repo, paths in report['files'].items():
        view.insert('end', f'{repo}  ·  {len(paths)} 个文件\n', 'field')
        if paths:
            view.insert('end', '\n'.join(paths) + '\n', 'code')
    view.configure(state='disabled')
    view.yview_moveto(scroll)
