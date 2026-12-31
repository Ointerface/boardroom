"""Verified Pitch Coach accounts; no pitches, individual answers, or files in Firestore.

The API uses Firebase-issued ID tokens, not the old email-derived beta codes.
All database requests use the verified user's Firebase ID token so Firestore
Security Rules enforce per-UID access. No persistent service account key is used.
Only the exact verified Google admin may list account metadata, never profiles.
Session counts are advisory: a verified user can increment their own count.
"""
from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timezone
from urllib.parse import quote

import requests
from google.auth.transport.requests import Request
from google.auth.exceptions import GoogleAuthError, TransportError
from google.oauth2 import id_token

PROJECT = "ointerface-pitch-coach"
COLLECTION = "pitch_accounts"
PROFILES = "pitch_profiles"
COLORS = ("red", "yellow", "green", "blue")
ALLOWED_ORIGINS = {"https://boardroom.ointerface.com", "https://pitchcoach.ointerface.com"}
FIELDS = {"name", "email", "company", "registeredAt", "lastLoginAt",
          "assessmentCompleted", "sessionsStarted", "lastSessionAt"}
ADMIN_FIELDS = FIELDS - {"lastSessionAt"}


class AccountError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def public_config():
    """Remain dark until the exact rules have been validated and deployed."""
    try:
        config = json.loads(os.environ.get("PITCH_FIREBASE_WEB_CONFIG", ""))
        if (
            os.environ.get("PITCH_FIREBASE_RULES_READY") != "1"
            or config.get("projectId") != PROJECT
            or config.get("authDomain") != PROJECT + ".firebaseapp.com"
            or not all(config.get(f) for f in ("apiKey", "appId"))
        ):
            return None
        return {f: config[f] for f in ("apiKey", "authDomain", "projectId", "appId")}
    except (TypeError, ValueError, AttributeError, KeyError):
        return None


def _http(identity, method, url, **kwargs):
    try:
        return requests.request(method, url, timeout=8, headers={
            "Authorization": "Bearer " + identity["_token"]
        }, **kwargs)
    except (requests.RequestException, ValueError, KeyError):
        raise AccountError("Account storage is temporarily unavailable.", 503)


def _base():
    return f"https://firestore.googleapis.com/v1/projects/{PROJECT}/databases/(default)/documents"


def _doc(uid, collection=COLLECTION):
    return f"{_base()}/{collection}/{quote(uid, safe='')}"


def _resource(uid, collection=COLLECTION):
    return f"projects/{PROJECT}/databases/(default)/documents/{collection}/{uid}"


def _as_time(ms):
    try:
        return datetime.fromtimestamp(int(ms) / 1000, timezone.utc).isoformat()
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _text(value, limit):
    return value.strip()[:limit] if isinstance(value, str) else ""


def verify(authorization):
    """Return a trusted identity. Reject revoked/disabled, expired, foreign,
    unverified, and non-Google/non-email tokens. Lookup is by ID token, never email.
    """
    config = public_config()
    if not config:
        raise AccountError("Account sign-in is not available yet.", 503)
    if not isinstance(authorization, str) or not authorization.startswith("Bearer "):
        raise AccountError("Sign in to your verified account first.", 401)
    token = authorization[7:]
    if not token or len(token) > 12000:
        raise AccountError("Please sign in again.", 401)
    try:
        claims = id_token.verify_firebase_token(token, Request(), audience=PROJECT)
        uid = claims.get("sub")
        email = claims.get("email")
        provider = claims.get("firebase", {}).get("sign_in_provider")
        if (
            claims.get("iss") != f"https://securetoken.google.com/{PROJECT}"
            or not isinstance(uid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", uid)
            or not isinstance(email, str) or not email or len(email) > 320
            or claims.get("email_verified") is not True or provider not in ("google.com", "password")
            or type(claims.get("auth_time")) is not int or not 0 < claims["auth_time"] <= time.time()+30
        ):
            raise ValueError("identity")
        result = requests.post(
            "https://identitytoolkit.googleapis.com/v1/accounts:lookup",
            params={"key": config["apiKey"]}, json={"idToken": token}, timeout=8
        )
        if result.status_code != 200:
            raise ValueError("lookup")
        users = result.json().get("users", [])
        if len(users) != 1:
            raise ValueError("user")
        user = users[0]
        if (
            user.get("localId") != uid or user.get("email") != email
            or user.get("emailVerified") is not True or user.get("disabled")
            or int(claims.get("auth_time", 0)) < int(user.get("validSince", 0))
        ):
            raise ValueError("revoked")
        return {
            "uid": uid, "email": email, "name": _text(user.get("displayName"), 120),
            "provider": provider, "_token": token, "authTime": int(claims["auth_time"])
        }
    except (requests.RequestException, TransportError):
        raise AccountError("Sign-in verification is temporarily unavailable.", 503)
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, GoogleAuthError):
        raise AccountError("Your sign-in is unverified or expired. Please sign in again.", 401)


