# Obsidian Quick Capture

Windows 本地快速收集工具：粘贴文字、截图或文件后，自动用 Ollama 整理成 Markdown，写入 `Universe storage/AI-OS`，再打开 Obsidian 定位到新笔记。

## 使用方法

1. 双击桌面的 **Obsidian 快速收集**，或运行本目录的 `ObsidianQuickCapture.exe`。
2. 默认按 `Ctrl+Alt+V` 唤起输入窗口；快捷键可在设置中修改。
3. 粘贴内容。若开启“粘贴后自动开始整理”，应用会立即处理。
4. 保存后可点击“打开笔记”；需要撤销时，点击状态栏右侧的“撤销”。

也可以在窗口中手动选择 PDF、Word、PowerPoint、Excel、Markdown、文本或图片。

## 内容质量

- 短文会通读全文后识别主题，长文会先逐段提取信息地图，再汇总全篇标题、分类和要点。
- AI 排版后会检查字数、关键数字/术语和重要段落覆盖；发现明显遗漏时自动改用完整基础 Markdown。
- 笔记底部始终保留可展开的“完整原文”，用于逐字核对和追溯，即使 AI 整理失败也不会丢内容。
- 标题限制为 4-18 个字符，突出中心主题或结论，不包含日期、时间、编号或“深度解析”等空泛套话。
- 标题会拒绝 `CLAUDE.md`、`AGENTS.md`、`README.md` 等文件名或配置名；遇到“关于……的三大要点”时会优先提取真正主题。
- 文件名直接使用笔记标题，不再添加类型代码和日期。

## 自动分类

- 播客、访谈文字稿：`AI-OS/02_Research/Podcasts`
- 文章、论文、报告和原始来源：`AI-OS/02_Research`
- 概念、原理、方法和知识说明：`AI-OS/03_Knowledge/Knowledge-Cards`
- 提示词、Agent、Skill、Workflow：`AI-OS/04_AI_Lab` 下对应目录
- 商业机会、市场与竞品分析：`AI-OS/05_Business_Intelligence`
- 个人项目、任务和里程碑：`AI-OS/06_Projects/Active`
- 个人成长、复盘和学习记录：`AI-OS/07_Personal_Growth`
- 无法可靠判断的零散内容：`AI-OS/01_Inbox`

分类会同时参考全文内容、结构特征和来源类型。只有确认是播客或访谈文字稿时才进入 `Podcasts`；普通文章不会再被误判为播客。“讨论提示词/上下文工程的方法与原则”归入知识卡，只有可直接复制执行的完整提示词正文才归入 Prompts。无法可靠判断时进入 Inbox，避免胡乱归档。

## 快捷键

默认快捷键是 `Ctrl+Alt+V`，以避开常见软件占用的 `Ctrl+Shift+V`。应用会读取设置中的组合；如果首选组合被占用，会自动尝试备用组合并在窗口顶部显示实际生效的快捷键。

打开“设置”可修改快捷键。格式示例：`Ctrl+Alt+V`、`Ctrl+Shift+Space`。快捷键必须包含 Ctrl、Alt、Shift 或 Win 之一，保存后会立即重新注册。

## 支持内容

- 剪贴板文字、聊天记录、网页复制内容
- 截图和图片 OCR（Windows 自带简体中文识别）
- PDF，包括扫描 PDF 的逐页 OCR
- Word：`.docx`、`.doc`
- PowerPoint：`.pptx`
- Excel：`.xlsx`、`.xlsm`
- `.md`、`.txt`、`.csv`、`.html`、`.json`、`.yaml`

旧版 `.doc` 需要本机安装 Microsoft Word。

## 本地 AI

默认模型是 `qwen2.5:7b-instruct`，可在设置中切换到：

- `qwen3.5:4b`
- `deepseek-r1:1.5b`

内容只发送给本机 Ollama，不上传云端。Ollama 未运行时，应用会尝试自动启动；AI 失败时仍会使用基础规则保存，并在笔记中显示警告。

应用会自动定位当前安装的 Obsidian，并通过 Obsidian URI 打开对应笔记。

## 安全与恢复

- 写入使用临时文件后原子替换，避免生成半截笔记。
- 完全相同的来源不会重复创建，而是直接打开原笔记。
- “撤销”不会永久删除文件，而是移到：
  `%LOCALAPPDATA%\ObsidianQuickCapture\recovery`
- 配置、任务和日志位于：
  `%LOCALAPPDATA%\ObsidianQuickCapture`

## 开发与测试

```powershell
python -m unittest discover -s tests -v
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File .\ObsidianQuickCapture.ps1 -SelfTest
```
