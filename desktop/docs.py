#!/usr/bin/env python3
"""Documents tool: write and read Word (.docx) and PDF files - standard library only.

The agent passes markdown-lite content:
    # Heading 1
    ## Heading 2
    - bullet
    normal paragraph lines (consecutive lines join into one paragraph)
Blank lines separate paragraphs.

    python docs.py --selftest     # writes a test .docx and .pdf, reads them back
"""
from __future__ import annotations

import os
import re
import sys
import time
import zipfile
import zlib

DEFAULT_DOCS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "documents")


# --------------------------------------------------------------------------- markdown-lite blocks


def parse_blocks(text):
    """Returns [(kind, text)] with kind in h1 / h2 / bullet / para."""
    blocks = []
    para = []

    def flush():
        if para:
            blocks.append(("para", " ".join(para).strip()))
            del para[:]

    for raw in (text or "").replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        if not line:
            flush()
            continue
        if line.startswith("## "):
            flush()
            blocks.append(("h2", line[3:].strip()))
        elif line.startswith("# "):
            flush()
            blocks.append(("h1", line[2:].strip()))
        elif line.startswith("- ") or line.startswith("* "):
            flush()
            blocks.append(("bullet", line[2:].strip()))
        else:
            para.append(line)
    flush()
    return blocks


# --------------------------------------------------------------------------- DOCX


def _xml_escape(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def _docx_paragraph(kind, text):
    escaped = _xml_escape(text)
    if kind == "h1":
        return ('<w:p><w:pPr><w:spacing w:before="240" w:after="120"/></w:pPr>'
                '<w:r><w:rPr><w:b/><w:sz w:val="36"/></w:rPr><w:t xml:space="preserve">%s</w:t></w:r></w:p>' % escaped)
    if kind == "h2":
        return ('<w:p><w:pPr><w:spacing w:before="200" w:after="80"/></w:pPr>'
                '<w:r><w:rPr><w:b/><w:sz w:val="28"/></w:rPr><w:t xml:space="preserve">%s</w:t></w:r></w:p>' % escaped)
    if kind == "bullet":
        return ('<w:p><w:pPr><w:ind w:left="360" w:hanging="240"/></w:pPr>'
                '<w:r><w:t xml:space="preserve">\u2022  %s</w:t></w:r></w:p>' % escaped)
    return ('<w:p><w:pPr><w:spacing w:after="120"/></w:pPr>'
            '<w:r><w:t xml:space="preserve">%s</w:t></w:r></w:p>' % escaped)


def write_docx(path, title, content):
    blocks = ([("h1", title)] if title else []) + parse_blocks(content)
    body = "".join(_docx_paragraph(kind, text) for kind, text in blocks)
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:body>%s<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr></w:body></w:document>'
        % body)
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '</Types>')
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/></Relationships>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", document)
    return path


