# AI Pitch Coach verified accounts

Only the dedicated Firebase project `ointerface-pitch-coach` is used. Do not deploy rules to MyCocoz or other Firebase projects.

- Firebase Authentication: Google + email-link provider; authorized origins `https://boardroom.ointerface.com` and `https://pitchcoach.ointerface.com`. The free plan's email delivery quota is enforced by Firebase. No email sending through this application.
- Render requires no long-lived database credential. Each account API strictly verifies the Firebase ID token signature, audience, issuer, email-verification status and latest Firebase account state, and uses that same ID token for Firestore REST requests. Rules enforce ownership and field restrictions regardless of which client submits requests.
- `pitch_accounts/{uid}`: verified email, display name/company (as provided), account registration and latest authenticated sign-in, saved-assessment flag, and advisory count of coaching sessions started. This is not a billing or audit counter because the verified user can submit rate-limited increment operations on their own record.
- `pitch_profiles/{uid}`: only explicitly saved four color totals. The authorized Google-admin account can read bounded metadata results but cannot read other users' profiles. No raw questions, pitch, document or AI transcript in either collection. Firebase Auth's own records are managed separately in the Firebase console.
- Delete the account and profile together through the account UI, followed by recent Firebase re-authentication/account deletion. Guests and legacy beta access remain separate.
- Pitch deck extraction is available to guests with an active trial session and CSRF token, and does not require a verified login. Rate/size/concurrency and isolated parsing limits remain enforced. Extracted text is shown for review before any AI request.
- Retain private data only while the user has an account; self-service assessment clear/account deletion. Pitch working data is held temporarily in memory for coaching; no raw conversation files or pitch-specific logs.

## Test rules and application before release

Use the official Firebase CLI, Firebase JS SDK and @firebase/rules-unit-testing. Run the rules emulator locally with a demo project ID (never production):

```sh
npm install --prefix /tmp/pitch-rules-test firebase-tools firebase @firebase/rules-unit-testing
NODE_PATH=/tmp/pitch-rules-test/node_modules /tmp/pitch-rules-test/node_modules/.bin/firebase \
  emulators:exec --project demo-pitch-rules-test --config firebase.pitch.json --only firestore \
  'node --test tests/pitch_rules.test.cjs'
python -m pytest -q tests/test_pitch_accounts.py tests/test_pitch.py tests/test_pitch_extract.py
node --test tests/test_pitch_profile.js tests/test_pitch_handoff.js
```

Only after rules tests pass, publish using the explicit dedicated project:
```sh
firebase deploy --project ointerface-pitch-coach --config firebase.pitch.json --only firestore:rules
```

Then configure Render `PITCH_FIREBASE_WEB_CONFIG` with the public web config for the dedicated Firebase project and `PITCH_FIREBASE_RULES_READY=1`. Never set the ready flag until the correct rules are verified deployed. Remove that flag to disable verified account UI/API without disrupting guest coaching. No service-account key or billing upgrade is required.
