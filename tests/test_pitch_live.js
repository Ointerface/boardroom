'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const vm=require('node:vm');
const source=readFileSync('web/static/pitch-coach.js','utf8');
function boot() {
  const colors=['red','yellow','green','blue'], els={}, listeners={}, requests=[], streams=[];
  const node=()=>({hidden:false,value:'',textContent:'',children:[],style:{},dataset:{},classList:{toggle(){},add(){}},focus(){this.focused=true;},scrollIntoView(){this.scrolled=true;},setAttribute(k,v){this[k]=v;},replaceChildren(){this.children=[];},append(...children){this.children.push(...children);},addEventListener(k,f){this[k]=f;},querySelectorAll(){return []},pause(){},removeAttribute(){},load(){}});
  const get=id=>els[id]??=node();
  const config={accountEnabled:false,uploadCsrf:'csrf',profileScope:'guest',publicGuest:true,used:0,free:1,colors:Object.fromEntries(colors.map(c=>[c,[c,'description']])),coaches:Object.fromEntries(colors.map(c=>[c,{one:['One','role']}]))};
  for(const c of colors)get('coach-'+c).value='one';
  get('pitch-config').textContent=JSON.stringify(config);get('pitch').value='We build inventory tools for local stores.';get('audience').value='customer';get('style').value='all';
  const store={getItem:()=>null,setItem(){},removeItem(){}};
  let denied=true, tracksStopped=0, blobUrls=0, revoked=0, lastRecorder=null;
  const mic={getTracks:()=>[{stop(){tracksStopped++;}}]};
  class Recorder {static isTypeSupported(){return true} constructor(){this.state='inactive';this.mimeType='audio/mp4';lastRecorder=this;}start(){this.state='recording';}stop(){this.state='inactive';this.ondataavailable?.({data:{size:7}});this.onstop?.();}}
  let invalid=true, remaining=5, refineFail=false;
  const window={confirm:()=>true,addEventListener(k,f){listeners[k]=f;}};
  const document={getElementById:get,createElement:node,addEventListener(k,f){listeners[k]=f;}};
  const context={document,window,localStorage:store,sessionStorage:store,Date,FormData:class{append(){}},
    fetch:async(path,opts)=>{
      requests.push([path,JSON.parse(opts.body)]);
      if(path.startsWith('/api/pitch/refine/'))return {ok:!refineFail,json:async()=>({pitch:'Refined words',error:refineFail?'Unavailable':undefined,remaining:--remaining})};
      if(invalid){invalid=false;return {ok:false,status:422,json:async()=>({error:'That sounds like a goal.',guidance:'Say what you do.',example:'We help [audience].'})};}
      return {ok:true,json:async()=>({session_id:'mock'})};
    },
    EventSource:function(path){this.path=path;this.close=()=>{this.closed=true;};streams.push(this);},
    navigator:{mediaDevices:{getUserMedia:async()=>{if(denied)throw Error('denied');return mic;}}},
    MediaRecorder:Recorder,Blob:class{constructor(chunks){this.size=chunks.length?7:0;}},
    URL:{createObjectURL(){blobUrls++;return 'blob:test';},revokeObjectURL(){revoked++;}},
    setTimeout:()=>1,clearTimeout(){},
  };
  vm.runInNewContext(source,context);
  return {get,requests,streams,failRefine:()=>{refineFail=true;},allow:()=>{denied=false;},counts:()=>({tracksStopped,blobUrls,revoked}),leave:()=>listeners.pagehide(),lastRecorder:()=>lastRecorder};
}
test('draft validation, genuine incoming coach cards, bounded iterative refinements and local rehearsal',async()=>{
  const a=boot(), draft=a.get('pitch').value;
  await a.get('start').onclick();
  assert.equal(a.get('pitch').value,draft);
  assert.equal(a.get('validation-feedback').hidden,false);
  assert.equal(a.streams.length,0);
  assert.equal(a.get('start').textContent,'Edit My Pitch');
  await a.get('start').onclick();
  assert.equal(a.requests.length,1);
  assert.equal(a.get('pitch').focused,true);
  assert.equal(a.get('pitch').scrolled,true);
  assert.equal(a.get('pitch').value,draft);
  const edited=draft+' Could we run a pilot?';a.get('pitch').value=edited;a.get('pitch').input();
  assert.equal(a.get('start').textContent,'Start Pitch Challenge (Free) →');
  await a.get('start').onclick();
  assert.equal(a.get('original-text').textContent,edited);
  assert.equal(a.requests[1][1].pitch.validation_override,false);
  assert.equal(a.get('pitch-wait').hidden,false);
  assert.equal(a.get('advisor-details').open,true);
  const stream=a.streams[0];
  const emit=(data,id)=>stream.onmessage({data:JSON.stringify(data),lastEventId:String(id)});
  emit({type:'thinking',seat:0,agent:'Real mock'},0);
  assert.match(a.get('advisor-status-red').textContent,/thinking/);
  emit({type:'message',sender:'Real mock',metadata:{seat:0,round:1},content:'Actual provider output'},1);
  emit({type:'message',sender:'Real mock',metadata:{seat:0,round:1},content:'Duplicate event ignored'},1);
  assert.equal(a.get('advisor-text-red').textContent,'Actual provider output');
  emit({type:'coach_error',seat:1,agent:'Unavailable'},2);
  assert.match(a.get('advisor-status-yellow').textContent,/unavailable/);
  emit({type:'summary',data:{pitch:'Improved words',coaching:['Tip'],versions:{red:'R',yellow:'Y',green:'G',blue:'B'},next_step:'Practice'}},3);
  emit({type:'done'},4);
  assert.equal(a.get('pitch-wait').hidden,true);
  assert.equal(a.get('refined').textContent,'Improved words');
  a.get('refine-custom-text').value='Use everyday words';
  await a.get('apply-custom').onclick();
  assert.equal(a.get('revised').textContent,'Refined words');
  assert.equal(a.get('refined').textContent,'Improved words');
  for(let i=0;i<5;i++)await a.get('apply-custom').onclick();
  assert.equal(a.requests.filter(r=>r[0].startsWith('/api/pitch/refine')).length,5);
  assert.equal(a.get('refine-booking').hidden,false);
  const requestCount=a.requests.length;
  await a.get('record-practice').onclick();
  assert.match(a.get('record-status').textContent,/Could not access/);
  a.allow();await a.get('record-practice').onclick();
  assert.equal(a.get('record-practice')['aria-pressed'],'true');
  await a.get('record-practice').onclick();
  assert.equal(a.get('practice-audio').hidden,false);
  assert.equal(a.counts().tracksStopped,1);
  await a.get('record-practice').onclick();
  assert.equal(a.counts().revoked,1);
  a.leave();
  assert.equal(a.counts().tracksStopped,2);
  assert.equal(a.requests.length,requestCount);
});

