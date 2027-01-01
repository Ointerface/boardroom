'use strict';
// Run locally: node --test tests/test_pitch_profile.js
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const vm=require('node:vm');
const script=readFileSync('web/static/pitch-coach.js','utf8');
const colors=['red','yellow','green','blue'];
const key='pitch_coach_profile_v1:guest';
const store=()=>{const values=new Map();return {getItem:k=>values.get(k)||null,setItem:(k,v)=>values.set(k,v),removeItem:k=>values.delete(k),values};};
function boot(storage=store(),scope='guest',ss=store(),upload=false,account=null,used=0,reply=null){
  const elements={};
  const node=()=>({hidden:false,value:'',children:[],style:{},classList:{toggle(){},add(){}},focus(){},setAttribute(){},replaceChildren(){this.children=[];},append(...children){this.children.push(...children);},addEventListener(event,fn){this[event]=fn;}});
  const get=id=>elements[id]??=(node());
  const config={accountEnabled:!!account,uploadCsrf:upload?'mock-csrf':'',profileScope:scope,publicGuest:scope==='guest',used,free:1,colors:Object.fromEntries(colors.map(c=>[c,[c,'description']])),coaches:Object.fromEntries(colors.map(c=>[c,{one:['One','role one'],two:['Two','role two']}]))};
  config.questions=Array.from({length:20},()=>({title:'Test',choices:colors.map(color=>({color,label:color}))}));
  for(const c of colors)get('coach-'+c).value='one';
  get('pitch-config').textContent=JSON.stringify(config);
  get('audience').value='investor';get('style').value='all';get('pitch').value='Test pitch';
  let sent;
  const listeners={};
  const document={getElementById:get,createElement:node,addEventListener:(event,fn)=>listeners[event]=fn};
  const context={document,localStorage:storage,sessionStorage:ss,Date,FormData:class{append(){}},window:{confirm:()=>true,pitchAccount:account},fetch:async(path,opts)=>{
    if(path==='/api/pitch/extract')return {ok:true,json:async()=>({text:'A sample extracted pitch',clipped:false})};
    sent=JSON.parse(opts.body);return reply||{ok:true,json:async()=>({session_id:'mock'})};
  },EventSource:function(){},navigator:{}};
  vm.runInNewContext(script,context);
  return {get,storage,ss,notify:(signedIn,hasSaved)=>listeners['pitch-account-changed']({detail:{signedIn,hasSaved}}),sent:()=>sent,complete:(choice=0)=>{get('take-assessment').onclick();for(let i=0;i<20;i++)get('choices').children[choice].onclick();}};
}
test('save only totals, reload and retake; skip does not delete, clear permanently removes',async()=>{
  const a=boot();a.complete();
  assert.deepEqual(JSON.parse(a.storage.getItem(key)),{version:1,scores:{red:20,yellow:0,green:0,blue:0}});
  const b=boot(a.storage);
  assert.equal(b.get('profile-card').hidden,false);
  assert.match(b.get('saved-status').textContent,/Saved on this device/);
  b.get('retake').onclick();for(let i=0;i<20;i++)b.get('choices').children[1].onclick();
  assert.equal(JSON.parse(a.storage.getItem(key)).scores.yellow,20);
  b.get('skip-profile').onclick();assert.equal(b.get('profile-card').hidden,true);
  b.get('coach-red').value='two';b.get('coach-red').onchange();
  assert.equal(b.get('coach-brief-red').textContent,'role two');
  await b.get('start').onclick();
  assert.equal(b.sent().pitch.scores,null);assert.equal(b.sent().pitch.coaches.red,'two');
  const c=boot(a.storage);c.get('remove-profile').onclick();
  assert.equal(c.storage.getItem(key),null);assert.equal(boot(a.storage).get('profile-card').hidden,true);
});
test('malformed and older versions ignored, user may skip or retake',()=>{
  for(const raw of ['{bad','{"version":0,"scores":{"red":20,"yellow":0,"blue":0,"green":0}}','{"version":1,"scores":{"red":99,"yellow":0,"blue":0,"green":0}}']){
    const s=store();s.setItem(key,raw);const a=boot(s);
    assert.equal(a.get('profile-card').hidden,true);a.get('take-assessment').onclick();a.get('skip-quiz').onclick();
    assert.equal(a.get('profile-card').hidden,true);
  }
});
test('account scopes isolated; explicit one-tab access handoff preserves result once',()=>{
  const local=store(),session=store();const a=boot(local,'guest',session);a.complete();
  assert.equal(boot(local,'account1',session).get('profile-card').hidden,true);
  a.get('request-profile-access').click();
  const b=boot(local,'account1',session);assert.equal(b.get('profile-card').hidden,false);
  assert.equal(boot(local,'account2',session).get('profile-card').hidden,true);
  assert.equal(boot(local,'account1',session).get('profile-card').hidden,false);
});

