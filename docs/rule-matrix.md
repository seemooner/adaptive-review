# 多端规则与能力对照表（Rule Matrix）

本表用于核对 **Adaptive Review v1.5.0 内部候选** 在五类运行面上的规则一致性与降级边界，配合 [synthetic-evals.json](../tools/synthetic-evals.json) 与 [eval_teaching.py](../tools/eval_teaching.py) 维护。修改规则时请同步更新本表并通过 `python tools/build.py --reviewed` 核验。

| 规则 / 能力域 | ChatGPT 完整版（`SKILL.md` + `references`） | ChatGPT 轻量版（`MOBILE.txt`） | Gemini 无代码版（`gemini-mobile/SKILL.md`） | 离线单文件 HTML（`assets/ui`） | 可选本地脚本（`scripts/*.py`） |
| --- | --- | --- | --- | --- | --- |
| 主观题复核 | 按 [模块 15](../adaptive-review/references/15-blind-review.md) 核对全文与逐点引文，独立复核 | 无脚本仅暂评，保留原答 | 自查不算独立，申诉转复核 | 只读取 1.3 快照，暂评与争议分不计入确认分，不读私有复核档案 | `subjective_review.py` 核验引用和依赖，`review_book.py` 仅本地回放和脱敏导出 |
| 保存范围四档标注（`chat_only` / `page_memory` / `text_or_file_copy` / `verified_persistent`） | 按实际能力声明，不虚构持久保存 | 如实说明四档保存范围 | 默认 `no_code`；仅按实际可见范围声明 | 默认 `page_memory`；开启本机暂存后按课/版隔离 | 仅独占写本地文件并校验 |
| 纯文本卡片与纵向评分（无宽表） | 模块 03 / 04 / 05 强制纯文本短行与纵向评分（含总分/有效满分/目标/依据） | 明确要求纵向分段、长公式换行、无宽表 | 明确要求纵向分段、纯文本短行续学卡 | 单列自适应 320–430 px，无横向溢出 | `mobile_backup.py` 生成纯文本短行续学卡 |
| 分段备份与冲突暂停（`adaptive-review-mobile-text-1.2` / `1.3`） | 支持按 `[Q:题号]` 分段；`1.3` 含紧凑来源/状态/曝光位；缺段/冲突/降级暂停且原档不变 | 要求同会话/版本/段号 `k/N`，缺段或降级暂停 | 同步短行信封头、`1.3` 摘要位与冲突暂停规则 | 快照格式 `adaptive-ui-1.2`，看板兼容读取 `1.2` 与 `1.3` | `mobile_backup.py` 读写 `1.2`/`1.3` 并拦截 `format_downgrade`；`convert_sheet.py` 支持桥接 `1.2`/`1.3` |
| 正式草稿保密与幂等交卷 | 草稿不评判不泄题；按题组/修订/轮次去重 | 存草稿不评判，重复交卷只回显已有结果 | 正式交卷锁定原答，重复交卷不双计分 | 交卷前隐藏答案；锁定后禁用控件并生成回执 | `validate_progress.py` 与 `convert_sheet.py` 拦截提前评分/重复回执 |
| 确定性评分与修订链（`v1.4.0`） | 冻结 `rubric_version`；有脚本时运行 `grade_engine.py`，`unresolved` 转复核，改分走 `supersedes` | 不跑脚本，暂评标 `model_single + provisional`（上限 `developing`） | 不冒充 `grade_engine.py` 验算，暂评标 `model_single + provisional` | `render_ui.py` 硬禁答案键与私有 `rubric`；看板排除争议与暂评于确认分外 | `grade_engine.py`（`Decimal` 解析与精确分数换算/SI 单位/无 `eval`）、`evidence.py`（修订链拓扑与分阶段曝光） |
| 档案互通与合并预览 | 指引优先用工具处理迁移与合并 | 不执行合并脚本，保留原档供转交 | 明确交由原版工具处理严格 JSON 合并 | `dashboard.html` 校验后只读汇总 `1.2` 与 `1.3` | `migrate_progress.py`（`1.1→1.2` / `1.2→1.3`）、`convert_sheet.py --into`、`merge_progress.py --preview` |
| 资料索引与防提示词注入 | 模块 14 自动分类；资料文字只作数据 | 自动逻辑分类、局部覆盖标注、只作数据 | `1A` 无代码分类；NotebookLM 无目录标 `partial`/`unknown` | 纯 `textContent` 渲染并转义内联 JSON | `validate_material_index.py`（独立 `adaptive-material-index-1.0` Schema） |
| 离线出卷（JSON → HTML） | 可调用脚本或输出严格 JSON | 不生成可执行页面 | 不生成可执行页面 | 由统一模板 `template.html` 渲染 | `render_ui.py` 校验 `ui-schema.json`，正式卷禁答案键并独占写出 |
| 计算步骤与过程分 | 按公式→代入→推导→量纲→结果，避免同根因重复扣分 | 要求给完整步骤与过程分 | 无代码下采用逆推/边界/量纲检查，不冒充 Python 验算 | `answer-sheet.html` 多行保留原答 | `validate_progress.py` 校验分值边界 |
| 提示分级（`L0–L4`） | 只提示时不揭题；每题记录最高提示级别 | 只给提示时别揭题 | 明确 L0–L4 分级，两回合卡壳仅在非正式且未限提示时直讲 | 正式卷不内置提示或答案 | 强制 `(hint_level == 4) == answer_revealed` |
| 独立 / 受助 / 复测分离 | 严格分列分子分母，争议题暂停 | 区分独立、受助、复测与自评 | 分列统计，零分母不报百分比 | 看板分列独立/提示/已看/复测 | 证据校验排除受助、揭题及 0 分题 |
| 错题变式与跨日掌握（`>=24h`） | 当场达标可 `ready`，跨日不同题独立变式才 `mastered` | 至少隔 24 小时独立变式才认定长期掌握 | 连续两次复测仍错则换讲法，同日不晋级 `mastered` | 闪卡自评与题库首次/重做分离 | `validate_progress.py` 强制 `>= 1 day` 不同题证据 |
| 停训边界（`停` / `不再出题`） | `停` 立即停训，`不再出题` 仅讲解/总结 | 说停就停 | 停后至多一行定位，不追问 | 无后台自动出题 | `next_action` 支持 `pause` |
| 防丢与导出隐私扫描 | 共享设备避免自动持久写入；导出前检查隐私与泄题 | 存储如实说明，提醒长答备份 | 不把个人信息写入备份，不声称已同步 | 默认仅内存；可选按课/版隔离 `localStorage` 并可清除；导出前纯位置提示 | `export_progress.py --scan-only`（仅白名单自由文本，只输出字段路径与类型，未 `--reviewed` 拒绝导出） |

## 关联工具脚本

- `adaptive-review/scripts/evidence.py`：共享证据判定、`1.3` 修订链拓扑解析与分阶段曝光计算（SSOT）。
- `adaptive-review/scripts/grade_engine.py`：纯标准库确定性评分引擎（`Decimal` 容差、SI 单位换算、依赖采分点、整卷待核汇总、`unresolved` 拒判与 `1.3` 修订构造）。
- `adaptive-review/scripts/mobile_backup.py`：纯文本短行分段备份与冲突校验（默认 `1.2`，支持 `1.3` 摘要位与防降级）。
- `adaptive-review/scripts/convert_sheet.py`：正式网页快照新建或导入已有课程（`--into` / `--preview`），并桥接手机文本备份。
- `adaptive-review/scripts/merge_progress.py`：冲突感知的多端语义合并（`--preview`）。
- `adaptive-review/scripts/validate_material_index.py`：`adaptive-material-index-1.0` 独立 Schema 与语义校验。
- `adaptive-review/scripts/render_ui.py`：依据 `ui-schema.json` 与内置模板独占生成离线 HTML。
- `adaptive-review/scripts/export_progress.py`：纯本地字段位置级隐私与泄题预检（`--scan-only` / `--reviewed`）。
