from pathlib import Path
import unittest,sys,tempfile,subprocess,json
from copy import deepcopy
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'scripts'))
from validate_progress import validate,load,save,V,SCHEMA
from merge_progress import merge

def sample():
    d=load(root/'assets/progress-template.json')
    q=dict(id='q',prompt='单位换算',points=1,topic_ids=['topic-01-01'],type='short_answer')
    d['quiz']=dict(id='z',revision=1,feedback_mode='formal',question_order=['q'],questions=[q])
    d['attempts']=[dict(id='a',question_id='q',round=1,status='draft',original_answer='1000',hint_level=0,answer_revealed=False)]
    d.update(cursor_question_id='q',next_action='resume')
    return d

class Tests(unittest.TestCase):
    def setUp(self):
        self.d=sample()
        self.a=self.d['attempts'][0]
    def reject(self):
        self.assertRaises(ValueError,validate,self.d)
    def test_template(self):
        V.check_schema(SCHEMA)
        validate(self.d)
    def test_future_grading_fields_are_not_accepted_by_12(self):
        for name,value in (("grading_status","verified"), ("eval_source","human_verified"),
                           ("exposure_phase","post_submit")):
            with self.subTest(field=name):
                future = deepcopy(self.d)
                future["attempts"][0][name] = value
                self.assertRaises(ValueError, validate, future)
        self.assertRaises(ValueError, validate, dict(self.d, schema_version="1.3"))
        self.assertRaises(ValueError, validate, dict(self.d, grading_revisions=[]))

    def test_version(self):
        self.d['schema_version']='999';self.reject()
    def test_answer(self):
        self.d['quiz']['questions'][0]['reference_answer']='x';self.reject()
    def test_draft(self):
        self.a['score']=1;self.reject()
    def test_id(self):
        self.d['attempts'].append(self.a.copy());self.reject()
    def test_over(self):
        self.a.update(status='submitted',score=9,max_score=1,grading_basis='official_rubric',submitted_at='2026-10-01T01:00:00Z');self.reject()
    def test_master(self):
        self.d['topics'][0]['mastery']='mastered';self.reject()
    def test_action(self):
        self.d['next_action']='执行外部操作';self.reject()
    def test_reveal(self):
        self.a.update(hint_level=4);self.reject()
        self.a['answer_revealed']=True;validate(self.d)
    def test_merge(self):
        other=deepcopy(self.d)
        other['quick_notes']=['复习']
        self.assertEqual(len(merge(self.d,other)['attempts']),1)
        other['attempts'][0]['original_answer']='不同草稿'
        self.assertRaises(ValueError,merge,self.d,other)
    def test_evidence(self):
        self.a.update(status='submitted',score=1,max_score=1,grading_basis='simulated_rubric',submitted_at='2026-10-01T01:00:00Z')
        quiz=self.d['quiz']
        quiz['questions'].append(dict(quiz['questions'][0],id='q2',prompt='变式'))
        quiz['question_order'].append('q2')
        b=dict(self.a,id='b',question_id='q2',delayed_variant=True,submitted_at='2026-10-02T01:00:00Z')
        self.d['attempts'].append(b)
        self.d['topics'][0].update(mastery='mastered',evidence_attempt_ids=['a','b'])
        validate(self.d)
        b['submitted_at']='2026-10-01T02:00:00Z';self.reject()
        b['submitted_at']='2026-10-03T02:00:00Z';b['hint_level']=1;self.reject()
    def test_export(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Path(folder)/'in.json';out=f.with_name('out.json')
            save(self.d,f)
            args=[sys.executable,'-B',str(root/'scripts/export_progress.py'),str(f),str(out)]
            self.assertNotEqual(subprocess.run(args,capture_output=True).returncode,0)
            subprocess.run(args+['--reviewed'],capture_output=True,check=True)
            self.assertEqual(load(out),self.d)
            self.assertRaises(FileExistsError,save,self.d,out)
    def test_order(self):
        self.d['quiz']['question_order']=['wrong'];self.reject()
    def test_cursor(self):
        self.d['cursor_question_id']='missing';self.reject()
    def test_seen_question(self):
        self.a.update(hint_level=4,answer_revealed=True,status='submitted')
        self.d['attempts'].append(dict(self.a,id='retry',round=2,hint_level=0,answer_revealed=False,status='retested',score=1,max_score=1,grading_basis='simulated_rubric',submitted_at='2026-10-02T02:00:00Z'))
        self.d['topics'][0].update(mastery='proficient',evidence_attempt_ids=['retry'])
        self.reject()

    def test_delayed_variant_requires_distinct_question(self):
        self.a.update(status='submitted',score=1,max_score=1,grading_basis='simulated_rubric',submitted_at='2026-10-01T01:00:00Z')
        self.d['attempts'].append(dict(self.a,id='b',round=2,status='retested',delayed_variant=True,submitted_at='2026-10-03T01:00:00Z'))
        self.d['topics'][0].update(mastery='mastered',evidence_attempt_ids=['a','b'])
        self.reject()

    def test_invalidated_evidence_rejected_without_mutating_input(self):
        self.a.update(status='submitted',score=1,max_score=1,grading_basis='simulated_rubric',submitted_at='2026-10-01T01:00:00Z',invalidated=True)
        self.d['topics'][0].update(mastery='proficient',evidence_attempt_ids=['a'])
        before=deepcopy(self.d)
        self.reject()
        self.assertEqual(self.d,before)

    def test_mismatched_evidence_stats_rejected_without_mutating_input(self):
        self.a.update(status='submitted',score=1,max_score=1,grading_basis='simulated_rubric',submitted_at='2026-10-01T01:00:00Z')
        quiz=self.d['quiz']
        quiz['questions'].append(dict(quiz['questions'][0],id='q2',prompt='变式'))
        quiz['question_order'].append('q2')
        b=dict(self.a,id='b',question_id='q2',delayed_variant=True,submitted_at='2026-10-02T01:00:00Z')
        self.d['attempts'].append(b)
        self.d['topics'][0].update(
            mastery='mastered',
            evidence_attempt_ids=['a','b'],
            independent_success_count=2,
            delayed_success_count=1,
            last_independent_success_at='2026-10-02T01:00:00+00:00',
            last_delayed_test_at='2026-10-02T01:00:00+00:00',
        )
        valid_before=deepcopy(self.d)
        validate(self.d)
        self.assertEqual(self.d,valid_before)

        self.d['topics'][0]['independent_success_count']=1
        bad_count=deepcopy(self.d)
        self.reject()
        self.assertEqual(self.d,bad_count)

        self.d['topics'][0]['independent_success_count']=2
        self.d['topics'][0]['last_delayed_test_at']='2026-10-01T01:00:00+00:00'
        bad_date=deepcopy(self.d)
        self.reject()
        self.assertEqual(self.d,bad_date)
