# 单文件模板

在允许本地 JavaScript 的浏览器单独打开 HTML。默认均为模拟示例，课程文件只含示例题时不可当作真题。网页不自动发送、不申请账号、不依赖网络；仅页内暂存，切后台可能丢失，请先下载或复制。恢复需回到同一版本、相同数据的 HTML。备份含原答，请妥善保管。仪表盘只读，不替代校验器。

- quiz-group.html：8 道正式选择题。answer-sheet.html：3 个关联计算小问。折叠、跳题和修改仅更新草稿，交卷需确认；锁定后下载，发给导师评分。重做追加轮次，不能替代跨端的提交去重服务。
- question-bank.html：带公开答案的连续练习库，选择后点核对；顺序、随机、章节、题型、错题、收藏、未做与首次/重做统计。错题按最近一次错误筛选。重做不算新知识掌握。
- flashcards.html：主动回忆后翻面，自评与测验隔离。
- dashboard.html：打开本地已校验的课程 1.2 JSON 或题库快照。正式网页的原始快照先转换为课程文件。

## 换成真实课程

按需复制一个模板。用可信序列化器替换脚本中 const DATA= 后、分号前的单行 JSON，编码时把小于号转义成反斜杠 u003c，不拼接用户 HTML 或执行导入文本。只读题目数据，不复制外部脚本。为每份材料设唯一 id、递增 revision，改 title、target、rules 和 items；kind 不变。items 每项必须有唯一字符串 id、chapter、text。按模板设置 points；选择题使用 options 对象（字母键）、multi 布尔值；多小问拆为关联 ID。正式卷不含任何 key、why、back 或暗示答案的规则。即时题库额外需要已核对的 key 字母数组与 why；闪卡使用 back。新卷生成后核对题源、总分、目标与答案映射，试答并恢复一次。界面示例的来源为 AI 模拟，真实题源另存课程档案。

页面快照格式 adaptive-ui-1.2，包含 data、answers、history、题序和轮次，仅适合原页面恢复。快照不等于课程总档。正式卷（`quiz-group`、`answer-sheet`）同时内置「复制交卷回执 / 复制文本回执」，导出与 `scripts/mobile_backup.py` 严格兼容的 `adaptive-review-mobile-text-1.2` 短行文本，方便在无聊天桥接的内置预览中一键贴回对话核对并批改。所有确认框均改为页内自定义 Modal（不依赖 `window.confirm`），剪贴板按 `navigator.clipboard.writeText` → 隐藏 `textarea` + `document.execCommand('copy')` → 底部只读文本框三段降级；在不支持 `Blob + a.download` 的内置预览中，可改用复制按钮与「粘贴恢复 / 粘贴读取」。网页没有聊天桥接，不知道页外是否获得提示；受助卷将回执或快照连同题号和提示等级交给导师核对，不能直接当独立成绩。共享瞬时库前注意其中含答案。

仓库维护者请修改根目录 tools/ui.html.in 或 tools/examples.json，再运行 python tools/build.py 同步五个页面。独立使用者可直接打开 HTML，定制时只替换 DATA。
