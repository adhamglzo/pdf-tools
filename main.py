"""Local PDF tools (merge / split / compress / rotate / write). Run: uvicorn main:app --reload"""
import base64
import glob
import io
import json
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import quote

import pikepdf
import pypdfium2 as pdfium
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from PIL import Image, ImageOps
from pypdf import PdfReader, PdfWriter

app = FastAPI(title="PDF Tools")
STATIC = Path(__file__).parent / "static"


def send(data: bytes, filename: str, media: str = "application/pdf"):
    """Return bytes as a downloadable file."""
    return StreamingResponse(
        io.BytesIO(data),
        media_type=media,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@app.get("/")
def home():
    return FileResponse(STATIC / "index.html")


@app.post("/pages")
async def pages(file: UploadFile = File(...)):
    """Return the page count, used to fill the range dropdowns in the UI."""
    try:
        return {"pages": len(PdfReader(io.BytesIO(await file.read())).pages)}
    except Exception:
        raise HTTPException(400, "This PDF cannot be read (corrupted or password-protected).")


@app.post("/merge")
async def merge(files: list[UploadFile] = File(...)):
    if len(files) < 2:
        raise HTTPException(400, "Select at least 2 PDFs.")
    writer = PdfWriter()
    for f in files:
        writer.append(PdfReader(io.BytesIO(await f.read())))
    out = io.BytesIO()
    writer.write(out)
    return send(out.getvalue(), "merged.pdf")


def parse_ranges(text: str, total: int) -> list[tuple[int, int]]:
    """'1-3,5' -> [(1,3),(5,5)]. Empty -> every page separately."""
    if not text.strip():
        return [(i, i) for i in range(1, total + 1)]
    ranges = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        start, _, end = part.partition("-")
        try:
            a, b = int(start), int(end or start)
        except ValueError:
            raise HTTPException(400, f"Invalid format: '{part}'. Example: 1-3,5")
        if not (1 <= a <= b <= total):
            raise HTTPException(400, f"'{part}' is out of range (PDF has {total} pages).")
        ranges.append((a, b))
    return ranges


@app.post("/split")
async def split(file: UploadFile = File(...), ranges: str = Form("")):
    reader = PdfReader(io.BytesIO(await file.read()))
    stem = Path(file.filename or "file").stem
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as z:
        for a, b in parse_ranges(ranges, len(reader.pages)):
            writer = PdfWriter()
            for i in range(a - 1, b):
                writer.add_page(reader.pages[i])
            part = io.BytesIO()
            writer.write(part)
            name = f"{stem}_p{a}.pdf" if a == b else f"{stem}_p{a}-{b}.pdf"
            z.writestr(name, part.getvalue())
    return send(zip_buf.getvalue(), f"{stem}_split.zip", "application/zip")


THUMB_WIDTH = 160   # px, preview width
THUMB_LIMIT = 300   # max pages to preview


@app.post("/thumbs")
async def thumbs(file: UploadFile = File(...)):
    """Render each page as a small JPEG (base64) for the UI preview."""
    try:
        pdf = pdfium.PdfDocument(await file.read())
    except Exception:
        raise HTTPException(400, "This PDF cannot be read (corrupted or password-protected).")
    images = []
    for i in range(min(len(pdf), THUMB_LIMIT)):
        page = pdf[i]
        img = page.render(scale=THUMB_WIDTH / page.get_width()).to_pil().convert("RGB")
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=70)
        images.append("data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode())
    total = len(pdf)
    pdf.close()
    return {"pages": total, "thumbs": images}


@app.post("/rotate")
async def rotate(file: UploadFile = File(...), rotations: str = Form(...)):
    """rotations = angle for each page in order, e.g. '90,0,0,270'."""
    reader = PdfReader(io.BytesIO(await file.read()))
    try:
        angles = [int(x) % 360 for x in rotations.split(",")]
    except ValueError:
        raise HTTPException(400, "Invalid rotation format.")
    if len(angles) != len(reader.pages) or any(a % 90 for a in angles):
        raise HTTPException(400, "Rotations do not match the page count.")
    writer = PdfWriter()
    for page, angle in zip(reader.pages, angles):
        if angle:
            page.rotate(angle)
        writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    stem = Path(file.filename or "file").stem
    return send(out.getvalue(), f"{stem}_rotated.pdf")


PAGE_WIDTH = 1500   # px, page picture for the Write tool


@app.post("/page")
async def page_image(file: UploadFile = File(...), n: int = Form(1)):
    """One page as a picture, plus its size in points, for the Write tool."""
    try:
        pdf = pdfium.PdfDocument(await file.read())
    except Exception:
        raise HTTPException(400, "This PDF cannot be read (corrupted or password-protected).")
    if not 1 <= n <= len(pdf):
        raise HTTPException(400, "That page does not exist.")
    page = pdf[n - 1]
    w, h = page.get_size()
    img = page.render(scale=PAGE_WIDTH / max(w, h * 0.7)).to_pil().convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88)
    return {"pages": len(pdf), "w": w, "h": h, "image": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()}


def image_object(pdf, data: bytes):
    """A picture as a PDF image. See-through parts stay see-through."""
    try:
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
        img.load()
    except Exception:
        raise HTTPException(400, "One of the images cannot be read. Use PNG or JPG.")
    clear = img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info
    img = img.convert("RGBA" if clear else "RGB")
    size = dict(Type=pikepdf.Name.XObject, Subtype=pikepdf.Name.Image, Width=img.width, Height=img.height, BitsPerComponent=8)
    if not clear:
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=92)
        return pdf.make_stream(buf.getvalue(), ColorSpace=pikepdf.Name.DeviceRGB, Filter=pikepdf.Name.DCTDecode, **size)
    mask = pdf.make_stream(img.getchannel("A").tobytes(), ColorSpace=pikepdf.Name.DeviceGray, **size)
    return pdf.make_stream(img.convert("RGB").tobytes(), ColorSpace=pikepdf.Name.DeviceRGB, SMask=mask, **size)


