# Adaptive Review · 自适应复习系统

**v1.2.1** · 面向大学课程学习、考试复习、真题训练和长期知识掌握的跨平台 AI Skill。

Adaptive Review is a modular, platform-aware study and exam-preparation skill with source indexing, guided learning, assessments and progress tracking.

## 选择版本

| 版本 | 适用环境 | 入口 / 下载 |
| --- | --- | --- |
| 完整版 | ChatGPT、Codex 或其他支持技能文件和可选代码执行的环境 | [SKILL.md](adaptive-review/SKILL.md) · [ZIP](downloads/adaptive-review-v1.2.1.zip) |
| Gemini Mobile 无代码版 | Gemini 移动端，尤其是关联 NotebookLM 且无法执行脚本的会话 | [SKILL.md](gemini-mobile/SKILL.md) · [ZIP](downloads/adaptive-review-gemini-mobile-v1.2.1.zip) |

[SHA-256 校验值](downloads/SHA256SUMS.txt)

## 核心功能

- 智能资料管理：课程、类别、章节多标签索引，增量核对、真题去重、版本冲突及覆盖范围标记。
- 四维独立调度：短期突击/长期系统学习、七种教学模式、四种交互形式、评价模式。
- 交互题组、独立题库、闪卡、计算与主观题答题卡。
- 正式交卷与草稿分离，采分点批改、错因诊断、错题变式和历史原答保留。
- 当场学习推进与跨日掌握分离；复习档案可备份和恢复。
- 完整版含 14 个参考模块、5 个 HTML 模板、5 个可选 Python 工具及测试。

## 快速开始

1. 下载适合的平台版本并解压。平台支持导入 Skill 时，按该平台入口导入相应文件夹或 ZIP。
2. 如果平台仅支持项目指令与附件，将对应 `SKILL.md` 作为项目/助手指令，完整版保留参考模块路径；无代码版是一份自包含文件。
3. 关联课程资料，并发送类似指令：  
   > 开始复习动物育种学，先整理可访问的课程资料，确定重点和知识地图。章节检测采用整组作答，交卷后评分。

Gemini 与 NotebookLM 关联场景可直接使用无代码版，不要求 Python、JavaScript 或文件系统权限。仅上传 ZIP 不代表已安装或已运行。实际交互、来源读取和持久化能力依平台而定。

## 可选本地工具（完整版）

Python 3.10+，依赖 `jsonschema[format]>=4.18`。

```bash
cd adaptive-review
python -m unittest discover -s tests -v
python scripts/validate_progress.py assets/progress-template.json
```

详见[完整版使用说明](adaptive-review/README.md)、[资料管理模块](adaptive-review/references/14-material-manager.md)和[更新记录](adaptive-review/CHANGELOG.md)。

## 验证与限制

- v1.2.1 原有 27 项 Python 回归测试已通过。
- HTML 页面需要支持 JavaScript 的浏览器，示例题不是真题；正式网页提交只锁定答卷，不自动回传模型评分。
- Gemini/NotebookLM 资料分类与移动端交互尚需目标客户端验收；索引仅覆盖实际可见资料，不保证后台扫描或跨端自动同步。
- 本仓库只发布 Skill 和示例模板，不包含个人课程原件、私人学习档案或账号凭据。发布 ZIP 额外附带 MIT 许可证，原教学规则及程序未改动。

## 许可证

[MIT License](LICENSE) · Copyright (c) 2026 seemooner.
