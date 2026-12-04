"""Prepare PDF/raster evidence without inferring a schematic or a land pattern."""

import argparse
import sys
from pathlib import Path

from _shared import sha256, write_json

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}


def _pages(expression: str, count: int) -> list[int]:
    numbers = set()
    for item in expression.split(","):
        ends = item.split("-")
        if len(ends) not in (1, 2) or any(not n.isdecimal() for n in ends):
            raise ValueError("--pages 使用 1 起始页码，如 2,7-9")
        start, end = int(ends[0]), int(ends[-1])
        if not 1 <= start <= end <= count:
            raise ValueError(f"页码 {item} 不在 1 至 {count} 范围")
        numbers.update(range(start, end + 1))
    return sorted(numbers)


def _image(source: Path, output: Path, crop):
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise ValueError("位图证据需要 Pillow") from exc

    with Image.open(source) as original:
        if getattr(original, "n_frames", 1) != 1:
            raise ValueError("多页位图请先拆成单页，避免漏读")
        image = ImageOps.exif_transpose(original)
        width, height = image.size
        if crop is None:
            crop = (0, 0, width, height)
        x0, y0, x1, y1 = crop
        if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
            raise ValueError("裁图区域必须在 EXIF 方向校正后的原图以内")
        output.mkdir()
        region = image.crop(crop)
        if region.mode not in ("1", "L", "LA", "P", "RGB", "RGBA", "I", "I;16"):
            region = region.convert("RGB")
        region.save(output / "image.png")
        return {"input_type": "raster", "image": "image.png",
                "image_size_px": region.size, "source_size_px": (width, height),
                "crop_px": crop, "coordinates": "top-left pixels after EXIF orientation"}


def _pdf(source: Path, output: Path, pages, dpi: int):
    try:
        import pymupdf
    except ImportError as exc:
        raise ValueError("PDF 证据需要 PyMuPDF") from exc
    if not 72 <= dpi <= 600:
        raise ValueError("PDF 渲染 DPI 须在 72 至 600")
    with pymupdf.open(source) as doc:
        if doc.needs_pass:
            raise ValueError("PDF 需要解密后的可读副本")
        review = _pages(pages, len(doc)) if pages else []
        inventory = []
        if not review:
            for page in doc:
                text = page.get_text(sort=True)
                inventory.append({"page": page.number + 1, "characters": len(text.strip()),
                                  "head": " ".join(text.split())[:160]})
        output.mkdir()
        pages_data = []
        for index in review:
            page = doc[index - 1]
            prefix = f"p{index:03d}"
            text = page.get_text(sort=True)
            (output / f"{prefix}.txt").write_text(text, encoding="utf-8", newline="\n")
            png = output / f"{prefix}.png"
            page.get_pixmap(dpi=dpi, alpha=False).save(png)
            words = []
            for *bounds, word, block, line, order in page.get_text("words", sort=True):
                rect = pymupdf.Rect(bounds) * page.rotation_matrix
                words.append({"text": word, "box_pt": [round(v, 3) for v in rect],
                              "block": block, "line": line, "word": order})
            write_json(output / f"{prefix}.words.json", words)
            pages_data.append({"page": index, "image": png.name, "text": f"{prefix}.txt",
                               "words": f"{prefix}.words.json", "characters": len(text.strip()),
                               "raster_review_needed": not bool(text.strip())})
        return {"input_type": "pdf", "page_count": len(doc), "inventory": inventory, "pages": pages_data,
                "dpi": dpi, "coordinates": "rotated page, top-left, PDF points (72 per inch)"}


def prepare(source: Path, output: Path, *, pages=None, dpi=220, crop=None):
    if not source.is_file():
        raise ValueError(f"找不到证据文件 {source}")
    if output.exists() or output.is_symlink():
        raise ValueError(f"请指定新的证据目录 {output}")
    digest = sha256(source)
    suffix = source.suffix.lower()
    if suffix == ".pdf":
        if crop is not None:
            raise ValueError("PDF 请选页，--crop 仅用于位图")
        data = _pdf(source, output, pages, dpi)
    elif suffix in IMAGE_SUFFIXES:
        if pages is not None:
            raise ValueError("--pages 仅用于 PDF")
        data = _image(source, output, crop)
    else:
        raise ValueError("输入须为 PDF、PNG、JPG、WebP、BMP 或单帧 TIFF")
    write_json(output / "evidence.json", {"source": str(source.resolve()), "sha256": digest, **data})
    return data


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="提取 PDF 文字和页图，或准备位图底图。不会推断电气连线。")
    parser.add_argument("source", type=Path)
    parser.add_argument("--out", type=Path, required=True, help="新证据目录")
    parser.add_argument("--pages", help="PDF 物理页码，从 1 开始，如 2,7-9。不指定仅生成索引。")
    parser.add_argument("--dpi", type=int, default=220)
    parser.add_argument("--crop", nargs=4, type=int, metavar=("X0", "Y0", "X1", "Y1"))
    args = parser.parse_args(argv)
    try:
        report = prepare(args.source, args.out, pages=args.pages, dpi=args.dpi, crop=args.crop)
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"证据准备失败：{exc}", file=sys.stderr)
        return 2
    print(f"{args.out / 'evidence.json'}（{report['input_type']}，原文件未改）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
