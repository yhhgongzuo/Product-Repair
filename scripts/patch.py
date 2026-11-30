"""Prepare a context crop and blend one generated edit back into its scene."""

import argparse
import base64
import hashlib
import io
import json
import math
import os
import sqlite3
import sys
import uuid
from contextlib import closing
from pathlib import Path

from PIL import Image, ImageChops, ImageCms, ImageDraw, ImageFilter, ImageOps


def open_scene(path):
    with Image.open(path) as image:
        image = ImageOps.exif_transpose(image)
        if image.mode == "CMYK" and image.info.get("icc_profile"):
            source = ImageCms.ImageCmsProfile(io.BytesIO(image.info["icc_profile"]))
            return ImageCms.profileToProfile(image, source, ImageCms.createProfile("sRGB"),
                                             outputMode="RGB")
        return image.convert("RGBA" if image.has_transparency_data else "RGB")


def polygon_arg(value):
    try:
        points = [tuple(map(int, pair.split(","))) for pair in value.split()]
        if len(set(points)) < 3 or any(len(point) != 2 for point in points):
            raise ValueError
    except ValueError:
        raise argparse.ArgumentTypeError("Use three or more ordered x,y pixel pairs.")
    return points


def crop_box(size, points):
    width, height = size
    if any(not (0 <= x < width and 0 <= y < height) for x, y in points):
        raise ValueError("Target coordinates fall outside the oriented scene.")
    xs, ys = zip(*points)
    tw, th = max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
    if tw < 2 or th < 2:
        raise ValueError("Target has no usable width or height.")
    cw, ch = math.ceil(tw * 1.30), math.ceil(th * 1.30)
    ratio = min((2/3, 1, 1.5), key=lambda r: abs(math.log(cw / ch / r)))
    # Use a familiar model canvas where it still leaves the product prominent.
    if 0.72 <= cw / ch / ratio <= 1.38:
        cw, ch = max(cw, round(ch * ratio)), max(ch, round(cw / ratio))
    cw, ch = min(cw, width), min(ch, height)
    left = max(0, min(width - cw, (min(xs) + max(xs) + 1 - cw) // 2))
    top = max(0, min(height - ch, (min(ys) + max(ys) + 1 - ch) // 2))
    return left, top, left + cw, top + ch


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def crop_reference(args):
    product = open_scene(args.product)
    left, top, right, bottom = args.box
    if not (0 <= left < right <= product.width and 0 <= top < bottom <= product.height):
        raise ValueError("Reference box must lie inside the oriented product image.")
    with args.out.open("xb") as stream:
        product.crop(args.box).save(stream, format="PNG")
    print(args.out)


def prepare(args):
    scene = open_scene(args.scene)
    box = crop_box(scene.size, args.polygon)
    crop = scene.crop(box)
    mask = Image.new("L", crop.size)
    ImageDraw.Draw(mask).polygon([(x - box[0], y - box[1]) for x, y in args.polygon], fill=255)
    if mask.getbbox() is None:
        raise ValueError("Target polygon is empty.")
    args.job.mkdir(parents=True, exist_ok=False)
    working = crop.rotate(-args.turn, expand=True)
    working.save(args.job / "crop.png")
    # A guide for visual verification only. Never give it to the generator.
    overlay = crop.convert("RGB")
    ImageDraw.Draw(overlay).line(
        [(x - box[0], y - box[1]) for x, y in args.polygon + args.polygon[:1]],
        fill="lime", width=2)
    overlay.save(args.job / "outline.png")
    mask.save(args.job / "mask.png")
    record = dict(scene=str(args.scene.resolve()), sha256=digest(args.scene),
                  box=box, size=scene.size, crop_size=crop.size, clockwise=args.turn)
    (args.job / "job.json").write_text(json.dumps(record, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
    print("Model canvas:", working.size, "from scene box", box)


def original_scene(record):
    scene_path = Path(record["scene"])
    if digest(scene_path) != record["sha256"]:
        raise ValueError("The source scene has changed since preparation.")
    return open_scene(scene_path)


def perimeter_mask(size, width, edges=(True, True, True, True)):
    mask = Image.new("L", size, 0)
    draw = ImageDraw.Draw(mask)
    band = max(1, min(width, (min(size) - 1) // 2))
    left, top, right, bottom = edges
    for inset in range(band + 1):
        rect = (inset * left, inset * top,
                size[0] - 1 - inset * right, size[1] - 1 - inset * bottom)
        if rect[2] >= rect[0] and rect[3] >= rect[1]:
            t = inset / band
            draw.rectangle(rect, fill=round(255 * t * t * (3 - 2 * t)))
    return mask


def polygon_mask(polygons, box):
    left, top, right, bottom = box
    mask = Image.new("L", (right - left, bottom - top))
    draw = ImageDraw.Draw(mask)
    for polygon in polygons:
        if any(not (left <= x < right and top <= y < bottom) for x, y in polygon):
            raise ValueError("Blend polygons must use original scene coordinates inside the job crop.")
        draw.polygon([(x - left, y - top) for x, y in polygon], fill=255)
    return mask


def zoned_mask(args, record):
    box = record["box"]
    if args.core_polygon:
        core = polygon_mask(args.core_polygon, box)
    else:
        with Image.open(args.job / "mask.png") as saved:
            core = saved.convert("L")
    alpha = core.filter(ImageFilter.GaussianBlur(0.85))
    if args.blend_polygon:
        width = args.feather_px or max(1, round(min(core.size) * 0.07))
        # A Gaussian step has a 10%-90% transition about 2.56 radii wide.
        shadow = polygon_mask(args.blend_polygon, box).filter(ImageFilter.GaussianBlur(width / 2.56))
        edges = (box[0] > 0, box[1] > 0,
                 box[2] < record["size"][0], box[3] < record["size"][1])
        shadow = ImageChops.multiply(shadow, perimeter_mask(core.size, width, edges))
        alpha = ImageChops.lighter(alpha, shadow)
    if args.protect_polygon:
        protected = polygon_mask(args.protect_polygon, box)
        # Keep the interior original, with antialiasing along the occlusion line.
        alpha = ImageChops.multiply(alpha, ImageOps.invert(protected.filter(ImageFilter.GaussianBlur(0.85))))
    return alpha


def compose(args):
    record = json.loads((args.job / "job.json").read_text(encoding="utf-8"))
    scene = original_scene(record)
    size = tuple(record["crop_size"])
    edit = open_scene(args.edit).rotate(record.get("clockwise", 0), expand=True)
    scale = min(size[0] / edit.width, size[1] / edit.height)
    if (round(edit.width * scale), round(edit.height * scale)) != size:
        raise ValueError("Direct paste requires matching framing and uniform scale.")
    if edit.mode == "RGBA" and edit.getchannel("A").getextrema() != (255, 255):
        raise ValueError("The generated crop must be opaque.")
    edit = edit.convert("RGB")
    edit_icc, scene_icc = edit.info.get("icc_profile"), scene.info.get("icc_profile")
    if edit_icc != scene_icc:
        def profile(raw):
            return ImageCms.ImageCmsProfile(io.BytesIO(raw)) if raw else ImageCms.createProfile("sRGB")
        edit = ImageCms.profileToProfile(edit, profile(edit_icc), profile(scene_icc))
    edit = edit.resize(size, Image.Resampling.LANCZOS)
    if args.seam == "zoned":
        soft = zoned_mask(args, record)
    elif args.seam == "crop":
        soft = perimeter_mask(size, args.feather_px or min(12, round(min(size) * 0.025)))
    else:
        with Image.open(args.job / "mask.png") as mask:
            blur = min(4, max(0.65, min(size) / 160))
            soft = mask.filter(ImageFilter.GaussianBlur(blur))
    if scene.mode == "RGBA":
        edit.putalpha(scene.crop(record["box"]).getchannel("A"))
    if args.out.suffix.lower() != ".png":
        raise ValueError("Use a new PNG output to preserve original scene pixels.")
    scene.paste(edit, tuple(record["box"][:2]), soft)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("xb") as stream:
        scene.save(stream, format="PNG", icc_profile=scene.info.get("icc_profile"))
    print(args.out)


def publish_preview(page, cache, folder):
    cache.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex
    name = f"ahui-preview-{token}.html"
    output = folder / name
    staging = output.with_suffix(".tmp")
    payload = page.encode("utf-8")
    # Register ownership before creating files. The database also serializes publishers in different chats.
    with closing(sqlite3.connect(cache / "previews.sqlite3", timeout=60)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS previews (id TEXT PRIMARY KEY, folder TEXT, published INTEGER)")
        db.execute("INSERT INTO previews VALUES (?, ?, 0)", (token, str(folder)))
        db.commit()
        db.execute("BEGIN IMMEDIATE")
        try:
            with staging.open("xb") as stream:
                stream.write(payload)
            if digest(staging) != hashlib.sha256(payload).hexdigest():
                raise OSError("Preview failed its write verification.")
            staging.replace(output)
        except Exception:
            staging.unlink(missing_ok=True)
            db.execute("DELETE FROM previews WHERE id = ?", (token,))
            db.commit()
            raise
        db.execute("UPDATE previews SET published = 1 WHERE id = ?", (token,))
        for old_id, old_folder, published in db.execute(
                "SELECT id, folder, published FROM previews WHERE id != ?", (token,)).fetchall():
            old = Path(old_folder) / f"ahui-preview-{uuid.UUID(old_id).hex}.html"
            pending = old.with_suffix(".tmp")
            # An unpublished row without a file may be waiting for this lock.
            if not published and not old.exists() and not pending.exists():
                continue
            try:
                old.unlink(missing_ok=True)
                if not published:
                    pending.unlink(missing_ok=True)
            except OSError as error:
                print(f"Previous preview cleanup will be retried: {error}", file=sys.stderr)
                continue
            db.execute("DELETE FROM previews WHERE id = ?", (old_id,))
    return output


def preview(args):
    after = args.after.resolve()
    record = json.loads((args.job / "job.json").read_text(encoding="utf-8"))
    scene = original_scene(record)
    finished_bytes = after.read_bytes()
    with Image.open(io.BytesIO(finished_bytes)) as finished:
        if finished.format != "PNG" or finished.size != scene.size:
            raise ValueError("Preview requires a full-scene PNG matching the original size.")
        finished.load()

    before = io.BytesIO()
    scene.save(before, format="PNG", icc_profile=scene.info.get("icc_profile"))

    def image_data(content):
        return {"src": "data:image/png;base64," + base64.b64encode(content).decode("ascii")}

    images = {"before": image_data(before.getbuffer()), "after": image_data(finished_bytes),
              "beforeOriginalSize": scene.size}
    folder = {"afterName": after.name, "folderPath": str(after.parent)}
    template = Path(__file__).resolve().parents[1] / "assets" / "preview" / "template.html"
    page = template.read_text(encoding="utf-8").replace("__IMAGE_DATA__", json.dumps(images))
    page = page.replace("__FOLDER_DATA__", json.dumps(folder).replace("<", "\\u003c"))

    if os.name == "nt":
        cache_root = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    else:
        cache_root = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    cache = Path(cache_root) / "ahui-product-repair" / "previews"
    output = publish_preview(page, cache, after.parent if args.in_output_dir else cache)
    print(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prep = commands.add_parser("prepare")
    prep.add_argument("--scene", type=Path, required=True)
    prep.add_argument("--polygon", type=polygon_arg, required=True)
    prep.add_argument("--turn", type=int, choices=(0, 90, 180, 270), default=0,
                      help="Clockwise quarter-turn to make existing print easier to read.")
    prep.add_argument("--job", type=Path, required=True)
    ref = commands.add_parser("crop-reference", help="Crop the product reference at its native resolution.")
    ref.add_argument("--product", type=Path, required=True)
    ref.add_argument("--box", type=int, nargs=4, required=True, metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"))
    ref.add_argument("--out", type=Path, required=True)
    join = commands.add_parser("compose")
    join.add_argument("--job", type=Path, required=True)
    join.add_argument("--edit", type=Path, required=True)
    join.add_argument("--seam", choices=("zoned", "crop", "target"), default="zoned",
                      help="Blend product and shadow separately, or use a legacy seam.")
    for zone in ("core", "blend", "protect"):
        join.add_argument(f"--{zone}-polygon", type=polygon_arg, action="append",
                          help=f"{zone.title()} region in original scene pixels; repeat for separate regions.")
    join.add_argument("--feather-px", type=int, help="Transition width for soft regions or crop edges.")
    join.add_argument("--out", type=Path, required=True)
    view = commands.add_parser("preview", help="Publish a temporary comparison and retire older managed previews")
    view.add_argument("--job", type=Path, required=True)
    view.add_argument("--after", type=Path, required=True)
    view.add_argument("--in-output-dir", action="store_true",
                      help="Place the managed preview beside the PNG when the host requires output-folder links.")
    args = parser.parse_args()
    if args.command == "compose":
        if args.seam != "zoned" and (args.core_polygon or args.blend_polygon or args.protect_polygon):
            parser.error("Polygon overrides require --seam zoned.")
        if args.feather_px is not None and (args.feather_px < 1 or args.seam == "target"
                                            or (args.seam == "zoned" and not args.blend_polygon)):
            parser.error("--feather-px needs a positive width and a crop edge or blend polygon.")
    {"prepare": prepare, "crop-reference": crop_reference, "compose": compose, "preview": preview}[args.command](args)


if __name__ == "__main__":
    main()
