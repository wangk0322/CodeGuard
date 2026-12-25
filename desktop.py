import os
from pathlib import Path
from queue import Queue, Empty
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from markdown_report import save_markdown
from monitor import DATA, DEFAULT, LABELS, details, git, load, save, scan, validate
from providers import (PROVIDERS, AGY_MODELS, DEFAULT_LABEL, MODEL_KEYS, check_environment,
                       review, cached_codex_models, model_label, selected_model, list_models)
from tasks import Task, Cancelled, check_cancelled
import windows

CONFIG = DATA / 'config.json'
INK, MUTED, BLUE, BG = '#152743', '#536781', '#205BCC', '#F1F5FA'
FONT = 'Microsoft YaHei UI'


def label(parent, text='', size=10, color=INK, bold=False, **kw):
    return tk.Label(parent, text=text, font=(FONT, size, 'bold' if bold else 'normal'),
                    bg=parent['bg'], fg=color, anchor='w', justify='left', **kw)


def button(parent, text, command, primary=False):
    return tk.Button(parent, text=text, command=command, font=(FONT, 10, 'bold' if primary else 'normal'),
                     bg=BLUE if primary else '#E8EFFB', fg='white' if primary else '#174BA6',
                     activebackground='#16489C' if primary else '#D8E6FD',
                     activeforeground='white' if primary else '#174BA6',
                     relief='flat', borderwidth=0, padx=14, pady=7, cursor='hand2')


