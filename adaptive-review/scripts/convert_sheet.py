"""Import a formal adaptive-ui snapshot into a NEW course file; no automatic grading."""
import json,sys
from pathlib import Path
from validate_progress import load,save,run,check,validate,pairs

def convert(s,course,session):
    data=s['data']
    check(s['format']=='adaptive-ui-1.2' and data['kind'] in ['quiz-group','answer-sheet'],'只接受正式卷')
    d=load(Path(__file__).resolve().parents[1]/'assets/progress-template.json')
    m=d['meta'];items=data['items']
    check(items and s['order']==list(range(len(items))) and all(type(i) is int for i in s['order'])
          and type(s['current']) is int and s['current'] in s['order'],'题序无效')
    check(all(set(q)<=set('id text chapter points options multi'.split()) for q in items),'正式卷字段不符，检查答案键')
    m.update(course=course,mode='calculation_drill' if data['kind']=='answer-sheet' else 'chapter_review',current_unit_id=data['id'])
    total=sum(q['points'] for q in items)
    m['target_score_rate']=data['target']/total if total else None
    d.update(topics=[],session_id=session,next_action='review' if s['receipt'] else 'resume',cursor_question_id=items[s['current']]['id'])
    quiz=dict(id=data['id'],revision=data['revision'],feedback_mode='formal',state=s['state'],current_round=s['round'],
              questions=[],question_order=[items[i]['id'] for i in s['order']],target_points=data['target'],public_rules=data['rules'])
    d['quiz']=quiz
    chapters={}
    for q in items:
        title=q['chapter']
        if title not in chapters:
            topic='t'+str(len(chapters)+1)
            chapters[title]=topic
            d['topics'].append(dict(id=topic,unit_id=data['id'],name=title,mastery='untested',exam_priority='medium',evidence_attempt_ids=[]))
        opts=q.get('options',{})
        quiz['questions'].append(dict(id=q['id'],type=('multiple_choice' if q['multi'] else 'single_choice') if opts else 'calculation',
            prompt=q['text'],points=q['points'],topic_ids=[chapters[title]],options=[dict(id=k,text=v) for k,v in opts.items()],option_order=list(opts)))
    history=list(s['history'])
    check(s['state']==('pending' if s['receipt'] else 'draft'),'页面状态不一致')
    if s['receipt']:
        check(history and history[-1]==dict(answers=s['answers'],round=s['round'],receipt=s['receipt']),'提交与历史不一致')
        quiz['submission_id']=s['receipt']['id']
    else:
        history.append(dict(answers=s['answers'],round=s['round'],receipt=None))
    check([x['round'] for x in history]==list(range(1,s['round']+1)),'轮次不连续')
    for h in history:
        receipt=h['receipt']
        check(receipt or h is history[-1],'旧轮次缺少回执')
        check(set(h['answers'])<={'q'+str(i) for i in range(len(items))},'未知作答')
        for i,q in enumerate(items):
            ans=h['answers'].get('q'+str(i),'')
            if isinstance(ans,list):
                check(len(ans)==len(set(ans)) and set(ans)<=set(q['options']) and (q['multi'] or len(ans)<=1),'选项不符')
                ans=json.dumps(ans,ensure_ascii=False) if ans else ''
            elif q.get('options'):
                check(ans=='','选项格式不符')
            a=dict(id=(receipt['id'] if receipt else 'draft')+'-'+q['id'],round=h['round'],question_id=q['id'],
                   status='pending' if receipt else 'draft',original_answer=ans,hint_level=0,answer_revealed=False)
            if receipt:a['submitted_at']=receipt['at']
            d['attempts'].append(a)
    return validate(d)

def main():
    if len(sys.argv)!=6 or sys.argv[5]!='--unassisted':
        sys.exit('convert_sheet.py SNAPSHOT OUT COURSE SESSION --unassisted')
    p=Path(sys.argv[1])
    check(p.stat().st_size<=16*1024*1024,'文件过大')
    save(convert(json.loads(p.read_text('utf-8-sig'),object_pairs_hook=pairs),sys.argv[3],sys.argv[4]),sys.argv[2])

if __name__=='__main__':
    run(main)
