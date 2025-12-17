"""Math-only index builder mirroring the physics CLI."""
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

parser = argparse.ArgumentParser(
    description="Build math-only questions JSON (optional OCR)."
)
parser.add_argument(
    "--math-dir",
    default="Math AA",
    help="Directory (relative to this script) that holds the Math AA sources.",
)
parser.add_argument(
    "--out",
    default="math_questions.json",
    help="Output JSON file name (default: math_questions.json).",
)
parser.add_argument(
    "--ocr",
    action="store_true",
    help="Extract OCR text for each image (requires Pillow + pytesseract).",
)
parser.add_argument(
    "--ocr-lang",
    default="eng",
    help="Language hint passed to Tesseract (default: eng).",
)
parser.add_argument(
    "--workers",
    type=int,
    default=max(1, cpu_count() // 2),
    help="Parallel workers for OCR (default: half cores).",
)
args = parser.parse_args()

ROOT = Path(__file__).resolve().parent
MATH_ROOT = ROOT / args.math_dir
IMAGE_EXTS = {".png", ".jpg", ".jpeg"}


def normalize_text(text: str) -> str:
    return " ".join(text.split())


def normalize_base(stem: str) -> str:
    s = stem.lower()
    s = s.replace("marksheme", "markscheme")
    s = s.replace("section-b", "sectionb")
    parts = re.split(r"[_-]+", s)

    paper = None
    zone = None
    level = None
    sectionb = False
    qnum = None

    for tok in parts:
        m = re.match(r"paper(\d+)", tok)
        if m:
            paper = m.group(1)
        m = re.match(r"tz(\d+)", tok)
        if m:
            zone = m.group(1)
        if tok in {"hl", "sl"}:
            level = tok
        if tok == "sectionb":
            sectionb = True
        m = re.match(r"q(\d+)", tok)
        if m:
            qnum = m.group(1)
        m = re.match(r"ms(\d+)", tok)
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

    m = re.search(r"(?:q|ms)(\d+)", s)
    if m:
        return f"q{m.group(1)}"

    return re.sub(r"\s+", "_", s)


def extract_text(image_path: Path) -> str:
    if not (Image and pytesseract):
        return ""
    try:
        with Image.open(image_path) as img:
            img = img.convert("L")
            text = pytesseract.image_to_string(
                img,
                lang=args.ocr_lang,
                config="--oem 1 --psm 6 -c preserve_interword_spaces=1",
            )
            return normalize_text(text)
    except Exception:
        return ""


def main() -> None:
    if not MATH_ROOT.exists():
        raise SystemExit(f"Math directory '{args.math_dir}' not found relative to {ROOT}")

    if args.ocr and (Image is None or pytesseract is None):
        print("[WARN] --ocr requested but Pillow/pytesseract not available. Skipping OCR.")
        args.ocr = False

    records = []
    image_paths = [p for p in MATH_ROOT.rglob("*") if p.suffix.lower() in IMAGE_EXTS]

    for path in image_paths:
        rel_root = path.relative_to(ROOT)
        rel_math = path.relative_to(MATH_ROOT)
        parts = rel_math.parts

        if len(parts) < 2:
            continue

        year = 0
        paper = "Unknown"
        topic = "Unknown"
        season = "Unknown"
        zone = "No Zone"

        if parts[0].isdigit() and len(parts[0]) == 4:
            year = int(parts[0])
            if len(parts) >= 2:
                paper = parts[1]
            if len(parts) >= 3:
                topic = parts[2]
            if len(parts) >= 4:
                season = parts[3]
            if len(parts) >= 5:
                zone = parts[4]
        else:
            m = re.search(r"(20[0-9]{2})", path.stem)
            if m:
                year = int(m.group(1))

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
            "path": str(rel_root).replace("\\", "/"),
            "file": file_name,
            "id": stem,
            "baseId": base_id,
            "isAnswer": is_answer,
            "subject": "Math AA",
            "year": year,
            "paper": paper,
            "topic": topic,
            "season": season,
            "zone": zone,
            "syllabus": "Math AA",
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

    records.sort(key=lambda r: (r["year"], r["paper"], r["topic"], r["file"]))

    out_path = ROOT / args.out
    with out_path.open("w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=2)

    print(f"Indexed {len(records)} Math AA images into {out_path}")


if __name__ == "__main__":
    main()
