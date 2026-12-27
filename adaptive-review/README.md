# 随身学习与备考 · Adaptive Review 1.5.0（内部候选）

## 主观题复核

已锁定的作答按冻结细则逐点核分。先核对原文位置，再由独立评审核对全文语义。使用 [复核与盲评指南](references/15-blind-review.md) 中的本地命令建立复核档案、检查隐私、生成盲评包并导出兼容 1.3 的成绩快照。只有完整复核档案保留逐点引文和历史结论。

## 智能资料管理

新课程、新资料或恢复时自动按 [模块 14](references/14-material-manager.md) 建立课程、类别、章节、来源与覆盖索引。支持“查看资料索引”“更新资料索引”“检查资料缺口”“导出资料索引”“恢复资料索引”；无代码环境也可使用。索引单独保存，不改变原始资料及学习档案 Schema。

## 手机上怎样开始

若平台支持导入技能，保留 adaptive-review 文件夹结构，按平台入口导入。只支持项目资料时可将 SKILL.md 设为项目指令，附上相关参考文件。普通对话可复制 MOBILE.txt。仅上传 ZIP 不代表安装成功。手机学习不需要运行 Python。

- 突击：“后天考饲料学，今晚只有 90 分钟。按我上传的试卷挑重点，先给我一组 8 题，交卷再改。”
- 长期：“用三个月学动物育种学，每天 40 分钟。先画知识地图，安排跨日复测。”
- 切换：“切到期末冲刺，目标 72/80，保留旧错题。考后恢复长期计划。”
- 多科：“明天两门考试，下午多出三小时，重新分配时间。”
- “只提示”“改 2 C”“存草稿”“交卷”“直接对答案”“停”均可。无控件时可发 1B 2C 3AD。主观题按题号分段。

## 体验可操作的页面

解压后使用浏览器打开 assets/ui 下的 HTML。选择题用 quiz-group，计算用 answer-sheet，刷题用 question-bank，回忆用 flashcards，查看进度用 dashboard。内置示例供试用，替换课程内容见 [模板指南](assets/ui/README.md)。部分 App 内置预览会禁用脚本或下载；改用支持脚本的浏览器或返回编号批答。

请在切后台前下载备份并确认文件存在。网页快照请用原网页恢复；正式卷交卷只锁定，不自动评分。将备份发给导师批改。跨课程、跨设备保留单独课程 JSON，续学卡只定位。请勿在共享设备留存含身份信息的答卷。

## 维护者工具（可选）

在解压后的 adaptive-review 目录执行，Python 3.10+，依赖 jsonschema[format]>=4.18。输入本地可信副本；输出使用未占用的新文件名。先人工检查隐私、同题历史及自由文本泄题。--reviewed 表示已检查。

    python scripts/validate_progress.py assets/progress-template.json
    python scripts/validate_progress.py assets/progress-template-1.3.json
    python scripts/validate_material_index.py material-index.json
    python scripts/grade_engine.py rubric.json submissions.json --out graded.json
    python scripts/render_ui.py quiz.json quiz.html
    python scripts/migrate_progress.py old-1.1.json new-1.2.json
    python scripts/migrate_progress.py new-1.2.json new-1.3.json --to 1.3
    python scripts/merge_progress.py a.json b.json --preview
    python scripts/merge_progress.py a.json b.json merged.json
    python scripts/export_progress.py new-1.3.json --scan-only
    python scripts/export_progress.py new-1.3.json backup.json --reviewed
    python scripts/convert_sheet.py sheet.json new-course.json 育种学 session-01 --unassisted --schema 1.3
    python scripts/convert_sheet.py sheet.json --into course.json --preview --unassisted
    python scripts/mobile_backup.py verify part-1-of-2.txt part-2-of-2.txt
    python -m unittest discover -s tests

数值题按细则声明的单位解释绝对容差和舍入位数。先换算作答单位，再按 `round_before_compare` 决定是否先舍入，默认直接比较。例如标准值为 100 cm，绝对容差为 1 时，1.01 m 在范围内，1.5 m 超出范围。相对容差以题目单位下的标准值计算。超出支持精度的作答保留待核状态，整卷暂不报最终总分。

把 `grade_quiz` 返回的单题结果交给 `build_grading_revision` 时，传入 `quiz=档案中的对应题组`，核对题组 ID、修订号、题号、满分与冻结的评分版本。独立调用 `grade_question` 时须由调用方选定对应版本的细则。已揭题但时间不明时使用 `unknown`。单模型暂评不能直接标为已核验。

转换仅限已确认所有轮次都未受助、未看过答案的正式网页卷，--unassisted 是对此的明确声明。转换生成独立课程副本，题目默认中等优先级，策略与资料出处需复核。已锁定卷处于 pending，不能计入成绩。受助卷需导师按题录入提示与揭题状态。无需转换也可在原页面恢复。

迁移保留 1.1 原件，按原 track 推断可修改的初始策略，旧题组状态未知置空，旧更正保留为 legacy_notes。缺失时间、异常草稿或冲突将拒绝导入，先对照原件人工复核，不补造。合并只接受同一会话且元数据、题库与调度一致的无冲突记录。检查器无法认定答案语义、真题来源和实际迁移能力。每门课用独立 session_id。

详见 [更新记录](CHANGELOG.md) 和 [教学验收](tests/teaching-scenarios.md)。
