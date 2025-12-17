from pathlib import Path
import argparse
import json
import re
from concurrent.futures import ProcessPoolExecutor, as_completed
from multiprocessing import cpu_count

try:
    from PIL import Image  # type: ignore
except ImportError:
    Image = None

try:
    import pytesseract  # type: ignore
except ImportError:
    pytesseract = None

parser = argparse.ArgumentParser(description="Build questions.json index from local question images.")
parser.add_argument("--ocr", action="store_true", help="Extract OCR text for each image (requires Pillow + pytesseract).")
parser.add_argument("--ocr-lang", default="eng", help="Language hint passed to Tesseract (default: eng).")
parser.add_argument("--workers", type=int, default=max(1, cpu_count() // 2), help="Parallel workers for OCR (default: half cores).")
args = parser.parse_args()

ROOT = Path(__file__).resolve().parent
IMAGE_EXTS = {".png", ".jpg", ".jpeg"}

def normalize_text(text: str) -> str:
    return " ".join(text.split())

def normalize_base(stem: str) -> str:
    """
    Build a stable base id so that question/answer variants of the same item
    collapse together. Supports Physics/Math/Economics patterns plus older
    numeric IB ids (e.g., 37748_q_134158_3_1 vs 37748_a_134158_3_1).
    """
    s = stem.lower()
    s = s.replace("marksheme", "markscheme")
    s = s.replace("section-b", "sectionb")

    # Detect long-form IB ids: _q_123456_3_1 or _a_123456_3_1 -> base 123456_3
    long_qid = None
    m = re.search(r"_(?:a|q)_([0-9]{3,})_([0-9]+)", s)
    if m:
        long_qid = f"{m.group(1)}_{m.group(2)}"

    parts = re.split(r"[_-]+", s)

    paper = None
    zone = None
    level = None
    sectionb = "sectionb" in s
    qnum = None

    for idx, tok in enumerate(parts):
        m = re.match(r"paper(\d+)", tok)
        if m:
            paper = m.group(1)
        if paper is None and tok == "paper" and idx + 1 < len(parts) and parts[idx + 1].isdigit():
            paper = parts[idx + 1]

        m = re.match(r"tz(\d+)", tok)
        if m:
            zone = m.group(1)
        if zone is None and tok == "tz" and idx + 1 < len(parts) and parts[idx + 1].isdigit():
            zone = parts[idx + 1]

        if level is None:
            if tok in {"hl", "sl"}:
                level = tok
            elif "hl" in tok:
                level = "hl"
            elif "sl" in tok:
                level = "sl"

        if tok == "sectionb":
            sectionb = True

        if qnum is None:
            m = re.match(r"q(\d+)", tok)
            if m:
                qnum = m.group(1)
            m = re.match(r"ms(\d+)", tok)
            if m:
                qnum = m.group(1)

    # Secondary passes for paper/zone/level/qnum if still missing
    if paper is None:
        m = re.search(r"paper[_-]?(\d+)", s)
        if m:
            paper = m.group(1)
    if zone is None:
        m = re.search(r"tz0*([0-9]+)", s)
        if m:
            zone = m.group(1)
    if level is None:
        if "hl" in s:
            level = "hl"
        elif "sl" in s:
            level = "sl"
    if qnum is None:
        m = re.search(r"(?:markscheme|ms|q)(\d+)", s)
        if m:
            qnum = m.group(1)

    if paper and qnum:
        zone = zone or "0"
        level = level or "x"
        base = f"p{paper}_tz{zone}_{level}"
        if sectionb:
            base += "_sb"
        base += f"_q{qnum}"
        return base

    if long_qid:
        return long_qid

    if qnum:
        return f"q{qnum}"

    return re.sub(r"\s+", "_", s)

def extract_text(image_path: Path) -> str:
    if not (Image and pytesseract):
        return ""
    try:
        with Image.open(image_path) as img:
            img = img.convert("L")  # grayscale
            text = pytesseract.image_to_string(
                img,
                lang=args.ocr_lang,
                config="--oem 1 --psm 6 -c preserve_interword_spaces=1",
            )
            return normalize_text(text)
    except Exception:
        return ""


def main():
    records = []

    if args.ocr and (Image is None or pytesseract is None):
        print("[WARN] --ocr requested but Pillow/pytesseract not available. Skipping OCR.")
        args.ocr = False

    image_paths = [p for p in ROOT.rglob("*") if p.suffix.lower() in IMAGE_EXTS]

    for path in image_paths:
        rel = path.relative_to(ROOT)
        parts = rel.parts

        if len(parts) < 2:
            continue

        subject = "Physics"
        offset = 0
        if not (parts[0].isdigit() and len(parts[0]) == 4):
            subject = parts[0].strip() or parts[0]
            offset = 1

        year = 0
        paper = "Unknown"
        topic = "Unknown"
        season = "Unknown"
        zone = "No Zone"

        if len(parts) > offset and parts[offset].isdigit() and len(parts[offset]) == 4:
            year = int(parts[offset])
            if len(parts) > offset + 1:
                paper = parts[offset + 1]
            if len(parts) > offset + 2:
                topic = parts[offset + 2]
            if len(parts) > offset + 3:
                season = parts[offset + 3]
            if len(parts) > offset + 4:
                zone = parts[offset + 4]
        else:
            m = re.search(r"(20[0-9]{2})", path.stem)
            if m:
                year = int(m.group(1))

        if subject.lower().startswith("math"):
            syllabus = "Math AA"
        elif subject.lower().startswith("economics"):
            syllabus = "Economics"
        elif subject == "Physics":
            syllabus = "New 2025" if year >= 2025 else "Old 2015–2024"
        else:
            syllabus = subject

        file_name = path.name
        stem = path.stem
        lower = stem.lower()
        base_id = normalize_base(stem)

        is_answer = False
        if re.search(r"[_-](a|ms)[_-]", lower) or "answer" in lower or "markscheme" in lower:
            is_answer = True
        if re.search(r"[_-]ms", lower):
            is_answer = True

        record = {
            "path": str(rel).replace("\\", "/"),
            "file": file_name,
            "id": stem,
            "baseId": base_id,
            "isAnswer": is_answer,
            "subject": subject,
            "year": year,
            "paper": paper,
            "topic": topic,
            "season": season,
            "zone": zone,
            "syllabus": syllabus,
        }
        records.append(record)

    if args.ocr and records:
        print(f"[OCR] Starting OCR on {len(records)} images with {args.workers} worker(s)...")
        with ProcessPoolExecutor(max_workers=args.workers) as ex:
            futures = {ex.submit(extract_text, ROOT / rec["path"]): idx for idx, rec in enumerate(records)}
            for i, fut in enumerate(as_completed(futures), 1):
                text = fut.result()
                idx = futures[fut]
                records[idx]["text"] = text
                if i % 50 == 0 or i == len(records):
                    pct = (i / len(records)) * 100
                    print(f"[OCR] Processed {i}/{len(records)} images ({pct:.1f}%)")

    records.sort(key=lambda r: (r["subject"], r["year"], r["paper"], r["topic"], r["file"]))

    out_path = ROOT / "questions.json"
    with out_path.open("w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=2)

    print(f"Indexed {len(records)} images into {out_path}")

if __name__ == "__main__":
    main()
