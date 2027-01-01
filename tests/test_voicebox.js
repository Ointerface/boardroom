'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const vm=require('node:vm');
const source=readFileSync('web/templates/_voicebox.html','utf8').split('<script>')[1].split('</script>')[0];

function boot(mode='ok'){
  const timers=new Map(), requests=[], docEvents={};
  let seq=0, focuses=0;
  function node(tag='SPAN'){
    const n={tagName:tag.toUpperCase(),dataset:{},style:{},children:[],events:{},hidden:false,value:'',textContent:'',maxLength:1400,attrs:{},_matches:{},
      classList:{toggle(){}},appendChild(x){x.parentNode=this;this.children.push(x);return x;},insertBefore(x){return this.appendChild(x);},
      setAttribute(k,v){this.attrs[k]=v;},focus(){focuses++},setSelectionRange(){},
      addEventListener(k,fn){(this.events[k]||=[]).push(fn)},dispatchEvent(e){(this.events[e.type]||[]).forEach(fn=>fn(e))},
      querySelector(k){return this._matches[k]??=node()},querySelectorAll(k){return k.includes(' i')?Array.from({length:32},()=>node('i')):[];},
      contains(x){return x===this||this.children.some(c=>c.contains(x));}};
    return n;
  }
  const wrapParent=node(), field=node('textarea'), hint=node('p');
  wrapParent.appendChild(field);field.value='  My original draft  ';
  class SR{
    constructor(){if(mode==='constructor')throw Error('No recognition service');requests.push(this);}
    start(){if(mode==='start')throw Error('No speech service');}
    abort(){this.aborted=true;this.onend?.();}
    result(transcript){const result=[{transcript}];result.isFinal=true;this.onresult({results:[result]});}
  }
  const document={readyState:'complete',querySelectorAll:()=>[field],createElement:node,getElementById:()=>hint,
    addEventListener(k,fn){docEvents[k]=fn;}};
  const window={SpeechRecognition:mode==='unsupported'?undefined:SR};
  const setTimer=fn=>{const id=++seq;timers.set(id,fn);return id;};
  vm.runInNewContext(source,{document,window,navigator:{language:'en-US'},getComputedStyle:()=>({}),MutationObserver:class{observe(){}},
    Event:class{constructor(type){this.type=type;}},setInterval:setTimer,setTimeout:setTimer,clearInterval:id=>timers.delete(id),Date,Math});
  const wrap=wrapParent.children.find(n=>n.className?.includes('vb-wrap')),btn=wrap?.children.find(n=>n.className==='vb-mic'),note=wrapParent.children.find(n=>n.className==='vb-note');
  const bar=wrap?.children.find(n=>n.className==='vb-rec');
  return {field,hint,window,wrap,btn,note,bar,requests,docEvents,focuses:()=>focuses,timers,fire:(n,name='click')=>n.dispatchEvent({type:name,preventDefault(){}})};
}
test('permission and network failures are actionable and never erase existing typed draft',()=>{
  for(const error of ['not-allowed','service-not-allowed','audio-capture','network','no-speech']){
    const a=boot();a.fire(a.btn);a.requests[0].onerror({error});
    assert.equal(a.field.value,'  My original draft  ');
    assert.match(a.note.textContent,/keyboard.*Safari/);
    assert.equal(a.note.hidden,false);
    assert.equal(a.bar.hidden,true);
    assert.equal(a.requests[0].aborted,true);
  }
});
test('constructor/start failure and unsupported browser retain typing and show dictation fallback',()=>{
  for(const mode of ['constructor','start']){
    const a=boot(mode);a.fire(a.btn);
    assert.equal(a.field.value,'  My original draft  ');
    assert.equal(a.bar.hidden,true);
    assert.match(a.note.textContent,/keyboard/);
  }
  const a=boot('unsupported');assert.equal(a.btn,undefined);assert.match(a.hint.textContent,/keyboard/);assert.equal(a.field.value,'  My original draft  ');
});
test('typing during browser speech cannot be overwritten by later results',()=>{
  const a=boot();a.fire(a.btn);const rec=a.requests[0];rec.result('spoken words');
  assert.match(a.field.value,/spoken words/);
  a.field.value='Typed replacement';a.fire(a.field,'input');
  rec.result('late unrelated speech');
  assert.equal(a.field.value,'Typed replacement');
  assert.equal(rec.aborted,true);
  assert.equal(a.bar.hidden,true);
});
test('tapping outside saves actual transcript without forcing mobile keyboard focus',()=>{
  const a=boot();a.fire(a.btn);const rec=a.requests[0];rec.result('spoken words');
  a.docEvents.pointerdown({target:{}});
  assert.match(a.field.value,/spoken words/);
  assert.equal(a.focuses(),0);
  assert.equal(a.bar.hidden,true);
});
test('cancel removes speech but preserves exact prior draft',()=>{
  const a=boot();a.fire(a.btn);a.requests[0].result('spoken words');
  a.fire(a.bar.querySelector('.vb-x'));
  assert.equal(a.field.value,'  My original draft  ');
});
