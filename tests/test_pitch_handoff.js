'use strict';
// Run locally: node --test tests/test_pitch_handoff.js
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const vm=require('node:vm');
const html=readFileSync('web/templates/pitch.html','utf8');
const script=html.match(/<script id="pitch-handoff">([\s\S]*?)<\/script>/)[1];
function execute(hash, initial='', failReplace=false) {
  const input={value:initial};
  let cleared=false, replaced=null, pending=null, navigated=null;
  const location={hash,pathname:'/try',search:'?mode=pitch',replace(url){navigated=url;}};
  const history={replaceState(state,title,url){assert.equal(state,null);if(failReplace)throw Error('blocked');replaced=url;location.hash='';cleared=true;}};
  const document={
    addEventListener(event,fn,{once}){assert.equal(event,'DOMContentLoaded');assert.equal(once,true);assert.equal(cleared,true);pending=fn;},
    getElementById(id){assert.equal(id,'pitch');return input;}
  };
  vm.runInNewContext(script,{location,history,document,encodeURIComponent,decodeURIComponent});
  if(pending)pending();
  return {input:input.value,cleared,replaced,navigated};
}
test('valid Unicode/special text is filled as literal text and fragment removed before DOM',()=>{
  const text='We build AI & XR. <script>alert(1)</script> 😀';
  const result=execute('#pitch='+encodeURIComponent(text));
  assert.equal(result.input,text);
  assert.equal(result.replaced,'/try?mode=pitch');
  assert.equal(result.cleared,true);
});
test('blank, malformed, over-limit, duplicate/unknown fragments are scrubbed without filling',()=>{
  for(const hash of ['#pitch=', '#pitch=%', '#pitch=hello&pitch=other','#q=hello','#pitch='+encodeURIComponent('a'.repeat(1401)),'#pitch='+encodeURIComponent(' ').repeat(3)]){
    const result=execute(hash);
    assert.equal(result.input,'');
    assert.equal(result.cleared,true);
  }
  assert.equal(execute('').cleared,false);
});
test('existing typing not overwritten, reload empty, failed history replacement navigates to clean page',()=>{
  assert.equal(execute('#pitch=hello','Typed already').input,'Typed already');
  assert.equal(execute('').input,'');
  const failed=execute('#pitch=hello','',true);
  assert.equal(failed.input,'');assert.equal(failed.navigated,'/try?mode=pitch');
});
test('length boundary exactly 1400 accepted',()=>{
  const text='x'.repeat(1400);
  assert.equal(execute('#pitch='+encodeURIComponent(text)).input,text);
});

test('known safe guest upload anchor remains available for browser navigation',()=>{const result=execute('#pitch-upload');assert.equal(result.cleared,false);assert.equal(result.input,'');});
