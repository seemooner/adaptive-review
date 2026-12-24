"""Local semantic checks. Never dereference imported URLs or perform suggested actions."""
import json, sys
from pathlib import Path
from datetime import datetime, timedelta
from jsonschema import Draft202012Validator, FormatChecker

SCHEMA = json.loads((Path(__file__).resolve().parents[1]/'assets/progress-schema.json').read_text('utf8'))
V = Draft202012Validator(SCHEMA, format_checker=FormatChecker())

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
    return datetime.fromisoformat(s.replace('Z','+00:00'))

def validate(d):
    error=next(V.iter_errors(d),None)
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
        check((a['hint_level']==4)==a['answer_revealed'],'揭题标志不符')
        if a['status']=='draft':
            check(active and key[0] in active['question_order'],'草稿不在当前题组')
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
    exposed={(a['question_id'],a['round']) for a in attempts.values() if a['answer_revealed']}
    for t in topics.values():
        check(set(t.get('prerequisites',[]))<=topics.keys(),'前置考点不存在')
        good=[]
        for i in t.get('evidence_attempt_ids',[]):
            a=attempts.get(i)
            check(a and t['id'] in questions[a['question_id']]['topic_ids'] and a['status'] in ('submitted','retested') and not a.get('invalidated'),'无效证据')
            max_score=a.get('max_score')
            score=a.get('score')
            if (not any(q==a['question_id'] and r<=a['round'] for q,r in exposed)
                    and a['hint_level']==0
                    and isinstance(max_score,(int,float)) and not isinstance(max_score,bool) and max_score>0
                    and isinstance(score,(int,float)) and not isinstance(score,bool) and score==max_score
                    and a['original_answer'].strip()):
                good.append((date(a['submitted_at']),a['question_id'],a.get('delayed_variant',False)))
        delayed=[b for b in good if b[2] and any(b[0]-a[0]>=timedelta(days=1) and a[1]!=b[1] for a in good)]
        if t['mastery']=='mastered':
            check(delayed,'缺跨日独立变式证据')
        if t['mastery']=='proficient':
            check(good,'缺独立成功证据')
        for k,g in [('last_independent_success_at',good),('last_delayed_test_at',delayed)]:
            if k in t:
                check((date(t[k]) if t[k] else None)==max((b[0] for b in g),default=None),'日期与有效证据不符')
        for k,g in [('independent_success_count',good),('delayed_success_count',delayed)]:
            check(k not in t or t[k]==len(g),'统计与证据不符')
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
