// Paste this into the ratings Google Sheet (Extensions, Apps Script), then
// deploy it as a web app and put its link in Render as RATINGS_SHEET_URL.
// The link stays in Render only. Ratings go to the first tab; beta feedback
// goes to a "Feedback" tab, beta access requests to a "Beta requests" tab, and
// personal codes with their free question counts to a "Codes" tab. The script
// makes each tab the first time. The app reads a code's count back (doGet) after
// a restart; the lookup needs the code and returns only its count.
function safe(s){s=String(s==null?'':s);return /^[=+\-@]/.test(s)?"'"+s:s;}
function upsert(sh, idCol, id, row){
  var last=sh.getLastRow();
  if(last>1){
    var ids=sh.getRange(2,idCol,last-1,1).getValues();
    for(var i=ids.length-1;i>=0;i--){
      if(String(ids[i][0])===String(id)){sh.getRange(i+2,1,1,row.length).setValues([row]);return;}
    }
  }
  sh.appendRow(row);
}
function codesSheet(ss){
  var sh=ss.getSheetByName('Codes');
  if(!sh){sh=ss.insertSheet('Codes');sh.appendRow(['Code','Name','Email','Company','Questions used','First seen','Last used']);}
  return sh;
}
function findRow(sh, code){
  var last=sh.getLastRow();
  if(last<2) return 0;
  var ids=sh.getRange(2,1,last-1,1).getValues();
  for(var i=0;i<ids.length;i++){ if(String(ids[i][0])===String(code)) return i+2; }
  return 0;
}
function doGet(e){
  var code=String((e&&e.parameter&&e.parameter.code)||'');
  var out={exists:false,used:0};
  if(/^[A-Z0-9]{6}-[A-Z0-9]{4}$/.test(code)){
    var sh=codesSheet(SpreadsheetApp.getActiveSpreadsheet());
    var r=findRow(sh,code);
    if(r){out.exists=true;out.used=Number(sh.getRange(r,5).getValue())||0;}
  }
  return ContentService.createTextOutput(JSON.stringify(out)).setMimeType(ContentService.MimeType.JSON);
}
function doPost(e){
  var lock=LockService.getScriptLock(); lock.waitLock(10000);
  try{
    var d=JSON.parse(e.postData.contents);
    var ss=SpreadsheetApp.getActiveSpreadsheet();
    var when=new Date(d.t*1000);
    if(d.kind==='code'||d.kind==='code_use'){
      var cs=codesSheet(ss);
      var r=findRow(cs,d.code);
      if(d.kind==='code'){
        if(!r){cs.appendRow([safe(d.code),safe(d.name),safe(d.email),safe(d.company),Number(d.used)||0,when,'']);}
      } else if(r){
        cs.getRange(r,5,1,1).setValue(Number(d.used)||0);cs.getRange(r,7,1,1).setValue(when);
      } else {
        cs.appendRow([safe(d.code),'','','',Number(d.used)||0,when,when]);
      }
    } else if(d.kind==='beta_request'){
      var br=ss.getSheetByName('Beta requests');
      if(!br){br=ss.insertSheet('Beta requests');br.appendRow(['When','Name','Email','Company','Request id']);}
      br.appendRow([when,safe(d.name),safe(d.email),safe(d.company),safe(d.rid)]);
    } else if(d.kind==='feedback'){
      var sh=ss.getSheetByName('Feedback');
      if(!sh){sh=ss.insertSheet('Feedback');sh.appendRow(['When','Stars','Anything confusing','Would use it','Would send to','Name and business','Free call','Email','Side','Meeting id']);}
      upsert(sh,10,d.sid,[when,d.stars||'',safe(d.confusing),safe(d.would_use),safe(d.send_to),safe(d.name_business),safe(d.wants_call),safe(d.email),safe(d.track),safe(d.sid)]);
    } else {
      upsert(ss.getSheets()[0],5,d.sid,[when,Number(d.stars),safe(d.comment),safe(d.track),safe(d.sid)]);
    }
    return ContentService.createTextOutput('ok');
  } finally { lock.releaseLock(); }
}
