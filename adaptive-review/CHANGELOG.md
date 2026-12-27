# 1.5.0 · 内部候选，未发布

- 新增主观题逐点核分、原答引文定位、语义判断记录、独立评审、申诉和人工裁决。
- 使用独立复核档案回放历史，兼容 1.3 快照。合并后不重复计分，争议期间暂停相关晋级。
- 新增人工确认后的本地脱敏盲评包和位置告警。完整复核档案不对外发送。

# 1.4.0 · 2026-12-27

- 看板拒绝越界、断链和快照不符的修订。档案和手机回执核对曝光与评分来源，争议考点暂停晋级。程序改分绑定题目及冻结版本，数值容差与舍入使用题目单位，超范围作答转复核，错误输出隐藏私有规则值。

- **整合 `1.3.2` 兼容加固（PR #10 & PR #11）**：统一证据计算模块 `scripts/evidence.py`，校验与合并共用单一事实源；两端掌握度不一致时须有新增有效独立成功或跨日变式证据才能推进（阻断错答、受助、空答、揭题重做借尸还魂旧高等级）；核对同题组 `rubric_version`、`public_rules`、`target_points` 并保留旧档可选字段与左侧复习游标；强化网页快照回执校验、`mobile_backup_to_progress` 历史完整性检查与未知题号子集拦截。
- **启用 Schema `1.3` 与修订链追溯**：新增 `assets/progress-schema-1.3.json` 与 `assets/progress-template-1.3.json`（保留 `1.2` 默认模板与严格隔离）；引入 `eval_source`、`grading_status`、`exposure_phase`（解绑 `hint_level == 4` 与 `answer_revealed`，区分 `pre_submit`/`post_submit`/`unknown`）及只追加 `grading_revisions` 修订链（`supersedes` 线性追溯、防环/分叉/跨作答冲突，支持合法更正后自动降级重算）。
- **迁移、回执与看板双版本互通**：`migrate_progress.py` 新增 `1.2 → 1.3` 无损迁移（写后读盘复核，历史评分保守标为 `legacy_unknown + provisional`）；`mobile_backup.py` 支持 `adaptive-review-mobile-text-1.3` 紧凑摘要位（默认仍输出 `1.2`，拦截重明细字段与 `format_downgrade`）；`convert_sheet.py` 支持 `--schema 1.2|1.3` 与 `1.3` 回执桥接；`export_progress.py` 扩展扫描 `grading_revisions[].reason`；`dashboard.html` 提前兼容读取 `1.2` 与 `1.3` 并分列确认分与待核暂评/争议摘要。
- **新增确定性评分引擎 `scripts/grade_engine.py`**：纯标准库、零 `eval`、零副作用纯函数，支持单选、多选（全对/无错漏选部分分）、判断、等价填空、`Decimal` 精确容差与舍入顺序、14 类 SI 量纲单位换算及含 `depends_on` / `carry_forward_error` 的多采分点评分；无法判定统一返回 `unresolved`（存在待核项时不报最终总分），默认反剧透不泄露参考答案，并支持 `build_grading_revision` 写入 `1.3` 修订链。
- **防泄题与五端规则同步**：`render_ui.py` 正式卷扩展禁嵌顶层与单题私有 `rubric`、`reference_solution`、`scoring_rules` 等字段；同步 `SKILL.md`、`references/04-assessment-and-mastery.md`、`MOBILE.txt`、`gemini-mobile/SKILL.md`、`docs/rule-matrix.md`、`README.md` 与 `tools/mobile-sync.json`。

# 1.3.1 · 2026-12-26

