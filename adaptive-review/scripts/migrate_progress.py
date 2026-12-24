"""Conservative conversion. Keep the input unchanged, fail closed on incomplete records."""
import sys,json
from copy import deepcopy
from pathlib import Path
from validate_progress import validate,check,run,save,pairs,ensure_utf8_stdio

def migrate(source):
    d=deepcopy(source)
    check(d.get('schema_version')=='1.1','只接受 1.1；请保留原件')
    d['schema_version']='1.2'
    m=d['meta']
    check(isinstance(m,dict) and m.get('track') in ('course_learning','exam_review'),'旧档案缺少有效 track，请保留原件并人工复核')
    m['strategy']='sprint' if m['track']=='exam_review' else 'long_term'
    m['sprint_level']=None
    m['interaction_mode']='quiz_group' if d.get('quiz') else 'dialogue'
    m['feedback_mode']=(d.get('quiz') or {}).get('feedback_mode','none')
    old_corr=d.pop('corrections',[])
    check(isinstance(old_corr,list) and all(isinstance(x,str) for x in old_corr),'旧更正格式不符，请保留原件并人工复核')
    d['legacy_notes']=old_corr
    d['corrections']=[]
    for a in d['attempts']:
        if a['status']!='draft' and a.get('score') is None:
            check(a.get('submitted_at'),'历史提交缺时间，保留原件并人工复核')
            d['legacy_notes'].append(a['id']+' 原状态 '+a['status'])
            a['status']='pending'
    for q in d['quiz_history']+([d['quiz']] if d.get('quiz') else []):
        q['state']=None
    return validate(d)

def main():
    ensure_utf8_stdio()
    if len(sys.argv)!=3: sys.exit('migrate_progress.py OLD NEW')
    p=Path(sys.argv[1])
    check(p.stat().st_size<=16*1024*1024,'文件过大')
    source=json.loads(p.read_text('utf-8-sig'),object_pairs_hook=pairs)
    save(migrate(source),sys.argv[2])
    print('请复核策略、交互模式及旧题组状态。未补造历史证据。')

if __name__=='__main__':
    run(main)