def is_admin(identity):
    # Deliberately not the old password or a supplied name/email. Only the
    # configured business owner using the verified Google provider.
    admin_email = "raj@ointerface.com"
    return bool(admin_email and identity["provider"] == "google.com"
                and identity["email"].casefold() == admin_email)


def _encode(value):
    if isinstance(value, bool):
        return {"booleanValue": value}
    if type(value) is int:
        return {"integerValue": str(value)}
    if isinstance(value, str):
        return {"stringValue": value}
    if isinstance(value, dict):
        return {"mapValue": {"fields": {k: _encode(v) for k, v in value.items()}}}
    if value is None:
        return {"nullValue": None}
    raise ValueError("Unsupported field")


def _decode(value):
    if "integerValue" in value:
        return int(value["integerValue"])
    for key in ("booleanValue", "stringValue", "nullValue", "timestampValue"):
        if key in value:
            return value[key]
    if "mapValue" in value:
        return {k: _decode(v) for k, v in value["mapValue"].get("fields", {}).items()}
    return None


def _fields(doc, allowed=FIELDS):
    return {k: _decode(v) for k, v in doc.get("fields", {}).items() if k in allowed}


def _read(identity, collection=COLLECTION):
    r = _http(identity, "GET", _doc(identity["uid"], collection))
    if r.status_code == 404:
        return None
    if r.status_code != 200:
        raise AccountError("Account storage is temporarily unavailable.", 503)
    return r.json()


def _commit(identity, writes, retryable=False):
    r = _http(identity, "POST", _base() + ":commit", json={"writes": writes})
    if retryable and r.status_code in (400, 409, 412):
        return False
    if r.status_code != 200:
        raise AccountError("Could not save your account changes. Please try again.", 503)
    return True


def _update(identity, values, collection=COLLECTION, mask=None, transforms=None, precondition=None):
    allowed = FIELDS if collection == COLLECTION else {"scores"}
    assert set(values) <= allowed
    write = {"update": {"name": _resource(identity["uid"], collection),
                       "fields": {k: _encode(v) for k,v in values.items()}}}
    if mask is not None:
        assert set(mask) <= allowed
        write["updateMask"] = {"fieldPaths": list(mask)}
    if transforms:
        assert all(t["fieldPath"] in allowed for t in transforms)
        write["updateTransforms"] = transforms
    if precondition is not None:
        write["currentDocument"] = precondition
    return write


def _format(doc):
    fields = _fields(doc, ADMIN_FIELDS)
    if type(fields.get("lastLoginAt")) is int:
        fields["lastLoginAt"] = _as_time(fields["lastLoginAt"]*1000)
    return fields