- 新增 Gemini 任务（Task）模式云电脑 + Canvas / 内置 HTML 预览适配与混合路由规范（`references/03-interactive-ui.md`、`gemini-mobile/SKILL.md`）：整组测验、计算答题卡、连续刷题库、闪卡与看板默认走交互 HTML，单题问答与极短速记留在纯文本对话，口令可覆盖；普通聊天/NotebookLM 仍保持默认 `no_code`。
- 加固离线与预览沙盒交互（`tools/ui.html.in` 及 5 个单文件页面）：移除原生 `window.confirm()` / `alert()`，改用适配 `320px` 竖屏且不与主内容 `<h2>` 冲突的页内自定义 Modal（`<h3>` 标题）；剪贴板升级为 `isSecureContext` Clipboard API → 同步隐藏 `textarea` + `document.execCommand('copy')` → 底部只读文本框三段式降级；新增「粘贴恢复 / 粘贴读取」绕开 `Blob + a.download` 与选文件限制。
- 正式卷新增「复制交卷回执 / 复制文本回执」，导出严格兼容 `scripts/mobile_backup.py` 的 `adaptive-review-mobile-text-1.2` 短行回执（含多行与首尾空白续行保留），支持云电脑侧解析、幂等去重与防篡改校验。
- 将打包目录模板 `adaptive-review/assets/ui/template.html.in` 重命名为 `template.html`，修复 Gemini 技能存储校验拒收 `.in`（`application/octet-stream`）的问题，并在 `tools/build.py --check` 与 `tools/test_release.py` 增加防回退断言。
- 补充前端 `mobileText()` → `mobile_backup.py` 互通测试、Chromium 自定义 Modal/复制降级/粘贴恢复测试及 D 项脱敏真机验收记录；学习档案格式保持 `1.2` 向后兼容。

# 1.3.0 · 2026-12-24

- 拆分日常检查与显式发布流水线（`ci.yml` / `release.yml`），新增 `tools/release.py` 对版本号、标签、变更日志与校验和及干净目录解压单测做强门禁核验并支持 `dry_run` 演练。
- 新增手机端纯文本短行分段备份协议（`adaptive-review-mobile-text-1.2`）、四档保存范围语义及 `mobile_backup.py` 缺段/冲突/历史成绩与评分依据及受助记录篡改、归档状态回退暂停校验。
- 增强跨会话与跨端档案互通：`convert_sheet.py` 支持导入已有课程与预览（`--into` / `--preview`）及手机文本备份桥接；`merge_progress.py` 支持预览合并与跨轮次去重对齐。
- 新增独立资料索引 Schema 与校验器（`material-index-schema.json`、`validate_material_index.py`）及离线出卷 HTML 渲染器（`ui-schema.json`、`render_ui.py`）。
- 离线网页模板新增默认关闭、按课程与版本隔离的可选本机暂存开关/清除按钮及导出前纯位置隐私提示；`export_progress.py` 新增纯本地字段位置级隐私与泄题预检（`--scan-only` / `--reviewed`）。
- 新增五端规则对照表（`docs/rule-matrix.md`）与零联网离线合成教学评测（`tools/eval_teaching.py`），修复 Windows 非 UTF-8 控制台编码输出；学习档案格式保持 1.2 向后兼容。

# 1.2.2 · 2026-12-23

- 修复单选恢复、多轮答卷校验与回执生成失败时的状态异常。
- 统一五个网页模板，增加 Gemini 同步检查、依赖清单及发布流程。保留 1.2 档案格式。

# 1.2.1 · 2026-12-23（首次公开）

- 新增模块 14 智能资料管理：自动分类、来源索引、覆盖状态、真题去重、版本冲突、增量核对及无代码索引备份。
- 主入口、移动提示、资料规划、进度规范、README 和教学验收同步接入；脚本、HTML 和原版 1.2 学习档案 Schema 保持不变。
- 新增行为验收场景，尚需真实客户端验证。

# 1.2 · 2026-12-14

- 新增 sprint / long_term，独立教学、交互和反馈维度，允许批答和多科调度。
- 当场放行与跨日掌握解耦。自评、受助、已揭题和独立成绩分开。
- 加入五份手机单文件模板，支持下载、复制或按版本恢复；正式卷本地锁定，需回传评分。
- 修复草稿条件约束、无提交时间、虚假最后成功日期和前置依赖环。新增 pending、题组轮次与状态、目标分、结构化更正和 1.1 迁移。
- 原 1.1 的 15 项回归测试继续保留。真机软键盘、客户端后台回收与跨平台文件能力需另测。
