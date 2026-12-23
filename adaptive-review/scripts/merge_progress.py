import sys
from copy import deepcopy
from validate_progress import load, save, run, validate, check

def merge(left,right):
    result=deepcopy(validate(left))
    validate(right)
    union={'attempts','quick_notes','unfinished_tasks','wrong_question_ids','corrections','legacy_notes'}
    for k in (left.keys()|right.keys())-union:
        check(left.get(k)==right.get(k),'需要人工选择基准: '+k)
    for k in union:
        if k=='attempts':
            by_id={a['id']:a for a in result.setdefault(k,[])}
            for value in right.get(k,[]):
                existing=by_id.get(value['id'])
                if existing is None:
                    result[k].append(value)
                    by_id[value['id']]=value
                else:
                    check(existing==value,'作答记录冲突: '+value['id'])
            continue
        for value in right.get(k,[]):
            if value not in result.setdefault(k,[]):
                result[k].append(value)
    return validate(result)

def main():
    if len(sys.argv)!=4:
        sys.exit('merge_progress.py A B OUT')
    save(merge(load(sys.argv[1]),load(sys.argv[2])),sys.argv[3])

if __name__=='__main__':
    run(main)
