/* Firebase Auth is loaded only when server-side account storage is configured. */
import {initializeApp} from "https://www.gstatic.com/firebasejs/13.5.1/firebase-app.js";
import {getAuth, setPersistence, browserSessionPersistence, GoogleAuthProvider, signInWithPopup, signOut,
  onAuthStateChanged, sendSignInLinkToEmail, isSignInWithEmailLink, signInWithEmailLink, deleteUser}
  from "https://www.gstatic.com/firebasejs/13.5.1/firebase-auth.js";
const $ = id => document.getElementById(id);
const config = JSON.parse($("pitch-account-config").textContent);
const auth = getAuth(initializeApp(config.firebase));
const status = text => {$("pitch-account-status").textContent = text;};
const emailKey = "pitch_coach_sign_in_email";
const adminPage = !!$("pitch-admin-results");
const allowedOrigins = new Set(["https://boardroom.ointerface.com", "https://pitchcoach.ointerface.com"]);
let account = null, admin = false, generation = 0;
const owned = () => Boolean(auth.currentUser && account);
const safeError = (error, fallback) => {
  if(error?.code==="auth/too-many-requests" || error?.code==="auth/quota-exceeded") return "Email links are temporarily limited. Continue with Google or try again tomorrow.";
  if(error?.code==="auth/popup-blocked") return "Allow the sign-in popup or use an email link.";
  if(error?.code==="auth/requires-recent-login") return "For your security, sign out and sign in again before deleting your account.";
  if(error?.code==="auth/invalid-action-code") return "This sign-in link has expired or been used. Request another one.";
  return error?.safeMessage || fallback;
};
async function request(path, method="GET", body) {
  if(!auth.currentUser) throw {safeMessage:"Sign in first."};
  const token = await auth.currentUser.getIdToken();
  const headers = {"Authorization":"Bearer "+token,"X-Pitch-CSRF":config.csrf};
  let input={method,headers,cache:"no-store"};
  if(body!==undefined) {headers["Content-Type"]="application/json";input.body=JSON.stringify(body);}
  const response=await fetch(path,input);
  const data=await response.json();
  if(!response.ok) throw {safeMessage:data.error||"Account access is temporarily unavailable."};
  return data;
}
window.pitchAccount = {
  isSignedIn:owned,
  token:async()=>owned()?auth.currentUser.getIdToken():null,
  async saveScores(scores) {
    const data=await request("/api/pitch/account/profile","PUT",{scores});
    account=data.account;
    return account;
  },
  async clearScores() {
    const data=await request("/api/pitch/account/profile","DELETE");
    account=data.account;
    return account;
  },
  savedScores:()=>account?.scores||null,
};
function notify() {
  document.dispatchEvent(new CustomEvent("pitch-account-changed",{detail:{signedIn:owned(),hasSaved:!!account?.scores}}));
}
function render() {
  $("pitch-account-signed").hidden=!owned();
  $("pitch-account-signin").hidden=owned();
  $("pitch-admin-link").hidden=!admin||adminPage;
  if(owned()) {
    $("pitch-account-who").textContent="Signed in as "+account.email;
    $("pitch-account-name").value=account.name||"";
    $("pitch-account-company").value=account.company||"";
  } else {
    $("pitch-account-who").textContent="";
    $("pitch-account-name").value="";
    $("pitch-account-company").value="";
  }
  if(adminPage && !admin) {
    $("pitch-admin-results").hidden=true;
    $("pitch-admin-rows").replaceChildren();
  }
  notify();
}
async function connect(user) {
  const run=++generation;
  account=null;admin=false;render();
  if(!user) return;
  try {
    const data=await request("/api/pitch/account");
    if(run!==generation || auth.currentUser?.uid!==user.uid) return;
    account=data.account;admin=Boolean(data.admin);
    render();status("Signed in securely.");
    if(adminPage) {
      if(admin)await loadAdmin();
      else status("This verified account is not authorized for the admin dashboard.");
    }
  } catch(error) {
    if(run===generation)status(safeError(error,"Account service is temporarily unavailable. You can still coach as a guest."));
  }
}
$("pitch-google").onclick=async()=>{
  status("Opening Google sign-in…");
  try{await signInWithPopup(auth,new GoogleAuthProvider());}
  catch(error){status(safeError(error,"Google sign-in did not finish. Try again or use an email link."));}
};
$("pitch-email-toggle").onclick=()=>{$("pitch-email-form").hidden=!$("pitch-email-form").hidden;};
$("pitch-email-send").onclick=async()=>{
  const email=$("pitch-account-email").value.trim();
  if(!email || !$("pitch-account-email").checkValidity()){status("Enter a valid email address.");return;}
  if(!allowedOrigins.has(location.origin)){status("Use the official Pitch Coach website.");return;}
  try{
    $("pitch-email-send").disabled=true;
    await sendSignInLinkToEmail(auth,email,{url:location.origin+(adminPage?"/pitch-admin":"/try?mode=pitch"),handleCodeInApp:true});
    try{sessionStorage.setItem(emailKey,email);}catch{}
    status("Check your inbox for a secure sign-in link. You can continue coaching as a guest.");
  } catch(error){status(safeError(error,"The sign-in link could not be sent. Try Google or try again later."));}
  finally{$("pitch-email-send").disabled=false;}
};
async function finishLink(email) {
  if(!email){status("Confirm your email address first.");return;}
  try{
    await signInWithEmailLink(auth,email,location.href);
    try{sessionStorage.removeItem(emailKey);}catch{}
    // Strip one-time credentials from the address bar and browser history.
    history.replaceState(null,"",location.pathname+(adminPage?"":"?mode=pitch"));
    $("pitch-link-finish").hidden=true;
  }catch(error){status(safeError(error,"The link could not be verified. Check your email or request another one."));}
}
$("pitch-link-complete").onclick=()=>finishLink($("pitch-link-email").value.trim());
$("pitch-account-logout").onclick=async()=>{
  await signOut(auth);status("Signed out. Any guest assessment stays on this browser.");
};
$("pitch-account-details-save").onclick=async()=>{
  try{const data=await request("/api/pitch/account/profile","PUT",{
    name:$("pitch-account-name").value,company:$("pitch-account-company").value});
    account=data.account;render();status("Account details saved.");
  }catch(error){status(safeError(error,"Couldn't save your details."));}
};
$("pitch-account-delete").onclick=async()=>{
  if(!owned() || !window.confirm("Permanently delete your Pitch Coach account and saved assessment? You can still coach as a guest."))return;
  // Require recent identity proof before initiating any deletion.
  const user=auth.currentUser;
  const result=await user.getIdTokenResult(true);
  if(Date.now()-new Date(result.authTime).getTime()>5*60*1000){
    status("Please sign out and sign in again, then delete your account.");return;
  }
  try{
    await request("/api/pitch/account","DELETE");
    await deleteUser(user);
    account=null;admin=false;render();status("Your account data has been deleted.");
  }catch(error){status(safeError(error,"Account deletion did not fully finish. Please try again."));}
};
let pageTokens=[""], nextToken="";
async function loadAdmin() {
  if(!admin || !owned() || !adminPage) return;
  const g=generation;
  try{
    const data=await request("/api/pitch/account/admin?page="+encodeURIComponent(pageTokens.at(-1)));
    if(g!==generation || !admin)return;
    $("pitch-admin-rows").replaceChildren();
    for(const row of data.accounts){
      const tr=document.createElement("tr");
      for(const value of [row.name,row.email,row.company,row.registeredAt,row.lastLoginAt,row.assessmentCompleted?"Yes":"No",row.sessionsStarted]){
        const td=document.createElement("td");td.textContent=value??"—";tr.append(td);
      }
      $("pitch-admin-rows").append(tr);
    }
    nextToken=data.nextPageToken;
    $("pitch-admin-prev").hidden=pageTokens.length===1;
    $("pitch-admin-next").hidden=!nextToken;
    $("pitch-admin-results").hidden=false;
  }catch(error){status(safeError(error,"Unable to load account records."));}
}
if(adminPage){
  $("pitch-admin-prev").onclick=()=>{if(pageTokens.length>1){pageTokens.pop();loadAdmin();}};
  $("pitch-admin-next").onclick=()=>{if(nextToken){pageTokens.push(nextToken);loadAdmin();}};
}
try {
  await setPersistence(auth,browserSessionPersistence);
  onAuthStateChanged(auth,connect);
  if(isSignInWithEmailLink(auth,location.href)){
    if($("pitch-account-details"))$("pitch-account-details").open=true;
    $("pitch-link-finish").hidden=false;
    try{$("pitch-link-email").value=sessionStorage.getItem(emailKey)||"";}catch{}
    status("Confirm your email to finish signing in.");
  }
}catch(error){status("Account sign-in is temporarily unavailable. You can still use guest coaching.");}
