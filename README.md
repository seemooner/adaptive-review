# Adaptive Review · 自适应复习系统

[![CI](https://github.com/seemooner/adaptive-review/actions/workflows/ci.yml/badge.svg)](https://github.com/seemooner/adaptive-review/actions/workflows/ci.yml) [![MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE) [![Release](https://img.shields.io/github/v/release/seemooner/adaptive-review)](https://github.com/seemooner/adaptive-review/releases/latest)

**v1.5.0** 内部候选 · 主观题逐点核分、引文定位、独立复核与脱敏盲评。见[操作示例](adaptive-review/references/15-blind-review.md)和[开发记录](docs/v1.5-review-log.md)。

以下 ZIP 与校验文件仍对应已发布的 **v1.4.0**。该版面向大学课程学习、考试复习、真题训练和长期知识掌握的跨平台 AI Skill。

Adaptive Review is a modular, platform-aware study and exam-preparation skill with source indexing, guided learning, assessments and progress tracking.

## 选择版本

| 版本 | 适用环境 | 入口 / 下载 |
| --- | --- | --- |
| 完整版 | ChatGPT、Codex 或其他支持技能文件和可选代码执行的环境 | [SKILL.md](adaptive-review/SKILL.md) · [ZIP](https://github.com/seemooner/adaptive-review/releases/download/v1.4.0/adaptive-review-v1.4.0.zip) |
| Gemini Mobile 无代码版 | Gemini 移动端，尤其是关联 NotebookLM 且无法执行脚本的会话 | [SKILL.md](gemini-mobile/SKILL.md) · [ZIP](https://github.com/seemooner/adaptive-review/releases/download/v1.4.0/adaptive-review-gemini-mobile-v1.4.0.zip) |

[SHA-256 校验值](https://github.com/seemooner/adaptive-review/releases/download/v1.4.0/SHA256SUMS.txt)

## 核心功能

- 智能资料管理：课程、类别、章节多标签索引，增量核对、真题去重、版本冲突及覆盖范围标记。
- 四维独立调度：短期突击/长期系统学习、七种教学模式、四种交互形式、评价模式。
- 交互题组、独立题库、闪卡、计算与主观题答题卡。
- 正式交卷与草稿分离，采分点批改、错因诊断、错题变式和历史原答保留。
- 当场学习推进与跨日掌握分离；复习档案可备份和恢复。
- 完整版含 15 个参考模块、5 个 HTML 模板、12 个可选 Python 模块（含 `review_book.py`）及测试。

## 快速开始

- Codex 用户可将完整版目录复制到项目的 `.agents/skills/adaptive-review/`，确认该目录下直接包含 SKILL.md，再打开新会话调用 `$adaptive-review`。
- ChatGPT 用户可新建项目，在项目设置中粘贴 [MOBILE.txt](adaptive-review/MOBILE.txt) 作为轻量指令。要用完整规则，请把 SKILL.md 与 references 下的文档加入项目来源，并在指令中指定先读 SKILL.md、再按模块编号检索。仅在支持代码执行时使用脚本。
- Gemini 手机端有两种用法：普通聊天/NotebookLM 场景（无代码）直接附上无代码版 [gemini-mobile/SKILL.md](gemini-mobile/SKILL.md)；若使用 **Gemini 任务（Task）模式云电脑 + 内置 HTML 预览**，建议上传完整版 ZIP，让云电脑按需运行 `scripts/render_ui.py` 与 `scripts/mobile_backup.py` 渲染交互 HTML 并核对交卷回执（单题问答与极短速记仍保持纯文本）。若账号没有 NotebookLM 关联入口，直接附上可分享的课件和规则文件。MOBILE.txt 只提供简短提示，Gemini 版包含详细的评分、资料索引与恢复规则。

### 一次示例对话

> 学生　根据第一章课件出两道单选，交卷前保密答案。  
> 导师　1. 哪一项描述效率？A 用更少投入完成任务 B 达成目标。2. 哪一项描述效果？A 减少投入 B 达成目标。  
> 学生　1A 2A，先存草稿。  
> 导师　本轮暂记 1A、2A，尚未评分。  
> 学生　正式交卷。  
> 导师　得分 1/2。第 2 题应选 B。效果看目标是否达成。保留本轮原答，另开一题复测。

Gemini 与 NotebookLM 关联场景可直接使用无代码版，不要求 Python、JavaScript 或文件系统权限。仅上传 ZIP 不代表已安装或已运行。实际交互、来源读取和持久化能力依平台而定。

### 界面预览（内置模拟题）

以下为单文件 HTML 在浏览器中的实际截图，不是 ChatGPT 或 Gemini 客户端原生界面。解压完整版后可直接打开对应页面体验。

| 正式题组（草稿、跳题、确认交卷） | 闪卡（翻面、自评） |
| --- | --- |
| <img src="docs/screenshots/quiz-group.png" alt="正式题组示例：选择答案、暂存和跳题" width="350"> | <img src="docs/screenshots/flashcards.png" alt="闪卡示例：翻面查看答案并进行自评" width="350"> |
| [题组 HTML](adaptive-review/assets/ui/quiz-group.html) | [闪卡 HTML](adaptive-review/assets/ui/flashcards.html) |

## 可选本地工具（完整版）

Python 3.10+，依赖 `jsonschema[format]>=4.18`。

```bash
cd adaptive-review
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python scripts/validate_progress.py assets/progress-template.json
```

详见[完整版使用说明](adaptive-review/README.md)、[资料管理模块](adaptive-review/references/14-material-manager.md)和[更新记录](adaptive-review/CHANGELOG.md)。

## 验证与限制

从仓库根目录运行 `python tools/build.py --check` 和 `node tools/test-ui.cjs` 检查生成文件与答卷恢复。CI 还在真实 Chromium 中执行离线页面的交互回归；发布前须通过两类检查。

如需本地重跑浏览器测试（仅开发/验收需要，与 Skill 使用依赖分开）：

```bash
python -m pip install -r tools/requirements-browser.txt
python -m playwright install chromium
python tools/test-browser.py
```

桌面和手机视口测试不等于真实 App 验收。ChatGPT Android、Gemini Android 与 NotebookLM 的可复跑合成用例见[移动端验收说明](docs/mobile-acceptance.md)，多端规则对照见[规则对照表](docs/rule-matrix.md)。离线用例校验运行 `python tools/eval_teaching.py`（付费模型实测仅限手动按需执行，不随推送调用）。测试状态见页首 CI。

### 维护与发布

1. 编辑 tools/ui.html.in 或 tools/examples.json 后运行 `python tools/build.py`，提交五份生成页面。
2. 修改教学规则后逐条对照 Gemini 单文件，保留无代码限制，核对资料增量、原答锁定和复测。同步 VERSION、两版标题、描述、README 与更新记录后运行 `python tools/build.py --reviewed`。摘要检查只能提示有变更，语义仍需人工复核。
3. 普通推送与 PR 合并到主分支仅运行 `ci.yml` 检查，不会自动发布。发布须显式触发 `release.yml`（手动 `workflow_dispatch` 指定 `tag`、`target_commit` 与默认开启的 `dry_run`，或显式推送 `vX.Y.Z` 标签）；工作流会核对 `VERSION`、标签、变更日志、目标提交（须位于 `main`）及远端是否已存在同名发布，通过并发控制串行生成两个独立 ZIP 与 `SHA256SUMS.txt` 且不静默覆盖。下载三份附件后执行 `sha256sum -c SHA256SUMS.txt`。发布进行中可从 Code → Download ZIP 获取源码。

### 使用边界

- HTML 页面需要支持 JavaScript 的浏览器，示例题不是真题；正式网页提交只锁定答卷，不自动回传模型评分。
- Gemini/NotebookLM 资料分类与移动端交互尚需目标客户端验收；索引仅覆盖实际可见资料，不保证后台扫描或跨端自动同步。
- 本仓库只发布 Skill 和示例模板，不包含个人课程原件、私人学习档案或账号凭据。发布 ZIP 额外附带 MIT 许可证；完整版同时支持 `1.2` 与 `1.3` 学习档案格式（默认保留 `1.2` 模板并附 `progress-template-1.3.json`）。

## 许可证

[MIT License](LICENSE) · Copyright (c) 2026 seemooner.
