# CodeGuard

[简体中文](#简体中文) · [English](#english) · [GitHub](https://github.com/wangk0322/CodeGuard)

**Windows 桌面端 Git 变更监控与 AI 回归审查工具**

**AI-assisted regression reviews for remote Git branches on Windows**

**[下载 Windows 版 / Download for Windows x64 (v1.4 · ZIP)](https://github.com/wangk0322/CodeGuard/releases/download/v1.4/CodeGuard-1.4-Windows-x64-EXE.zip)** · [发布说明 / Release notes](https://github.com/wangk0322/CodeGuard/releases/tag/v1.4)

**源码 / Source: v1.5** · [从源码启动](#从源码启动) · [Run from source](#run-from-source)

## 简体中文

后端把返回字段 `userName` 改成了 `name`，前端列表还在调用 `row.userName.trim()`。这次提交只改了 Java 文件，却可能让 Vue 页面在加载时出错。

CodeGuard 定时检查远程分支，把新增代码差异和相关调用片段交给你选择的 AI 工具，帮助你找到这类跨文件、跨仓库的回归风险。你可以监控一个仓库，也可以同时监控一对前后端仓库。程序在个人电脑上运行，无需部署服务、数据库或 Webhook。

[功能特点](#功能特点) · [安装与启动](#安装与启动) · [配置仓库](#配置仓库) · [第一次审查](#第一次审查) · [数据与隐私](#数据与隐私)

### 功能特点

- **增量监控**　按远程分支比较上次记录的版本和当前版本。团队直接推送到公共分支时，监控该分支即可。采用合并流程时，监控合并目标分支。
- **跨仓库分析**　根据接口路径、模块和关键字段查找相关代码。即使只有后端变更，也可以检查前端调用点。适合 Vue 3 与 Spring Boot 等分仓项目。
- **可选工具和模型**　通过本机 CLI 调用 Codex、Cursor 或 Antigravity。可填写重点关注的功能，审查规则见 [Skill](skills/codeguard-review/SKILL.md) 和 [自动审查提示词](skills/codeguard-review/automatic.txt)。
- **后台运行**　支持系统托盘、桌面通知、登录 Windows 后启动、进度计时和取消检测。通过独立 Git 副本获取变更，不切换开发分支，也不修改工作区。
- **可追溯的报告**　按高、中、低风险列出代码位置、触发条件、判断依据、修复建议和复验步骤。历史报告可导出为 Markdown。
- **按提交人查看（v1.5）**　点击审查记录的「提交人」列，查看每个人的提交说明和文件变更。风险详情会标明命中的改动行或仅涉及同一文件的候选提交。Git 记录只能说明谁修改了代码，不能单独证明问题原因。

### 安装与启动

Windows x64 用户推荐直接使用 EXE，**无需安装 Python 或下载源码**。两种启动方式都需要安装 [Git for Windows](https://gitforwindows.org/)，并安装、登录下表中的**一种**命令行工具。请确保 Windows 的 `PATH` 中能找到 Git 和所选工具。

| 审查工具 | CodeGuard 识别的命令 | 模型设置 |
| --- | --- | --- |
| [Codex CLI](https://developers.openai.com/codex/cli/) | `codex` | 沿用工具默认模型、刷新列表或手填模型 ID |
| [Cursor CLI](https://cursor.com/cli) | `cursor-agent` 或兼容的 `agent` | 沿用工具默认模型、刷新列表或手填模型 ID |
| [Antigravity CLI](https://antigravity.google/docs/install/?tab=cli) | `agy` | 从预设列表选择，默认 Gemini Neon (Extra High) |

#### 使用 EXE 启动（推荐）

1. 下载 [CodeGuard-1.4-Windows-x64-EXE.zip](https://github.com/wangk0322/CodeGuard/releases/download/v1.4/CodeGuard-1.4-Windows-x64-EXE.zip)。从 [Releases 页面](https://github.com/wangk0322/CodeGuard/releases/tag/v1.4) 下载时，请在 **Assets** 中选择这个文件。`Source code (zip)` 只包含源码。
2. 右键点击 ZIP，选择 **全部解压**。打开解压后的文件夹，双击 `CodeGuard-1.4.exe`。
3. 首次启动时，在 **仓库与规则** 中选择已登录的审查工具，点击 **检查本机环境**。检查通过后，按下方步骤[配置仓库](#配置仓库)并[开始第一次审查](#第一次审查)。

**从旧版升级**　先在旧版窗口点击 **退出**，再启动新版。点击窗口关闭按钮通常只会收起到托盘。同一 Windows 用户可以沿用原有配置和审查记录。如果启用了 **登录 Windows 后启动**，请在新版中点击一次 **保存设置**，更新启动路径。

#### 从源码启动

安装带 Tkinter 的 [Python](https://www.python.org/downloads/windows/)（推荐 3.11）。CodeGuard 只使用 Python 标准库，无需安装额外的 pip 包。在 PowerShell 中运行以下命令。

```powershell
git clone https://github.com/wangk0322/CodeGuard.git
cd CodeGuard
python -B .\CodeGuard.pyw
```

也可以双击 `启动代码监控.cmd`，该脚本需要能找到 `pythonw.exe`。

### 配置仓库

1. 先在本机克隆要监控的项目，确保 Git 可以通过 SSH 或凭据管理器访问 `origin`。请勿把密码或令牌写进远程地址。
2. 打开 **仓库与规则**，选择前端、后端或两者的本地 Git 目录。程序会读取当前分支，请改成希望监控的远程分支名，例如 `main` 或 `develop`，无需填写 `origin/`。
3. 设置轮询间隔（v1.5 默认 15 分钟，v1.4 默认 5 分钟，可选 1–1440 分钟）。仅在勾选 **跳过纯本人提交** 时需要本人 Git 邮箱。如果一批提交中同时有其他作者，仍会审查整批变更。
4. 选择审查工具和模型。点击 **检查本机环境** 验证 Git、CLI 和登录状态。可选的 **试运行** 会发送虚构的字段改名示例，消耗一次 AI 调用额度，不读取你的项目。
5. 在 **重点关注的功能和规则** 中填写业务关注点，然后点击 **保存设置**。例如，`检查用户列表和详情页是否仍能正常展示姓名，特别关注字段改名和空值处理。`

### 第一次审查

> **第一次点击「立即检测」只记录当前远程版本，不调用 AI。** 想马上看到一份真实报告，可以点击 **审查最近提交**。这会把每个已配置分支的最新提交与其第一父提交比较，不改变增量监控进度。

以开头的字段改名为例，在 **监控概览** 中按以下步骤操作。

1. 点击 **立即检测** 建立基线。等后端的字段改名提交推送或合并到受监控分支。
2. 点击 **发送预览**，检查准备发送的差异、关联片段、文件路径和关注规则。预览会访问 Git，不调用 AI，也不更新基线。仅想预览时请先暂停自动监控。
3. 点击 **立即检测** 发起审查。程序会重新获取远程版本，如果有新提交，实际材料可能与预览不同。
4. 双击 **审查记录**，查看报告是否指出前端仍在读取旧字段。按复验步骤打开用户列表，分别检查正常姓名和空值。点击 **导出 Markdown** 或按 `Ctrl+S` 保存报告，导出不会再次调用 AI。
5. 点击 **开始监控** 启用定时检查。自动监控与 **立即检测** 共用进度。关闭窗口通常会收起到托盘，彻底结束程序请点 **退出**。

| 操作 | 对监控进度的影响 |
| --- | --- |
| 暂停监控 | 停止后续轮询，当前审查继续执行 |
| 取消检测 | 中止当前检测，暂停自动监控，保留原进度 |
| 重设基线 | 跳过尚未审查的变更，用最新远程版本作为起点，操作前请确认 |

### 数据与隐私

- **发送范围**　有符合条件的源码差异时，程序向所选 CLI 提交审查指令、关注规则、版本标识、变更路径清单、差异和抽取的关联片段。大变更可能分批调用，消耗多次额度。
- **脱敏限制**　程序会排除部分敏感文件内容，并遮盖部分常见凭据。被排除的文件名仍可能出现在清单中。关注规则、个人信息和业务数据也可能包含敏感内容。审查私有代码前，请确认有权将材料交给所选服务。
- **本地存储**　v1.5 使用程序同级的 `data/`，请放在可写目录。首次启动时，若该目录不存在或为空，会从 v1.4 的 `%LOCALAPPDATA%\CodeGuard` 复制数据并保留原件。切换程序目录前请先退出，再将整个 `data/` 一起迁移到新目录，避免覆盖已有数据。
- **请勿上传或分享 `data/`**　其中有个人设置 `config.json`、仓库副本和进度 `mirrors/`、审查报告 `reports/` 以及默认导出目录 `exports/`。分享 Markdown 前，请检查作者、分支、路径和代码证据。
- **审查边界**　CodeGuard 只做静态分析，关联代码为抽样片段。它不会编译或运行被审查的项目。“未发现”仅表示在已提供的材料中未发现风险，仍需运行测试并人工复核。

### 常见问题

**有本地提交，为什么提示没有变化？**

请确认提交已推送或合并到所选远程分支。本地未提交和未推送的改动均不参与监控。若状态为“已跳过”，请检查这次变更是否只有被排除的文件或非源码文件。

**检测失败或耗时较长怎么办？**

单击底部失败提示查看原因。检查 Git 访问权限、CLI 版本、登录状态和模型可用性。每批 AI 调用超时上限为 15 分钟。大范围变更可能需要回到前台，先预览，再手动确认发送。审查未完成时，原增量进度会保留。

---

## English

[简体中文](#简体中文) · [Features](#features) · [Installation](#installation) · [Configuration](#configuration) · [First review](#first-review) · [Data and privacy](#data-and-privacy)

A backend change renames `userName` to `name`, but a Vue list still calls `row.userName.trim()`. Only the Java code changed, yet the page may fail when it loads.

CodeGuard polls remote Git branches and sends new diffs and related code excerpts to your chosen AI tool to help identify regressions like this one. Monitor one repository or a frontend and backend pair from your Windows desktop. No server, database, or webhook is required.

The desktop interface and review reports are in Chinese. The instructions below include the exact button labels.

### Features

- **Incremental reviews.** Compare the last recorded revision with the current remote tip. Track the shared branch for direct pushes or the target branch for merged changes.
- **Cross-repository analysis.** Look up callers by API route, module, and field name, even when only one repository changed. This is especially useful for Vue 3 and Spring Boot projects.
- **Choice of provider and model.** Use Codex, Cursor, or Antigravity through its local CLI. Customize the review focus and inspect the [review skill](skills/codeguard-review/SKILL.md) and [automated review instructions](skills/codeguard-review/automatic.txt).
- **Background monitoring.** Use the system tray, desktop notifications, optional startup at sign-in, elapsed time, and cancellation. CodeGuard fetches into separate Git mirrors and leaves your working tree and checked-out branch untouched.
- **Markdown reports.** Each finding includes severity, location, trigger, evidence, a suggested fix, and verification steps. You can also export past reports.
- **Review by author (v1.5).** Click **提交人** in the history table to see each author's commits and changed files. Findings distinguish line matches from possible matches in the same file. Git history alone cannot establish the cause of a regression.

### Installation

On Windows x64, the packaged EXE is the quickest way to start. **No Python installation or source checkout is required.** Both options require [Git for Windows](https://gitforwindows.org/). Install and sign in to **one** of the CLIs below. Make sure Git and the selected CLI are on your Windows `PATH`.

| Provider | Commands recognized by CodeGuard | Model selection |
| --- | --- | --- |
| [Codex CLI](https://developers.openai.com/codex/cli/) | `codex` | Use the CLI default, refresh the list, or enter a model ID |
| [Cursor CLI](https://cursor.com/cli) | `cursor-agent` or a compatible `agent` | Use the CLI default, refresh the list, or enter a model ID |
| [Antigravity CLI](https://antigravity.google/docs/install/?tab=cli) | `agy` | Choose a preset. The default is Gemini Neon (Extra High) |

#### Run the EXE (recommended)

1. Download [CodeGuard-1.4-Windows-x64-EXE.zip](https://github.com/wangk0322/CodeGuard/releases/download/v1.4/CodeGuard-1.4-Windows-x64-EXE.zip). On the [release page](https://github.com/wangk0322/CodeGuard/releases/tag/v1.4), choose that file under **Assets**. The `Source code (zip)` archive contains only the source files.
2. Right-click the ZIP and choose **Extract All**. Open the extracted folder and double-click `CodeGuard-1.4.exe`.
3. On first launch, open **仓库与规则** (Repositories and rules), select the CLI you signed in to, and click **检查本机环境** (Check environment). Once the check passes, [configure your repositories](#configuration) and [run your first review](#first-review).

**Upgrading from an earlier version?** Click **退出** (Exit) in the old version before starting the new one. Closing the window usually hides it in the tray. The same Windows account keeps its settings and review history. If **登录 Windows 后启动** (Start at sign-in) is enabled, click **保存设置** (Save settings) in the new version to update the startup path.

#### Run from source

Install [Python for Windows](https://www.python.org/downloads/windows/) with Tkinter. Python 3.11 is recommended. CodeGuard uses the Python standard library and requires no additional pip packages. Run these commands in PowerShell.

```powershell
git clone https://github.com/wangk0322/CodeGuard.git
cd CodeGuard
python -B .\CodeGuard.pyw
```

Alternatively, double-click `启动代码监控.cmd` if `pythonw.exe` is on your path.

### Configuration

1. Clone the project you want to monitor. Make sure Git can access `origin` through SSH or a credential manager. Keep passwords and tokens out of the remote URL.
2. Open **仓库与规则** (Repositories and rules). Select a local frontend repository, backend repository, or both. CodeGuard fills in the current branch. Change it to the remote branch you want to track, such as `main` or `develop`, without the `origin/` prefix.
3. Set the polling interval from 1 to 1,440 minutes. The default is 15 minutes in v1.5 and 5 minutes in v1.4. Your Git email is required only for **跳过纯本人提交** (Skip changes authored only by me). A batch with other authors is reviewed in full.
4. Choose your provider and model. Click **检查本机环境** (Check environment) to verify Git, the CLI, and sign-in. The optional **试运行** (Trial run) sends a fictional field rename and uses one AI call without reading your project.
5. Enter optional instructions under **重点关注的功能和规则** (Review focus). For example, `Check whether the user list and detail page still display names after field renames or null values.` Click **保存设置** (Save settings).

### First review

> **The first incremental check records the remote revision without calling AI.** To review existing code immediately, choose **审查最近提交** (Review latest commit). This compares the tip of each configured branch with its first parent and leaves the monitoring baseline unchanged.

To follow the field rename example, open **监控概览** (Monitoring overview).

1. Click **立即检测** (Check now) to establish the baseline. Wait for the backend rename to reach the monitored branch.
2. Click **发送预览** (Preview payload) to inspect the diff, excerpts, paths, and review instructions. Preview fetches from Git without calling AI or advancing the baseline. Pause automatic monitoring first if you only want a preview.
3. Click **立即检测** again to start the review. CodeGuard fetches again, so commits that arrive after the preview may change the payload.
4. Double-click a row in **审查记录** (Review history). Check whether the report identifies the old field access. Verify the list with both a valid name and a missing name. Click **导出 Markdown** (Export Markdown) or press `Ctrl+S` to save the report without another AI call.
5. Select **开始监控** (Start monitoring) to enable polling. Manual incremental checks and scheduled checks share a baseline. Closing the window normally hides it in the tray. Choose **退出** (Exit) to quit.

| Action | Effect |
| --- | --- |
| 暂停监控 · Pause monitoring | Stops future polls and lets the current review finish |
| 取消检测 · Cancel check | Stops the running check, pauses monitoring, and keeps the previous baseline |
| 重设基线 · Reset baseline | Skips pending changes and starts tracking from the current remote tip |

### Data and privacy

- **What is sent.** When eligible source changes exist, CodeGuard passes review instructions, your focus text, revision IDs, changed paths, diffs, and selected excerpts to the chosen CLI. Large changes may consume multiple AI calls.
- **Redaction limits.** CodeGuard excludes the contents of some sensitive files and masks some common credential patterns. Excluded filenames may still appear in the path list. Focus text, personal information, and business data can remain visible. Confirm you have permission to share private code with the selected service.
- **Local storage.** Version 1.5 uses a writable `data/` folder next to the application. If it is missing or empty at startup, CodeGuard copies the v1.4 data from `%LOCALAPPDATA%\CodeGuard` and keeps the originals. When switching folders, exit first and bring `data/` with you. Avoid overwriting existing data.
- **Keep `data/` private.** It contains settings in `config.json`, Git mirrors and checkpoints in `mirrors/`, reports in `reports/`, and exports in `exports/` by default. Check author names, branches, paths, and code evidence before sharing an export.
- **Review limits.** CodeGuard performs static analysis on the supplied diff and sampled context. It does not build or run the monitored project. A clean report only covers the material reviewed. Run your tests and verify the affected behavior.

### Troubleshooting

**Why does CodeGuard show no changes after a local commit?**

Confirm that the commit was pushed or merged into the monitored remote branch. Local edits and unpushed commits are outside the monitoring scope. A skipped report may indicate that only excluded files or non-source files changed.

**What if a review fails or takes a long time?**

Click the failure message in the status bar for details. Check Git access, CLI compatibility, sign-in, and model availability. Each AI batch has a 15-minute timeout. Large changes may require a preview and manual confirmation in the foreground. An incomplete review keeps the previous checkpoint.

[Back to top](#codeguard) · [返回中文](#简体中文)
