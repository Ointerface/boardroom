// Paste this into the ratings Google Sheet (Extensions, Apps Script), then
// deploy it as a web app and put its link in Render as RATINGS_SHEET_URL.
// The link stays in Render only. Ratings go to the first tab; beta feedback
// goes to a "Feedback" tab and beta access requests to a "Beta requests" tab,
// both made by the script the first time.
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
function doPost(e){
  var lock=LockService.getScriptLock(); lock.waitLock(10000);
  try{
    var d=JSON.parse(e.postData.contents);
    var ss=SpreadsheetApp.getActiveSpreadsheet();
    var when=new Date(d.t*1000);
    if(d.kind==='beta_request'){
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
