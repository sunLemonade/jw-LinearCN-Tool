# LinearCN Tool — Linear Windows 桌面客户端简体中文汉化工具

参考 [auberginewly/LinearCN-Desktop](https://github.com/auberginewly/LinearCN-Desktop)（macOS 版）移植到 **Windows**，保留其「复用 LinearCN 中文词库 + MutationObserver 动态汉化」思路，并针对当前 Windows 客户端（Linear 1.32.10 / Electron 44）重新实现。

## 功能

- 自动检测 Linear 安装位置（默认路径 + 注册表卸载项）与客户端版本
- 复用 LinearCN 词库并针对当前界面逐页查漏补缺：**2683 条**有效词条 + **84 条**动态文案规则（日期、相对时间、计数、面包屑、浮层提示等），覆盖导航与侧边栏、命令面板、议题/项目/周期/视图/团队、设置各页（含权限、安全、计费、自动化、审查、Linear Code 等）、集成目录及详情页的通用界面文案
- 运行时动态汉化：`MutationObserver` 增量翻译 + 路由变化重扫 + 每 2.6 秒兜底重扫（防止框架回写英文或漏网节点）
- 图形界面（GUI）：一键汉化 / 一键恢复英文 / 刷新检测 / 打开备份目录，带执行日志与进度提示
- 修改前自动备份 `Linear.exe` 与 `resources/app.asar`（按内容去重，不支持覆盖原始备份）
- 检测 Linear 更新导致的汉化失效：状态显示「汉化失效 / 检测到 Linear 已更新（旧版本 → 新版本）」，支持一键重新应用
- 不读写 Linear 用户数据、登录信息；不拦截或修改任何网络请求
- 不关闭 Electron 安全机制：不改 Fuse（`RunAsNode`、`NodeOptions`、`Sandbox`、`ContextIsolation`、`AsarIntegrityValidation`、`OnlyLoadAppFromAsar` 等全部保持原样）
- 品牌名、产品名、团队标识、议题编号、用户名与用户输入内容按设计保持原文；已翻译内容的覆盖率与验证方式见下文「汉化覆盖与验证」

## 使用

直接双击 `dist/LinearCN-Tool.exe`（免安装单文件，约 10 MB）。

| 按钮 | 作用 |
|------|------|
| 一键汉化 / 重新应用汉化 | 关闭 Linear → 备份原始文件 → 注入词库并重封完整性 → 启动 Linear |
| 恢复英文 | 使用原始备份覆盖 `app.asar` 与 `Linear.exe`，恢复为官方原版 |
| 刷新检测 | 重新读取安装目录、版本与补丁状态 |
| 打开备份文件夹 | 打开 `%LOCALAPPDATA%\LinearCN-Tool\backups` |

命令行（便于排障与自动化）：

```text
LinearCN-Tool.exe --status  [--report out.json]
LinearCN-Tool.exe --apply   [--launch] [--report out.json]
LinearCN-Tool.exe --restore [--launch] [--report out.json]
LinearCN-Tool.exe --verify  [--report out.json]
```

## 原理（与 macOS 参考项目的差异）

参考项目直接解包 / 重打包 macOS 版 `app.asar`，并在主进程 `did-finish-load` 注入 `executeJavaScript`。在当前 Windows 客户端上该方案不可行，实测发现：

1. **注入点不同**：Windows 版主进程未打包成相同结构，且开启了沙箱预加载；因此改为把汉化脚本追加到 `out/preload/index.js`（预加载脚本，隔离世界运行，仅操作 DOM，不需要 Node 权限）。
2. **ASAR 完整性校验**：`EnableEmbeddedAsarIntegrityValidation` Fuse 开启，`Linear.exe` 的 `INTEGRITY/ELECTRONASAR` 资源保存 asar 头部哈希，asar 头部内还包含每个文件的内容哈希。直接重打包 `app.asar` 会触发 `FATAL: Integrity check failed`（已实测）。本工具在重建 asar 时重新计算全部文件哈希，并**同步更新** `Linear.exe` 中 `ELECTRONASAR` 资源记录的头部哈希（等长替换 64 位十六进制串），不修改任何 Fuse 配置。
3. **水合时机**：脚本在 `window.load` 之后延迟约 3.2 秒再启动观察器与首轮扫描，避免在 React 水合期间修改文本节点。
4. **动态更新**：React 后续渲染产生的新节点由 `MutationObserver` 增量翻译；每 400ms 检查 `location.href` / `document.title` 变化以处理 SPA 路由切换；另每 2.6 秒做一次轻量兜底重扫，观察器未挂上时自动补挂，确保慢加载页面与框架回写都能收敛。
5. **规则串联**：动态规则支持最多 3 轮串联替换，例如 `you created Dec 15, 22:23:50` → `你创建于 12月15日, 22:23:50`。

### 汉化覆盖与验证

- 使用「调查模式」（临时把采集脚本与汉化脚本一起注入，自动遍历页面并记录仍为英文的可见文本/属性）对真实客户端逐页检查并多轮补漏：最终一轮复检覆盖 **70 个页面 + 3 个浮层（命令面板、新建议题、快捷键/帮助）**。
- 复检结果：核心界面（导航、议题、项目、周期、团队、视图、草稿、设置各页等）中仍为英文的仅 54 项，全部是品牌与产品名（Slack、GitHub、Figma、Linear Code、各集成应用名等）、团队/议题标识（如 `JW0-1`）、用户名与工作区名，以及被组件拆分的句子碎片（与链接/品牌混排、无法独立成句）与用户输入内容；除这些以外，未发现可独立成句却仍未翻译的界面文案。
- 其余 291 项集中在「设置 › 集成」各集成详情页，属于第三方产品的说明文案、截图说明与代码/JSON 片段（与集成文档同类的内容），以及目录中的产品名称，按内容型文案处理，保留原文。
- 日期、相对时间、计数类动态文案由规则处理：`Dec 16` → `12月16日`、`Wed Dec 16, 2026, 14:11:57` → `周三 12月16日，2026年, 14:11:57`、`12h ago` → `12 小时前`、`1 draft` → `1 个草稿`、`$0.00 remaining` → `剩余 $0.00` 等。

被修改的只有 Linear 安装目录下的两个文件：

- `resources/app.asar`（预加载脚本追加汉化运行时代码）
- `Linear.exe`（仅更新完整性元数据中的哈希字符串，文件大小不变）

用户数据目录（`%APPDATA%\Linear` 等）完全不动。工具自身数据位于 `%LOCALAPPDATA%\LinearCN-Tool`。

## 兼容性说明

- 已在 **Linear 1.32.10（Electron 44.12.0）Windows x64** 上实测：汉化生效（设置、团队、项目、周期、自动化等界面）、恢复英文后与官方文件 SHA256 完全一致、更新失效检测与重新应用均通过。
- Linear 升级后 `app.asar` / `Linear.exe` 会被覆盖，工具会自动识别为「汉化失效」；此时点击「重新应用汉化」即可新备份并重新注入。若更新后的客户端结构变化（例如预加载文件改名、注入逻辑调整）可能需要适配代码。
- 词库不翻译用户输入的内容（标题、描述等可编辑区域已排除）；极少数界面词可能与用户内容重名，属精确匹配机制的固有局限。

## 目录结构

```
LinearCN-Tool/
├─ app/
│  ├─ main.py            GUI（tkinter，DPI 自适应）+ CLI 入口
│  ├─ core.py            检测 / 备份 / asar 重建 / exe 完整性重封 / 进程管理
│  ├─ translator.js      运行时汉化脚本模板（DOM + MutationObserver）
│  ├─ dict_base.json     复用自 LinearCN 词库（1796 条）
│  ├─ dict_extra.json    面向当前 Windows 界面的补充词库（896 条，去重后有效词条合计 2683 条）
│  └─ rules.json         动态文案正则规则（84 条，支持多轮串联）
├─ assets/               图标（icon.ico / icon.png）
├─ build.py              PyInstaller 打包脚本
├─ make_icon.py          图标生成脚本
└─ dist/LinearCN-Tool.exe  成品（免安装单文件）
```

## 构建

依赖 Python 3.13 + PyInstaller + Pillow（仅生成图标时需要）：

```bash
python -m pip install pyinstaller pillow
python make_icon.py
python build.py
```

## 许可与致谢

- 翻译词库来自 [LinearCN](https://chromewebstore.google.com/detail/LinearCN/iadjepkibljfmgjomobigajcegclfedc) Chrome 扩展（作者 darwin），经 [auberginewly/LinearCN-Desktop](https://github.com/auberginewly/LinearCN-Desktop) 整理；本项目沿袭 GPL-3.0 许可。
- 本工具仅用于个人学习与本地界面汉化，请自行评估修改客户端文件的后果。