class App:
    def __init__(self, root):
        self.root = root
        self.config = {**DEFAULT, **load(CONFIG, {})}
        self.busy = False
        self.closing = False
        self.task = None
        self.failures = 0
        self.last_error = None
        self.due = time.monotonic()
        self.events = Queue()
        root.title('CodeGuard 1.4  ·  代码变更监控')
        root.configure(bg=BG)
        root.option_add('*Font', (FONT, 10))
        scale = max(1, root.winfo_fpixels('1i') / 105)
        width = min(root.winfo_screenwidth()-40, int(960 * scale))
        height = min(root.winfo_screenheight()-90, int(705 * scale))
        root.geometry(f'{width}x{height}')
        root.minsize(min(width, 800), min(height, 600))
        top = tk.Frame(root, bg='#102441', padx=22, pady=14)
        top.pack(fill='x')
        label(top, 'CodeGuard', 17, 'white', True).pack(side='left')
        label(top, '  /  个人代码监控', 10, '#BED3F4').pack(side='left')
        self.badge = label(top, '', 10, '#82E3CB', True)
        self.badge.pack(side='right')
        self.nav = tk.Frame(root, bg='white', padx=18, pady=7)
        self.nav.pack(fill='x')
        self.tabs = []
        for i, name in enumerate(('监控概览', '仓库与规则')):
            btn = button(self.nav, name, lambda n=i: self.page(n))
            btn.pack(side='left', padx=3)
            self.tabs.append(btn)
        button(self.nav, '退出', self.exit).pack(side='right', padx=3)
        self.hide_button = button(self.nav, '收起到托盘', self.hide)
        self.hide_button.pack(side='right', padx=3)
        self.cancel_button = button(self.nav, '取消检测', self.cancel)
        self.cancel_button.configure(state='disabled')
        self.cancel_button.pack(side='right', padx=3)
        self.status = label(root, '首次增量检查会记录远程版本。关闭窗口将收起到托盘。', 10, MUTED)
        self.status.pack(side='bottom', fill='x', padx=22, pady=8)
        self.status.bind('<Button-1>', self.error_detail)
        self.main = tk.Frame(root, bg=BG)
        self.settings = tk.Frame(root, bg='white')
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

    def page(self, n):
        for i, page in enumerate([self.main, self.settings]):
            page.pack_forget()
            self.tabs[i].configure(bg='#DFEBFF' if i == n else 'white', fg=BLUE if i == n else MUTED)
        (self.main, self.settings)[n].pack(fill='both', expand=True, padx=20, pady=(14, 0))

    def build_main(self):
        card = tk.Frame(self.main, bg='white', padx=16, pady=12)
        card.pack(fill='x')
        self.summary = label(card, '', 11, INK, True)
        self.summary.pack(fill='x')
        self.activity = label(card, '', 10, MUTED)
        self.activity.pack(fill='x', pady=(4, 10))
        row = tk.Frame(card, bg='white')
        row.pack(fill='x')
        self.toggle_button = button(row, '开始监控', self.toggle, True)
        self.toggle_button.pack(side='left')
        self.poll = button(row, '立即检测', lambda: self.start('poll'))
        self.poll.pack(side='left', padx=7)
        self.preview = button(row, '发送预览', lambda: self.start('preview'))
        self.preview.pack(side='left', padx=(0,7))
        self.latest = button(row, '审查最近提交', lambda: self.start('latest'))
        self.latest.pack(side='left')
        self.reset = button(row, '重设基线', self.reset_baseline)
        self.reset.pack(side='right')
        label(card, '立即检测会将新增源码差异、相关片段及关注规则交给所选工具。发送预览只访问 Git，不调用 AI。', 9, MUTED).pack(fill='x', pady=(8,0))
        header = tk.Frame(self.main, bg=BG, pady=9)
        header.pack(fill='x')
        label(header, '审查记录', 11, INK, True).pack(side='left')
        label(header, '双击查看审查详情或导出 Markdown', 9, MUTED).pack(side='right')
        panel = tk.Frame(self.main, bg='white')
        panel.pack(fill='both', expand=True)
        style = ttk.Style()
        style.theme_use('clam')
        style.configure('Treeview', font=(FONT, 10), rowheight=max(36, int(self.root.winfo_fpixels('14p')*2)),
                        fieldbackground='white', background='white', foreground=INK, borderwidth=0)
        style.configure('Treeview.Heading', background='#E3EBF7', foreground=MUTED,
                        font=(FONT, 10, 'bold'), relief='flat', padding=6)
        style.map('Treeview', background=[('selected', '#DCEAFF')], foreground=[('selected', INK)])
        self.history = ttk.Treeview(panel, show='headings', columns=('time','result','summary'),
                                    selectmode='browse', height=5)
        for key, title, width in [('time','检测时间',150), ('result','结果',104), ('summary','审查摘要',300)]:
            self.history.heading(key, text=title, anchor='w')
            self.history.column(key, width=width, stretch=key=='summary', anchor='w')
        for name, color in [('高风险','#B32532'), ('中风险','#995300'), ('未完成','#AD3030'),
                            ('未发现','#09705A'), ('已跳过',MUTED)]:
            self.history.tag_configure(name, foreground=color)
        scroll = ttk.Scrollbar(panel, command=self.history.yview)
        scroll.pack(side='right', fill='y')
        self.history.configure(yscrollcommand=scroll.set)
        self.history.pack(fill='both', expand=True)
        self.history.bind('<Double-1>', self.open_report)
        self.history.bind('<Return>', self.open_report)
        self.empty = label(panel, '暂无审查记录。设置仓库后可点击「审查最近提交」。', 10, MUTED)
        bottom = tk.Frame(self.main, bg=BG, pady=6)
        bottom.pack(fill='x')
        button(bottom, '查看详情', self.open_report).pack(side='right')
        button(bottom, '打开报告目录', self.open_folder).pack(side='right', padx=8)
        label(bottom, '最近 200 条  ·  静态审查，不执行项目代码', 9, MUTED).pack(side='left')

    def build_settings(self):
        foot = tk.Frame(self.settings, bg='white', padx=16, pady=10)
        foot.pack(side='bottom', fill='x')
        self.save_button = button(foot, '保存设置', self.apply, True)
        self.save_button.pack(side='right')
        self.check_button = button(foot, '检查本机环境', self.check)
        self.check_button.pack(side='right', padx=8)
        self.trial_button = button(foot, '试运行', lambda: self.check(True))
        self.trial_button.pack(side='right')
        label(foot, '保存后可在「监控概览」开启监控。', 9, MUTED).pack(side='left')
        canvas = tk.Canvas(self.settings, bg='white', highlightthickness=0)
        bar = ttk.Scrollbar(self.settings, command=canvas.yview)
        bar.pack(side='right', fill='y')
        canvas.pack(side='left', fill='both', expand=True)
        canvas.configure(yscrollcommand=bar.set)
        form = tk.Frame(canvas, bg='white', padx=20, pady=12)
        slot = canvas.create_window(0, 0, window=form, anchor='nw')
        canvas.bind('<Configure>', lambda e: canvas.itemconfigure(slot, width=e.width))
        form.bind('<Configure>', lambda e: canvas.configure(scrollregion=canvas.bbox('all')))
        self.root.bind('<MouseWheel>', lambda e: canvas.yview_scroll(-int(e.delta/120), 'units')
                       if self.settings.winfo_ismapped() and e.widget.winfo_toplevel() == self.root else None)
        form.columnconfigure(1, weight=1)
        self.values = {k: (tk.BooleanVar if isinstance(v, bool) else tk.StringVar)(value=v)
                       for k, v in self.config.items()}

        def entry(k, col, row, width):
            ttk.Entry(form, textvariable=self.values[k], width=width, font=(FONT, 10)).grid(
                row=row, column=col, sticky='ew', padx=6, pady=5, ipady=4)
        label(form, '本地 Git 仓库', 11, INK, True).grid(row=0, column=0, columnspan=5, sticky='w')
        label(form, '可只选一端。读取 origin，独立拉取指定远程分支，不改本地开发目录。', 9, MUTED).grid(
            row=1, column=0, columnspan=5, sticky='w', pady=(2, 6))
        for i, (key, name) in enumerate(LABELS.items(), 2):
            label(form, name + '目录').grid(row=i, column=0, sticky='w')
            entry(key, 1, i, 24)
            button(form, '选择', lambda k=key: self.choose(k)).grid(row=i, column=2, padx=4)
            label(form, '分支').grid(row=i, column=3, padx=(10, 2))
            entry(key + '_branch', 4, i, 16)
        label(form, '本人邮箱').grid(row=4, column=0, sticky='w')
        entry('identity', 1, 4, 24)
        label(form, '间隔（分钟）').grid(row=4, column=2, columnspan=2)
        entry('minutes', 4, 4, 16)
        options = tk.Frame(form, bg='white')
        options.grid(row=5, column=0, columnspan=5, sticky='w', pady=4)
        for key, title in [('ignore_self','跳过纯本人提交'), ('alerts_only','前台仅提醒风险和失败'), ('startup','登录 Windows 后启动')]:
            tk.Checkbutton(options, text=title, variable=self.values[key], bg='white', fg=INK,
                           activebackground='white', selectcolor='white').pack(side='left', padx=(0,12))
        row = tk.Frame(form, bg='white')
        row.grid(row=6, column=0, columnspan=5, sticky='w', pady=(8, 6))
        label(row, '审查工具', 11, INK, True).pack(side='left', padx=(0,10))
        self.provider_box = ttk.Combobox(row, state='readonly', width=16,
                                         values=[tool.name for tool in PROVIDERS.values()])
        self.provider_box.set(PROVIDERS[self.config['provider']].name)
        self.provider_box.pack(side='left')
        self.cli_hint = label(row, '', 9, MUTED)
        self.cli_hint.pack(side='left', padx=10)
        self.provider_box.bind('<<ComboboxSelected>>', self.select_provider)
        self.model_row = tk.Frame(form, bg='white')
        self.model_row.grid(row=7, column=0, columnspan=5, sticky='w', pady=4)
        label(self.model_row, '审查模型', 11, INK, True).pack(side='left', padx=(0,10))
        self.model_options = {'codex': cached_codex_models(), 'cursor': []}
        self.model_key = None
        self.model_box = ttk.Combobox(self.model_row, width=28)
        self.model_box.pack(side='left')
        self.reload_models = button(self.model_row, '刷新模型', self.refresh_models)
        self.reload_models.pack(side='left', padx=6)
        label(self.model_row, '  每批最多等待 15 分钟', 9, MUTED).pack(side='left')
        self.select_provider()
        label(form, '重点关注的功能和规则（可选）', 10, INK, True).grid(row=8, column=0, columnspan=5, sticky='w', pady=4)
        self.focus = tk.Text(form, font=(FONT, 10), wrap='word', height=3, bg='#F5F8FD', fg=INK,
                             relief='flat', highlightbackground='#CFDAE9', highlightthickness=1, padx=8, pady=6)
        self.focus.grid(row=9, column=0, columnspan=5, sticky='ew')
        self.focus.insert('1.0', self.config['focus'])
        label(form, '只向所选工具发送源码差异、相关片段和关注规则，使用该工具的账号额度。\n'
                    '首次增量检测仅记录版本。最近提交审查会分别比较两端最新提交与其第一父提交。', 9, MUTED).grid(
                        row=10, column=0, columnspan=5, sticky='w', pady=8)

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
        self.task = task = Task()
        def runner():
            try:
                result = task.execute(work)
            except Cancelled:
                result = ('cancelled', '', None)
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
                self.cancel_button.configure(state='disabled')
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
                    self.status.configure(text=msg.splitlines()[0], fg=MUTED if kind=='check_ok' else '#AA3030')
                    if self.root.state() in ('withdrawn', 'iconic'):
                        self.tray.notify(report, msg, kind=='check_failed')
                        continue
                    dialog = messagebox.showinfo if kind == 'check_ok' else messagebox.showerror
                    dialog(f'{report} · ' + ('检查通过' if kind == 'check_ok' else '检查失败'), msg)
                    continue
                failed = kind == 'error' or report and not report['complete']
                self.failures = self.failures + 1 if failed else 0
                interval = int(self.config['minutes']) * 60
                delay = max(interval, min(3600, 300 * 2**min(4, self.failures-1))) if failed else interval
                self.due = time.monotonic() + delay
                prefix = '检测未完成（点击查看）  ' if failed else ''
                elapsed = time.monotonic() - self.started
                self.status.configure(text=time.strftime('%H:%M:%S  ') + f'耗时 {elapsed:.1f} 秒  ' + prefix + msg.replace('\n',' ')[:84],
                                      fg='#AA3030' if failed else MUTED, cursor='hand2' if failed else '')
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
        self.badge.configure(text='●  检测中' if self.busy else '●  监控中' if active else '○  已暂停')
        names = [f"{name}   {Path(self.config[k]).name} / {self.config[k+'_branch']}"
                 for k, name in LABELS.items() if self.config[k]]
        self.summary.configure(text='     ·     '.join(names) or '请先选择 Git 仓库')
        delay = max(0, int(self.due - time.monotonic()))
        if self.busy:
            minutes, seconds = divmod(int(time.monotonic() - self.started), 60)
            hint = f'{self.stage}  ·  {minutes:02d}:{seconds:02d}'
            self.status.configure(text=hint, fg=BLUE)
        elif active:
            hint = f'{delay//60:02d}:{delay%60:02d} 后' + ('重试' if self.failures else '检查')
        else:
            hint = '自动监控已暂停'
        provider = self.config['provider']
        shown = model_label(provider, self.config[MODEL_KEYS[provider]])
        self.activity.configure(text=hint if self.busy else
                                f"{PROVIDERS[provider].name} · {shown}   /   每 {self.config['minutes']} 分钟   /   {hint}")
        self.tick_timer = self.root.after(150 if self.busy else 350, self.tick)

    def show_preview(self, message, prompts):
        key = self.config['provider']
        name = PROVIDERS[key].name + ' · ' + model_label(key, selected_model(self.config))
        if not prompts:
            messagebox.showinfo('发送预览 · ' + name, message)
            return
        win = tk.Toplevel(self.root, bg='white')
        win.title('发送预览 · ' + name)
        win.geometry(f'{min(950,self.root.winfo_screenwidth()-80)}x{min(700,self.root.winfo_screenheight()-120)}')
        label(win, message, 11, INK, True).pack(fill='x', padx=16, pady=(12,4))
        label(win, '下方为 CodeGuard 准备的审查提示词和数据，已展开换行。正式检测重新获取远端版本。', 9, MUTED).pack(fill='x', padx=16)
        if self.config['active']:
            label(win, '自动监控仍按计划运行。仅想查看内容时，请先暂停监控。', 9, '#995300').pack(fill='x', padx=16)
        selector = ttk.Combobox(win, state='readonly', values=[item[0] for item in prompts])
        selector.pack(fill='x', padx=16, pady=8)
        view = ScrolledText(win, wrap='char', padx=12, pady=8, font=('Consolas',10), relief='flat', bg=BG)
        view.pack(fill='both', expand=True, padx=16, pady=(0,16))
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
        self.history.delete(*self.history.get_children())
        for path in sorted((DATA / 'reports').glob('*.json'), reverse=True)[:200]:
            try:
                r = load(path, {})
                self.history.insert('', 'end', iid=path.name, values=(r['time'][5:], r['result'],
                                    r.get('provider', 'Codex') + ' · ' + r['summary'].replace('\n',' ')), tags=(r['result'],))
            except (OSError, KeyError, ValueError):
                continue
        if self.history.get_children():
            self.empty.place_forget()
            self.history.selection_set(self.history.get_children()[0])
        else:
            self.empty.place(relx=.5, rely=.54, anchor='center')

    def open_folder(self):
        folder = DATA / 'reports'
        folder.mkdir(parents=True, exist_ok=True)
        os.startfile(folder)

    def open_report(self, event=None):
        items = self.history.selection()
        if not items:
            return
        report = load(DATA / 'reports' / items[0], None)
        if not report:
            self.refresh()
            return
        win = tk.Toplevel(self.root)
        win.title('审查详情  ·  ' + report['time'])
        win.geometry(f'{min(880,self.root.winfo_screenwidth()-80)}x{min(680,self.root.winfo_screenheight()-120)}')
        filename = f'CodeGuard-审查报告-{Path(items[0]).stem}.md'

        def export(event=None):
            path = filedialog.asksaveasfilename(
                parent=win, title='导出审查报告', initialfile=filename,
                defaultextension='.md', filetypes=[('Markdown 文档', '*.md')], confirmoverwrite=True)
            if path:
                try:
                    save_markdown(report, path)
                except (OSError, ValueError) as exc:
                    messagebox.showerror('导出失败', str(exc), parent=win)
                else:
                    messagebox.showinfo('导出成功', f'审查报告已保存到\n{path}', parent=win)
            return 'break'

        toolbar = tk.Frame(win, bg=BG, padx=16, pady=8)
        toolbar.pack(fill='x')
        button(toolbar, '导出 Markdown', export, True).pack(side='right')
        label(toolbar, 'Ctrl+S', 9, MUTED).pack(side='right', padx=10)
        win.bind('<Control-s>', export)
        view = ScrolledText(win, wrap='char', padx=22, pady=18, fg=INK, bg='white',
                            font=(FONT,11), spacing1=4, spacing3=3, relief='flat')
        view.pack(fill='both', expand=True)
        view.insert('1.0', details(report))
        view.configure(state='disabled')
        win.bind('<Escape>', lambda e: win.destroy())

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

