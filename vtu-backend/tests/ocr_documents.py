"""Generated, fictional signed-list documents for the real-engine OCR tests (tests/test_ocr_engine.py).

Every name and USN here is invented. Pages are drawn with Pillow in the two real layouts and saved as PNG, JPEG or
PDF, so the real PaddleOCR engine has to read actual pixels.
"""
import io
import random

from PIL import Image, ImageDraw, ImageFilter, ImageFont

# role -> (printed header label, left edge in px)
LAYOUTS = {
    "usn_first": [("usn", "USN", 60), ("name", "Name", 330), ("points", "Points", 860)],
    "rvce": [("serial", "Sl No", 50), ("name", "Name", 170), ("usn", "USN", 660), ("points", "Points", 960)],
}
WIDTH, TOP, ROW_H = 1200, 70, 58

TITLE = "Cloud Computing Workshop - Coding Club - Activity Points List"
FOOTER = ["27/10/25", "Dean Student Affairs"]
SIGNATURE_NUMBERS = ["24.34"]

# (name, usn, points): invented. The USNs follow the official pattern unless a test says otherwise.
STUDENTS = [
    ("Neha Patil", "1RV22CD033", "10"), ("Ishita Rao", "1RV22EC008", "10"), ("Karthik Bhat", "1RV23EI419", "7.5"),
    ("Aarav Sharma", "1RV22CS001", "15"), ("Diya Nair", "1RV22IS014", "5"),
    ("Kushaal Raghav Benakur", "1RV23ME041", "15"), ("K.Lokeswar Naiduu", "1RV24CS066", "10"),
    ("B K Tejus", "1RV22EC071", "12"), ("Sanjana Krithvi B N", "1RV23IS052", "15"), ("Omkara B", "1RV24ET019", "10"),
    ("Pallavi BG", "1RV22CS134", "15"), ("Dakshak Pradeep", "1RV23CV017", "12"), ("Rohan Das", "1RV22CS011", "5"),
]


def font(size=30):
    return ImageFont.load_default(size=size)


def render_page(rows, layout="rvce", title=None, header=True, first_serial=1, footer=True, signature=True,
                height=None, row_h=ROW_H) -> Image.Image:
    """One page. rows: list of dicts {name, usn, points} where a value of None leaves that cell empty. row_h is the
    row pitch; the real RVCE lists are printed about as densely as row_h=36 (pitch close to the text height)."""
    cols = LAYOUTS[layout]
    n_lines = len(rows) + (3 if title else 0) + (1 if header else 0) + (3 if footer else 0)
    img = Image.new("RGB", (WIDTH, height or TOP * 2 + row_h * n_lines), "white")
    draw, f = ImageDraw.Draw(img), font()
    y = TOP
    if title:
        draw.text((50, y), title, fill="black", font=font(32))
        y += row_h * 2
    if header:
        for _, label, x in cols:
            draw.text((x, y), label, fill="black", font=f)
        rule = min(40, row_h - 4)                       # 40 at the default pitch, as before
        draw.line((40, y + rule, WIDTH - 40, y + rule), fill="black", width=2)
        y += row_h
    for i, r in enumerate(rows):
        values = {"serial": str(first_serial + i), **r}
        for role, _, x in cols:
            if values.get(role) is not None:
                draw.text((x, y), values[role], fill="black", font=f)
        y += row_h
    if footer:
        y += row_h // 2
        draw.text((WIDTH - 360, y), FOOTER[0], fill="black", font=f)
        if signature:
            draw.text((WIDTH - 360, y + row_h), SIGNATURE_NUMBERS[0], fill="black", font=f)
        draw.text((WIDTH - 460, y + row_h * 2), FOOTER[1], fill="black", font=f)
    return img


def rows_of(students):
    return [{"name": n, "usn": u, "points": p} for n, u, p in students]


def render_letter() -> Image.Image:
    """A page with no participant table: an ordinary request letter."""
    img = Image.new("RGB", (WIDTH, 700), "white")
    draw, f = ImageDraw.Draw(img), font()
    for i, text in enumerate(["Dean Student Affairs,", "R V College of Engineering.",
                              "Subject: Request for activity points", "Respected Sir,",
                              "We request activity points for a recent community event.",
                              "Kindly do the needful. Warm regards, Coding Club"]):
        draw.text((60, 60 + 80 * i), text, fill="black", font=f)
    return img


def degrade(img: Image.Image, seed=7) -> Image.Image:
    """A poor scan: smaller, blurred, noisy and slightly rotated."""
    rng = random.Random(seed)
    img = img.resize((int(img.width * 0.62), int(img.height * 0.62)), Image.BILINEAR)
    img = img.rotate(0.8, expand=True, fillcolor="white").filter(ImageFilter.GaussianBlur(0.9))
    px = img.load()
    for _ in range(img.width * img.height // 40):
        x, y = rng.randrange(img.width), rng.randrange(img.height)
        v = rng.randrange(150, 255)
        px[x, y] = (v, v, v)
    return img


def png(img) -> bytes:
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def jpeg(img, quality=90) -> bytes:
    out = io.BytesIO()
    img.convert("RGB").save(out, "JPEG", quality=quality)
    return out.getvalue()


def pdf(pages) -> bytes:
    out = io.BytesIO()
    pages = [p.convert("RGB") for p in pages]
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], resolution=100.0)
    return out.getvalue()
