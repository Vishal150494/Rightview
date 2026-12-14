"""Small helpers for the browser tests: one-page text PDFs and API calls from inside a page."""
import re
import uuid


def unique(prefix):
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def make_pdf(lines):
    """A valid one-page PDF with the given lines of plain text (pypdf can read it)."""
    def esc(text):
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    stream = "BT /F1 12 Tf 72 720 Td 16 TL " + " ".join(f"({esc(line)}) Tj T*" for line in lines) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        "/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
    ]
    out = "%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n"
    out += "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    return out.encode("latin-1")


def write_pdf(directory, name, lines):
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(make_pdf(lines))
    return path


def search_names(page, question):
    """File names the signed-in user's search returns, called from inside the page (same cookie, CSRF header)."""
    return [hit["name"] for hit in search_hits(page, question)]


def search_hits(page, question):
    """The signed-in user's search hits ({name, text, ...}), called from inside the page."""
    return page.evaluate(
        """async (question) => {
            const me = await (await fetch('/api/me')).json();
            const r = await fetch('/api/search', {method: 'POST',
              headers: {'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf_token},
              body: JSON.stringify({question})});
            if (!r.ok) throw new Error('search HTTP ' + r.status);
            return (await r.json()).results;
        }""",
        question,
    )


def no_sideways_scroll(page):
    return page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")


SUMMARY = re.compile(r"\d+ ready")
