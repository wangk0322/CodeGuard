import os
from datetime import date, timedelta
from pathlib import Path
from queue import Queue, Empty
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from attribution import link_findings
from markdown_report import save_markdown
from history import (Record, duration, legacy_commits, recover_commits, unique_authors)
from monitor import (DATA, LABELS, ConfirmationRequired, git, load, load_config,
                     report_authors, save, scan, validate)
from providers import (PROVIDERS, AGY_MODELS, DEFAULT_LABEL, MODEL_KEYS, check_environment,
                       review, cached_codex_models, model_label, selected_model, list_models)
from tasks import Task, Cancelled, check_cancelled
from ui import (AMBER, BG, BLUE, DANGER, INK, LINE, MINT, MUTED, NAV, NAV_ACTIVE, NAV_TEXT,
                PAPER, RISKS, button, configure, divider, fill_commits, fill_report, fit_value, font, icon, label, panel,
                px, section, size_window)
import windows

CONFIG = DATA / 'config.json'


class App:
    def __init__(self, root):
        self.root = root
        self.config = load_config(CONFIG)
        self.busy = False
        self.closing = False
        self.task = None
        self.failures = 0
        self.last_error = None
        self.pending_notice = None
        self.due = time.monotonic()
        self.events = Queue()
        root.title('CodeGuard 1.5  ·  代码变更监控')
        configure(root)
        self.build_sidebar()
        workspace = tk.Frame(root, bg=BG)
        workspace.pack(fill='both', expand=True)
        footer = tk.Frame(workspace, bg=PAPER, padx=px(22), height=px(54))
        footer.pack(side='bottom', fill='x')
        footer.pack_propagate(False)
        tk.Frame(workspace, bg=LINE, height=1).pack(side='bottom', fill='x')
        self.cancel_button = button(footer, '取消检测', self.cancel, kind='cancel')
        self.status = label(footer, '首次增量检测只记录远程版本。可用「审查最近提交」查看实际结果。', 13, MUTED)
        self.status.pack(side='left', fill='x', expand=True)
        self.status.bind('<Configure>', lambda e: self.status.configure(wraplength=max(e.width-4, 1)))
        self.status.bind('<Button-1>', self.error_detail)
        self.main = tk.Frame(workspace, bg=BG)
        self.settings = tk.Frame(workspace, bg=BG)
        self.build_main()
        self.build_settings()
        self.refresh()
        self.page(0 if CONFIG.exists() else 1)
        self.tray = windows.Tray(root, self.restore)
        root.protocol('WM_DELETE_WINDOW', self.hide)
        if not self.tray.available:
            self.hide_button.configure(text='最小化')
            self.status.configure(text='系统托盘不可用，关闭窗口会最小化到任务栏。要停止程序，请点击「退出」。')
        if '--tray' in sys.argv:
            self.hide()
        self.tick()

    def build_sidebar(self):
        rail = tk.Frame(self.root, width=px(184), bg=NAV)
        rail.pack(side='left', fill='y')
        rail.pack_propagate(False)
        brand = tk.Frame(rail, bg=NAV)
        brand.pack(fill='x', padx=px(16), pady=(px(25), px(32)))
        icon(brand, 'shield', MINT, 32).pack(side='left')
        label(brand, 'CodeGuard', 19, PAPER, True).pack(side='left', padx=(px(7), 0))
        self.tabs = []
        for index, (symbol, title) in enumerate((('pulse','监控概览'), ('settings','仓库与规则'))):
            frame = tk.Frame(rail, bg=NAV)
            frame.pack(fill='x', padx=px(12), pady=px(3))
            marker = tk.Frame(frame, width=px(3), bg=NAV)
            marker.pack(side='left', fill='y')
            glyph = icon(frame, symbol, NAV_TEXT, 20)
            glyph.pack(side='left', padx=(px(12), 0))
            btn = button(frame, title, lambda n=index: self.page(n), kind='nav')
            btn.pack(side='left', fill='x', expand=True)
            glyph.bind('<Button-1>', lambda e, b=btn: b.invoke())
            glyph.configure(cursor='hand2')
            self.tabs.append((frame, marker, glyph, btn))

        tools = tk.Frame(rail, bg=NAV, padx=px(12), pady=px(16))
        tools.pack(side='bottom', fill='x')
        self.hide_button = button(tools, '收起到托盘', self.hide, kind='nav')
        self.hide_button.pack(fill='x')
        button(tools, '退出', self.exit, kind='nav').pack(fill='x')
        tk.Frame(rail, height=1, bg=NAV_ACTIVE).pack(side='bottom', fill='x', padx=px(20))
        state = tk.Frame(rail, bg=NAV)
        state.pack(side='bottom', fill='x', padx=px(22), pady=px(22))
        self.badge = label(state, '', 14, MINT, True)
        self.badge.pack(fill='x')
        self.activity = label(state, '', 13, NAV_TEXT)
        self.activity.pack(fill='x', pady=(px(6), 0))

    def page(self, n):
        for index, (frame, marker, glyph, btn) in enumerate(self.tabs):
            on = index == n
            bg = NAV_ACTIVE if on else NAV
            frame.configure(bg=bg)
            marker.configure(bg=MINT if on else NAV)
            glyph.configure(bg=bg)
            btn.select_tab(on)
        for view in (self.main, self.settings):
            view.pack_forget()
        (self.main, self.settings)[n].pack(fill='both', expand=True, padx=px(24), pady=(0, px(16)))

    def heading(self, parent, title):
        head = tk.Frame(parent, bg=BG)
        head.pack(fill='x', pady=(px(22), px(18)))
        label(head, title, 24, INK, True).pack(side='left')
        return head

    def build_main(self):
        head = self.heading(self.main, '监控概览')
        self.poll = button(head, '立即检测', lambda: self.start('poll'), True)
        self.poll.pack(side='right')
        self.toggle_button = button(head, '开始监控', self.toggle)
        self.toggle_button.pack(side='right', padx=px(10))

        card = panel(self.main)
        card.pack(fill='x')
        info = tk.Frame(card, bg=PAPER, padx=px(18), pady=px(16))
        info.pack(fill='x')
        self.repo_labels = {}
        for i, (key, name) in enumerate(LABELS.items()):
            info.columnconfigure(i, weight=1, uniform='meta')
            block = tk.Frame(info, bg=PAPER)
            block.grid(row=0, column=i, sticky='nsew', padx=(0, px(12)))
            label(block, name + '仓库', 13, MUTED).pack(fill='x')
            repo = label(block, '', 16, INK, True, width=1)
            repo.pack(fill='x', pady=px(4))
            branch = label(block, '', 13, BLUE, width=1)
            branch.pack(fill='x')
            self.repo_labels[key] = (repo, branch)
        info.columnconfigure(2, weight=1, uniform='meta')
        model = tk.Frame(info, bg=PAPER)
        model.grid(row=0, column=2, sticky='nsew')
        label(model, '审查工具', 13, MUTED).pack(fill='x')
        self.provider_name = label(model, '', 16, INK, True)
        self.provider_name.pack(fill='x', pady=px(4))
        self.model_name = label(model, '', 13, MUTED, width=1)
        self.model_name.pack(fill='x')
        self.update_overview()
        divider(card)
        row = tk.Frame(card, bg=PAPER, padx=px(12), pady=px(9))
        row.pack(fill='x')
        self.latest = button(row, '审查最近提交', lambda: self.start('latest'))
        self.latest.pack(side='left')
        self.preview = button(row, '发送预览', lambda: self.start('preview'), kind='quiet')
        self.preview.pack(side='left', padx=px(6))
        self.reset = button(row, '重设基线', self.reset_baseline, kind='quiet')
        self.reset.pack(side='right')
        label(self.main, '检测会将代码差异、关联片段和关注规则交给所选工具。「发送预览」仅访问 Git。', 13, MUTED,
              wraplength=px(640)).pack(fill='x', pady=(px(6), px(10)))
        self.build_history()

    def update_overview(self):
        for key, (repo, branch) in self.repo_labels.items():
            path = self.config[key]
            repo.configure(fg=INK if path else MUTED)
            fit_value(repo, Path(path).name if path else '未配置')
            fit_value(branch, self.config[key+'_branch'] if path else '—')
        provider = self.config['provider']
        self.provider_name.configure(text=PROVIDERS[provider].name)
        fit_value(self.model_name, model_label(provider, self.config[MODEL_KEYS[provider]]))

    def build_history(self):
        stats = tk.Frame(self.main, bg=BG)
        stats.pack(fill='x', pady=(0, px(10)))
        self.metrics = []
        for col, (title, color) in enumerate([('审查记录', BLUE), ('风险总数', AMBER),
                                               ('高风险问题', DANGER), ('提交人数', INK)]):
            stats.columnconfigure(col, weight=1, uniform='stats')
            card = panel(stats)
            card.grid(row=0, column=col, sticky='ew', padx=(px(8) if col else 0, 0))
            label(card, title, 13, MUTED).pack(side='left', padx=px(10))
            number = label(card, '0', 19, color, True)
            number.pack(side='right', padx=px(10), pady=px(7))
            self.metrics.append(number)
        header = tk.Frame(self.main, bg=BG)
        header.pack(fill='x', pady=(0, px(7)))
        label(header, '审查记录', 18, INK, True).pack(side='left')
        self.count = label(header, '', 13, MUTED)
        self.count.pack(side='left', padx=px(7))

        def selector(width, choices):
            combo = ttk.Combobox(header, width=width, state='readonly', font=font(13), values=choices)
            combo.current(0)
            combo.pack(side='right', padx=(px(6), 0))
            combo.bind('<<ComboboxSelected>>', self.filter_history)
            return combo

        self.result_filter = selector(8, ['全部结果', '仅看风险', *RISKS])
        self.scope_filter = selector(8, ['全部范围', '前端', '后端', '前后端'])
        self.author_filter = selector(12, ['全部提交人'])
        self.time_filter = selector(8, ['全部时间', '今天', '近 7 天', '近 30 天'])

        bottom = tk.Frame(self.main, bg=BG)
        bottom.pack(side='bottom', fill='x', pady=(px(10), 0))
        self.detail_button = button(bottom, '查看详情', self.open_report)
        self.detail_button.pack(side='right')
        self.commit_button = button(bottom, '按提交人查看', lambda: self.open_report(by_author=True))
        self.commit_button.pack(side='right', padx=(px(8), px(8)))
        button(bottom, '打开报告目录', self.open_folder, kind='quiet').pack(side='right', padx=px(8))
        label(bottom, '最近 200 条  ·  风险按整批统计', 13, MUTED).pack(side='left')
        box = panel(self.main)
        box.pack(fill='both', expand=True)
        self.history = ttk.Treeview(box, columns=('time','authors','scope','files','risks','provider','elapsed'),
                                    selectmode='browse', height=3)
        for key, title, width in [('#0','结果',98), ('time','检测时间',126), ('authors','提交人',145),
                                  ('scope','变更范围',80), ('files','变更文件',80), ('risks','风险数量',130),
                                  ('provider','审查工具',105), ('elapsed','耗时',70)]:
            align = 'w' if key == '#0' else 'center'
            self.history.heading(key, text=title, anchor=align)
            self.history.column(key, width=px(width), minwidth=px(112 if key=='authors' else 60),
                                stretch=key=='authors', anchor=align)
        self.dots = {}
        for name, color in RISKS.items():
            dot = tk.PhotoImage(master=box, width=px(22), height=px(14))
            for y in range(dot.height()):
                for x in range(dot.width()):
                    if (x-px(11))**2 + (y-px(7))**2 <= px(4)**2:
                        dot.put(color, (x, y))
            self.dots[name] = dot
        self.history.tag_configure('stripe', background='#F8FAFD')
        scroll = ttk.Scrollbar(box, command=self.history.yview)
        horizontal = ttk.Scrollbar(box, orient='horizontal', command=self.history.xview)
        def update_scroll(first, last):
            if float(first) == 0 and float(last) == 1:
                horizontal.pack_forget()
            elif not horizontal.winfo_manager():
                horizontal.pack(side='bottom', fill='x', before=scroll)
            horizontal.set(first, last)

        scroll.pack(side='right', fill='y')
        self.history.configure(yscrollcommand=scroll.set, xscrollcommand=update_scroll)
        self.history.pack(fill='both', expand=True)
        self.history.bind('<Button-1>', self.click_author)
        self.history.bind('<Motion>', lambda e: self.history.configure(
            cursor='hand2' if self.history.identify_column(e.x)=='#2' and self.history.identify_row(e.y) else ''))
        self.history.bind('<Double-1>', self.open_report)
        self.history.bind('<Return>', self.open_report)
        self.empty = tk.Frame(box, bg=PAPER)
        self.empty_title = label(self.empty, '', 16, INK, True)
        self.empty_title.pack()
        self.empty_hint = label(self.empty, '', 13, MUTED)
        self.empty_hint.pack(pady=(px(6), 0))

    def build_settings(self):
        head = self.heading(self.settings, '仓库与规则')
        self.save_button = button(head, '保存设置', self.apply, True)
        self.save_button.pack(side='right')
        self.check_button = button(head, '检查本机环境', self.check)
        self.check_button.pack(side='right', padx=px(10))
        self.trial_button = button(head, '试运行', lambda: self.check(True), kind='quiet')
        self.trial_button.pack(side='right')

        canvas = tk.Canvas(self.settings, bg=BG, bd=0, highlightthickness=0, yscrollincrement=px(16))
        bar = ttk.Scrollbar(self.settings, command=canvas.yview)
        bar.pack(side='right', fill='y')
        canvas.pack(side='left', fill='both', expand=True)
        canvas.configure(yscrollcommand=bar.set)
        form = tk.Frame(canvas, bg=BG)
        slot = canvas.create_window(0, 0, window=form, anchor='nw')
        canvas.bind('<Configure>', lambda e: canvas.itemconfigure(slot, width=e.width-px(8)))
        form.bind('<Configure>', lambda e: canvas.configure(scrollregion=canvas.bbox('all')))

        def wheel(event):
            if (self.settings.winfo_ismapped() and isinstance(event.widget, tk.Widget)
                    and event.widget.winfo_toplevel() == self.root
                    and event.widget != self.focus):
                canvas.yview_scroll(-int(event.delta/120)*3, 'units')
            return 'break'

        def reveal(event):
            # Keep keyboard navigation usable below the fold.
            field = event.widget
            if not isinstance(field, tk.Widget) or not str(field).startswith(str(form) + '.') or not field.winfo_ismapped():
                return
            y = field.winfo_rooty() - canvas.winfo_rooty()
            bottom = y + field.winfo_height() - canvas.winfo_height()
            if y < 0 or bottom > 0:
                delta = y - px(12) if y < 0 else bottom + px(12)
                canvas.yview_moveto((canvas.canvasy(0) + delta) / max(1, form.winfo_height()))

        self.root.bind('<MouseWheel>', wheel)
        self.root.bind('<FocusIn>', reveal, add='+')
        self.values = {key: (tk.BooleanVar if isinstance(value, bool) else tk.StringVar)(value=value)
                       for key, value in self.config.items()}

        def entry(parent, key, row, col, width=1):
            ttk.Entry(parent, textvariable=self.values[key], width=width, font=font()).grid(
                row=row, column=col, sticky='ew', pady=px(4))

        repos = section(form, 'branch', '监控仓库', '至少选择一个本地 Git 仓库，分支名无需填写 origin/')
        paths = tk.Frame(repos, bg=PAPER)
        paths.pack(fill='x')
        paths.columnconfigure(1, weight=1)
        label(paths, '本地目录', 13, MUTED).grid(row=0, column=1, sticky='w')
        label(paths, '远程分支', 13, MUTED).grid(row=0, column=3, sticky='w')
        for i, (key, name) in enumerate(LABELS.items(), 1):
            label(paths, name, 14, INK, True).grid(row=i, column=0, padx=(0, px(16)))
            entry(paths, key, i, 1)
            button(paths, '选择', lambda k=key: self.choose(k)).grid(row=i, column=2, padx=px(10))
            entry(paths, key+'_branch', i, 3, 16)

        ai = section(form, 'review', 'AI 审查', '每批最多等待 15 分钟')
        row = tk.Frame(ai, bg=PAPER)
        row.pack(fill='x')
        row.columnconfigure(1, weight=1)
        label(row, '审查工具', 13, MUTED).grid(row=0, column=0, sticky='w')
        label(row, '审查模型', 13, MUTED).grid(row=0, column=1, sticky='w')
        self.provider_box = ttk.Combobox(row, state='readonly', width=15, font=font(),
                                         values=[tool.name for tool in PROVIDERS.values()])
        self.provider_box.set(PROVIDERS[self.config['provider']].name)
        self.provider_box.grid(row=1, column=0, padx=(0, px(16)), pady=px(5))
        self.provider_box.bind('<<ComboboxSelected>>', self.select_provider)
        self.model_options = {'codex': cached_codex_models(), 'cursor': []}
        self.model_key = None
        self.model_box = ttk.Combobox(row, width=1, font=font())
        self.model_box.grid(row=1, column=1, sticky='ew')
        for combo in (self.provider_box, self.model_box):
            combo.bind('<MouseWheel>', wheel)
        self.reload_models = button(row, '刷新模型', self.refresh_models)
        self.reload_models.grid(row=1, column=2, padx=(px(10), 0))
        self.cli_hint = label(ai, '', 13, MUTED, wraplength=px(600))
        self.cli_hint.pack(fill='x')
        self.select_provider()
        rule = tk.Frame(ai, bg=PAPER)
        rule.pack(fill='x', pady=(px(14), px(6)))
        label(rule, '重点关注的功能和规则（可选）', 14).pack(side='left')
        counter = label(rule, '', 13, MUTED)
        counter.pack(side='right')
        self.focus = tk.Text(ai, font=font(), width=1, wrap='word', height=3, bg='#F8FAFD', fg=INK,
                             relief='flat', highlightbackground='#B9C7DA', highlightcolor=BLUE,
                             highlightthickness=1, padx=px(9), pady=px(7), undo=True)
        self.focus.pack(fill='x')

        def count_chars(event=None):
            length = len(self.focus.get('1.0', 'end-1c'))
            counter.configure(text=f'{length} / 2000', fg=DANGER if length > 2000 else MUTED)
            self.focus.edit_modified(False)

        self.focus.insert('1.0', self.config['focus'])
        count_chars()
        self.focus.bind('<<Modified>>', count_chars)
        def leave_rules(event):
            self.focus.tk_focusNext().focus_set()
            return 'break'

        self.focus.bind('<Tab>', leave_rules)
        label(ai, '审查会向所选工具发送变更路径、代码差异、关联片段和关注规则，并使用该账号的额度。',
              13, MUTED, wraplength=px(600)).pack(fill='x', pady=(px(7), 0))

        prefs = section(form, 'settings', '监控偏好', '保存后可在「监控概览」开启自动监控')
        row = tk.Frame(prefs, bg=PAPER)
        row.pack(fill='x')
        row.columnconfigure(1, weight=1)
        label(row, '本人邮箱', 13, MUTED).grid(row=0, column=0, padx=(0, px(10)))
        entry(row, 'identity', 0, 1)
        for col, (key, title, choices) in enumerate([
                ('minutes', '检测间隔（分钟）', (5, 15, 30, 60)),
                ('auto_batches', '免确认上限（批）', (1, 4, 8, 16, 24, 32))]):
            label(row, title, 13, MUTED).grid(row=0, column=2+col*2, padx=px(9))
            combo = ttk.Combobox(row, textvariable=self.values[key], values=choices,
                                 width=5, font=font())
            combo.grid(row=0, column=3+col*2)
            combo.bind('<MouseWheel>', wheel)
        options = tk.Frame(prefs, bg=PAPER)
        options.pack(fill='x', pady=(px(9), 0))
        for key, title in [('ignore_self','跳过纯本人提交'), ('alerts_only','前台仅提醒风险和失败'),
                           ('startup','登录 Windows 后启动')]:
            ttk.Checkbutton(options, text=title, variable=self.values[key], cursor='hand2').pack(
                side='left', padx=(0, px(15)))
        label(prefs, '仅跳过本人提交时需要 Git 邮箱。检测间隔可设为 1 至 1440 分钟。\n'
              '每批单独调用 AI，最多两批并行。超过免确认上限请点「立即检测」确认，单次最多 32 批。', 13, MUTED,
              wraplength=px(600)).pack(fill='x', pady=(px(8), 0))

    def choose(self, key):
        folder = filedialog.askdirectory(title='选择' + LABELS[key] + '本地仓库')
        if not folder:
            return
        try:
            base = git(folder, 'rev-parse', '--show-toplevel')
            branch = git(folder, 'branch', '--show-current')
            self.values[key].set(base)
            self.values[key + '_branch'].set(branch)
            if not self.values['identity'].get():
                self.values['identity'].set(git(folder, 'config', '--get', 'user.email', no_match=True))
        except Exception as e:
            messagebox.showerror('无法读取 Git 项目', str(e))

    def select_provider(self, event=None):
        key = self.provider_box.get().lower()
        if self.model_key:
            self.values[MODEL_KEYS[self.model_key]].set(self.model())
        self.model_key = key
        self.values['provider'].set(key)
        self.cli_hint.configure(text=PROVIDERS[key].hint)
        model = self.values[MODEL_KEYS[key]].get()
        if key == 'antigravity':
            self.model_box.configure(state='readonly', values=list(AGY_MODELS.values()))
            self.reload_models.configure(state='disabled')
        else:
            options = [DEFAULT_LABEL, *self.model_options[key]]
            if model and model not in options:
                options.append(model)
            self.model_box.configure(state='normal', values=options)
            self.reload_models.configure(state='disabled' if self.busy else 'normal')
        self.model_box.set(model_label(key, model))

    def model(self):
        text = self.model_box.get().strip()
        if self.model_key == 'antigravity':
            return next((k for k,v in AGY_MODELS.items() if v == text), text)
        return '' if text == DEFAULT_LABEL else text

    def refresh_models(self):
        key = self.model_key
        def worker():
            try:
                return 'models', key, list_models(key)
            except Cancelled:
                raise
            except Exception as exc:
                return 'check_failed', str(exc), PROVIDERS[key].name
        self.launch('check', '正在获取模型列表，不读取项目代码', worker)

    def check(self, trial=False):
        if self.busy or self.closing:
            return
        key = self.values['provider'].get()
        model = self.model()
        name = PROVIDERS[key].name
        if trial:
            name += ' · ' + model_label(key, model)
        if trial and not messagebox.askyesno('试运行', f'向 {name} 发送一条虚构的字段改名示例，'
                                             '使用一次审查额度。不会读取项目或改变监控进度。继续吗？'):
            return
        if self.busy or self.closing:
            return
        stage = f'{name} 正在试运行…' if trial else f'正在检查 {name}…'
        self.cli_hint.configure(text=stage)

        def worker():
            try:
                if trial:
                    sample = dict(repo='demo.git', before='demo-old', after='demo-new',
                                  changed=['User.java'], related_after={'User.vue': '1 {{ row.userName.trim() }}'},
                                  diff='--- a/User.java\n+++ b/User.java\n@@ -1 +1 @@\n'
                                       '-record User(String userName) {}\n+record User(String name) {}')
                    result = review(key, None, [sample], '', model)
                    if not result['complete']:
                        raise ValueError(result['limitations'] or '示例审查未完成。')
                    msg = '已收到有效的结构化报告。\n\n' + result['summary']
                else:
                    msg = check_environment(key)
                return 'check_ok', msg, name
            except Cancelled:
                raise
            except Exception as e:
                return 'check_failed', str(e), name
        self.launch('check', stage, worker)

    def error_detail(self, event):
        if self.last_error:
            messagebox.showerror('检测未完成 · 点击立即检测可重试', self.last_error)

    def apply(self):
        cfg = {k: v.get() for k, v in self.values.items()}
        for k in cfg:
            if isinstance(cfg[k], str):
                cfg[k] = cfg[k].strip()
        cfg[MODEL_KEYS[cfg['provider']]] = self.model()
        cfg.update(active=self.config['active'], focus=self.focus.get('1.0','end').strip())
        try:
            validate(cfg)
            if cfg['startup'] != self.config['startup'] or (cfg['startup'] and getattr(sys, 'frozen', False)):
                windows.startup(cfg['startup'])
            save(CONFIG, cfg)
        except Exception as e:
            messagebox.showerror('保存失败', str(e))
            return
        self.config = cfg
        self.update_overview()
        self.due = time.monotonic()
        self.failures = 0
        self.status.configure(text='设置已保存。自动监控和「立即检测」共用同一进度。', fg=MUTED)
        self.page(0)

    def toggle(self):
        if not any(self.config[k] for k in LABELS):
            self.page(1)
            return
        cfg = dict(self.config, active=not self.config['active'])
        save(CONFIG, cfg)
        self.config = cfg
        self.due = time.monotonic()
        self.failures = 0
        self.status.configure(text='监控已开启。' if cfg['active'] else '已暂停后续轮询，正在执行的审查会继续。', fg=MUTED)

    def reset_baseline(self):
        if messagebox.askyesno('重设基线', '将跳过尚未审查的变更，并将当前远程版本记为新起点。继续吗？'):
            self.start('reset')

    def start(self, mode):
        if self.busy or self.closing:
            return
        if not any(self.config[k] for k in LABELS):
            self.page(1)
            return
        cfg = self.config.copy()
        def confirm(count):
            reply = Queue()
            self.events.put(('confirm', count, reply))
            while True:
                check_cancelled()
                try:
                    return reply.get(timeout=0.2)
                except Empty:
                    pass

        def worker():
            options = {'confirm': confirm} if mode in ('poll', 'latest') else {}
            msg, report = scan(cfg, mode, lambda s: self.events.put(('stage',s,None)), **options)
            return ('preview' if mode == 'preview' else 'done'), msg, report
        self.launch(mode, '正在核对仓库配置', worker)

    def launch(self, mode, stage, work):
        if self.busy or self.closing:
            return
        self.busy = True
        self.mode = mode
        self.started = time.monotonic()
        self.stage = stage
        self.status.configure(text=stage, fg=BLUE, cursor='')
        self.badge.configure(text='●  检测中')
        self.controls = (self.save_button, self.poll, self.preview, self.latest, self.reset,
                         self.trial_button, self.check_button)
        self.reload_models.configure(state='disabled')
        for btn in self.controls:
            btn.configure(state='disabled')
        self.cancel_button.configure(state='normal')
        self.cancel_button.pack(side='right', before=self.status)
        self.task = task = Task()
        def runner():
            try:
                result = task.execute(work)
            except Cancelled:
                result = ('cancelled', '', None)
            except ConfirmationRequired as exc:
                result = ('pending', str(exc), None)
            except Exception as e:
                result = ('error', str(e), None)
            if task.stopped.is_set() and result[0] != 'done':
                result = ('cancelled', '', None)
            self.events.put(result)
        threading.Thread(target=runner, daemon=True).start()

    def cancel(self):
        if not self.busy or self.task.stopped.is_set():
            return
        self.cancel_button.configure(state='disabled')
        self.stage = '正在结束本次任务并清理临时目录'
        self.status.configure(text=self.stage, fg=BLUE)
        self.task.cancel()
        if not self.closing and self.mode not in ('check','preview') and self.config['active']:
            self.config['active'] = False
            save(CONFIG, self.config)

    def tick(self):
        try:
            while True:
                kind, msg, report = self.events.get_nowait()
                if kind == 'confirm':
                    tool = self.config['provider']
                    name = PROVIDERS[tool].name + ' · ' + model_label(tool, selected_model(self.config))
                    accepted = (not self.task.stopped.is_set() and self.root.state() in ('normal','zoomed')
                                and messagebox.askyesno('大范围变更', f'当前变更需要分成 {msg} 批发给 {name}，'
                                    '每批单独调用 AI，可能消耗较多额度。\n\n继续发送吗？'
                                    '选择“否”保留原进度，可先用「发送预览」查看内容。', default='no'))
                    report.put(accepted)
                    continue
                if kind == 'stage':
                    if not self.task.stopped.is_set():
                        self.stage = msg
                    continue
                self.busy = False
                if self.closing:
                    self.exit()
                    return
                self.cancel_button.pack_forget()
                for btn in self.controls:
                    btn.configure(state='normal')
                if self.model_key != 'antigravity':
                    self.reload_models.configure(state='normal')
                if kind == 'models':
                    self.model_options[msg] = report
                    self.select_provider()
                    self.status.configure(text=f'{PROVIDERS[msg].name} 已读取 {len(report)} 个模型，可下拉选择或手填 ID。', fg=MUTED)
                    continue
                if kind == 'preview':
                    self.status.configure(text=msg, fg=MUTED)
                    self.show_preview(msg, report)
                    continue
                if kind == 'cancelled':
                    self.select_provider()
                    text = '已取消检查。' if self.mode in ('check','preview') else '已取消检测，自动监控已暂停，原进度已保留。'
                    self.status.configure(text=text, fg=MUTED)
                    continue
                if kind in ('check_ok', 'check_failed'):
                    self.select_provider()
                    self.status.configure(text=msg.splitlines()[0], fg=MUTED if kind=='check_ok' else DANGER)
                    if self.root.state() in ('withdrawn', 'iconic'):
                        self.tray.notify(report, msg, kind=='check_failed')
                        continue
                    dialog = messagebox.showinfo if kind == 'check_ok' else messagebox.showerror
                    dialog(f'{report} · ' + ('检查通过' if kind == 'check_ok' else '检查失败'), msg)
                    continue
                if kind == 'pending':
                    self.last_error = None
                    self.failures = 0
                    self.due = time.monotonic() + int(self.config['minutes']) * 60
                    self.status.configure(text='等待确认  ·  ' + msg, fg=AMBER, cursor='')
                    if self.pending_notice != msg:
                        self.tray.notify('CodeGuard · 等待确认', msg, False)
                    self.pending_notice = msg
                    continue
                self.pending_notice = None
                failed = kind == 'error' or report and not report['complete']
                self.failures = self.failures + 1 if failed else 0
                interval = int(self.config['minutes']) * 60
                delay = max(interval, min(3600, 300 * 2**min(4, self.failures-1))) if failed else interval
                self.due = time.monotonic() + delay
                prefix = '检测未完成（点击查看）  ' if failed else ''
                elapsed = time.monotonic() - self.started
                self.status.configure(text=time.strftime('%H:%M:%S  ') + f'耗时 {elapsed:.1f} 秒  ' + prefix + msg.replace('\n',' ')[:84],
                                      fg=DANGER if failed else MUTED, cursor='hand2' if failed else '')
                if report:
                    self.refresh()
                if failed and self.last_error != msg:
                    self.tray.notify('CodeGuard · 检测未完成', msg)
                elif report and not failed and (report['findings'] or not self.config['alerts_only']
                                                or (report['result'] != '已跳过' and self.root.state() in ('withdrawn', 'iconic'))):
                    self.tray.notify('CodeGuard · ' + report['result'], msg, bool(report['findings']))
                self.last_error = msg if failed else None
        except Empty:
            pass
        active = self.config['active']
        if active and not self.busy and time.monotonic() >= self.due:
            self.start('auto')
        self.toggle_button.configure(text='暂停监控' if active else '开始监控')
        delay = max(0, int(self.due - time.monotonic()))
        hint = f"每 {self.config['minutes']} 分钟检查"
        if self.busy:
            minutes, seconds = divmod(int(time.monotonic() - self.started), 60)
            hint = f'已用时 {minutes:02d}:{seconds:02d}'
            self.status.configure(text=f'{self.stage}  ·  {minutes:02d}:{seconds:02d}', fg=BLUE)
            self.badge.configure(text='●  检测中', fg='#9DC4FF')
        elif active:
            hint = f'{delay//60:02d}:{delay%60:02d} 后' + ('重试' if self.failures else '检查')
            self.badge.configure(text='●  监控中', fg=MINT)
        else:
            self.badge.configure(text='○  已暂停', fg=NAV_TEXT)
        self.activity.configure(text=hint)
        self.tick_timer = self.root.after(150 if self.busy else 350, self.tick)

    def show_preview(self, message, prompts):
        key = self.config['provider']
        name = PROVIDERS[key].name + ' · ' + model_label(key, selected_model(self.config))
        if not prompts:
            messagebox.showinfo('发送预览 · ' + name, message)
            return
        win = tk.Toplevel(self.root, bg=BG)
        win.title('发送预览 · ' + name)
        size_window(win, 950, 700)
        head = tk.Frame(win, bg=PAPER, padx=px(22), pady=px(16))
        head.pack(fill='x')
        label(head, '发送预览', 20, INK, True).pack(anchor='w')
        label(head, name + '  ·  ' + message, 14, BLUE, wraplength=px(690)).pack(fill='x', pady=px(5))
        label(head, '下方是拟发送的提示词和数据，已展开换行。正式检测时将重新获取远程版本。',
              13, MUTED, wraplength=px(690)).pack(fill='x')
        if self.config['active']:
            label(head, '自动监控仍按计划运行。仅想查看内容时，请先暂停监控。', 13, AMBER).pack(fill='x')
        divider(win)
        selector = ttk.Combobox(win, state='readonly', font=font(), values=[item[0] for item in prompts])
        selector.pack(fill='x', padx=px(20), pady=px(12))
        view = ScrolledText(win, wrap='char', padx=px(16), pady=px(12), font=font(14, family='Consolas'),
                            relief='flat', bg=NAV, fg='#E3EFFB', selectbackground=BLUE, selectforeground=PAPER)
        view.pack(fill='both', expand=True, padx=px(20), pady=(0, px(18)))

        def display(event=None):
            view.configure(state='normal')
            view.delete('1.0','end')
            view.insert('1.0', prompts[selector.current()][1].replace('\\n','\n'))
            view.configure(state='disabled')
        selector.current(0)
        selector.bind('<<ComboboxSelected>>', display)
        display()
        win.bind('<Escape>', lambda e: win.destroy())

    def refresh(self):
        self.records = []
        for path in sorted((DATA / 'reports').glob('*.json'), reverse=True)[:200]:
            try:
                self.records.append(Record.from_report(path.name, load(path, {})))
            except (OSError, KeyError, TypeError, ValueError):
                continue
        authors = unique_authors(name for row in self.records for name in row.authors)
        selected = self.author_filter.get()
        self.author_filter.configure(values=['全部提交人', *sorted(authors, key=str.casefold)])
        if selected not in authors:
            self.author_filter.current(0)
        self.filter_history()

    def filter_history(self, event=None):
        selected = self.history.selection()
        self.history.delete(*self.history.get_children())
        choice = self.result_filter.get()
        author = self.author_filter.get() if self.author_filter.current() > 0 else ''
        scope = self.scope_filter.get()
        days = (None, 1, 7, 30)[self.time_filter.current()]
        since = date.today() - timedelta(days=days-1) if days else None
        people = set()
        total_risks = high = visible = 0
        for row in self.records:
            if since and row.when.date() < since:
                continue
            if scope != '全部范围' and row.scope != scope:
                continue
            if author and not any(n.casefold() == author.casefold() for n in row.authors):
                continue
            if choice == '仅看风险':
                if not row.risks:
                    continue
            elif choice != '全部结果' and row.result != choice:
                continue
            self.history.insert('', 'end', iid=row.filename, text=row.result,
                                image=self.dots.get(row.result, ''), values=row.values(author),
                                tags=('stripe',) if visible % 2 else ())
            people.update(n.casefold() for n in row.authors)
            total_risks += sum(row.risks.values())
            high += row.risks['高']
            visible += 1
        for widget, value in zip(self.metrics, (visible, total_risks, high, len(people))):
            widget.configure(text=str(value))
        items = self.history.get_children()
        self.count.configure(text=f'{visible} / {len(self.records)}' if visible != len(self.records) else '')
        self.commit_button.configure(state='normal' if items else 'disabled')
        self.detail_button.configure(state='normal' if items else 'disabled')
        if items:
            self.empty.place_forget()
            item = selected[0] if selected and selected[0] in items else items[0]
            self.history.selection_set(item)
            self.history.focus(item)
            self.history.see(item)
        else:
            self.empty_title.configure(text='没有匹配的记录' if self.records else '暂无审查记录')
            self.empty_hint.configure(text='请调整筛选条件。' if self.records else
                                     '配置仓库后，点击「审查最近提交」生成第一份报告。')
            self.empty.place(relx=.5, rely=.59, anchor='center')

    def open_folder(self):
        folder = DATA / 'reports'
        folder.mkdir(parents=True, exist_ok=True)
        os.startfile(folder)

    def click_author(self, event):
        row = self.history.identify_row(event.y)
        if (row and self.history.identify_column(event.x) == '#2'
                and self.history.identify_region(event.x, event.y) == 'cell'):
            self.history.selection_set(row)
            self.history.focus(row)
            self.open_report(by_author=True)
            return 'break'

    def open_report(self, event=None, by_author=False):
        if event and event.num == 1 and (not self.history.identify_row(event.y)
                                         or self.history.identify_column(event.x) == '#2'):
            return
        items = self.history.selection()
        if not items:
            return
        report = load(DATA / 'reports' / items[0], None)
        if not report:
            self.refresh()
            return
        win = tk.Toplevel(self.root, bg=BG)
        win.title('审查详情  ·  ' + report['time'])
        size_window(win, 880, 690)
        filename = f'CodeGuard-审查报告-{Path(items[0]).stem}.md'
        recover = bool('commits' not in report and report.get('changes'))
        pending = recover or any('git_links' not in issue for issue in report['findings'])
        if 'commits' not in report:
            report['commits'] = legacy_commits(report)

        def export(event=None):
            if export_button['state'] == 'disabled':
                return 'break'
            path = filedialog.asksaveasfilename(
                parent=win, title='导出审查报告', initialdir=str(DATA / 'exports'), initialfile=filename,
                defaultextension='.md', filetypes=[('Markdown 文档', '*.md')], confirmoverwrite=True)
            if path:
                try:
                    save_markdown(report, path)
                except (OSError, ValueError) as exc:
                    messagebox.showerror('导出失败', str(exc), parent=win)
                else:
                    messagebox.showinfo('导出成功', f'审查报告已保存到\n{path}', parent=win)
            return 'break'

        toolbar = tk.Frame(win, bg=BG, padx=px(22), pady=px(15))
        toolbar.pack(fill='x')
        export_button = button(toolbar, '导出 Markdown', export, True)
        export_button.pack(side='right')
        label(toolbar, '导出整批报告  ·  Ctrl+S', 13, MUTED).pack(side='right', padx=px(12))
        label(toolbar, '审查详情', 20, INK, True).pack(side='left')
        result = report['result']
        label(toolbar, result, 15, RISKS.get(result, MUTED), True).pack(side='left', padx=px(14))
        provider = report.get('provider', 'Codex')
        model = model_label(provider.lower(), report['model']) if report.get('model') else ''
        elapsed = '耗时 ' + duration(report['elapsed']) if 'elapsed' in report else ''
        info = '   ·   '.join(filter(None, (report['time'], report['kind'], provider, model, elapsed)))
        label(win, info, 13, MUTED, wraplength=px(710)).pack(fill='x', padx=px(22), pady=(0, px(14)))
        divider(win)
        win.bind('<Control-s>', export)
        tabs = ttk.Notebook(win)
        tabs.pack(fill='both', expand=True)
        review = tk.Frame(tabs, bg=PAPER)
        changes = tk.Frame(tabs, bg=PAPER)
        tabs.add(review, text='整批审查')
        tabs.add(changes, text='按提交人查看')
        view = ScrolledText(review, wrap='char', padx=px(24), pady=px(8), fg=INK, bg=PAPER,
                            font=font(15), spacing1=px(3), spacing3=px(4), relief='flat')
        view.pack(fill='both', expand=True)
        fill_report(view, report, report_authors(report), pending)
        bar = tk.Frame(changes, bg=PAPER, padx=px(18), pady=px(10))
        bar.pack(fill='x')
        selector = ttk.Combobox(bar, state='readonly', font=font(), width=18)
        selector.pack(side='left')
        paths = tk.BooleanVar(win)
        message = label(bar, '', 13, MUTED)
        message.pack(side='right')
        divider(changes)
        log = ScrolledText(changes, wrap='char', padx=px(20), pady=px(10), fg=INK, bg=PAPER,
                           font=font(14), spacing3=px(4), relief='flat')
        log.pack(fill='both', expand=True)

        def display(*_):
            name = selector.get() if selector.current() > 0 else ''
            fill_commits(log, report['commits'], name, paths.get(), report['findings'])

        def select_author(event=None):
            paths.set(selector.current() > 0)
            display()

        def update_commits(commits):
            selected = selector.get() or (self.author_filter.get() if self.author_filter.current() > 0 else '')
            report['commits'] = commits
            authors = unique_authors(c['author'] for c in commits)
            selector.configure(values=['全部提交人', *authors])
            selector.current(next((i for i, a in enumerate(authors, 1) if a.casefold() == selected.casefold()), 0))
            message.configure(text=f'共 {len(authors)} 人  ·  {len(commits)} 条提交')
            display()

        selector.bind('<<ComboboxSelected>>', select_author)
        ttk.Checkbutton(bar, text='显示文件路径', variable=paths, command=display).pack(side='left', padx=px(14))
        paths.set(self.author_filter.current() > 0 or len(report_authors(report)) == 1)
        update_commits(report['commits'])
        if by_author:
            tabs.select(changes)
        if pending:
            message.configure(text='正在关联本地 Git 提交…')
            export_button.configure(state='disabled', text='正在关联提交…')

            def on_ready(data):
                commits, findings = data
                report['findings'] = findings
                update_commits(commits)
                fill_report(view, report, report_authors(report))
                export_button.configure(state='normal', text='导出 Markdown')

            self.recover_history(win, report, recover, on_ready)
        win.bind('<Escape>', lambda e: win.destroy())

    def recover_history(self, win, report, recover, update):
        # Older reports have only short log lines. Avoid Git work on the Tk thread.
        ready = Queue()

        def worker():
            commits, findings = report['commits'], report['findings']
            try:
                if recover:
                    commits = recover_commits(report, DATA / 'mirrors')
                findings = link_findings(dict(report, commits=commits), DATA / 'mirrors')
            except (OSError, ValueError, RuntimeError, TypeError, KeyError):
                # Missing historical objects must not make the original report unusable.
                pass
            finally:
                ready.put((commits, findings))

        def poll():
            if not win.winfo_exists():
                return
            try:
                update(ready.get_nowait())
            except Empty:
                self.root.after(100, poll)

        threading.Thread(target=worker, daemon=True).start()
        self.root.after(100, poll)

    def hide(self):
        if self.tray.available:
            self.root.withdraw()
        else:
            self.root.iconify()

    def restore(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def exit(self):
        self.closing = True
        if self.busy:
            self.cancel()
            return
        self.root.after_cancel(self.tick_timer)
        self.tray.close()
        self.root.destroy()

