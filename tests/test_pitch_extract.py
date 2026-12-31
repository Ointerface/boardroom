"""Guest and signed-in pitch extraction, no storage or paid providers."""
import io
import json
import re
import zipfile

import pytest

from web import demo, pitch_extract
from web.knowledge import KnowledgeError


def deck(*slides):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("ppt/presentation.xml", "<presentation/>")
        for n, text in enumerate(slides, 1):
            z.writestr(f"ppt/slides/slide{n}.xml",
                       f'<p:sld xmlns:p="urn:test" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:t>{text}</a:t></p:sld>')
    return stream.getvalue()


def pdf():
    # A minimal genuine PDF with a single text drawing command.
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    w = PdfWriter()
    page = w.add_blank_page(width=250, height=250)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): w._add_object(font)})})
    content = DecodedStreamObject()
    content.set_data(b"BT /F1 12 Tf 20 200 Td (Our pitch is useful.) Tj ET")
    page[NameObject("/Contents")] = w._add_object(content)
    stream=io.BytesIO()
    w.write(stream)
    return stream.getvalue()


@pytest.fixture
def signed(monkeypatch, tmp_path):
    monkeypatch.setenv("BOARDROOM_PASSWORD", "test-pitch-extraction")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PUBLIC_TRIAL_ENABLED", "1")
    monkeypatch.delenv("RATINGS_SHEET_URL", raising=False)
    demo.app.config.update(TESTING=True, SESSION_COOKIE_SECURE=False)
    demo._pitch_extract_hits.clear()
    c=demo.app.test_client()
    assert c.post("/login", data={"password":"test-pitch-extraction"}).status_code==302
    page=c.get("/").text
    config=json.loads(re.search(r'<script id="pitch-config" type="application/json">(.*?)</script>',page).group(1))
    return c, config["uploadCsrf"], tmp_path


@pytest.fixture
def guest(monkeypatch, tmp_path):
    monkeypatch.setenv("BOARDROOM_PASSWORD", "test-pitch-extraction")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PUBLIC_TRIAL_ENABLED", "1")
    monkeypatch.delenv("PITCH_FIREBASE_RULES_READY", raising=False)
    demo.app.config.update(TESTING=True, SESSION_COOKIE_SECURE=False)
    demo._pitch_extract_hits.clear()
    c=demo.app.test_client()
    page=c.get("/try?mode=pitch&intent=upload").text
    config=json.loads(re.search(r'<script id="pitch-config" type="application/json">(.*?)</script>',page).group(1))
    return c, config["uploadCsrf"], tmp_path, page


def test_guest_upload_and_admin_stays_private(guest):
    c, csrf, tmp, page=guest
    assert "Sign In to Upload" not in page and 'id="pitch-file"' in page
    assert 'id="pitch-upload"' in page and "No sign-in needed." in page
    assert csrf and c.post("/api/pitch/extract").status_code==400
    assert demo.app.test_client().post("/api/pitch/extract", data={"csrf":csrf}).status_code==401
    assert c.get("/admin").headers["Location"] == "/admin/login"
    assert c.post("/api/kb").status_code==401
    before=list(tmp.rglob("*"))
    for filename,content,want in [("deck.pptx",deck("Investor pitch","Evidence and outcomes"),"Evidence and outcomes"),("pitch.pdf",pdf(),"Our pitch is useful.")]:
        r=c.post("/api/pitch/extract",data={"csrf":csrf,"file":(io.BytesIO(content), filename)})
        assert r.status_code==200, r.json
        assert want in r.json["text"]
        assert r.headers["Cache-Control"]=="no-store"
    assert list(tmp.rglob("*"))==before
    assert not demo.kb_lib._store


