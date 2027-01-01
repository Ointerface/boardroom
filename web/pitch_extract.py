"""Bounded, text-only pitch document extraction in a short-lived subprocess.

No file is saved, no links are fetched, no macros are executed, and no model is
called. The service receives only the text to present for user review.
"""
from __future__ import annotations

import io
import json
import re
import sys
import zipfile
from xml.etree import ElementTree

from web.knowledge import KnowledgeError, MAX_BYTES, MAX_CHARS, _pdf, _clip

SLIDE = re.compile(r"ppt/slides/slide([1-9][0-9]*)\.xml")
DRAWING_TEXT = "{http://schemas.openxmlformats.org/drawingml/2006/main}t"
MAX_SLIDE_BYTES = 1024 * 1024
MAX_XML_BYTES = 8 * 1024 * 1024
MAX_SLIDES = 80


def _pptx(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as doc:
            if "ppt/presentation.xml" not in doc.namelist():
                raise KnowledgeError("Please upload a PowerPoint .pptx file or an exported PDF.")
            slides = [(int(m.group(1)), info) for info in doc.infolist() if (m := SLIDE.fullmatch(info.filename))]
            if not slides or len(slides) > MAX_SLIDES:
                raise KnowledgeError("Please use a presentation with 1–80 slides.")
            if len({n for n, _ in slides}) != len(slides):
                raise KnowledgeError("That presentation contains duplicate slide entries.")
            if sum(i.file_size for _, i in slides) > MAX_XML_BYTES:
                raise KnowledgeError("That presentation is too large to read. Export a shorter PDF.")
            result = []
            for n, info in sorted(slides, key=lambda pair: pair[0]):
                if info.file_size > MAX_SLIDE_BYTES or info.flag_bits & 1:
                    raise KnowledgeError("A slide is too large or encrypted. Export a shorter PDF.")
                with doc.open(info) as f:
                    raw = f.read(MAX_SLIDE_BYTES+1)
                if len(raw) > MAX_SLIDE_BYTES or b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
                    raise KnowledgeError("That slide uses an unsupported document format.")
                root = ElementTree.fromstring(raw)
                text = "\n".join(t.text or "" for t in root.iter(DRAWING_TEXT)).strip()
                if text:
                    result.append(f"Slide {n}\n{text}")
                if sum(len(t) for t in result) > MAX_CHARS*2:
                    break
            if not result:
                raise KnowledgeError("No slide text was found. Export a PDF with selectable text or type your pitch.")
            return "\n\n".join(result)
    except KnowledgeError:
        raise
    except (ValueError, OSError, zipfile.BadZipFile, ElementTree.ParseError, RuntimeError) as exc:
        raise KnowledgeError("That PowerPoint could not be read. Export it as PDF and try again.") from exc


def extract_pitch(extension: str, data: bytes) -> tuple[str, bool]:
    if not data or len(data) > MAX_BYTES:
        raise KnowledgeError("Choose a nonempty PDF or PowerPoint file up to 10 MB.")
    if extension == ".pdf" and data.startswith(b"%PDF"):
        return _clip(_pdf(data))
    if extension == ".pptx" and data.startswith(b"PK"):
        return _clip(_pptx(data))
    raise KnowledgeError("Use a PDF or PowerPoint .pptx. Export older .ppt or Keynote files as PDF.")


def main() -> None:
    try:
        import resource
        # Per-worker memory, CPU, and output file limits. Render runs on Linux.
        # Fail closed if limits cannot be installed; no parsing in the web worker.
        resource.setrlimit(resource.RLIMIT_AS, (256*1024*1024, 256*1024*1024))
        resource.setrlimit(resource.RLIMIT_CPU, (4, 5))
        resource.setrlimit(resource.RLIMIT_FSIZE, (1024*1024, 1024*1024))
        raw = sys.stdin.buffer.read(MAX_BYTES+1)
        text, clipped = extract_pitch(sys.argv[1], raw)
        print(json.dumps({"text": text, "clipped": clipped}))
    except KnowledgeError as exc:
        print(json.dumps({"error": str(exc)}))
    except Exception:
        print(json.dumps({"error": "This document could not be safely read. Try a smaller exported PDF."}))


if __name__ == "__main__":
    main()
