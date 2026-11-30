"""Stage the painted elder fox parts and chair cushion for the Remotion test."""
from pathlib import Path
import sys

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageOps


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from animation.cozy_burrow_intro import ART, SIZE
from animation.elder_fox_test import BODY_MASK, FRONT_MASK, HEAD_MASK, HIND_MASK, TAIL_MASK, layer


def cutout(art, polygon, feather):
    image = art.copy()
    alpha = Image.new("L", image.size)
    ImageDraw.Draw(alpha).polygon(polygon, fill=255)
    image.putalpha(alpha.filter(ImageFilter.GaussianBlur(feather)))
    return image


def main():
    destination = ROOT / "remotion/public/cozy-burrow/chair-rig"
    destination.mkdir(parents=True, exist_ok=True)
    art = ImageOps.fit(Image.open(ART / "interior.png").convert("RGBA"), SIZE, Image.Resampling.LANCZOS)
    art.save(destination / "room.png")
    cushion = [(815,366),(842,361),(912,360),(949,364),(979,380),(977,411),(956,418),
               (844,417),(815,406)]
    cutout(art, cushion, 4).save(destination / "cushion.png")
    fox = Image.open(ART / "elder-fox.png").convert("RGBA")
    parts = [("body", BODY_MASK, 15), ("head", HEAD_MASK, 18), ("tail", TAIL_MASK, 15),
             ("front", FRONT_MASK, 6), ("hind", HIND_MASK, 6)]
    for name, polygon, feather in parts:
        piece = layer(fox, polygon, feather)
        if name in {"front", "hind"}:
            pw, ph = piece.size
            # Keep enough ankle paint for the separate foot to overlap the shin.
            knee = Image.new("L", piece.size)
            ImageDraw.Draw(knee).rectangle((0, 0, pw, round(804/887*ph)), fill=255)
            knee = knee.filter(ImageFilter.GaussianBlur(2.1))
            foot = piece.copy()
            sole = Image.new("L", piece.size)
            ImageDraw.Draw(sole).rectangle((0, round(771/887*ph), pw, ph), fill=255)
            foot.putalpha(ImageChops.multiply(foot.getchannel("A"), sole.filter(ImageFilter.GaussianBlur(1.9))))
            foot.save(destination / f"{name}-foot.png")
            ImageEnhance.Brightness(foot).enhance(.72).save(destination / f"far-{name}-foot.png")
            piece.putalpha(ImageChops.multiply(piece.getchannel("A"), knee))
            ImageEnhance.Brightness(piece).enhance(.72).save(destination / f"far-{name}.png")
        piece.save(destination / f"{name}.png")
    print(f"Staged the editable fox and chair layers in {destination}")


if __name__ == "__main__":
    main()
