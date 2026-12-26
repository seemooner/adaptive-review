# Adaptive Review Schema 1.3 契约与迁移映射草案

- **状态**：设计草案（仅规划与样例，**`v1.3.2` 不启用 1.3 读写**）
- **上游路线图**：[grading-roadmap-v2.md](grading-roadmap-v2.md)
- **基准格式**：`schema_version: "1.2"`（[progress-schema.json](../adaptive-review/assets/progress-schema.json)）、`adaptive-review-mobile-text-1.2`、`adaptive-ui-1.2`
- **启用阶段**：`v1.4.0`（先升级读端，再启用写端；期间保留 `1.1 → 1.2` 迁移路径并新增 `1.2 → 1.3`）

---

## 一、`1.2 → 1.3` 迁移映射表

严格遵循原则：**保留原件、先验输入、输出新文件、读回核对；不猜测历史备注、不伪造新证据、不把未知历史评分标为 `verified`。**

| 区域 / 字段 | `1.2` 现状 | `1.3` 拟定字段 / 取值 | 迁移默认值与不推断规则 |
| --- | --- | --- | --- |
| 顶层 `schema_version` | `"1.2"` | `"1.3"` | 迁移脚本显式升级，保留 `1.2` 原件供回退 |
| `attempts[].status` | `draft \| pending \| submitted \| retested` | 保持不变 | 仅描述作答阶段，不承载评分核验状态 |
| `attempts[].grading_basis` | `official_rubric \| simulated_rubric \| null` | 保持不变 | 描述评分标准来源；官方标准不等于评分已核验 |
| `quiz.rubric_version` | 可选字符串（未强校验） | 保持不变，在 `v1.4.0` 启用冻结校验 | 旧档缺失时保持缺失或 `null`，不补造版本号 |
| `attempts[].eval_source` | 无 | `deterministic \| model_single \| model_audited \| human_verified \| self_reported \| legacy_unknown` | 已评分旧记录迁为 `legacy_unknown`；`draft`/`pending` 为 `null` 或省略 |
| `attempts[].grading_status` | 无 | `ungraded \| provisional \| verified \| disputed \| superseded` | `draft`/`pending` 迁为 `ungraded`；历史已评分且无核验记录时保守迁为 `provisional`（绝不自动标 `verified`） |
| `attempts[].exposure_phase` | 仅布尔 `answer_revealed`（强绑 `hint_level == 4`） | `none \| pre_submit \| post_submit \| unknown` | 若 `answer_revealed == true` 且缺少曝光时机证明，保守迁为 `unknown`（保留原 `answer_revealed`）；否则 `none` |
| 评分修订链（替代无标识覆盖） | `corrections[]`（`attempt_id`, `reason`, `impact`, `at`） | `grading_revisions[]`：`revision_id`、`attempt_id`、`supersedes`（首条为 `null`）、`rubric_version`、`eval_source`、`grading_status`、`score`、`max_score`、`reason`、`recorded_at` | 原样保留 `corrections[]` 历史说明，**不根据旧自由文本猜测改分数值或自动生成修订** |
| 短行回执格式 | `adaptive-review-mobile-text-1.2` | `adaptive-review-mobile-text-1.3`（读端同时兼容 `1.2`） | 每题仅附紧凑摘要位：`eval_source`、`grading_status`、`exposure_phase`；完整细则、引文与修订链仅存完整 JSON |
| 离线答卷快照 | `adaptive-ui-1.2` | 暂沿用 `adaptive-ui-1.2` | 仅当快照内容确需扩展时另定新版本 |
| `topics[].mastery` 与统计 | `mastery` + `evidence_attempt_ids` + 可选统计/日期 | 保持原结构；统一由 `recompute_topic_state()` 从唯一生效修订计算 | 迁移本身不制造晋级证据；原有可验证证据照常生效，历史不明项保留快照并标明待核 |

### 修订链与冲突规则

- 每次作答（`question_id`, `round`）只保留一条 `attempts` 记录；重评追加新修订，复测另开轮次或新题号。
- 首条修订 `supersedes: null`，后续修订必须指向同一 `attempt_id` 下的既有 `revision_id`；拒绝环、悬空引用与跨作答替代。
- 同一 `revision_id` 重复导入保持幂等；同 `revision_id` 不同内容或同一 `supersedes` 分叉出两个互冲突修订时，保留双方、相关考点暂停晋级并提示人工复核（不按时间戳或高分选胜者）。
- 撤销更正同样追加新修订，绝不删除历史。

---

## 二、`v1.4.0` 先行测试规格（4 个预期样例）

> 以下用例依赖 `1.3` 字段，将在 `1.3` 开发分支编写自动化测试代码；**`v1.3.2` 补丁版不读取这些未定义字段**。

