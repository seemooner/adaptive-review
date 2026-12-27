# 主观题逐点评分与盲评

## 先锁定题目和原答

在作答前确定题组 ID、修订号、评分版本、每个采分点的含义、分值、依赖和关键点。把私有细则另存，不放进正式卷、草稿、学生端提示或日志。细则发生实质变化时另开版本。提交后保留原文、题序、轮次、提示和曝光阶段。拒绝使用参考解法补写原答。

逐点返回 `point_id`、布尔值 `hit`、`reason` 和 `semantic`。命中还须给出可以在原答中找到的 `quote`。未命中可以省略引文。引文在原答出现多次时加 `start`。位置按 Python 字符串从零计数，结果中的 `span` 为左闭右开区间。只合并连续空白、折叠全角 ASCII。原文中的正负号、小数点、单位和否定不能丢。引文不符时停止写入，核对原文并安排复核。评分者不填写分数，程序只累计依赖已满足的命中点。

## 逐点判断语义

先读完整原答，再核对引用附近的否定、限定条件、方向、单位、例外与后文修正。说明原文怎样支持判断，等价解法说明等价条件。不得把字符串匹配当作语义证明。

| semantic | 使用条件 |
| --- | --- |
| `supports` | 原答在题设条件下直接支持该点 |
| `equivalent` | 满足相同条件的等价表达或解法 |
| `absent` | 没有证据，说明缺失之处 |
| `contradicts` | 原答与采分点矛盾，注明冲突依据 |
| `unclear` | 表达有歧义或证据不足，保持待核 |

例如，原答“温度升高并不一定加速反应”中的“加速反应”可以定位，但不能支持“总会加速”。应查看整句并说明否定条件。出现否定或转折线索时，命中点另填 `context_reason` 说明上下文。程序只能提示风险，仍需有独立判断能力的人或模型检查全文。

## 独立复核和申诉

首次模型评分留作暂评。满分可能影响晋级，其他临界情形标 `borderline: true`。关键点分歧、引用不符和申诉优先复核。不同评分者应分别判断，引文不必相同。对照每个点的结论，不能只比较总分。分歧写为 `disputed`，保留各次判断和原分，暂停相关晋级，不取平均。申诉用单独的 `appeal` 记录，不改原答。独立人工裁决用 `resolve` 写入新修订。

评分者和会话都用本地匿名代号，不放入盲评包。只有能确认独立来源和独立会话时才声明 `independent: true`。重复自查、同一会话切换角色、复制先前评语后改写都不能作为独立确认。程序可检查代号冲突，无法证明真实身份或评审过程。无独立来源时保持暂评。

## 本地操作示例

从完整版目录执行。以下示例对应已交卷的 1.3 档案 `course.json`，题组 `z` 修订号 1，评分版本 `r1`，题目 `q` 满分 1，作答 `a` 的原文为“质量为 １.５  kg”。示例文件均使用 UTF-8。1.2 档案须先保留原件并迁移到新文件。使用真实题组时替换 ID、时间和内容。

`rules.json`

```json
[{"quiz_id":"z","quiz_revision":1,"rubric_version":"r1","question_id":"q","points":[
  {"point_id":"value","description":"给出数值","points":0.7,"critical":true},
  {"point_id":"unit","description":"给出相应单位","points":0.3,"depends_on":["value"]}
]}]
```

`initial.json`

```json
{
  "review_id":"r1","previous":null,"attempt_id":"a","action":"initial",
  "reviewer":"R1","session":"S1","kind":"model","recorded_at":"2026-10-05T10:00:01Z",
  "reason":"核对数值与量纲",
  "findings":[
    {"point_id":"value","hit":true,"quote":"1.5","semantic":"supports","reason":"原答数值符合题设"},
    {"point_id":"unit","hit":true,"quote":"kg","semantic":"equivalent","reason":"千克的标准符号"}
  ]
}
```

```sh
python scripts/review_book.py init course.json rules.json book0.json
python scripts/review_book.py append book0.json initial.json book1.json
python scripts/review_book.py scan book1.json
```

预检只报告位置和类别。人工检查题干、原答、细则和新增理由中的身份、联系方式、地名、学校、评语和旧成绩。将需要额外遮盖的姓名、别名等存为本地 JSON 字符串数组 `mask.json`，无附加项时可省略 `--redactions mask.json`。核对后生成本地盲评包。遮盖可能改变语义，导出后再次检查。不能安全脱敏时不要转交。

```sh
python scripts/review_book.py blind book1.json a packet.json --redactions mask.json --reviewed
```

只有 `packet.json` 供独立复核。它包含脱敏题干、匿名编号的采分细则和脱敏原答。不得把整个复核档案、评分历史或遮盖表发给评审。不自动外发。评审按 P1、P2 等编号返回逐点判断。本地记录人随后补入匿名代号、前序与时间。原始引文被遮盖或位置变化时须回到原文核对，不能编造引用。

`second.json`

```json
{
  "review_id":"r2","previous":"r1","attempt_id":"a","action":"review",
  "reviewer":"R2","session":"S2","kind":"human","independent":true,"blind_ids":true,
  "recorded_at":"2026-10-06T10:00:00Z","reason":"独立核对完整作答",
  "findings":[
    {"point_id":"P1","hit":true,"quote":"１.５","semantic":"supports","reason":"数量正确"},
    {"point_id":"P2","hit":true,"quote":"kg","semantic":"supports","reason":"质量单位正确"}
  ]
}
```

```sh
python scripts/review_book.py append book1.json second.json book2.json
python scripts/review_book.py status book2.json a
python scripts/review_book.py scan book2.json
python scripts/review_book.py snapshot book2.json reviewed-course.json --reviewed
```

`status` 给出复核风险、核验状态、各考点暂停标记、独立成功与延迟成功资格。已有成绩也可直接以申诉开始，此时前序为 null，后续须独立人工裁决。其他申诉沿用上一条记录的作答 ID，将 `action` 改为 `appeal`，使用新 ID、前序、时间与申诉理由，去掉 `findings`、`independent`、`blind_ids`。裁决需另一位独立人工逐点确认，使用 `kind: human` 和 `action: resolve`。同一份作答的 `previous` 只指向它自己的上条记录。

完整留存最新的 `adaptive-review-subjective-1.0` 复核档案，含冻结原档、细则、历次提交、引文位置和计算结果。命令只写新文件。回放会检查内容摘要和逐点评分，能发现意外编辑，不能认证身份。每次继续都从最新复核档案追加。1.3 快照只承载当前成绩和修订链，短行回执只承载摘要，均不能代替完整档案。部分批完的正式轮次须完成其余题目后再生成快照。旧档回退时另存后续复核，不能覆盖新记录。