test('explicit continue anyway starts unchanged draft with advisory override',async()=>{
  const a=boot(),draft=a.get('pitch').value;
  await a.get('start').onclick();
  assert.equal(a.get('start').textContent,'Edit My Pitch');
  await a.get('continue-anyway').onclick();
  assert.equal(a.requests.length,2);
  assert.equal(a.requests[1][1].pitch.validation_override,true);
  assert.equal(a.requests[1][1].pitch.text,draft);
  assert.equal(a.get('original-text').textContent,draft);
});

async function challengeBoot(){
  const a=boot();
  await a.get('start').onclick();await a.get('continue-anyway').onclick();
  const stream=a.streams[0];
  stream.onmessage({data:JSON.stringify({type:'summary',data:{pitch:'Initial improved words',coaching:['Tip'],versions:{red:'R',yellow:'Y',green:'G',blue:'B'},next_step:'Practice',objection:{question:'What evidence do you have?',quote:'The audience will want evidence.'},strengths:[{point:'Clear offer',quote:'Your offer is clear.'}],improvement:{point:'Show evidence',quote:'The audience will want evidence.'}}}),lastEventId:'1'});
  stream.onmessage({data:JSON.stringify({type:'done'}),lastEventId:'2'});
  return a;
}
test('challenge can be skipped without another API request',async()=>{
  const a=await challengeBoot(),count=a.requests.length;
  assert.equal(a.get('challenge-panel').hidden,false);
  assert.equal(a.get('report').hidden,true);
  a.get('skip-challenge').onclick();
  assert.equal(a.get('report').hidden,false);
  assert.equal(a.get('refined').textContent,'Initial improved words');
  assert.equal(a.requests.length,count);
});
test('challenge answer consumes one refinement, retains original, and displays revised pitch',async()=>{
  const a=await challengeBoot();
  a.get('challenge-answer').value='We have pilot evidence.';
  await a.get('submit-challenge').onclick();
  assert.equal(a.get('report').hidden,false);
  assert.equal(a.get('refined').textContent,'Refined words');
  assert.equal(a.get('original-text').textContent,a.get('pitch').value);
  assert.equal(a.requests.at(-1)[1].choice,'challenge');
  a.get('refine-custom-text').value='Make it clear';
  for(let i=0;i<5;i++)await a.get('apply-custom').onclick();
  assert.equal(a.requests.filter(r=>r[0].startsWith('/api/pitch/refine/')).length,5);
});
test('failed answer allows skipping to untouched improved pitch',async()=>{
  const a=await challengeBoot();a.failRefine();
  a.get('challenge-answer').value='We have pilot evidence.';
  await a.get('submit-challenge').onclick();
  assert.equal(a.get('challenge-panel').hidden,false);
  assert.match(a.get('challenge-status').textContent,/skip/i);
  a.get('skip-challenge').onclick();
  assert.equal(a.get('refined').textContent,'Initial improved words');
  assert.equal(a.get('report').hidden,false);
});
