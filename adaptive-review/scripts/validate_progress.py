"""Local semantic checks. Never dereference imported URLs or perform suggested actions."""
import json, sys
from pathlib import Path
from jsonschema import Draft202012Validator, FormatChecker
from evidence import (
    check_grading_flags,
    collect_exposed,
    collect_exposure_map,
    parse_iso_datetime,
    resolve_grading_revisions,
    validate_topic_evidence,
)

ASSETS = Path(__file__).resolve().parents[1] / 'assets'
SCHEMA = json.loads((ASSETS / 'progress-schema.json').read_text('utf8'))
V = Draft202012Validator(SCHEMA, format_checker=FormatChecker())
SCHEMA_1_3 = json.loads((ASSETS / 'progress-schema-1.3.json').read_text('utf8'))
V_1_3 = Draft202012Validator(SCHEMA_1_3, format_checker=FormatChecker())

def check(ok, message):
    if not ok:
        raise ValueError(message)

def distinct(items):
    out = {i['id']:i for i in items}
    check(len(out)==len(items), '重复 ID')
    return out

def pairs(items):
    check(len(dict(items))==len(items), '重复 JSON 键')
    return dict(items)

def load(path):
    check(Path(path).stat().st_size <= 16*1024*1024, '文件过大，请分课程处理')
    return validate(json.loads(Path(path).read_text('utf-8-sig'), object_pairs_hook=pairs,
                               parse_constant=lambda _: check(False, '非法数字')))

def save(data, path):
    text=json.dumps(validate(data),ensure_ascii=False,indent=2,allow_nan=False)
    with open(path,'x',encoding='utf8') as f:
        f.write(text+'\n')

def date(s):
    return parse_iso_datetime(s)