def register(identity):
    # Use preconditions so simultaneous create/update cannot reset user totals.
    for _ in range(3):
        current = _read(identity)
        if current is None:
            values = {"name": identity["name"], "email": identity["email"], "company": "",
                      "lastLoginAt": identity["authTime"], "assessmentCompleted": False,
                      "sessionsStarted": 0, "lastSessionAt": None}
            write = _update(identity, values,
                transforms=[{"fieldPath":"registeredAt","setToServerValue":"REQUEST_TIME"}],
                precondition={"exists": False})
            if not _commit(identity, [write], retryable=True):
                continue
            current = _read(identity)
        else:
            stored = _fields(current)
            values = {"email": identity["email"]}
            if identity["name"] and identity["name"] != stored.get("name"):
                values["name"] = identity["name"]
            if identity["authTime"] > stored.get("lastLoginAt",0):
                values["lastLoginAt"] = identity["authTime"]
            values = {k:v for k,v in values.items() if stored.get(k)!=v}
            if values:
                write = _update(identity,values,mask=values,precondition={"updateTime":current["updateTime"]})
                if not _commit(identity,[write],retryable=True):
                    continue
                current = _read(identity)
        if current is None:
            continue
        result = _format(current)
        # Style totals come from a distinct owner-only collection: admin list
        # cannot read these records even with its valid token.
        profile = _read(identity, PROFILES)
        if profile:
            result.update(_fields(profile, {"scores"}))
        return result
    raise AccountError("Could not save your account, please retry.",503)


def save_profile(identity, data):
    if not isinstance(data, dict) or set(data) - {"scores","company","name"}:
        raise AccountError("Only assessment totals and optional name/company may be saved.")
    writes = []
    values = {}
    if "scores" in data:
        totals=data["scores"]
        if (not isinstance(totals,dict) or set(totals)!=set(COLORS)
                or any(type(v) is not int or not 0<=v<=20 for v in totals.values())
                or sum(totals.values())!=20):
            raise AccountError("Complete the assessment before saving it.")
        writes.append(_update(identity, {"scores":totals}, collection=PROFILES))
        values["assessmentCompleted"]=True
    if "company" in data:
        values["company"]=_text(data["company"],120)
    if "name" in data and not identity["name"]:
        values["name"]=_text(data["name"],120)
    if not values:
        raise AccountError("Nothing to save.")
    register(identity)
    writes.append(_update(identity,values,mask=values,precondition={"exists":True}))
    _commit(identity,writes)
    return register(identity)


def clear_profile(identity):
    register(identity)
    _commit(identity, [
        {"delete": _resource(identity["uid"],PROFILES)},
        _update(identity,{"assessmentCompleted":False},mask=["assessmentCompleted"],
                precondition={"exists":True}),
    ])
    return register(identity)


def record_start(identity):
    register(identity)
    # Atomic transform. Rules restrict increments to one at a time, with a
    # 15-second minimum interval. A user still controls their own metadata.
    _commit(identity, [{"transform":{
        "document":_resource(identity["uid"]),
        "fieldTransforms":[{"fieldPath":"sessionsStarted","increment":{"integerValue":"1"}},
                           {"fieldPath":"lastSessionAt","setToServerValue":"REQUEST_TIME"}]},
        "currentDocument":{"exists":True}}])


def delete_account_data(identity):
    # Both owner-only records must disappear in one commit.
    _commit(identity,[{"delete":_resource(identity["uid"],PROFILES)},
                      {"delete":_resource(identity["uid"])}])


def list_accounts(identity, page_token=""):
    if not is_admin(identity):
        raise AccountError("Administrator access only.",403)
    if not isinstance(page_token,str) or (page_token and not re.fullmatch(r"[A-Za-z0-9_-]{1,128}",page_token)):
        raise AccountError("Invalid page.")
    # Explicit bounded query, with deterministic document-ID cursor. Never query
    # the profile collection. Firestore rules also enforce a maximum list size.
    query={"from":[{"collectionId":COLLECTION}],
           "select":{"fields":[{"fieldPath":f} for f in sorted(ADMIN_FIELDS)]},
           "orderBy":[{"field":{"fieldPath":"__name__"},"direction":"ASCENDING"}],
           "limit":50}
    if page_token:
        query["startAt"]={"values":[{"referenceValue":_resource(page_token)}],"before":False}
    r=_http(identity,"POST",_base()+":runQuery",json={"structuredQuery":query})
    if r.status_code!=200:
        raise AccountError("Account storage is temporarily unavailable.",503)
    docs=[row["document"] for row in r.json() if "document" in row]
    return {"accounts":[_format(doc) for doc in docs],
            "nextPageToken":docs[-1]["name"].rsplit("/",1)[-1] if len(docs)==50 else ""}
