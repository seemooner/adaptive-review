const fs=require('node:fs'),assert=require('node:assert/strict'),vm=require('node:vm');

function loadPage(name){
  const html=fs.readFileSync(`adaptive-review/assets/ui/${name}.html`,'utf8');
  const js=html.split('<script>').pop().split('</script>')[0];
  new vm.Script(js,{filename:`${name}.html`});
  const data=vm.runInNewContext(js.match(/const DATA=.*;/)[0]+';DATA');
  const slice=js.slice(js.indexOf('function has('),js.indexOf('// end validation'));
  const check=vm.runInNewContext(
    js.match(/const DATA=.*;/)[0]+
    `const items=DATA.items,formal=['quiz-group','answer-sheet'].includes(DATA.kind),key=i=>"q"+i;`+
    slice+';validateSheet'
  );
  return {data,check};
}

const at='2026-12-23T00:00:00Z';
const receipt={id:'a',at};

// 1. quiz-group
{
  const {data,check}=loadPage('quiz-group');
  const answers={q0:['A'],q1:['A','C']};
  const draft={order:data.items.map((_,i)=>i),round:1,answers,state:'draft',receipt:null,history:[]};
  check(draft);
  assert.throws(()=>check({...draft,order:[...draft.order].reverse()}));
  const submitted={...draft,state:'pending',receipt,history:[{round:1,receipt,answers:{q1:['A','C'],q0:['A']}}]};
  check(submitted);
  check({...draft,round:2,history:submitted.history});
  check({...draft,fold:[0,7],star:[],filters:['全部','全部章节','全部题型']});
  for(const bad of [{q0:['A','B']},{q0:['A','A']},{q00:['A']},{q0:['Z']},[]])
    assert.throws(()=>check({...draft,answers:bad}));
  assert.throws(()=>check({...submitted,answers:{}}));
  assert.throws(()=>check({...draft,round:2,history:[]}));
  for(const bad of [[99],[0,0],'0'])
    assert.throws(()=>check({...draft,fold:bad}));
  for(const bad of [[99],[-1],'1'])
    assert.throws(()=>check({...draft,star:bad}));
  for(const bad of [['全部'],[1,'全部章节','全部题型']])
    assert.throws(()=>check({...draft,filters:bad}));
}

// 2. answer-sheet
{
  const {data,check}=loadPage('answer-sheet');
  const answers={q0:'R = h²S\n0.30 × 12 = 3.6 kg'};
  const draft={order:data.items.map((_,i)=>i),round:1,answers,state:'draft',receipt:null,history:[]};
  check(draft);
  check({...draft,state:'pending',receipt,history:[{round:1,receipt,answers}]});
  assert.throws(()=>check({...draft,answers:{q0:['A']}}));
  assert.throws(()=>check({...draft,state:'pending',receipt,history:[null]}));
}

// 3. question-bank
{
  const {data,check}=loadPage('question-bank');
  const okHist=[{i:0,id:data.items[0].id,answer:['C'],ok:true,at}];
  const base={answers:{},history:okHist,star:[0],fold:[],filters:['错题',data.items[0].chapter,'单选']};
  check(base);
  for(const bad of [
    [null],
    [{...okHist[0],answer:['A']}],
    [{i:99,id:'x',answer:['A'],ok:true,at}],
    [{i:0,id:'wrong',answer:['C'],ok:true,at}],
    [{i:0,id:data.items[0].id,answer:['Z'],ok:true,at}],
    [{i:0,id:data.items[0].id,answer:['A','C'],ok:true,at}],
    [{i:0,id:data.items[0].id,answer:['C'],ok:'yes',at}],
    [{i:0,id:data.items[0].id,answer:['C'],ok:true,at:'invalid'}],
  ]) assert.throws(()=>check({...base,history:bad}));
  for(const bad of [
    ['未知','全部章节','全部题型'],
    ['全部','不存在章节','全部题型'],
    ['全部','全部章节','简答'],
  ]) assert.throws(()=>check({...base,filters:bad}));
  assert.throws(()=>check({...base,star:[99]}));
}

// 4. flashcards
{
  const {data,check}=loadPage('flashcards');
  const base={answers:{},history:[{i:0,id:data.items[0].id,self:'稳固',at}],star:[],fold:[],filters:['全部','全部章节','全部题型']};
  check(base);
  for(const self of ['忘记','犹豫','稳固'])
    check({...base,history:[{i:0,id:data.items[0].id,self,at}]});
  for(const bad of [
    [null],
    [{i:0,id:data.items[0].id,self:'很好',at}],
    [{i:0,id:'wrong',self:'稳固',at}],
    [{i:0,id:data.items[0].id,self:'稳固',at:'bad'}],
  ]) assert.throws(()=>check({...base,history:bad}));
  assert.throws(()=>check({...base,answers:{q0:'x'}}));
}