def read_docx(path):
    """Returns the document text (paragraphs separated by newlines)."""
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode("utf-8", "replace")
    paras = re.findall(r"<w:p[ >].*?</w:p>", xml, flags=re.DOTALL)
    out = []
    for p in paras:
        texts = re.findall(r"<w:t[^>]*>(.*?)</w:t>", p, flags=re.DOTALL)
        line = "".join(texts)
        line = (line.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&amp;", "&")).strip()
        if line:
            out.append(line)
    return "\n".join(out)


# --------------------------------------------------------------------------- PDF

_PAGE_W, _PAGE_H, _MARGIN = 595, 842, 56


def _pdf_escape(s):
    s = s.encode("latin-1", "replace").decode("latin-1")
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _wrap(text, size, width):
    per_char = size * 0.5
    max_chars = max(10, int(width / per_char))
    words, lines, cur = text.split(), [], ""
    for w in words:
        candidate = (cur + " " + w).strip()
        if len(candidate) <= max_chars:
            cur = candidate
        else:
            if cur:
                lines.append(cur)
            while len(w) > max_chars:  # very long token
                lines.append(w[:max_chars])
                w = w[max_chars:]
            cur = w
    if cur:
        lines.append(cur)
    return lines or [""]


def write_pdf(path, title, content):
    blocks = ([("h1", title)] if title else []) + parse_blocks(content)
    styles = {"h1": (18, True, 26), "h2": (14, True, 20), "para": (11, False, 16), "bullet": (11, False, 16)}
    pages = []          # each page: list of (font, size, x, y, text)
    cur = []
    y = _PAGE_H - _MARGIN
    for kind, text in blocks:
        size, bold, lead = styles[kind]
        font = "/F2" if bold else "/F1"
        width = _PAGE_W - 2 * _MARGIN
        indent = 14 if kind == "bullet" else 0
        for line in _wrap(("\u2022 " if kind == "bullet" else "") + text, size, width - indent):
            if y - lead < _MARGIN:
                pages.append(cur)
                cur = []
                y = _PAGE_H - _MARGIN
            y -= lead
            cur.append((font, size, _MARGIN + indent, y, line))
        y -= 4
    pages.append(cur)

    objs = []  # object bodies, 1-based index + 1

    def add(body):
        objs.append(body)
        return len(objs)

    font_regular_id = add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    font_bold_id = add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
    pages_id_placeholder = add("")  # filled in later
    page_ids = []
    for page in pages:
        ops = ["BT"]
        for font, size, x, py, line in page:
            ops.append(f"{font} {size} Tf 1 0 0 1 {x} {py} Tm ({_pdf_escape(line)}) Tj")
        ops.append("ET")
        stream = "\n".join(ops).encode("latin-1", "replace")
        content_id = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        page_id = add((f"<< /Type /Page /Parent {pages_id_placeholder} 0 R /MediaBox [0 0 {_PAGE_W} {_PAGE_H}] "
                       f"/Resources << /Font << /F1 {font_regular_id} 0 R /F2 {font_bold_id} 0 R >> >> "
                       f"/Contents {content_id} 0 R >>").encode("latin-1"))
        page_ids.append(page_id)
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objs[pages_id_placeholder - 1] = (f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>").encode("latin-1")
    catalog_id = add(f"<< /Type /Catalog /Pages {pages_id_placeholder} 0 R >>".encode("latin-1"))

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode("ascii")
        out += body if isinstance(body, (bytes, bytearray)) else body.encode("latin-1")
        out += b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii")
    for off in offsets[1:]:
        out += f"{off:010d} 00000 n \n".encode("ascii")
    out += (f"trailer\n<< /Size {len(objs) + 1} /Root {catalog_id} 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n").encode("ascii")
    with open(path, "wb") as f:
        f.write(bytes(out))
    return path


def read_pdf(path):
    """Very small text extractor: pulls the (..) Tj strings out of the content streams."""
    data = open(path, "rb").read()
    lines = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, flags=re.DOTALL):
        chunk = m.group(1)
        for t in re.finditer(rb"\((.*?)\) Tj", chunk):
            s = t.group(1).decode("latin-1", "replace")
            s = s.replace("\\(", "(").replace("\\)", ")").replace("\\\\", "\\")
            lines.append(s)
    return "\n".join(lines)


# --------------------------------------------------------------------------- generic


def write_document(path, content, title=None):
    ext = os.path.splitext(path)[1].lower()
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    if ext == ".pdf":
        return write_pdf(path, title, content)
    if ext == ".docx":
        return write_docx(path, title, content)
    raise ValueError("unsupported document type '%s' - use .pdf or .docx" % (ext or "(none)"))


def read_document(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return read_pdf(path)
    if ext == ".docx":
        return read_docx(path)
    raise ValueError("unsupported document type '%s' - use .pdf or .docx" % (ext or "(none)"))


def selftest():
    import tempfile
    d = tempfile.mkdtemp()
    ok = True
    sample = "# Report\n\nHello **world** and friends, this is paragraph one that is long enough to wrap across lines nicely.\n\n## Section\n- first point\n- second point\n\nClosing paragraph."
    docx_path = write_document(os.path.join(d, "t.docx"), sample, "Pilot Doc")
    pdf_path = write_document(os.path.join(d, "t.pdf"), sample, "Pilot Doc")
    back_docx = read_document(docx_path)
    back_pdf = read_document(pdf_path)
    print("docx:", os.path.getsize(docx_path), "bytes; text ok:", "first point" in back_docx and "Report" in back_docx)
    pdf_bytes = open(pdf_path, "rb").read()
    print("pdf:", len(pdf_bytes), "bytes; header:", pdf_bytes[:8], "pages:", pdf_bytes.count(b"/Type /Page "))
    print("pdf text has content:", "Closing paragraph" in back_pdf and "first point" in back_pdf)
    ok = ("first point" in back_docx and pdf_bytes.startswith(b"%PDF-1.4") and pdf_bytes.rstrip().endswith(b"%%EOF")
          and "Closing paragraph" in back_pdf and pdf_bytes.count(b"/Type /Page ") >= 1)
    print("DOCS SELFTEST", "OK" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    print("usage: python docs.py --selftest")
