"""Conservative conversion. Keep the input unchanged, fail closed on incomplete records."""
import argparse, sys, json
from copy import deepcopy
from pathlib import Path
from validate_progress import validate, check, run, save, load, pairs, ensure_utf8_stdio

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

def _verify_migration_1_2_to_1_3(source, out):
    check(out.get('schema_version') == '1.3', '迁移输出版本不是 1.3')
    for key in (
        'session_id',
        'meta',
        'cursor_question_id',
        'next_action',
        'quiz',
        'quiz_history',
        'wrong_question_ids',
        'unfinished_tasks',
        'quick_notes',
        'legacy_notes',
        'corrections',
    ):
        check(out.get(key) == source.get(key), f'迁移核对失败: {key}')
    check(out.get('grading_revisions') == [], '迁移不得凭空生成评分修订')
    check(out.get('topics') == source.get('topics'), '迁移核对失败: topics')
    check(len(out['attempts']) == len(source['attempts']), '迁移核对失败: attempts 数量不一致')
    for sa, oa in zip(source['attempts'], out['attempts']):
        for field in (
            'id',
            'question_id',
            'round',
            'status',
            'original_answer',
            'hint_level',
            'answer_revealed',
            'score',
            'max_score',
            'grading_basis',
            'submitted_at',
            'feedback',
            'error_types',
            'invalidated',
            'delayed_variant',
        ):
            check(oa.get(field) == sa.get(field), f"迁移核对失败: attempts.{sa['id']}.{field}")
        expected_phase = 'unknown' if sa.get('answer_revealed') else 'none'
        check(oa.get('exposure_phase') == expected_phase, f"迁移核对失败: attempts.{sa['id']}.exposure_phase")
        if sa['status'] in ('draft', 'pending'):
            check(
                oa.get('eval_source') is None and oa.get('grading_status') == 'ungraded',
                f"迁移核对失败: attempts.{sa['id']} 未评状态不符",
            )
        else:
            check(
                oa.get('eval_source') == 'legacy_unknown' and oa.get('grading_status') == 'provisional',
                f"迁移核对失败: attempts.{sa['id']} 历史评分不得自动标记为 verified",
            )


def migrate_1_2_to_1_3(source):
    check(isinstance(source, dict) and source.get('schema_version') == '1.2', '只接受 1.2；请保留原件')
    validated_src = validate(deepcopy(source))
    d = deepcopy(validated_src)
    d['schema_version'] = '1.3'
    d['grading_revisions'] = []
    for a in d['attempts']:
        a['exposure_phase'] = 'unknown' if a.get('answer_revealed') else 'none'
        if a['status'] in ('draft', 'pending'):
            a['eval_source'] = None
            a['grading_status'] = 'ungraded'
        else:
            a['eval_source'] = 'legacy_unknown'
            a['grading_status'] = 'provisional'
    out = validate(d)
    _verify_migration_1_2_to_1_3(validated_src, out)
    return out


def main():
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description='Migrate Adaptive Review progress archives without mutating input.')
    parser.add_argument('old')
    parser.add_argument('new')
    parser.add_argument('--to', choices=('1.2', '1.3'), dest='target_version')
    args = parser.parse_args()
    p = Path(args.old)
    check(p.stat().st_size <= 16 * 1024 * 1024, '文件过大')
    source = json.loads(p.read_text('utf-8-sig'), object_pairs_hook=pairs)
    src_ver = source.get('schema_version') if isinstance(source, dict) else None
    target = args.target_version or ('1.2' if src_ver == '1.1' else '1.3' if src_ver == '1.2' else None)
    check(target in ('1.2', '1.3'), '不支持的源版本或目标版本；请保留原件')
    if target == '1.2':
        out = migrate(source)
        save(out, args.new)
        reread = load(args.new)
        check(reread == out, '迁移后读回核对失败，请保留原件')
        print('请复核策略、交互模式及旧题组状态。未补造历史证据。')
    else:
        out = migrate_1_2_to_1_3(source)
        save(out, args.new)
        reread = load(args.new)
        _verify_migration_1_2_to_1_3(source, reread)
        print('已迁移至 1.3 并完成读回核对。历史评分标记为 legacy_unknown/provisional，已揭题记录标记为 unknown；请保留 1.2 原件供回退。')

if __name__=='__main__':
    run(main)