| 编号 | 样例文件 | 验证场景 | 关键预期 |
| --- | --- | --- | --- |
| 01 | [01-post-submit-exposure.json](examples/schema-1.3/01-post-submit-exposure.json) | 当轮独立交卷后首次查看解析（`post_submit`），次轮同题重做满分 | Round 1 仍可作独立证据；Round 2 视为已曝光同题重做，只作记忆保持证据，不推动晋级 |
| 02 | [02-superseded-full-score-downgrade.json](examples/schema-1.3/02-superseded-full-score-downgrade.json) | 原 `mastered` 依赖跨日变式 `a1` + `a2`，关键满分 `a2` 被 `supersedes` 修订更正为部分得分 | 旧修订状态标 `superseded` 并保留历史；生效修订重算后 `mastered` 回退为 `proficient` |
| 03 | [03-nocode-provisional-preserves-mastered.json](examples/schema-1.3/03-nocode-provisional-preserves-mastered.json) | 已有两次可信证据达到 `mastered`，新增一条手机无代码暂评（`model_single + provisional`） | 暂评单条上限为 `developing`（不能推动 `proficient`/`mastered`），但也不压低已有可信证据支持的 `mastered` |
| 04 | [04-concurrent-revision-conflict.json](examples/schema-1.3/04-concurrent-revision-conflict.json) | 同一 `revision_id` 出现不同内容，或同一 `supersedes` 分叉出两条冲突修订 | fail-closed 保留双方并报 `revision_conflict`，暂停该考点自动晋级，不按时间或最高分选胜者 |

---

## 三、受影响入口与跨端降级核对清单

| 入口文件 | `v1.3.2` 现状 | `v1.4.0` 变更要求 | 跨端降级约束 |
| --- | --- | --- | --- |
| [progress-schema.json](../adaptive-review/assets/progress-schema.json) | 维持 `1.2` 不变 | 升级为 `1.3`（或保留 `1.2` 校验器做双版本分派） | `additionalProperties: false` 下须先升读端再启写端 |
| [progress-template.json](../adaptive-review/assets/progress-template.json) | 维持 `1.2` 不变 | 与 `1.3` Schema 同步更新 | 干净目录解压门禁会校验模板 |
| [evidence.py](../adaptive-review/scripts/evidence.py) | 已抽离为 `1.2` 证据计算 SSOT | 接入唯一生效修订筛选、`exposure_phase` 与 `provisional` 上限 | 校验模式只读，合并/重算模式显式更新 |
| [validate_progress.py](../adaptive-review/scripts/validate_progress.py) | 已复用 `evidence.py`，保持 `1.2` 校验 | 解绑 `hint_level == 4` 硬绑，校验修订链无环/无悬空 | 非法输入必须 fail-closed，不静默修复 |
| [merge_progress.py](../adaptive-review/scripts/merge_progress.py) | 已复用 `evidence.py`，修复盲目取高缺陷 | 接入修订链去重与分叉冲突检测，合并后重算 | 冲突时保留双方且返回 `merged: null` |
| [migrate_progress.py](../adaptive-review/scripts/migrate_progress.py) | 保留 `1.1 → 1.2` | 新增 `1.2 → 1.3`，读回核对后才报告成功 | 失败保留原件并输出字段位置 |
| [convert_sheet.py](../adaptive-review/scripts/convert_sheet.py) | 维持 `1.2` 快照与回执桥接 | 适配 `1.3` 回执导入复核与缺失明细提示 | 无法唯一关联修订时标缺口，不覆盖完整档案 |
| [mobile_backup.py](../adaptive-review/scripts/mobile_backup.py) | 维持 `adaptive-review-mobile-text-1.2` | 升级支持读 `1.2`/`1.3`、写 `1.3` 紧凑摘要位 | 不向剪贴板塞入完整 Rubric 或引用树 |
| [export_progress.py](../adaptive-review/scripts/export_progress.py) | 既有隐私/泄题位置告警 | 补查新增修订备注与自由文本字段 | 导出前人工确认，不自动外发 |
| [render_ui.py](../adaptive-review/scripts/render_ui.py) | 已硬禁 `quiz-group`/`answer-sheet` 答案键 | 补禁私有 `rubric` 与参考解法字段 | 严禁把私有细则嵌入正式 HTML |
| [ui.html.in](../tools/ui.html.in) | 维持 `adaptive-ui-1.2` | 仪表盘先兼容读取 `1.2`/`1.3` 新旧档案 | 经 `python tools/build.py` 重建 `template.html` 与 5 页 |
| [rule-matrix.md](rule-matrix.md) | 维持 `v1.3.1` 规则矩阵 | 同步补录延迟结算、曝光分期与回执 `1.3` | 修改后核对五端降级边界 |
| [SKILL.md](../adaptive-review/SKILL.md) | 维持 `1.3.1` | 强制冻结 Rubric 与执行脚本前提声明 | 仅实际跑通脚本时才报 `deterministic` |
| [MOBILE.txt](../adaptive-review/MOBILE.txt) | 无代码端规则 | 明确暂评标 `model_single + provisional` | 不冒充程序验算，提示导入完整端复核 |
| [gemini-mobile/SKILL.md](../gemini-mobile/SKILL.md) | 默认 `no_code` | 与 `MOBILE.txt` 对齐暂评上限与回执摘要位 | 修改后执行 `python tools/build.py --reviewed` |
| [mobile-sync.json](../tools/mobile-sync.json) | 维持 `v1.3.1` 同步哈希基线 | 仅在提示词核对通过后更新 | 运行 `python tools/build.py --reviewed` 刷新 |