def placement(page, x, y, w, h):
    """PDF matrix for a box measured in points from the top left of the page as it is SEEN (crop and rotation included)."""
    m, c = [[float(v) for v in box] for box in (page.mediabox, page.cropbox)]
    x0, y0 = max(min(m[0], m[2]), min(c[0], c[2])), max(min(m[1], m[3]), min(c[1], c[3]))
    x1, y1 = min(max(m[0], m[2]), max(c[0], c[2])), min(max(m[1], m[3]), max(c[1], c[3]))
    turn = int(page.rotation) % 360 if hasattr(page, "rotation") else 0
    spot = {0: lambda a, b: (x0 + a, y1 - b), 90: lambda a, b: (x0 + b, y0 + a),
            180: lambda a, b: (x1 - a, y0 + b), 270: lambda a, b: (x1 - b, y1 - a)}[turn]
    (ox, oy), (rx, ry), (ux, uy) = spot(x, y + h), spot(x + w, y + h), spot(x, y)
    return rx - ox, ry - oy, ux - ox, uy - oy, ox, oy


@app.post("/write")
async def write(file: UploadFile = File(...), items: str = Form(...), images: list[UploadFile] = File(...)):
    """Put pictures (typed text arrives as a picture too) on top of the pages."""
    try:
        boxes = [(int(i["page"]), *(float(i[k]) for k in "xywh")) for i in json.loads(items)]
    except (ValueError, KeyError, TypeError):
        raise HTTPException(400, "The items could not be read.")
    if len(boxes) != len(images):
        raise HTTPException(400, "Items and images do not match.")
    try:
        pdf = pikepdf.open(io.BytesIO(await file.read()))
    except pikepdf.PdfError:
        raise HTTPException(400, "This PDF cannot be read (corrupted or password-protected).")
    with pdf:
        if "/AcroForm" in pdf.Root:     # form fields are drawn above the page and would hide what was added
            pdf.generate_appearance_streams()
            pdf.flatten_annotations()
        wrapped = set()
        for (n, x, y, w, h), upload in zip(boxes, images):
            if not (1 <= n <= len(pdf.pages) and w > 0 and h > 0):
                raise HTTPException(400, "An item is outside the document.")
            page = pdf.pages[n - 1]
            if n not in wrapped:        # keep the page's own drawing settings away from what we add
                page.contents_add(b"q", prepend=True)
                page.contents_add(b"Q")
                wrapped.add(n)
            name = page.add_resource(image_object(pdf, await upload.read()), pikepdf.Name.XObject)
            matrix = " ".join(f"{v:.4f}" for v in placement(page, x, y, w, h))
            page.contents_add(f"q {matrix} cm {name} Do Q".encode())
        out = io.BytesIO()
        pdf.save(out)
    return send(out.getvalue(), f"{Path(file.filename or 'file').stem}_edited.pdf")


def find_ghostscript() -> str | None:
    """Find gswin64c.exe (PATH first, then the default install folder)."""
    for name in ("gswin64c", "gs"):
        if path := shutil.which(name):
            return path
    found = sorted(glob.glob(r"C:\Program Files\gs\*\bin\gswin64c.exe"))
    return found[-1] if found else None


# Compress level -> Ghostscript preset (lower image dpi = smaller file)
GS_LEVELS = {"low": "/printer", "medium": "/ebook", "high": "/screen"}


def compress_light(data: bytes) -> bytes:
    """Light compression with pikepdf (image quality untouched)."""
    with pikepdf.open(io.BytesIO(data)) as pdf:
        pdf.remove_unreferenced_resources()
        out = io.BytesIO()
        pdf.save(
            out,
            compress_streams=True,
            recompress_flate=True,
            object_stream_mode=pikepdf.ObjectStreamMode.generate,
        )
    return out.getvalue()


def compress_gs(data: bytes, level: str, gs: str) -> bytes:
    """Strong compression with Ghostscript (downsample + recompress images)."""
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp) / "in.pdf", Path(tmp) / "out.pdf"
        src.write_bytes(data)
        cmd = [
            gs, "-sDEVICE=pdfwrite", "-dCompatibilityLevel=1.5",
            f"-dPDFSETTINGS={GS_LEVELS[level]}",
            "-dNOPAUSE", "-dQUIET", "-dBATCH", "-dSAFER",
            f"-sOutputFile={dst}", str(src),
        ]
        proc = subprocess.run(cmd, capture_output=True, timeout=300)
        if proc.returncode != 0 or not dst.exists():
            raise HTTPException(500, "Ghostscript failed: " + proc.stderr.decode(errors="ignore")[:300])
        return dst.read_bytes()


@app.post("/compress")
async def compress(file: UploadFile = File(...), level: str = Form("medium")):
    if level not in ("light", *GS_LEVELS):
        raise HTTPException(400, "Level must be light, low, medium or high.")
    data = await file.read()
    gs = find_ghostscript()
    if level == "light" or gs is None:
        result = compress_light(data)
    else:
        result = compress_gs(data, level, gs)
    if len(result) >= len(data):  # not smaller, return the original
        result = data
    stem = Path(file.filename or "file").stem
    resp = send(result, f"{stem}_compressed.pdf")
    resp.headers["X-Original-Size"] = str(len(data))
    resp.headers["X-New-Size"] = str(len(result))
    resp.headers["X-Engine"] = "light" if (level == "light" or gs is None) else "ghostscript"
    return resp