def validate(d):
    check(isinstance(d, dict), '结构或字段错误 [] / type')
    ver = d.get('schema_version')
    if ver == '1.2':
        validator = V
    elif ver == '1.3':
        validator = V_1_3
    else:
        raise ValueError("结构或字段错误 ['schema_version'] / const")
    error=next(validator.iter_errors(d),None)
    if error:
        raise ValueError('结构或字段错误 '+str(list(error.absolute_path))+' / '+str(error.validator))
    topics=distinct(d['topics'])
    active=d.get('quiz')
    quizzes=d['quiz_history']+([active] if active else [])
    distinct(quizzes)
    questions=distinct([q for quiz in quizzes for q in quiz['questions']])
    for quiz in quizzes:
        check(sorted(quiz['question_order'])==sorted(distinct(quiz['questions'])), '题序不符')
        for q in quiz['questions']:
            check(set(q['topic_ids'])<=topics.keys(),'未知考点')
            opts=distinct(q.get('options') or [])
            if q['type'] in ('single_choice','multiple_choice'):
                check(len(opts)>=2,'选项不足')
            check(sorted(opts)==sorted(q.get('option_order') or []),'选项顺序不符')
    cursor=d.get('cursor_question_id')
    check(cursor is None or active and cursor in active['question_order'],'恢复位置无效')
    check(set(d['wrong_question_ids'])<=questions.keys(),'错题不存在')
    attempts=distinct(d['attempts'])
    seen=set()
    for a in attempts.values():
        key=(a['question_id'],a['round'])
        check(key not in seen and key[0] in questions,'重复轮次或题号缺失')
        seen.add(key)
        if ver == '1.2':
            check((a['hint_level']==4)==a['answer_revealed'],'揭题标志不符')
        if a['status']=='draft':
            check(active and key[0] in active['question_order'],'草稿不在当前题组')
        if ver == "1.3":
            check_grading_flags(a.get('eval_source'), a.get('grading_status'),
                                a['answer_revealed'], a['exposure_phase'])
        score=a.get('score')
        if score is not None:
            check(0<=score<=questions[key[0]]['points']==a.get('max_score'),'分数越界')
            check(a.get('grading_basis') and a.get('submitted_at'),'缺评分依据或提交时间')
    from graphlib import TopologicalSorter, CycleError
    try:
        tuple(TopologicalSorter({k:t.get('prerequisites',[]) for k,t in topics.items()}).static_order())
    except CycleError:
        raise ValueError('前置知识循环依赖')
    for c in d.get('corrections',[]):
        check(c['attempt_id'] in attempts,'更正对象不存在')
    receipts=set()
    for quiz in quizzes:
        state=quiz.get('state')
        check(quiz.get('target_points',0)<=sum(q['points'] for q in quiz['questions']),'目标分超出总分')
        rounds=[a['round'] for a in attempts.values() if a['question_id'] in quiz['question_order']]
        current=quiz.get('current_round',max(rounds,default=1))
        if state:
            check('current_round' in quiz,'缺少题组轮次')
        check(not any(a['question_id'] in quiz['question_order'] and
                      (a['round']>current or
                       (a['status']=='draft' and a['round']!=current))
                      for a in attempts.values()),'题组包含未来轮次或旧草稿')
        for r in range(1, current):
            prev=[a for a in attempts.values() if a['question_id'] in quiz['question_order'] and a['round']==r]
            check(prev,'历史轮次缺失')
            check(all(a['status'] in ('pending','submitted','retested') and a.get('submitted_at') for a in prev),'历史轮次状态无效')
            if quiz['feedback_mode']=='formal':
                check(len(prev)==len(quiz['questions']),'历史正式轮次不完整')
        if not state: continue
        records=[a for a in attempts.values() if a['question_id'] in quiz['question_order'] and a['round']==quiz['current_round']]
        if state in ('graded','pending','archived'):
            sid=quiz.get('submission_id')
            check(sid and sid not in receipts,'提交凭据缺失或重复')
            receipts.add(sid)
            check(len(records)==len(quiz['questions']),'交卷题目不完整')
            allowed={'pending'} if state=='pending' else {'submitted','retested'}
            check(all(a['status'] in allowed for a in records),'题组与作答状态冲突')
        elif quiz['feedback_mode']=='formal':
            check(not quiz.get('submission_id') and all(a['status']=='draft' for a in records),'正式草稿不可提前评分')
    if ver == '1.3':
        revisions = d.get('grading_revisions')
        resolved = resolve_grading_revisions(revisions, attempts, questions)
        frozen = {q['id']: quiz.get('rubric_version') for quiz in quizzes for q in quiz['questions']}
        for rev in revisions or []:
            version = frozen[attempts[rev['attempt_id']]['question_id']]
            if version is not None and rev.get('rubric_version') is not None:
                check(rev['rubric_version'] == version, '修订与冻结评分版本不符')
        for aid, active_rev in resolved['active_by_attempt'].items():
            a = attempts[aid]
            check(
                a.get('score') == active_rev['score']
                and a.get('max_score') == active_rev['max_score']
                and a.get('eval_source') == active_rev['eval_source']
                and a.get('grading_status') == active_rev['grading_status']
                and (active_rev.get('grading_basis') is None or a.get('grading_basis') == active_rev['grading_basis']),
                '作答快照与生效评分修订不一致',
            )
        exposed = collect_exposure_map(attempts.values(), schema_version='1.3')
        for t in topics.values():
            check(set(t.get('prerequisites',[]))<=topics.keys(),'前置考点不存在')
            validate_topic_evidence(t,attempts,questions,exposed,revisions=revisions,schema_version='1.3')
    else:
        exposed=collect_exposed(attempts.values())
        for t in topics.values():
            check(set(t.get('prerequisites',[]))<=topics.keys(),'前置考点不存在')
            validate_topic_evidence(t,attempts,questions,exposed)
    return d

def ensure_utf8_stdio():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')

def run(main):
    ensure_utf8_stdio()
    try:
        main()
        print('OK')
    except (ValueError, OSError, RecursionError, OverflowError) as exc:
        sys.exit('未完成: '+str(exc))

if __name__=='__main__':
    ensure_utf8_stdio()
    run(lambda:load(sys.argv[1]) if len(sys.argv)==2 else sys.exit('validate_progress.py FILE'))
