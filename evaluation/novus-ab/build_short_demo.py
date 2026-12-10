"""Build the ~18 s evidence clip from assets/demo/story.json.

Numbers in the story come from RESULTS.md (public A/B). No screen recording,
no keys, no banner. Needs `cairosvg` and `ffmpeg`.

    python evaluation/novus-ab/build_short_demo.py            # English
    python evaluation/novus-ab/build_short_demo.py --lang es  # Spanish
"""
from __future__ import annotations

import argparse
import html
import json
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STORY = ROOT / "assets" / "demo" / "story.json"
OUT = ROOT / "docs" / "img"
WIDTH, HEIGHT = 1200, 676  # even height for yuv420p


def frame_svg(scene: dict, lang: str) -> str:
    headline = html.escape(scene["headline"])
    detail = html.escape(scene["detail"])
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}"
  viewBox="0 0 {WIDTH} {HEIGHT}">
  <rect width="{WIDTH}" height="{HEIGHT}" fill="#0e1824"/>
  <rect x="0" y="0" width="12" height="{HEIGHT}" fill="#26b9cf"/>
  <text x="70" y="280" fill="#eef4f4" font-size="56"
        font-family="Arial, Helvetica, sans-serif">{headline}</text>
  <text x="70" y="365" fill="#9fe3d8" font-size="32"
        font-family="Arial, Helvetica, sans-serif">{detail}</text>
  <text x="70" y="620" fill="#8297a5" font-size="22"
        font-family="Arial, Helvetica, sans-serif">Novus RAG · evidence · evaluation/novus-ab</text>
</svg>
"""


def render(story: dict, lang: str) -> None:
    scenes = story["scenes"] if lang == "en" else story["variant_es"]["scenes"]
    suffix = "" if lang == "en" else "-es"
    with tempfile.TemporaryDirectory(prefix="novus-demo-") as tmp:
        work = Path(tmp)
        frames: list[Path] = []
        for index, scene in enumerate(scenes):
            source = work / f"scene-{index:02d}.svg"
            source.write_text(frame_svg(scene, lang), encoding="utf-8")
            frame = work / f"frame-{index:02d}.png"
            subprocess.run(["cairosvg", str(source), "-o", str(frame)], check=True)
            frames.append(frame)
        concat = work / "frames.txt"
        lines = []
        for frame, scene in zip(frames, scenes):
            lines.append(f"file '{frame}'")
            lines.append(f"duration {scene['seconds']}")
        lines.append(f"file '{frames[-1]}'")
        concat.write_text("\n".join(lines) + "\n", encoding="utf-8")

        mp4 = OUT / f"demo-short{suffix}.mp4"
        subprocess.run([
            "ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
            "-i", str(concat), "-c:v", "libx264",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(mp4),
        ], check=True)
        subprocess.run([
            "ffmpeg", "-y", "-loglevel", "error", "-i", str(mp4),
            "-vf", "fps=10,split[a][b];[a]palettegen[p];[b][p]paletteuse",
            "-loop", "0", str(OUT / f"demo-short{suffix}.gif"),
        ], check=True)
        (OUT / f"demo-short{suffix}-poster.png").write_bytes(frames[0].read_bytes())
    print(f"built {OUT / f'demo-short{suffix}.mp4'} and .gif (poster .png)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lang", choices=("en", "es"), default="en")
    args = parser.parse_args()
    render(json.loads(STORY.read_text(encoding="utf-8")), args.lang)


if __name__ == "__main__":
    main()
