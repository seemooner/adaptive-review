const fs=require('node:fs'),assert=require('node:assert/strict'),vm=require('node:vm');
const html=fs.readFileSync('adaptive-review/assets/ui/quiz-group.html','utf8');
const js=html.split('<script>').pop().split('</script>')[0];
new vm.Script(js);
const check=vm.runInNewContext(js.match(/const DATA=.*;/)[0]+
  'const items=DATA.items,formal=true,key=i=>"q"+i;'+js.slice(js.indexOf('function validateSheet'),js.indexOf('// end validation'))+';validateSheet');
const answers={q0:['A']},receipt={id:'a',at:'2026-12-23T00:00:00Z'};
const draft={round:1,answers,state:'draft',receipt:null,history:[]};
check(draft);
const submitted={...draft,state:'pending',receipt,history:[{round:1,receipt,answers}]};
check(submitted);
check({...draft,round:2,history:submitted.history});
for(const bad of [{q0:['A','B']},{q0:['A','A']},{q00:['A']},{q0:['Z']},[]])
  assert.throws(()=>check({...draft,answers:bad}));
assert.throws(()=>check({...submitted,answers:{}}));
assert.throws(()=>check({...draft,round:2,history:[]}));