test('file preview does not submit or change pitch until user chooses extracted text',async()=>{
  const a=boot(store(),'guest',store(),true);
  a.get('pitch-file').files=[{size:120,name:'pitch.pptx'}];
  await a.get('pitch-file').onchange();
  assert.equal(a.get('pitch').value,'Test pitch');
  assert.equal(a.get('file-preview').hidden,false);
  assert.equal(a.get('extracted-text').value,'A sample extracted pitch');
  assert.equal(a.sent(),undefined);
  a.get('use-extracted').onclick();
  assert.equal(a.get('pitch').value,'A sample extracted pitch');
  a.get('pitch').value='My reviewed editable pitch';
  await a.get('start').onclick();
  assert.equal(a.sent().pitch.text,'My reviewed editable pitch');
  a.get('clear-extracted').onclick();
  assert.equal(a.get('extracted-text').value,'');
  assert.equal(a.get('file-preview').hidden,true);
});

test('verified profile saves only on explicit action; signing out clears account result', async()=>{
  const local=store();let signed=false,saved=null,calls=0;
  const account={isSignedIn:()=>signed,savedScores:()=>saved,token:async()=>signed?'verified':null,
    saveScores:async scores=>{calls++;saved=scores;return{scores};},clearScores:async()=>{saved=null;return{};}};
  const a=boot(local,'guest',store(),true,account);a.complete();
  assert.equal(a.get('save-account-profile').hidden,false);
  await a.get('save-account-profile').onclick();
  assert.equal(a.get('pitch-account-details').open,true);assert.equal(calls,0);
  assert.equal(calls,0);assert.equal(JSON.parse(local.getItem(key)).scores.red,20);
  signed=true;a.notify(true,false);
  assert.equal(a.get('save-account-profile').hidden,false);
  await a.get('save-account-profile').onclick();assert.equal(calls,1);
  a.get('retake').onclick();for(let i=0;i<20;i++)a.get('choices').children[1].onclick();
  assert.equal(JSON.parse(local.getItem(key)).scores.red,20);
  signed=false;a.notify(false,true);
  assert.match(a.get('profile-desc').textContent,/red/);
  signed=true;a.notify(true,true);a.get('skip-profile').onclick();
  a.get('load-account-profile').onclick();assert.match(a.get('saved-status').textContent,/verified account/);
  await a.get('clear-account-profile').onclick();assert.equal(saved,null);
  assert.equal(JSON.parse(local.getItem(key)).scores.red,20);
});

test('stale guest cookie does not stop the server request; reason shown without sign-in',async()=>{
  const a=boot(store(),'guest',store(),false,null,1,{ok:false,json:async()=>({error:'Your network has reached the limit of five free trials.',limit:true,retry_at:200000})});
  await a.get('start').onclick();assert.equal(a.sent().mode,'pitch');
  assert.match(a.get('form-error').textContent,/Your network has reached the limit of five free trials/);assert.equal(a.get('trial-help').hidden,false);
});

test('default first-use pitch asks for audience context without assessment or coach customization', async()=>{
  const a=boot();a.get('audience-context').value='An investor looking for early customer traction';
  await a.get('start').onclick();
  assert.equal(a.sent().pitch.audience_context,'An investor looking for early customer traction');
  assert.equal(a.sent().pitch.scores,null);assert.equal(a.sent().pitch.style,'all');
  for(const c of colors)assert.equal(a.sent().pitch.coaches[c],'one');
});
