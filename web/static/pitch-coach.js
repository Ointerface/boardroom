'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const config = JSON.parse($('pitch-config').textContent);
  const colors = ['red', 'yellow', 'green', 'blue'];
  let selected = {};
  for (const c of colors) {
    const select = $('coach-'+c);
    select.onchange=()=>{$('coach-brief-'+c).textContent=config.coaches[c][select.value][1];};
  }
  const examples={investor:'e.g., a hardware investor looking for early customer traction',customer:'e.g., a buyer who needs lower costs and faster setup',distributor:'e.g., a distributor looking for margin and reliable supply',partner:'e.g., a partner looking for complementary products',other:'e.g., their priorities, challenges or decision criteria'};
  if($('audience'))$('audience').onchange=()=>{if($('audience-context'))$('audience-context').placeholder=examples[$('audience').value]||examples.other;};
  const coachName = c => config.coaches[c][selected[c] || $('coach-'+c).value][0];
  let idx = 0, answers = [], scores = null, source = null, sessionId = null, busy = false, used = config.used;
  const profileKey = 'pitch_coach_profile_v1:' + config.profileScope;
  const transferKey = 'pitch_coach_profile_transfer_v1';
  let stored = null;
  let accountProfile = false, wasSignedIn = false;
  function validScores(value) {
    return value && Object.keys(value).length===4 && colors.every(c=>Number.isInteger(value[c]) && value[c]>=0 && value[c]<=20) && colors.reduce((sum,c)=>sum+value[c],0)===20;
  }
  function decode(raw) {
    try { const record=JSON.parse(raw); return record && record.version===1 && validScores(record.scores) ? record.scores : null; }
    catch { return null; }
  }
  function saveProfile(value) {
    if((typeof window !== "undefined" ? window.pitchAccount : null)?.isSignedIn()) return false; // account style is opt-in, never leaked into guest storage
    try {
      if(!value) localStorage.removeItem(profileKey);
      else localStorage.setItem(profileKey,JSON.stringify({version:1,scores:value}));
      return true;
    } catch { return false; }
  }
  try { stored=decode(localStorage.getItem(profileKey)); } catch {}
  let isSaved=!!stored;
  // An explicit access request or sign-in from the result can preserve the
  // result in this tab only. Never move it to another account automatically.
  try {
    const raw=sessionStorage.getItem(transferKey);
    const transfer=JSON.parse(raw);
    if(config.profileScope!=='guest' && raw) {
      sessionStorage.removeItem(transferKey);
      if(!stored && transfer.version===1 && transfer.expires>Date.now() && validScores(transfer.scores)) {
        stored=transfer.scores; isSaved=saveProfile(stored);
      }
    }
  } catch {}
  scores=stored;
  for(const id of ['request-profile-access','signin-profile']) {
    if($(id)) $(id).addEventListener('click',()=>{
      if(scores) {
        try { sessionStorage.setItem(transferKey,JSON.stringify({version:1,scores,expires:Date.now()+15*60*1000})); } catch {}
      }
    });
  }
  function show(id) {
    for (const section of ['quiz','pitch-form','coaching']) $(section).hidden = id !== section;
    if($('pitch-intro'))$('pitch-intro').hidden=id!=='pitch-form';

  }
  function question() {
    show('quiz');
    $('progress-label').textContent = `Question ${idx+1} of 20`;
    $('progress').value = idx;
    $('question').textContent = config.questions[idx].title;
    $('choices').replaceChildren();
    for (const choice of config.questions[idx].choices) {
      const b = document.createElement('button');
      b.type='button'; b.textContent=choice.label;
      b.setAttribute('aria-pressed',String(answers[idx]===choice.color));
      b.onclick=()=>{
        answers[idx]=choice.color;
        if(idx===19) {
          scores = Object.fromEntries(colors.map(c=>[c,answers.filter(a=>a===c).length]));
          answers=[]; accountProfile=false;
          if(!(typeof window !== "undefined" ? window.pitchAccount : null)?.isSignedIn())stored=scores;
          isSaved=saveProfile(scores); prepare();
          $('profile-heading')?.focus({preventScroll:false});
        } else { idx++; question(); }
      };
      $('choices').append(b);
    }
    $('question').focus({preventScroll:false});
  }
  function quiz() { idx=0; answers=[]; if($('advanced-options'))$('advanced-options').open=true; question(); }
  function prepare() {
    show('pitch-form');
    $('profile-card').hidden = !scores;
    if($('personalization-state'))$('personalization-state').textContent=scores?' · Your saved style is active':'';
    if(scores) {
      $('saved-status').textContent=accountProfile?'Saved in your verified account. You can clear or retake it anytime.':isSaved?'Saved on this device. Retake the assessment or change your style anytime.':'Your result is available for this visit. Browser storage is unavailable.';
      $('profile').replaceChildren();
      const max = Math.max(...Object.values(scores));
      const best=colors.filter(c=>scores[c]===max).map(c=>config.colors[c][0]);
      $('profile-desc').textContent = 'You most often chose '+(best.length===4?'all four equally':best.join(' and '))+'. This reflects your current preferences, which may change by situation.';
      for(const c of colors) {
        const item=document.createElement('div'); item.className=c;
        const text=document.createElement('strong'); text.textContent=`${c[0].toUpperCase()+c.slice(1)} · ${config.colors[c][0]}: ${scores[c]*5}%`;
        text.style.color='var(--color)';
        const bar=document.createElement('div'); bar.className='bar'; const fill=document.createElement('span'); fill.style.width=(scores[c]*5)+'%'; bar.append(fill); item.append(text,bar); $('profile').append(item);
      }
    }
    $('assessment-option').hidden=!!scores;
    $('restore-profile').hidden=!!scores||!stored||!!(typeof window !== "undefined" ? window.pitchAccount : null)?.isSignedIn();
    const signed=!!(typeof window !== "undefined" ? window.pitchAccount : null)?.isSignedIn();
    if(config.accountEnabled) {
      $('remove-profile').textContent=signed?'Stop Using This Assessment':'Clear Saved Assessment';
    }
    refreshAccountActions();
  }
  function refreshAccountActions() {
    if(!config.accountEnabled)return;
    const signed=!!window.pitchAccount?.isSignedIn();
    for(const id of ['save-account-profile','save-result-profile']) if($(id)) $(id).hidden=!scores||accountProfile;
    if($('save-footer-profile'))$('save-footer-profile').hidden=!signed||!scores||accountProfile;
    if($('clear-account-profile'))$('clear-account-profile').hidden=!signed||!window.pitchAccount.savedScores();
    if($('load-account-profile'))$('load-account-profile').hidden=!signed||!window.pitchAccount.savedScores()||!!scores;
    if($('pitch-account-summary'))$('pitch-account-summary').textContent=signed?'Manage your saved assessment':'Already have an assessment? Sign in';
  }
  function promptAccount() {
    const details=$('pitch-account-details');
    if(details)details.open=true;
    const target=$('pitch-google');
    if(target){target.scrollIntoView?.({block:'center',behavior:'smooth'});target.focus({preventScroll:true});}
  }
  function skip(){answers=[]; scores=null;accountProfile=false;prepare();}
  function clearProfile(){
    answers=[]; scores=null; accountProfile=false;
    if(!(typeof window !== "undefined" ? window.pitchAccount : null)?.isSignedIn())stored=null;
    isSaved=false; saveProfile(null);
    try{sessionStorage.removeItem(transferKey);}catch{}
    prepare();
  }
  $('retake').onclick=quiz;
  $('take-assessment').onclick=quiz;
  $('skip-quiz').onclick=skip;
  $('remove-profile').onclick=clearProfile;
  $('skip-profile').onclick=skip;
  $('restore-profile').onclick=()=>{scores=stored;prepare();};
  if(config.accountEnabled && $('save-account-profile')) {
    const accountStatus=message=>{
      for(const id of ['saved-status','result-save-status','pitch-account-status'])if($(id))$(id).textContent=message;
    };
    const saveAssessment=async()=>{
      if(!scores||accountProfile)return;
      if(!window.pitchAccount?.isSignedIn()){promptAccount();return;}
      try{
        await window.pitchAccount.saveScores(scores);accountProfile=true;
        if($('coaching').hidden&&$('quiz').hidden)prepare();
        else refreshAccountActions();
        accountStatus('Assessment saved securely to your account.');
      }catch(e){accountStatus(e.safeMessage||'Could not save your assessment. Please try again.');}
    };
    for(const id of ['save-account-profile','save-result-profile','save-footer-profile'])if($(id))$(id).onclick=saveAssessment;
    $('load-account-profile').onclick=()=>{
      const value=window.pitchAccount.savedScores();
      if(validScores(value)){scores=value;accountProfile=true;prepare();}
    };
    $('clear-account-profile').onclick=async()=>{
      if(!window.confirm('Clear the assessment saved in your account?'))return;
      try{await window.pitchAccount.clearScores();accountProfile=false;scores=null;prepare();}
      catch(e){accountStatus(e.safeMessage||'Could not clear your assessment. Please try again.');}
    };
    document.addEventListener('pitch-account-changed',event=>{
      const signed=event.detail.signedIn;
      // A different account never inherits a previous account's result.
      if(!signed && wasSignedIn){scores=stored;accountProfile=false;isSaved=!!stored;answers=[];}
      wasSignedIn=signed;
      // Preserve initial guest result for explicit opt-in, not automatic saving.
      if(!$('coaching').hidden || !$('quiz').hidden){refreshAccountActions();return;}
      prepare();
    });
  }
  $('back-question').onclick=()=>{ if(idx>0){idx--;question();}else prepare(); };
  function count() {
    if(used!==null) return used;
    try{return Number(localStorage.getItem('boardroom_questions_used'))||0;}catch{return 0;}
  }
  function consume() { if(used!==null) used++; else try{localStorage.setItem('boardroom_questions_used',String(count()+1));}catch{} }
  function formError(s,limit=false) {$('form-error').textContent=s;$('form-error').hidden=false;if($('trial-help'))$('trial-help').hidden=!limit;}
  let afterId=-1, streamFailures=0, refinementsLeft=5, refining=false, challengeOpen=false;
  function finish(message) {
    if(source)source.close(); source=null; busy=false;
    $('pitch-wait').hidden=true;
    $('status').textContent=message; $('stop').hidden=true; $('edit-pitch').hidden=false; $('start').disabled=false;
    setRefinementButtons($('report').hidden || refinementsLeft<=0);
    $('submit-challenge').disabled=refinementsLeft<=0;
    if(challengeOpen)$('status').textContent='Your coaches have one challenge for you. Answer or skip.';
    
  }
  async function copy(text,button) {
    try {await navigator.clipboard.writeText(text);button.textContent='Copied';}
    catch {const t=document.createElement('textarea');t.value=text;button.after(t);t.select();button.textContent='Select & copy';}
  }
  function report(data) {
    $('report').hidden=!!data.objection;challengeOpen=!!data.objection;
    $('challenge-panel').hidden=!challengeOpen;
    $('result-title').textContent=challengeOpen?'Test your pitch':'Your improved pitch';
    if(challengeOpen){$('challenge-question').textContent=data.objection.question;$('challenge-quote').textContent=data.objection.quote;}
    $('improved-label').textContent='Improved pitch generated from your coaches’ feedback';
    $('strengths').replaceChildren();
    const strengths=data.strengths||[];
    for(const strength of strengths){const li=document.createElement('li');li.textContent=strength.point;const evidence=document.createElement('small');evidence.textContent='Coach feedback: “'+strength.quote+'”';li.append(evidence);$('strengths').append(li);}
    $('strengths-note').hidden=strengths.length===3;$('strengths-note').textContent=strengths.length?'The coaches identified fewer than three clearly supported strengths.':'The coaches did not provide a clearly supported strength summary.';
    $('improvement').textContent=data.improvement?.point||'No specific improvement could be reliably extracted; see the coaching tips below.';
    $('improvement-quote').hidden=!data.improvement;$('improvement-quote').textContent=data.improvement?'Coach feedback: “'+data.improvement.quote+'”':'';
    $('pitch-wait').hidden=true;
    // Keep the full, genuine discussion available under its disclosure.
    if($('advisor-details'))$('advisor-details').open=false;
    $('refined').textContent=data.pitch;$('copy-main').onclick=()=>copy(data.pitch,$('copy-main'));
    $('tips').replaceChildren();
    for(const tip of data.coaching){const li=document.createElement('li');li.textContent=tip;$('tips').append(li);}
    $('variants').replaceChildren();
    for(const c of colors){
      const card=document.createElement('div');card.className='variant '+c;
      if($('style').value===c)card.classList.add('selected-variant');
      const title=document.createElement('strong');title.textContent=c[0].toUpperCase()+c.slice(1)+' · '+coachName(c);
      const p=document.createElement('p');p.textContent=data.versions[c];const b=document.createElement('button');b.type='button';b.textContent='Copy';b.onclick=()=>copy(data.versions[c],b);card.append(title,p,b);$('variants').append(card);
    }
    $('next-step').textContent=data.next_step;refreshAccountActions();
  }
  function events(ev) {
    const c=colors[ev.seat ?? (ev.metadata||{}).seat];
    if(ev.type==='thinking') {
      $('status').textContent='Advisors are reviewing your pitch…';
      if(c){$('advisor-'+c).dataset.state='thinking';$('advisor-status-'+c).textContent=(ev.agent||'Coach')+' is thinking'+(ev.round>1?' · round '+ev.round:'')+'…';}
    } else if(ev.type==='message') {
      const m=ev.metadata||ev.meta||{};const color=colors[m.seat];if(color){
        const content=ev.content||ev.message||'';const p=$('advisor-text-'+color);
        if(content){p.textContent=(p.textContent?p.textContent+'\n\n':'')+content;}
        $('advisor-'+color).dataset.state='answered';
        $('advisor-status-'+color).textContent=(ev.sender||'Coach')+' responded'+(m.round>1?' · round '+m.round:'');
      }
    } else if(ev.type==='coach_error') {
      if(c){$('advisor-'+c).dataset.state='error';$('advisor-status-'+c).textContent=(ev.agent||'Coach')+' is unavailable · other coaches continue';}
    } else if(ev.type==='summary_thinking'||ev.type==='summary_retry') $('status').textContent='Writing your improved pitch from the available coach feedback…';
    else if(ev.type==='summary')report(ev.data);
    else if(ev.type==='summary_error') { $('result-title').textContent='Coach feedback';if($('advisor-details'))$('advisor-details').open=true;finish(ev.message); }
    else if(ev.type==='error'){if($('report').hidden&&$('advisor-details'))$('advisor-details').open=true;finish(ev.message||'Something went wrong. Please try again.');}
    else if(ev.type==='done'){if($('report').hidden&&!challengeOpen&&$('advisor-details'))$('advisor-details').open=true;finish($('report').hidden?'The discussion ended.':'Your pitch is ready. Refine it or practice it out loud!');}
  }
  function connectStream() {
    const stream = new EventSource('/api/stream/'+encodeURIComponent(sessionId)+'?after='+afterId);
    source=stream;
    stream.onmessage=event=>{
      if(source!==stream)return;
      streamFailures=0;
      const id=event.lastEventId===''||event.lastEventId==null?null:Number(event.lastEventId);
      if(id!==null && id<=afterId)return;
      if(id!==null)afterId=id;
      try{events(JSON.parse(event.data));}catch{finish('The coaching response could not be displayed. Your original pitch is still available.');}
    };
    stream.onerror=()=>{
      if(source!==stream)return;
      streamFailures++;
      if(streamFailures>=5){finish('Connection interrupted. Your existing feedback is still available; you can edit the original pitch.');return;}
      $('status').textContent='Connection interrupted. Reconnecting to your coaches…';
      // EventSource reconnects automatically using Last-Event-ID. Never replay
      // a paid request or restart the debate to recover the stream.
      if(stream.readyState===2){finish('The coaching connection closed. Your existing feedback is still available.');}
    };
  }
  function setRefinementButtons(disabled) {
    for(const button of $('refinement-actions').querySelectorAll?.('button')||[])button.disabled=disabled;
    $('apply-custom').disabled=disabled;
    if($('refine-booking'))$('refine-booking').hidden=refinementsLeft>0;
  }
  function revealPitch() {
    if(refining)return;
    if(typeof window.vbStop==='function')window.vbStop();
    challengeOpen=false;$('challenge-panel').hidden=true;$('report').hidden=false;$('result-title').textContent='Your improved pitch';$('status').textContent='Your pitch is ready. Refine it or practice it out loud!';
    setRefinementButtons(busy||refinementsLeft<=0);$('result-title').focus({preventScroll:false});
  }
  $('skip-challenge').onclick=revealPitch;
  $('submit-challenge').onclick=()=>refine('challenge');
  async function refine(choice) {
    const challenge=choice==='challenge';
    if(refining||refinementsLeft<=0||busy||!sessionId||(challenge?!challengeOpen:$('report').hidden))return;
    if(typeof window.vbStop==='function')window.vbStop();
    const custom=challenge?$('challenge-answer').value.trim():choice==='custom'?$('refine-custom-text').value.trim():'';
    if(challenge&&(!custom||custom.length>300)){$('challenge-status').textContent='Enter an answer of 1–300 characters, or skip.';return;}
    if(choice==='custom'&&(!custom||custom.length>300)){$('refine-status').textContent='Enter a custom request (1–300 characters).';return;}
    refining=true;setRefinementButtons(true);const status=challenge?$('challenge-status'):$('refine-status');status.textContent='Refining your pitch…';$('submit-challenge').disabled=true;$('skip-challenge').disabled=true;
    const sid=sessionId;
    try {
      const response=await fetch('/api/pitch/refine/'+encodeURIComponent(sid),{
        method:'POST',headers:{'Content-Type':'application/json','X-Pitch-CSRF':config.uploadCsrf},body:JSON.stringify({choice,custom})
      });
      const data=await response.json();
      if(sessionId!==sid)return;
      if(Number.isInteger(data.remaining))refinementsLeft=Math.max(0,data.remaining);
      if(!response.ok)throw Error(data.error||'Refinement unavailable. Your improved pitch is unchanged.');
      if(challenge){$('refined').textContent=data.pitch;$('improved-label').textContent='Improved pitch incorporating your challenge answer';$('copy-main').onclick=()=>copy(data.pitch,$('copy-main'));refining=false;revealPitch();$('refine-status').textContent='Your challenge answer is included. '+refinementsLeft+' refinements remaining.';return;}
      $('revised').textContent=data.pitch;$('revised-box').hidden=false;
      $('copy-revised').onclick=()=>copy(data.pitch,$('copy-revised'));
      $('refine-status').textContent='Refined version ready. Your original improved pitch is still shown above. '+refinementsLeft+' refinements remaining.';
    }catch(err){if(sessionId===sid)status.textContent=(err.message||'Refinement unavailable.')+(challenge?' You can skip to the original improved pitch.':'');}
    finally{if(sessionId===sid){refining=false;$('skip-challenge').disabled=false;$('submit-challenge').disabled=refinementsLeft<=0;setRefinementButtons(challengeOpen||refinementsLeft<=0);}}
  }
  $('refinement-actions').addEventListener('click',e=>{const b=e.target.closest?.('[data-refine]');if(b)refine(b.dataset.refine);});
  $('custom-refine-toggle').onclick=()=>{
    const field=$('custom-refine');field.hidden=!field.hidden;
    $('custom-refine-toggle').setAttribute('aria-expanded',String(!field.hidden));
    if(!field.hidden)$('refine-custom-text').focus();
  };
  $('apply-custom').onclick=()=>refine('custom');
  // Audio rehearsal is local-only: a single in-memory recording, object URL
  // revoked on repeat, leaving the result, or page exit. No network calls.
  let practiceRecorder=null, practiceStream=null, practiceUrl=null, practiceTimer=null, practiceGeneration=0;
  function practiceLabel(recording) {
    $('record-practice').setAttribute('aria-pressed',String(recording));
    $('record-label').textContent=recording?'Stop recording':'Record my pitch';
  }
  function stopTracks() { if(practiceStream){practiceStream.getTracks().forEach(t=>t.stop());practiceStream=null;} }
  function clearPractice() {
    practiceGeneration++;
    if(practiceTimer){clearTimeout(practiceTimer);practiceTimer=null;}
    if(practiceRecorder&&practiceRecorder.state!=='inactive'){try{practiceRecorder.stop();}catch{}}
    practiceRecorder=null;stopTracks();
    const player=$('practice-audio');player.pause?.();player.removeAttribute?.('src');player.load?.();player.hidden=true;
    if(practiceUrl){URL.revokeObjectURL(practiceUrl);practiceUrl=null;}
    $('record-practice').disabled=false;practiceLabel(false);
  }
  $('record-practice').onclick=async()=>{
    if(practiceRecorder&&practiceRecorder.state==='recording'){practiceRecorder.stop();return;}
    clearPractice();
    if(!navigator.mediaDevices?.getUserMedia||typeof MediaRecorder==='undefined'){
      $('record-status').textContent='Microphone recording is not supported here. You can still practice the pitch aloud.';return;
    }
    if(typeof window.vbStop==='function')window.vbStop();
    const gen=practiceGeneration; $('record-practice').disabled=true;
    $('record-status').textContent='Allow microphone access to record your practice.';
    try{
      const mic=await navigator.mediaDevices.getUserMedia({audio:true});
      if(gen!==practiceGeneration){mic.getTracks().forEach(t=>t.stop());return;}
      practiceStream=mic;
      const mime=['audio/webm;codecs=opus','audio/webm','audio/mp4'].find(t=>MediaRecorder.isTypeSupported?.(t));
      const rec=mime?new MediaRecorder(mic,{mimeType:mime}):new MediaRecorder(mic);
      practiceRecorder=rec; const chunks=[];
      rec.ondataavailable=e=>{if(e.data?.size)chunks.push(e.data);};
      rec.onstop=()=>{
        if(gen!==practiceGeneration)return;
        if(practiceTimer){clearTimeout(practiceTimer);practiceTimer=null;}
        stopTracks();practiceRecorder=null;practiceLabel(false);$('record-practice').disabled=false;
        const blob=new Blob(chunks,{type:rec.mimeType||mime||'audio/webm'});
        if(!blob.size){$('record-status').textContent='No audio was captured. Try again.';return;}
        practiceUrl=URL.createObjectURL(blob);const player=$('practice-audio');player.src=practiceUrl;player.hidden=false;
        $('record-status').textContent='Listen to your recording, or record again to replace it.';
      };
      rec.onerror=()=>{if(gen===practiceGeneration){clearPractice();$('record-status').textContent='Recording failed. Check your microphone and try again.';}};
      rec.start();practiceLabel(true);$('record-practice').disabled=false;$('record-status').textContent='Recording locally… Tap Stop when finished.';
      practiceTimer=setTimeout(()=>{if(gen===practiceGeneration&&rec.state==='recording')rec.stop();},90000);
    }catch(err){if(gen===practiceGeneration){clearPractice();$('record-status').textContent='Could not access your microphone. Allow access in your browser settings, or practice aloud.';}}
  };
  $('practice-audio').addEventListener('error',()=>{if(practiceUrl&&!$('practice-audio').hidden)$('record-status').textContent='This browser could not play the recording. Try recording again or use another browser.';});
  window.addEventListener?.('pagehide',clearPractice);
  if(config.uploadCsrf && $('choose-pitch-file')) {
    const fileInput=$('pitch-file'), status=$('upload-status');
    let uploadGeneration=0;
    $('choose-pitch-file').onclick=()=>fileInput.click();
    $('clear-extracted').onclick=()=>{
      uploadGeneration++;fileInput.value='';$('extracted-text').value='';$('file-preview').hidden=true;status.hidden=true;
    };
    fileInput.onchange=async()=>{
      const file=fileInput.files && fileInput.files[0];
      if(!file)return;
      const generation=++uploadGeneration;
      $('file-preview').hidden=true;$('extracted-text').value='';
      status.hidden=false;status.textContent='Reading file text…';
      if(file.size>10*1024*1024 || !/\.(pdf|pptx)$/i.test(file.name)){status.textContent='Choose a PDF or PowerPoint .pptx up to 10 MB.';fileInput.value='';return;}
      const form=new FormData();form.append('csrf',config.uploadCsrf);form.append('file',file);
      try{
        const response=await fetch('/api/pitch/extract',{method:'POST',body:form});
        const data=await response.json();
        if(generation!==uploadGeneration)return;
        if(!response.ok)throw Error(data.error||'Could not read file.');
        $('extracted-text').value=data.text;
        $('extract-note').textContent=(data.clipped?'The file text was shortened. ':'')+'Review below or select the most relevant text. Your final pitch is limited to 1,400 characters and can be edited before you submit.';
        $('file-preview').hidden=false;status.textContent='Text extracted. Nothing has been sent to the AI coaches.';
      }catch(e){if(generation===uploadGeneration)status.textContent=e.message;}
      finally{if(generation===uploadGeneration)fileInput.value='';}
    };
    $('use-extracted').onclick=()=>{
      const field=$('extracted-text'), pitch=$('pitch');
      const text=(field.selectionEnd>field.selectionStart?field.value.slice(field.selectionStart,field.selectionEnd):field.value).trim();
      if(!text)return;
      // Never overwrite a typed or dictated pitch without a deliberate choice.
      if(pitch.value.trim()&&!window.confirm('Replace your current pitch with this extracted text?'))return;
      pitch.value=text.slice(0,1400);
      if(validationDraft!==null && pitch.value.trim()!==validationDraft)clearValidation();
      if(text.length>1400){status.hidden=false;status.textContent='The selected text was shortened to 1,400 characters. Edit it before coaching.';}
      pitch.focus();
    };
  }
  let validationDraft=null;
  function clearValidation() {
    validationDraft=null;$('validation-feedback').hidden=true;$('form-error').hidden=true;
    $('start').textContent='Start Pitch Challenge (Free) →';
  }
  function editValidationDraft() {
    const field=$('pitch');
    field.focus({preventScroll:true});
    field.scrollIntoView?.({block:'center',behavior:window.matchMedia?.('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'});
  }
  $('pitch').addEventListener('input',()=>{if(validationDraft!==null && $('pitch').value.trim()!==validationDraft)clearValidation();});
  $('start').onclick=()=>{
    if(validationDraft!==null && $('pitch').value.trim()===validationDraft){editValidationDraft();return;}
    return startPitch(false);
  };
  $('continue-anyway').onclick=()=>{
    if(validationDraft!==null && $('pitch').value.trim()===validationDraft)return startPitch(true);
  };
  async function startPitch(override) {
    if(busy)return;
    if(typeof window!=='undefined' && typeof window.vbStop==='function')window.vbStop();
    const text=$('pitch').value.trim();
    clearValidation();if($('trial-help'))$('trial-help').hidden=true;
    if(!text)return formError('Enter your elevator pitch first.');
    const audienceContext=($('audience-context')?.value||'').trim();
    if(audienceContext.length>200)return formError('Please keep optional audience details under 200 characters.');
    // Guest eligibility is always determined by the server ledger, not an old
    // browser flag or a prior unsuccessful response. Never block before asking.
    if(!config.publicGuest&&!config.unlimited&&config.free>0&&count()>=config.free)return formError('You have reached the free limit for this browser or access code.',true);
    if(busy)return;
    busy=true;$('start').disabled=true;
    selected=Object.fromEntries(colors.map(c=>[c,$('coach-'+c).value]));
    try {
      const token=await (typeof window !== "undefined" ? window.pitchAccount : null)?.token();
      const headers={'Content-Type':'application/json'};if(token)headers.Authorization='Bearer '+token;
      const response=await fetch('/api/start',{method:'POST',headers,body:JSON.stringify({mode:'pitch',pitch:{text,audience:$('audience').value,audience_context:audienceContext,style:$('style').value,scores,coaches:selected,validation_override:override}})});
      const data=await response.json();
      if(!response.ok){
        let message=data.error||'Unable to start.';
        if(data.limit&&data.retry_at){try{message+=' Available again: '+new Date(data.retry_at*1000).toLocaleString()+'.';}catch{}}
        formError(message,!!data.limit);
        if(response.status===422&&data.guidance){validationDraft=text;$('validation-guidance').textContent=data.guidance;$('validation-example').textContent=data.example||'';$('validation-feedback').hidden=false;$('start').textContent='Edit My Pitch';$('start').focus({preventScroll:true});}
        busy=false;$('start').disabled=false;return;
      }
      clearPractice();sessionId=data.session_id;consume();afterId=-1;streamFailures=0;refinementsLeft=5;refining=false;challengeOpen=false;$('challenge-panel').hidden=true;$('challenge-answer').value='';$('challenge-status').textContent='';$('submit-challenge').disabled=true;$('skip-challenge').disabled=false;
      $('revised-box').hidden=true;$('refine-status').textContent='';$('refine-custom-text').value='';$('custom-refine').hidden=true;$('custom-refine-toggle').setAttribute('aria-expanded','false');setRefinementButtons(true);
      show('coaching');$('result-title').textContent='Reviewing your pitch…';$('original-text').textContent=text;$('original-pitch').open=true;$('report').hidden=true;$('pitch-wait').hidden=false;if($('result-details'))$('result-details').open=false;if($('advisor-details'))$('advisor-details').open=true;$('stop').hidden=false;$('stop').disabled=false;$('edit-pitch').hidden=true;
      for(const c of colors){$('advisor-label-'+c).textContent=c[0].toUpperCase()+c.slice(1)+' · '+coachName(c);if($('advisor-'+c).dataset)$('advisor-'+c).dataset.state='waiting';$('advisor-status-'+c).textContent='Waiting to speak…';$('advisor-text-'+c).textContent='';}
      $('status').textContent='Connecting to your advisors…';
      connectStream();
      $('result-title').focus({preventScroll:false});
    } catch(e){formError(e.message);busy=false;$('start').disabled=false;}
  }
  $('stop').onclick=async()=>{try{await fetch('/api/stop/'+encodeURIComponent(sessionId),{method:'POST'});$('status').textContent='Stopping after the current advisor…';$('stop').disabled=true;}catch{$('status').textContent='Could not stop. Please try again.';} };
  $('edit-pitch').onclick=()=>{clearPractice();if(typeof window.vbStop==='function')window.vbStop();$('stop').disabled=false;sessionId=null;prepare();$('pitch').focus({preventScroll:false});};
  prepare();
})();