// 5. dashboard
{
  const {data}=loadPage('dashboard');
  assert.ok(!data.rules.includes('按小问记录过程'));
  const html=fs.readFileSync('adaptive-review/assets/ui/dashboard.html','utf8');
  const js=html.split('<script>').pop().split('</script>')[0];
  const vp=vm.runInNewContext(js.slice(js.indexOf('function validateProgress('),js.indexOf('function validateSheet('))+';validateProgress');
  assert.throws(()=>vp({meta:{target_score_rate:0.8,completed_unit_ids:[]},quiz:'bad',quiz_history:[],attempts:[]}));
  assert.throws(()=>vp({meta:{target_score_rate:0.8,completed_unit_ids:[]},quiz:null,quiz_history:[null],attempts:[]}));
  const q13={id:'q1',points:2};
  const grade={score:1,max_score:2,eval_source:'deterministic',grading_status:'verified',grading_basis:'simulated_rubric'};
  const attempt={...grade,id:'a1',question_id:'q1',round:1,status:'submitted',answer_revealed:false,exposure_phase:'none'};
  const root={...grade,revision_id:'r1',attempt_id:'a1',supersedes:null,score:2,reason:'first',recorded_at:'2026-12-27T00:00:00Z'};
  const tail={...root,revision_id:'r2',supersedes:'r1',score:1};
  const base13={schema_version:'1.3',meta:{target_score_rate:0.8,completed_unit_ids:[]},quiz:{questions:[q13]},quiz_history:[],attempts:[attempt],grading_revisions:[tail,root]};
  vp(base13);
  for(const revisions of [
    [{...root,attempt_id:'missing'}],[{...root,score:3}],[root,{...tail,revision_id:'r1'}],
    [{...root,score:99,max_score:99}],[tail],[root],[root,tail,{...tail,revision_id:'fork'}],
    [root,{...tail,supersedes:'r2'}],[root,tail,{...tail,revision_id:'cycle1',supersedes:'cycle2'},{...tail,revision_id:'cycle2',supersedes:'cycle1'}],
    [root,{...tail,supersedes:null}],[root,{...tail,grading_status:'provisional'}],
    [{...root,eval_source:'model_single'},tail]
  ])assert.throws(()=>vp({...base13,grading_revisions:revisions}));
  for(const changes of [{answer_revealed:true},{eval_source:'model_single'},{grading_status:'bad'},{status:'pending'}])
    assert.throws(()=>vp({...base13,attempts:[{...attempt,...changes}],grading_revisions:[]}));
  assert.throws(()=>vp({...base13,attempts:[attempt,{...attempt,id:'a2',round:2}],grading_revisions:[root,{...tail,attempt_id:'a2'}]}));
  assert.throws(()=>vp({...base13,grading_revisions:'bad'}));
}

// 6. privacy reminder helper (position-only, no PII echo)
{
  const html=fs.readFileSync('adaptive-review/assets/ui/answer-sheet.html','utf8');
  const js=html.split('<script>').pop().split('</script>')[0];
  const helper=js.slice(js.indexOf('function scanExportPrivacy('),js.indexOf('// end helpers'));
  const pii='alice@example.com';
  const hits=vm.runInNewContext('const s={answers:{q0:'+JSON.stringify('联系 '+pii+' 13800138000')+'},history:[]};'+helper+';scanExportPrivacy()');
  assert.deepEqual(Array.from(hits),['第 1 题']);
  assert.ok(!hits.join(',').includes(pii));
}

// 7. no native confirm/alert dialogs across generated pages
for(const name of ['quiz-group','answer-sheet','question-bank','flashcards','dashboard']){
  const html=fs.readFileSync(`adaptive-review/assets/ui/${name}.html`,'utf8');
  const js=html.split('<script>').pop().split('</script>')[0];
  assert.ok(!/\b(?:window\.)?(?:confirm|alert)\s*\(/.test(js),`${name} must not call native confirm/alert`);
}

// 8. mobileText() serializer contract for quiz-group & answer-sheet
{
  const loadMobile=name=>{
    const html=fs.readFileSync(`adaptive-review/assets/ui/${name}.html`,'utf8');
    const js=html.split('<script>').pop().split('</script>')[0];
    const helper=js.slice(js.indexOf('function encField('),js.indexOf('// end helpers'));
    const dataDecl=js.match(/const DATA=.*;/)[0];
    return stateObj=>vm.runInNewContext(
      dataDecl+
      `const items=DATA.items,kind=DATA.kind,key=i=>'q'+i,s=${JSON.stringify(stateObj)},ans=i=>s.answers[key(i)];`+
      helper+';mobileText()'
    );
  };
  const qg=loadMobile('quiz-group');
  const draftTxt=qg({round:1,current:0,state:'draft',receipt:null,answers:{q0:['B'],q1:['A','C']},history:[]});
  assert.ok(draftTxt.startsWith('=== ADAPTIVE-REVIEW-BACKUP ===\n'));
  assert.ok(draftTxt.includes('format: adaptive-review-mobile-text-1.2\n'));
  assert.ok(draftTxt.includes('state: draft\n'));
  assert.ok(!draftTxt.includes('submission_id:'));
  assert.ok(draftTxt.includes('answer: A,C\n'));
  assert.ok(draftTxt.trimEnd().endsWith('=== END-PART 1/1 ==='));

  const r1Receipt={id:'rec-1',at:'2026-12-26T02:00:00Z'};
  const pendingTxt=qg({round:1,current:0,state:'pending',receipt:r1Receipt,answers:{q0:['B'],q1:['A','C']},history:[{round:1,receipt:r1Receipt,answers:{q0:['B'],q1:['A','C']}}]});
  assert.ok(pendingTxt.includes('state: pending\n'));
  assert.ok(pendingTxt.includes('submission_id: rec-1\n'));
  assert.ok(!pendingTxt.includes('[HISTORY round=1 ')); // current round must not duplicate into history

  const as=loadMobile('answer-sheet');
  const multiAns='R = h²S\n0.30 × 12 = 3.6 kg\n\n|核对行';
  const r2Txt=as({round:2,current:0,state:'draft',receipt:null,answers:{q0:'新答'},history:[{round:1,receipt:r1Receipt,answers:{q0:multiAns}}]});
  assert.ok(r2Txt.includes('round: 2\n'));
  assert.ok(r2Txt.includes('[HISTORY round=1 submission_id=rec-1 submitted_at=2026-12-26T02:00:00Z]'));
  assert.ok(r2Txt.includes('  | R = h²S\n  | 0.30 × 12 = 3.6 kg\n  |\n  | |核对行'));
}
