"""Convert 60fps transparent ProRes .mov exports into tightly-framed,
foot-aligned 120fps transparent animated WebP sprites.
"""
import argparse
import subprocess
import sys
import tempfile
import time
from pathlib import Path
import imageio_ffmpeg
from PIL import Image


def convert_one(mov_path: Path, out_webp: Path, target_size: int = 440) -> dict:
    t0 = time.perf_counter()
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        # Step 1: Extract sampled frames (~12 frames) to quickly compute union core body bbox
        sample_cmd = [
            ffmpeg, "-y", "-i", str(mov_path),
            "-vf", "fps=6",
            "-pix_fmt", "rgba",
            str(td_path / "s_%03d.png"),
        ]
        subprocess.run(sample_cmd, check=True, capture_output=True)
        samples = [Image.open(p).convert("RGBA") for p in sorted(td_path.glob("s_*.png"))]
        if not samples:
            raise RuntimeError(f"No frames extracted from {mov_path}")

        w0, h0 = samples[0].size
        bx0, by0, bx1, by1 = w0, h0, 0, 0
        for fr in samples:
            # Solid opaque core (ignore faint ground shadow & far flying particles)
            core = fr.getchannel("A").point(lambda a: 255 if a >= 180 else 0)
            bb = core.getbbox()
            if bb:
                bx0 = min(bx0, bb[0])
                by0 = min(by0, bb[1])
                bx1 = max(bx1, bb[2])
                by1 = max(by1, bb[3])

        if bx1 <= bx0 or by1 <= by0:
            bx0, by0, bx1, by1 = 0, 0, w0, h0

        # Compute square crop centered horizontally on body, with foot baseline aligned to ~85% height
        bw = bx1 - bx0
        bh = by1 - by0
        pad_x = max(24, int(bw * 0.14))
        pad_top = max(30, int(bh * 0.18))
        # Foot bottom sits at ~85% of final crop height => bottom margin ~15% of total crop side
        raw_side = max(bw + pad_x * 2, int((bh + pad_top) / 0.85))
        side = min(w0, h0, max(120, raw_side))

        cx = (bx0 + bx1) * 0.5
        sx0 = int(round(cx - side * 0.5))
        sx0 = max(0, min(w0 - side, sx0))

        # Place core bottom (by1) near 85% down the crop square so hero feet always land on pedestal!
        sy0 = int(round(by1 - side * 0.85))
        sy0 = max(0, min(h0 - side, sy0))

        # Preserve native ProRes resolution up to target_size (never wastefully downscale to tiny 220px)
        out_size = min(side, target_size)

        # Step 2: Dual-channel synchronized optical-flow 120fps interpolation (RGB + Alpha -> alphamerge)
        vf = (
            f"[0:v]crop={side}:{side}:{sx0}:{sy0},"
            f"scale={out_size}:{out_size}:flags=lanczos,format=rgba,split=2[c][a];"
            f"[c]format=rgb24,minterpolate=fps=120:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1[c120];"
            f"[a]alphaextract,minterpolate=fps=120:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1[a120];"
            f"[c120][a120]alphamerge,format=rgba[out]"
        )
        interp_dir = td_path / "f120"
        interp_dir.mkdir()
        cmd = [
            ffmpeg, "-y", "-i", str(mov_path),
            "-filter_complex", vf,
            "-map", "[out]",
            "-pix_fmt", "rgba",
            str(interp_dir / "f_%04d.png"),
        ]
        subprocess.run(cmd, check=True, capture_output=True)
        frame_paths = sorted(interp_dir.glob("f_*.png"))
        frames = [Image.open(p).convert("RGBA") for p in frame_paths]

        out_webp.parent.mkdir(parents=True, exist_ok=True)
        tmp_webp = out_webp.with_suffix(".tmp.webp")
        frames[0].save(
            tmp_webp,
            save_all=True,
            append_images=frames[1:],
            duration=8,  # exact 120.0 fps
            loop=0,
            lossless=False,
            quality=92,
            method=4,
        )
        tmp_webp.replace(out_webp)
        return {
            "out": str(out_webp),
            "frames": len(frames),
            "kb": round(out_webp.stat().st_size / 1024, 1),
            "crop": (sx0, sy0, side),
            "sec": round(time.perf_counter() - t0, 2),
        }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mov", help="Input transparent ProRes .mov path")
    parser.add_argument("out", help="Output 120fps animated .webp path")
    parser.add_argument("--size", type=int, default=440)
    args = parser.parse_args()
    info = convert_one(Path(args.mov), Path(args.out), target_size=args.size)
    print(info)


if __name__ == "__main__":
    main()
