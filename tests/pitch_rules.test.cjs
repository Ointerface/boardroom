// Run against a local Firestore emulator, never production. Instructions in
// docs/pitch-accounts.md. Requires official firebase + @firebase/rules-unit-testing.
const {test, before, after} = require('node:test');
const {readFileSync} = require('node:fs');
const {initializeTestEnvironment, assertSucceeds, assertFails} = require('@firebase/rules-unit-testing');
const {doc, collection, getDoc, getDocs, query, limit, setDoc, updateDoc, writeBatch,
  serverTimestamp, increment, deleteDoc} = require('firebase/firestore');
let env;
const projectId='demo-pitch-rules-test';
const now=Math.floor(Date.now()/1000);
const claims=(email,verified=true,provider='google.com')=>({
  email,email_verified:verified,auth_time:now,firebase:{sign_in_provider:provider,identities:{}}
});
const account=(db,uid)=>doc(db,'pitch_accounts',uid);
const profile=(db,uid)=>doc(db,'pitch_profiles',uid);
const metadata=(email,other={})=>({name:'Test',email,company:'',registeredAt:serverTimestamp(),
  lastLoginAt:now,assessmentCompleted:false,sessionsStarted:0,lastSessionAt:null,...other});
before(async()=>{env=await initializeTestEnvironment({projectId,firestore:{rules:readFileSync('firestore.pitch.rules','utf8')}});});
after(async()=>{if(env)await env.cleanup();});
test('verified UID isolation; only Google owner may read bounded metadata; private scores are owner-only',async()=>{
  const a=env.authenticatedContext('alice',claims('alice@example.test')).firestore();
  const b=env.authenticatedContext('bob',claims('bob@example.test')).firestore();
  const unverified=env.authenticatedContext('unverified',claims('unverified@example.test',false)).firestore();
  const anonymous=env.unauthenticatedContext().firestore();
  const admin=env.authenticatedContext('raj',claims('raj@ointerface.com')).firestore();
  const wrongProvider=env.authenticatedContext('other',claims('raj@ointerface.com',true,'password')).firestore();
  await assertFails(setDoc(account(unverified,'unverified'),metadata('unverified@example.test')));
  await assertFails(setDoc(account(a,'bob'),metadata('alice@example.test')));
  await assertFails(setDoc(account(a,'alice'),metadata('fake@example.test')));
  await assertFails(setDoc(account(a,'alice'),metadata('alice@example.test',{pitch:'private'})));
  await assertFails(setDoc(account(a,'alice'),metadata('alice@example.test',{sessionsStarted:99})));
  await assertSucceeds(setDoc(account(a,'alice'),metadata('alice@example.test')));
  await assertSucceeds(setDoc(account(b,'bob'),metadata('bob@example.test')));
  await assertSucceeds(getDoc(account(a,'alice')));
  await assertFails(getDoc(account(b,'alice')));
  await assertFails(getDoc(account(anonymous,'alice')));
  await assertFails(getDocs(query(collection(a,'pitch_accounts'),limit(50))));
  await assertSucceeds(getDocs(query(collection(admin,'pitch_accounts'),limit(50))));
  await assertFails(getDocs(query(collection(admin,'pitch_accounts'),limit(51))));
  await assertFails(getDocs(query(collection(wrongProvider,'pitch_accounts'),limit(50))));
  await assertFails(updateDoc(account(admin,'alice'),{company:'changed by admin'}));
  await assertFails(updateDoc(account(a,'alice'),{email:'fake@example.test'}));
  await assertFails(updateDoc(account(a,'alice'),{assessmentCompleted:true}));
  const totals={red:6,yellow:4,green:5,blue:5};
  await assertFails(setDoc(profile(a,'alice'),{scores:totals}));
  let batch=writeBatch(a);
  batch.set(profile(a,'alice'),{scores:totals});
  batch.update(account(a,'alice'),{assessmentCompleted:true});
  await assertSucceeds(batch.commit());
  await assertSucceeds(getDoc(profile(a,'alice')));
  await assertFails(getDoc(profile(admin,'alice')));
  await assertFails(getDoc(profile(b,'alice')));
  await assertFails(getDocs(query(collection(admin,'pitch_profiles'),limit(50))));
  await assertFails(setDoc(profile(a,'alice'),{scores:totals,answers:['private answer']}));
  await assertFails(setDoc(profile(a,'alice'),{scores:{...totals,red:200}}));
  await assertFails(updateDoc(account(a,'alice'),{sessionsStarted:99,lastSessionAt:serverTimestamp()}));
  await assertSucceeds(updateDoc(account(a,'alice'),{sessionsStarted:increment(1),lastSessionAt:serverTimestamp()}));
  await assertFails(updateDoc(account(a,'alice'),{sessionsStarted:increment(1),lastSessionAt:serverTimestamp()}));
  await assertFails(updateDoc(account(a,'alice'),{sessionsStarted:0,lastSessionAt:null}));
  await assertFails(deleteDoc(profile(a,'alice')));
  await assertFails(deleteDoc(account(a,'alice')));
  batch=writeBatch(a);batch.delete(profile(a,'alice'));batch.update(account(a,'alice'),{assessmentCompleted:false});
  await assertSucceeds(batch.commit());
  batch=writeBatch(a);batch.delete(profile(a,'alice'));batch.delete(account(a,'alice'));
  await assertSucceeds(batch.commit());
  await assertFails(setDoc(doc(a,'anything_else','doc'),{data:'no'}));
});
