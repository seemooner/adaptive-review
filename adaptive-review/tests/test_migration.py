from test_progress import sample,validate,unittest,deepcopy
from migrate_progress import migrate
from validate_progress import V

class Regression(unittest.TestCase):
    def setUp(self):
        self.d=sample()
        self.a=self.d['attempts'][0]
        self.t=self.d['topics'][0]
        self.q=self.d['quiz']
        self.now='2026-12-14T10:00:00+08:00'
    def bad(self):self.assertRaises(ValueError,validate,self.d)
    def test_full_draft(self):
        self.a.update(score=1,max_score=1,grading_basis='official_rubric',submitted_at=self.now)
        self.assertFalse(V.is_valid(self.d));self.bad()
    def test_feedback(self):
        self.a['feedback']='错';self.assertFalse(V.is_valid(self.d));self.bad()
    def test_missing_grade(self):
        self.a['status']='submitted';self.bad()
        self.a['submitted_at']=self.now;self.bad()
    def test_wrong_date(self):
        self.t['last_independent_success_at']=self.now;self.bad()
    def test_self(self):
        self.t['prerequisites']=[self.t['id']];self.bad()
    def test_cycle(self):
        self.d['topics'].append(dict(self.t,id='other',prerequisites=[self.t['id']]))
        self.t['prerequisites']=['other'];self.bad()
    def test_allowed(self):
        self.a.update(answer_revealed=True,hint_level=4)
        self.q.update(state='draft',current_round=1)
        validate(self.d)
    def test_group(self):
        self.q.update(state='pending',submission_id='r',current_round=1)
        self.bad()
        self.a.update(status='pending',submitted_at=self.now)
        validate(self.d)
        self.q['state']='graded';self.bad()
        self.a.update(status='submitted',score=1,max_score=1,grading_basis='simulated_rubric')
        validate(self.d)
        self.d['attempts']=[];self.bad()
    def test_migrate(self):
        self.d['schema_version']='1.1'
        for k in ['interaction_mode','strategy','feedback_mode','sprint_level']:self.d['meta'].pop(k)
        self.d['corrections']=['原说明']
        before=deepcopy(self.d);new=migrate(self.d)
        self.assertEqual(self.d,before)
        self.assertEqual(new['attempts'],self.d['attempts'])
        self.assertEqual(new['legacy_notes'],['原说明'])
        self.assertRaises(ValueError,migrate,new)
    def test_switch(self):
        before=deepcopy(self.d['attempts'])
        for k in ['long_term','sprint']:
            self.d['meta']['strategy']=k;validate(self.d)
            self.assertEqual(self.d['attempts'],before)

    def test_sheet(self):
        from convert_sheet import convert
        item=dict(id='q',text='x',chapter='unit',points=2)
        data=dict(id='paper',title='quiz',kind='answer-sheet',items=[item],revision=1,target=1,rules='partial')
        s=dict(format='adaptive-ui-1.2',data=data,state='draft',current=0,order=[0],history=[],receipt=None,round=1,answers={'q0':'a'})
        d=convert(s,'course','s1')
        self.assertEqual(d['attempts'][0]['original_answer'],'a')
        s.update(state='pending',receipt={'id':'R','at':self.now})
        s['history'].append(dict(round=1,receipt=s['receipt'],answers=s['answers']))
        self.assertEqual(convert(s,'course','s1')['attempts'][0]['status'],'pending')
        item['key']='a'
        self.assertRaises(ValueError,convert,s,'course','s1')
    def test_snapshot_history_must_use_integer_rounds_and_real_receipts(self):
        from convert_sheet import convert
        item = dict(id="q", text="x", chapter="unit", points=2)
        data = dict(id="paper", title="quiz", kind="answer-sheet", items=[item],
                    revision=1, target=1, rules="partial")
        receipt = dict(id="r1", at=self.now)
        first = dict(round=1, receipt=receipt, answers={"q0": "原答"})
        sheet = dict(format="adaptive-ui-1.2", data=data, state="draft", current=0,
                     order=[0], round=2, history=[first], receipt=None, answers={})
        self.assertEqual(convert(sheet, "course", "s")["attempts"][0]["original_answer"], "原答")
        for entry in (None, dict(first, round=True), dict(first, receipt={}),
                      dict(first, receipt=dict(receipt, id="  ")), dict(first, answers=[])):
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                convert(dict(sheet, history=[entry]), "course", "s")

    def test_stale_draft(self):
        self.q.update(state='draft',current_round=2)
        self.bad()

    def test_zero_point_not_proficient(self):
        self.q['questions'][0]['points']=0
        self.a.update(status='submitted',score=0,max_score=0,grading_basis='simulated_rubric',submitted_at=self.now)
        self.t.update(mastery='proficient',evidence_attempt_ids=['a'])
        self.bad()

    def test_legacy_history_without_state(self):
        validate(self.d)
        self.a['round']=2
        self.bad()
        self.q['current_round']=2
        self.bad()
        self.d['attempts'].append(dict(self.a,id='first',round=1))
        self.bad()
        self.d['attempts'][1].update(status='pending',submitted_at=self.now)
        validate(self.d)
        self.q['questions'].append(dict(self.q['questions'][0],id='q2'))
        self.q['question_order'].append('q2')
        self.bad()

    def test_formal_order(self):
        from convert_sheet import convert
        data=dict(
            kind='quiz-group',
            id='demo-quiz-group',
            revision=1,
            title='formal-order-fixture',
            items=[
                dict(id='t1',text='q1',chapter='unit',multi=False,options={'A':'1','B':'2'},points=2),
                dict(id='t2',text='q2',chapter='unit',multi=True,options={'A':'1','B':'2'},points=2),
            ],
            target=2,
            rules='strict',
        )
        s=dict(format='adaptive-ui-1.2',data=data,state='draft',current=0,
               order=[0,1],history=[],receipt=None,round=1,answers={})
        self.assertEqual(convert(s,'course','s1')['quiz']['question_order'],['t1','t2'])
        s['order'].reverse()
        with self.assertRaisesRegex(ValueError,'题序'):
            convert(s,'course','s1')

    def test_prior_round_completeness(self):
        self.q['questions'].append(dict(self.q['questions'][0],id='q2',prompt='变式'))
        self.q['question_order'].append('q2')
        self.q.update(state='draft',current_round=2)
        self.a.update(status='pending',submitted_at=self.now)
        self.bad()
        self.d['attempts'].append(dict(self.a,id='a2',question_id='q2'))
        validate(self.d)

    def test_merge_legacy_and_conflict(self):
        from merge_progress import merge
        self.d['legacy_notes']=['旧注1']
        other=deepcopy(self.d)
        other['legacy_notes']=['旧注2']
        merged=merge(self.d,other)
        self.assertEqual(merged['legacy_notes'],['旧注1','旧注2'])
        self.assertEqual(len(merged['attempts']),1)
        other['attempts'][0]['original_answer']='冲突草稿'
        with self.assertRaisesRegex(ValueError,'作答记录冲突: a'):
            merge(self.d,other)

    def test_migrate_invalid_legacy_fields(self):
        bad_track=deepcopy(self.d)
        bad_track['schema_version']='1.1'
        bad_track['meta'].pop('track')
        self.assertRaises(ValueError,migrate,bad_track)
        bad_corr=deepcopy(self.d)
        bad_corr['schema_version']='1.1'
        bad_corr['corrections']=[{'reason':'obj'}]
        self.assertRaises(ValueError,migrate,bad_corr)

    def test_migrate_preserves_graded_revealed_history_and_notes(self):
        self.d['schema_version']='1.1'
        for k in ['interaction_mode','strategy','feedback_mode','sprint_level']:
            self.d['meta'].pop(k)
        self.a.update(
            status='submitted',
            original_answer='原答1',
            hint_level=4,
            answer_revealed=True,
            score=0,
            max_score=1,
            grading_basis='simulated_rubric',
            submitted_at='2026-10-01T01:00:00Z',
        )
        retry=dict(
            self.a,
            id='a_r2',
            round=2,
            status='retested',
            original_answer='原答2',
            hint_level=0,
            answer_revealed=False,
            score=1,
            max_score=1,
            submitted_at='2026-10-02T01:00:00Z',
        )
        self.d['attempts'].append(retry)
        self.d['corrections']=['人工备注：复核待确认']
        self.t.update(mastery='developing',evidence_attempt_ids=['a_r2'])
        before=deepcopy(self.d)

        migrated=migrate(self.d)
        self.assertEqual(self.d,before)
        self.assertEqual(migrated['schema_version'],'1.2')
        self.assertEqual(migrated['attempts'],before['attempts'])
        self.assertEqual(migrated['legacy_notes'],['人工备注：复核待确认'])
        self.assertEqual(migrated['corrections'],[])
        self.assertEqual(migrated['topics'][0]['mastery'],'developing')
        self.assertIsNone(migrated['quiz']['state'])
        self.assertRaises(ValueError,migrate,migrated)