def test_guest_session_limit_and_disabled_trial(guest, monkeypatch):
    c, csrf, _, _=guest
    for _ in range(5):
        assert c.post("/api/pitch/extract",data={"csrf":csrf,"file":(io.BytesIO(b"%PDF fake"),"fake.pdf")}).status_code==400
    assert c.post("/api/pitch/extract",data={"csrf":csrf,"file":(io.BytesIO(pdf()),"pitch.pdf")}).status_code==429
    # A fresh guest cookie doesn't bypass the IP limit.
    other=demo.app.test_client()
    config=json.loads(re.search(r'<script id="pitch-config" type="application/json">(.*?)</script>',other.get("/try?mode=pitch").text).group(1))
    assert other.post("/api/pitch/extract",data={"csrf":config["uploadCsrf"],"file":(io.BytesIO(pdf()),"pitch.pdf")}).status_code==429
    monkeypatch.setenv("PUBLIC_TRIAL_ENABLED","0")
    assert c.post("/api/pitch/extract",data={"csrf":csrf,"file":(io.BytesIO(pdf()),"pitch.pdf")}).status_code==401


def test_guest_rejects_unsupported_and_malformed_files(guest):
    c, csrf, _, _=guest
    for filename, data in [("deck.key", b"unsupported"), ("deck.pptx", deck("a"*pitch_extract.MAX_SLIDE_BYTES)), ("pitch.pdf",b"%PDF fake"),("pitch.pdf",b"x"*(10*1024*1024+1))]:
        response=c.post("/api/pitch/extract",data={"csrf":csrf,"file":(io.BytesIO(data),filename)})
        assert response.status_code==400


def test_real_pdf_pptx_and_no_persistent_file(signed):
    c, csrf, tmp = signed
    before=list(tmp.rglob("*"))
    for filename,content,want in [("deck.pptx",deck("Investor pitch","Evidence and outcomes"),"Evidence and outcomes"),("pitch.pdf",pdf(),"Our pitch is useful.")]:
        r=c.post("/api/pitch/extract",data={"csrf":csrf,"file":(io.BytesIO(content), filename)})
        assert r.status_code==200, r.json
        assert want in r.json["text"]
        assert r.headers["Cache-Control"]=="no-store"
    assert list(tmp.rglob("*"))==before
    assert not demo.kb_lib._store


def test_csrf_wrong_type_scan_and_bounded_decompression(signed):
    c, csrf, _=signed
    assert c.post("/api/pitch/extract",data={"file":(io.BytesIO(deck("private")), "deck.pptx")}).status_code==400
    assert c.post("/api/pitch/extract",data={"csrf":csrf,"file":(io.BytesIO(b"unsupported"), "deck.key")}).status_code==400
    assert c.post("/api/pitch/extract",data={"csrf":csrf,"file":(io.BytesIO(deck("a"*pitch_extract.MAX_SLIDE_BYTES)), "deck.pptx")}).status_code==400
    assert c.post("/api/pitch/extract",data={"csrf":csrf,"file":(io.BytesIO(b"%PDF fake"), "pitch.pdf")}).status_code==400


def test_actual_slide_order_and_no_links_or_macros():
    text,_=pitch_extract.extract_pitch(".pptx",deck("First", "Second"))
    assert text.index("First") < text.index("Second")
    with pytest.raises(KnowledgeError):
        pitch_extract.extract_pitch(".pptx",deck("<!DOCTYPE a [<!ENTITY x 'y'>]>&x;"))
    with pytest.raises(KnowledgeError):
        pitch_extract.extract_pitch(".pptx",b"PKnot a deck")


def test_audience_options_and_voice_markup(signed):
    c, _, _=signed
    page=c.get("/").text
    for value,label in [("red","Results and ROI"),("yellow","Vision and possibilities"),("green","Trust and relationships"),("blue","Facts and evidence"),("all","Not sure (show me all four)")]:
        assert f'<option value="{value}">{label}</option>' in page
    assert "What matters most to your audience?" in page
    assert 'data-voice id="pitch"' in page and "Speak instead of typing" in page
    assert 'id="file-preview" hidden' in page
    assert "Keynote files to PDF" in page
