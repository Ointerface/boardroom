"""Account authorization/storage contract; no network or paid calls."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from web import demo, pitch_accounts as accounts


@pytest.fixture
def config(monkeypatch):
    monkeypatch.setenv("PITCH_FIREBASE_WEB_CONFIG", json.dumps({
        "projectId": accounts.PROJECT, "authDomain": accounts.PROJECT + ".firebaseapp.com",
        "apiKey": "fake-web-key", "appId": "fake-app", "notPublic": "test"
    }))
    monkeypatch.setenv("PITCH_FIREBASE_RULES_READY", "1")
    monkeypatch.setenv("PITCH_FIREBASE_ADMIN_EMAIL", "raj@ointerface.com")
    monkeypatch.setenv("PUBLIC_TRIAL_ENABLED", "1")
    monkeypatch.setenv("BOARDROOM_PASSWORD", "legacy")
    demo.app.config.update(TESTING=True, SESSION_COOKIE_SECURE=False)


def identity(**overrides):
    return {"uid": "real_uid_1", "email": "user@example.net", "name": "Test User",
            "provider": "google.com", "_token": "test-id-token", "authTime": 20, **overrides}


def claims(**overrides):
    return {"sub": "real_uid_1", "email": "user@example.net", "email_verified": True,
            "iss": f"https://securetoken.google.com/{accounts.PROJECT}", "auth_time": 20,
            "firebase": {"sign_in_provider": "google.com"}, **overrides}


def lookup(**overrides):
    return Mock(status_code=200, json=lambda: {"users": [{
        "localId": "real_uid_1", "email": "user@example.net", "emailVerified": True,
        "validSince": "19", "displayName": "Test User", "createdAt": "1798588800000",
        "lastLoginAt": "1798588800000", **overrides
    }]})


def test_feature_disabled_without_matching_project(config, monkeypatch):
    assert accounts.public_config()["projectId"] == accounts.PROJECT
    assert "notPublic" not in accounts.public_config()
    monkeypatch.setenv("PITCH_FIREBASE_RULES_READY", "0")
    assert accounts.public_config() is None
    client = demo.app.test_client()
    assert "pitch-account-config" not in client.get("/try?mode=pitch").get_data(as_text=True)


def test_real_verified_identity_lookup_not_by_email(config, monkeypatch):
    check = Mock(return_value=claims())
    request = Mock(return_value=lookup())
    monkeypatch.setattr(accounts.id_token, "verify_firebase_token", check)
    monkeypatch.setattr(accounts.requests, "post", request)
    result = accounts.verify("Bearer test-id-token")
    assert result["uid"] == "real_uid_1"
    assert check.call_args.kwargs["audience"] == accounts.PROJECT
    assert request.call_args.kwargs["json"] == {"idToken":"test-id-token"}
    assert not accounts.is_admin(result)


@pytest.mark.parametrize("overrides", [
    {"email_verified": False}, {"iss": "https://securetoken.google.com/mycocoz"},
    {"sub": "bad/path"}, {"firebase": {"sign_in_provider": "anonymous"}},
])
def test_invalid_claim_rejected_before_account_lookup(config, monkeypatch, overrides):
    monkeypatch.setattr(accounts.id_token, "verify_firebase_token", Mock(return_value=claims(**overrides)))
    monkeypatch.setattr(accounts.requests, "post", lambda *a,**k: pytest.fail("invalid claims reached lookup"))
    with pytest.raises(accounts.AccountError) as exc:
        accounts.verify("Bearer invalid")
    assert exc.value.status == 401


@pytest.mark.parametrize("overrides", [{"disabled": True}, {"validSince": "21"}, {"emailVerified": False}, {"localId": " অন্য"}])
def test_revoked_or_mismatched_identity(config, monkeypatch, overrides):
    monkeypatch.setattr(accounts.id_token, "verify_firebase_token", Mock(return_value=claims()))
    monkeypatch.setattr(accounts.requests, "post", Mock(return_value=lookup(**overrides)))
    with pytest.raises(accounts.AccountError) as exc:
        accounts.verify("Bearer invalid")
    assert exc.value.status == 401


def test_admin_requires_verified_google_owner(config):
    assert accounts.is_admin(identity(email="raj@ointerface.com"))
    assert not accounts.is_admin(identity(email="raj@ointerface.com", provider="password"))
    assert not accounts.is_admin(identity(email="other@ointerface.com"))


def test_register_and_save_never_accept_private_content(monkeypatch):
    current={"fields":{"email":{"stringValue":"user@example.net"},"name":{"stringValue":"Test User"},
                      "lastLoginAt":{"integerValue":"20"},"sessionsStarted":{"integerValue":"9"}},
             "updateTime":"example"}
    monkeypatch.setattr(accounts,"_read",lambda i,collection=accounts.COLLECTION:current if collection==accounts.COLLECTION else None)
    commit=Mock(return_value=True)
    monkeypatch.setattr(accounts,"_commit",commit)
    accounts.register(identity())
    assert commit.call_count==0
    for invalid in [{"pitch":"secret"}, {"answers":["red"]}, {"attachment":"secret"},
                    {"scores":{"red":True,"blue":1,"green":1,"yellow":17}}]:
        with pytest.raises(accounts.AccountError): accounts.save_profile(identity(),invalid)
    totals={"red":5,"blue":5,"green":5,"yellow":5}
    accounts.save_profile(identity(),{"scores":totals,"company":"Example"})
    writes=commit.call_args.args[1]
    assert writes[0]["update"]["name"].endswith("/pitch_profiles/real_uid_1")
    assert set(writes[0]["update"]["fields"])=={"scores"}
    assert set(writes[1]["update"]["fields"])=={"company","assessmentCompleted"}
    accounts.clear_profile(identity())
    assert commit.call_args.args[1][0]["delete"].endswith("/pitch_profiles/real_uid_1")
    assert commit.call_args.args[1][1]["update"]["fields"]=={"assessmentCompleted":{"booleanValue":False}}


def test_counts_only_start_and_deny_nonadmin_listing(config, monkeypatch):
    monkeypatch.setattr(accounts,"register",lambda i: {})
    http=Mock(return_value=Mock(status_code=200,json=lambda:[{"document":{"name":"projects/example/databases/(default)/documents/pitch_accounts/real_uid_1","fields":{
        "email":{"stringValue":"user@example.net"},"scores":{"mapValue":{"fields":{"red":{"integerValue":"20"}}}}
    }}}]))
    monkeypatch.setattr(accounts,"_http",http)
    accounts.record_start(identity())
    write=http.call_args.kwargs["json"]["writes"][0]
    assert write["transform"]["fieldTransforms"][0]["fieldPath"] == "sessionsStarted"
    with pytest.raises(accounts.AccountError): accounts.list_accounts(identity())
    result=accounts.list_accounts(identity(email="raj@ointerface.com"))
    assert result["accounts"] == [{"email":"user@example.net"}]
    assert http.call_args.kwargs["json"]["structuredQuery"]["limit"]==50
    assert all(f["fieldPath"]!="scores" for f in http.call_args.kwargs["json"]["structuredQuery"]["select"]["fields"])


def test_database_requests_use_user_token_not_project_credentials(monkeypatch):
    call=Mock(return_value=Mock(status_code=200))
    monkeypatch.setattr(accounts.requests,"request",call)
    accounts._http(identity(),"GET",accounts._doc("real_uid_1"))
    assert call.call_args.kwargs["headers"]=={"Authorization":"Bearer test-id-token"}


def test_http_auth_csrf_and_guest_no_legacy_unlock(config, monkeypatch):
    client=demo.app.test_client()
    html=client.get("/try?mode=pitch").get_data(as_text=True)
    assert "Continue with Google" in html
    assert "PITCH_FIREBASE_SERVICE_ACCOUNT" not in html
    assert client.get("/api/pitch/account").status_code == 401
    def verify(token):
        if token!="Bearer verified": raise accounts.AccountError("invalid",401)
        return identity()
    monkeypatch.setattr(accounts,"verify",verify)
    monkeypatch.setattr(accounts,"register",lambda i:{"email":i["email"]})
    save=Mock(return_value={"assessmentCompleted":True})
    monkeypatch.setattr(accounts,"save_profile",save)
    headers={"Authorization":"Bearer verified","Origin":"https://pitchcoach.ointerface.com"}
    r=client.get("/api/pitch/account",headers=headers)
    assert r.status_code==200 and not r.json["admin"]
    assert r.headers["Cache-Control"] == "no-store"
    assert client.get("/?mode=business",headers=headers).status_code==302
    assert client.get("/admin",headers=headers).status_code==302
    assert client.get("/api/pitch/account/admin",headers=headers).status_code==403
    assert client.put("/api/pitch/account/profile",headers=headers,json={"scores":{}}).status_code==403
    with client.session_transaction() as s: csrf=s["csrf"]
    headers["X-Pitch-CSRF"]=csrf
    assert client.put("/api/pitch/account/profile",headers=dict(headers,Origin="https://evil.example"),json={}).status_code==403
    assert client.put("/api/pitch/account/profile",headers=headers,json={"scores":{}}).status_code==200
    assert save.call_count==1


def test_guest_coaching_count_only_with_valid_verified_token(config, monkeypatch, tmp_path):
    client=demo.app.test_client();client.get("/try?mode=pitch")
    monkeypatch.setenv("DATA_DIR",str(tmp_path))
    monkeypatch.setenv("BOARDROOM_SETTINGS",json.dumps({"rounds":2,"free_seats":3}))
    monkeypatch.setenv("OPENAI_API_KEY","fake")
    monkeypatch.setattr(demo.threading,"Thread",lambda *a,**k:SimpleNamespace(start=lambda:None))
    monkeypatch.setattr(demo.public_trial,"reserve_with_reason",lambda *a:demo.public_trial.Reservation(True))
    monkeypatch.setattr(accounts,"verify",lambda _:identity())
    count=Mock()
    monkeypatch.setattr(accounts,"record_start",count)
    demo._sessions.clear();demo._rate_limits.clear()
    p={"mode":"pitch","pitch":{"text":"Hello, I build useful tools.","audience":"investor","style":"all"}}
    assert client.post("/api/start",json=p).status_code==200
    assert count.call_count==0
    assert client.post("/api/start",json=p,headers={"Authorization":"Bearer verified"}).status_code==200
    assert count.call_count==1
    count.side_effect=accounts.AccountError("metadata temporary failure",503)
    # Optional account metadata may not block an already eligible guest coach.
    assert client.post("/api/start",json=p,headers={"Authorization":"Bearer verified"}).status_code==200
    assert count.call_count==2
    demo._sessions.clear();demo._rate_limits.clear()

def test_account_controls_follow_coaching_and_header_has_no_sign_in(config):
    page = demo.app.test_client().get("/try?mode=pitch").get_data(as_text=True)
    header = page.split("<header>",1)[1].split("</header>",1)[0]
    assert "My Account" not in header and "Beta Access" not in header and "/login" not in header
    assert page.index('id="coach-picker"') < page.index('id="pitch-form"') < page.index('id="coaching"') < page.index('id="pitch-account-details"')
    assert "Already have an assessment? Sign in" in page and "Legacy beta access" in page
    assert "tailor your pitch to your audience while keeping it authentic to you" in page
    admin = demo.app.test_client().get("/pitch-admin").get_data(as_text=True)
    assert "Administrator Sign-In" in admin and "Continue with Google" in admin
