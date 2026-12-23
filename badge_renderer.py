from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
from pathlib import Path
from typing import Callable
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps, ImageSequence

_VIGNETTE_MASK_CACHE: dict[tuple[int, int], Image.Image] = {}
_STAGE_IMG_CACHE: dict[tuple[str, int, int], tuple[Image.Image, tuple[float, float]]] = {}
_STAGE_DIR = Path(__file__).resolve().parent / "assets" / "stage"
_METRICS_MEM_CACHE: dict[tuple[str, int, int], dict] = {}
_SOLID_ALPHA_LUT = [255 if a >= 195 else 0 for a in range(256)]
_VIS_ALPHA_LUT = [255 if a >= 135 else 0 for a in range(256)]
_CORE_ALPHA_LUT = [255 if a >= 200 else 0 for a in range(256)]
# Suppress low-alpha dark charcoal fog (alpha < 120 & max_rgb < 70) that forms dirty grey boxes on light UI
_SMOKE_ALPHA_KEEP_LUT = [
    255 if a >= 130 else int(round(255.0 * ((max(0, a - 55) / 75.0) ** 1.6)))
    for a in range(256)
]
_BRIGHT_VFX_KEEP_LUT = [
    255 if v >= 85 else int(round(255.0 * ((max(0, v - 28) / 57.0) ** 1.3)))
    for v in range(256)
]


def _lerp_color(c1: tuple[int, ...], c2: tuple[int, ...], t: float) -> tuple[int, ...]:
    t = max(0.0, min(1.0, t))
    return tuple(int(round(a + (b - a) * t)) for a, b in zip(c1, c2))


def _create_metallic_ring_mask(size: int, outer_r: float, inner_r: float) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(mask)
    cx = cy = size / 2.0
    d.ellipse((cx - outer_r, cy - outer_r, cx + outer_r, cy + outer_r), fill=255)
    d.ellipse((cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r), fill=0)
    return mask


def _create_vertical_gradient(
    size: int,
    top_col: tuple[int, int, int, int],
    mid_col: tuple[int, int, int, int],
    bot_col: tuple[int, int, int, int],
) -> Image.Image:
    grad = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    px = grad.load()
    for y in range(size):
        t = y / max(1, size - 1)
        if t < 0.45:
            col = _lerp_color(top_col, mid_col, t / 0.45)
        else:
            col = _lerp_color(mid_col, bot_col, (t - 0.45) / 0.55)
        for x in range(size):
            px[x, y] = col
    return grad


def _draw_diamond(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    fill=None,
    outline=None,
    width: int = 1,
) -> None:
    pts = [
        (cx, cy - ry),
        (cx + rx, cy),
        (cx, cy + ry),
        (cx - rx, cy),
    ]
    draw.polygon(pts, fill=fill, outline=outline)
    if outline and width > 1:
        draw.line(pts + [pts[0]], fill=outline, width=width, joint="curve")


def _render_bridge_stage_from_asset(
    side: str, width: int, height: int
) -> tuple[Image.Image, tuple[float, float]] | None:
    """Render the Howling Abyss diagonal bridge using pre-keyed high-res transparent PNG stage assets."""
    is_blue = side == "blue"
    asset_path = _STAGE_DIR / ("bridge_blue.png" if is_blue else "bridge_red.png")
    if not asset_path.exists():
        return None
    cache_key = (side, int(width), int(height))
    cached = _STAGE_IMG_CACHE.get(cache_key)
    if cached is not None:
        return cached[0].copy(), cached[1]

    try:
        src = Image.open(asset_path).convert("RGBA")
    except Exception:
        return None

    W, H = max(80, int(width)), max(60, int(height))
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    if is_blue:
        # Lower-left ice-blue tip anchor (hero cleanly covers the entire blue shrine end)
        ped_rx, ped_ry = 0.215, 0.925
        glow_outer = (12, 182, 255, 118)
        glow_inner = (90, 232, 255, 165)
    else:
        # Upper-right crimson-red deck anchor (matched visual exposed bridge length to Blue side)
        ped_rx, ped_ry = 0.768, 0.305
        glow_outer = (238, 48, 72, 118)
        glow_inner = (255, 114, 128, 165)

    # Identical bridge scale & placement on both Blue and Red sides (100% symmetrical)
    # Leave generous bottom & side margin so soft drop shadow & pedestal glow never clip window edges
    target_h = int(round(H * 0.47))
    target_w = int(round(target_h * src.width / src.height))
    if target_w > int(W * 0.60):
        target_w = int(round(W * 0.60))
        target_h = int(round(target_w * src.height / src.width))
    bx = int(round((W - target_w) * 0.50))
    by = int(round(H * 0.91 - target_h))

    bx = max(14, min(bx, W - target_w - 14))
    by = max(10, min(by, H - target_h - 16))
    bridge = src.resize((max(1, target_w), max(1, target_h)), Image.Resampling.LANCZOS)
    fx = bx + target_w * ped_rx
    fy = by + target_h * ped_ry

    # Soft floating shadow hugging the Freljord stone bridge silhouette (border-feathered to alpha 0)
    sh_alpha = bridge.getchannel("A").point(lambda a: int(a * 0.44))
    sh_img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    black = Image.new("RGBA", bridge.size, (0, 0, 0, 255))
    black.putalpha(sh_alpha)
    sh_img.paste(black, (bx, min(H - 1, by + max(3, int(H * 0.020)))))
    sh_img = sh_img.filter(ImageFilter.GaussianBlur(radius=max(3.0, H * 0.020)))
    edge_mask_stage = _get_edge_mask(W, H, edge_ratio=0.07)
    sh_img.putalpha(ImageChops.multiply(sh_img.getchannel("A"), edge_mask_stage))
    canvas.alpha_composite(sh_img)

    # Luminous Blue/Red radial aura behind the active shrine (border-feathered to alpha 0)
    aura = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ad = ImageDraw.Draw(aura)
    rx, ry = W * 0.145, H * 0.082
    ad.ellipse((fx - rx * 1.20, fy - ry * 1.20, fx + rx * 1.20, fy + ry * 1.20), fill=glow_outer)
    ad.ellipse((fx - rx * 0.72, fy - ry * 0.72, fx + rx * 0.72, fy + ry * 0.72), fill=glow_inner)
    aura = aura.filter(ImageFilter.GaussianBlur(radius=max(3.5, H * 0.032)))
    aura.putalpha(ImageChops.multiply(aura.getchannel("A"), edge_mask_stage))
    canvas.alpha_composite(aura)

    canvas.alpha_composite(bridge, (bx, by))
    _STAGE_IMG_CACHE[cache_key] = (canvas, (fx, fy))
    return canvas.copy(), (fx, fy)


def _render_bridge_stage_3d(side: str, width: int, height: int) -> tuple[Image.Image, tuple[float, float]]:
    """Render the Howling Abyss diagonal mini-bridge with an isometric glowing rune pedestal
    for a standing 3D hero. Returns (stage_rgba, hero_foot_center_xy).
    """
    asset_stage = _render_bridge_stage_from_asset(side, width, height)
    if asset_stage is not None:
        return asset_stage

    ss = 4
    W, H = max(80, int(width) * ss), max(60, int(height) * ss)
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    # Diagonal bridge endpoints (generous headroom for both blue & red standing 3D heroes)
    p_blue = (W * 0.29, H * 0.84)
    p_red = (W * 0.72, H * 0.62)
    p_mid = ((p_blue[0] + p_red[0]) * 0.5, (p_blue[1] + p_red[1]) * 0.5)

    is_blue = side == "blue"
    hero_foot = p_blue if is_blue else p_red
    enemy_pos = p_red if is_blue else p_blue

    if is_blue:
        glow_outer = (12, 178, 248, 125)
        glow_inner = (95, 232, 255, 200)
        pedestal_rim = (78, 212, 255, 235)
        bridge_near = (20, 56, 86, 230)
        bridge_far = (14, 20, 32, 205)
        enemy_core = (155, 58, 68, 130)
        enemy_ring = (145, 114, 68, 165)
    else:
        glow_outer = (232, 52, 74, 125)
        glow_inner = (255, 116, 128, 200)
        pedestal_rim = (255, 104, 120, 235)
        bridge_near = (74, 24, 34, 230)
        bridge_far = (14, 20, 32, 205)
        enemy_core = (45, 136, 184, 130)
        enemy_ring = (145, 114, 68, 165)

    dx = p_red[0] - p_blue[0]
    dy = p_red[1] - p_blue[1]
    length = math.hypot(dx, dy)
    ux, uy = dx / length, dy / length
    nx, ny = -uy, ux

    bridge_half_w = H * 0.068

    # 1. Soft shadow under bridge
    shadow_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow_layer)
    sh_hw = bridge_half_w * 1.5
    sd.polygon(
        [
            (p_blue[0] + nx * sh_hw, p_blue[1] + ny * sh_hw),
            (p_red[0] + nx * sh_hw, p_red[1] + ny * sh_hw),
            (p_red[0] - nx * sh_hw, p_red[1] - ny * sh_hw),
            (p_blue[0] - nx * sh_hw, p_blue[1] - ny * sh_hw),
        ],
        fill=(0, 0, 0, 145),
    )
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=H * 0.036))
    canvas.alpha_composite(shadow_layer)

    # 2. Segmented bridge body with gold rails
    bridge_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    bd = ImageDraw.Draw(bridge_layer)
    steps = 18
    for i in range(steps):
        t0, t1 = i / steps, (i + 1) / steps
        tm = (t0 + t1) * 0.5
        dist_t = tm if is_blue else (1.0 - tm)
        col = _lerp_color(bridge_near, bridge_far, dist_t ** 0.85)
        x0, y0 = p_blue[0] + dx * t0, p_blue[1] + dy * t0
        x1, y1 = p_blue[0] + dx * t1, p_blue[1] + dy * t1
        bd.polygon(
            [
                (x0 + nx * bridge_half_w, y0 + ny * bridge_half_w),
                (x1 + nx * bridge_half_w, y1 + ny * bridge_half_w),
                (x1 - nx * bridge_half_w, y1 - ny * bridge_half_w),
                (x0 - nx * bridge_half_w, y0 - ny * bridge_half_w),
            ],
            fill=col,
        )

    bd.line([p_blue, p_red], fill=(200, 170, 110, 75), width=max(2, int(H * 0.012)))
    rail_w = max(2, int(H * 0.015))
    rail_col = (186, 152, 92, 215)
    rail_outer = bridge_half_w * 1.03
    for sign in (1, -1):
        bd.line(
            [
                (p_blue[0] + nx * rail_outer * sign, p_blue[1] + ny * rail_outer * sign),
                (p_red[0] + nx * rail_outer * sign, p_red[1] + ny * rail_outer * sign),
            ],
            fill=rail_col,
            width=rail_w,
        )

    # Center Howling Abyss small diamond
    mid_r = H * 0.048
    _draw_diamond(
        bd,
        p_mid[0],
        p_mid[1],
        mid_r,
        mid_r * 0.78,
        fill=(14, 22, 34, 245),
        outline=(200, 170, 110, 215),
        width=max(2, int(H * 0.012)),
    )
    canvas.alpha_composite(bridge_layer)

    # 3. Opposite muted nexus crystal (perspective flattened diamond)
    ex, ey = enemy_pos
    erx, ery = H * 0.115, H * 0.072
    ed = ImageDraw.Draw(canvas)
    _draw_diamond(
        ed,
        ex,
        ey,
        erx,
        ery,
        fill=(14, 20, 30, 235),
        outline=enemy_ring,
        width=max(2, int(H * 0.014)),
    )
    _draw_diamond(ed, ex, ey, erx * 0.48, ery * 0.48, fill=enemy_core)

    # 4. Isometric glowing rune pedestal under the hero's feet
    fx, fy = hero_foot
    prx = H * 0.215
    pry = H * 0.098

    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((fx - prx * 1.45, fy - pry * 1.55, fx + prx * 1.45, fy + pry * 1.55), fill=glow_outer)
    gd.ellipse((fx - prx * 1.05, fy - pry * 1.05, fx + prx * 1.05, fy + pry * 1.05), fill=glow_inner)
    glow = glow.filter(ImageFilter.GaussianBlur(radius=H * 0.048))
    canvas.alpha_composite(glow)

    pd = ImageDraw.Draw(canvas)
    # Dark stone disc + champagne-gold & side-energy rings
    pd.ellipse(
        (fx - prx, fy - pry, fx + prx, fy + pry),
        fill=(12, 20, 32, 235),
        outline=(208, 178, 118, 240),
        width=max(2, int(H * 0.016)),
    )
    pd.ellipse(
        (fx - prx * 0.80, fy - pry * 0.78, fx + prx * 0.80, fy + pry * 0.78),
        outline=pedestal_rim,
        width=max(2, int(H * 0.012)),
    )

    stage = canvas.resize((int(width), int(height)), Image.Resampling.LANCZOS)
    return stage, (fx / ss, fy / ss)


def _get_edge_mask(w: int, h: int, edge_ratio: float = 0.16) -> Image.Image:
    edge = max(12, int(round(min(w, h) * edge_ratio)))
    key = (w, h, edge)
    cached = _VIGNETTE_MASK_CACHE.get(key)
    if cached is not None:
        return cached
    mask = Image.new("L", (w, h), 255)
    mpx = mask.load()
    for y in range(h):
        dy = min(y, h - 1 - y)
        if dy >= edge:
            for x in range(edge):
                t = x / float(edge)
                v = int(round(255.0 * t * t * (3.0 - 2.0 * t)))
                mpx[x, y] = v
                mpx[w - 1 - x, y] = v
        else:
            for x in range(w):
                dx = min(x, w - 1 - x)
                d = min(dx, dy)
                t = d / float(edge)
                mpx[x, y] = int(round(255.0 * t * t * (3.0 - 2.0 * t)))
    _VIGNETTE_MASK_CACHE[key] = mask
    return mask


def _feather_vfx_edges(fr: Image.Image) -> Image.Image:
    """Clean low-alpha dark charcoal fog and feather border-touching VFX so no square box ever appears."""
    w, h = fr.size
    r, g, b, alpha = fr.split()
    bb = alpha.getbbox()
    if not bb:
        return fr
    touches_border = bb[0] == 0 or bb[1] == 0 or bb[2] >= w or bb[3] >= h
    if not touches_border:
        return fr

    # 1. Remove low-alpha dark charcoal haze (keeps bright orange flames/sparks & solid hero silhouette intact)
    max_rgb = ImageChops.lighter(ImageChops.lighter(r, g), b)
    keep_weight = ImageChops.lighter(
        alpha.point(_SMOKE_ALPHA_KEEP_LUT),
        max_rgb.point(_BRIGHT_VFX_KEEP_LUT),
    )
    cleaned_alpha = ImageChops.multiply(alpha, keep_weight)

    # 2. Smoothstep border feathering on semi-transparent outer VFX so frame borders fade cleanly to 0
    edge_mask = _get_edge_mask(w, h, edge_ratio=0.18)
    feathered = ImageChops.multiply(cleaned_alpha, edge_mask)
    solid_mask = cleaned_alpha.point(_SOLID_ALPHA_LUT)
    final_alpha = Image.composite(cleaned_alpha, feathered, solid_mask)
    out = fr.copy()
    out.putalpha(final_alpha)
    return out


def _interval_from_im(im: Image.Image) -> float:
    raw_ms = int(im.info.get("duration", 17) or 17)
    if 15 <= raw_ms <= 18:
        return 1.0 / 60.0
    if 7 <= raw_ms <= 9:
        return 1.0 / 120.0
    return max(1.0 / 120.0, min(0.12, raw_ms / 1000.0))


def _metrics_from_frames(frames_iter, fw0: int, fh0: int, n_frames: int, interval_s: float) -> dict:
    step = max(1, n_frames // 48)
    ux0, uy0, ux1, uy1 = fw0, fh0, 0, 0
    bx0, by0, bx1, by1 = fw0, fh0, 0, 0
    foot_ys: list[int] = []
    for idx, fr in enumerate(frames_iter):
        if idx % step != 0:
            continue
        alpha_ch = fr.getchannel("A")
        vis_bb = alpha_ch.point(_VIS_ALPHA_LUT).getbbox()
        if vis_bb:
            ux0 = min(ux0, vis_bb[0])
            uy0 = min(uy0, vis_bb[1])
            ux1 = max(ux1, vis_bb[2])
            uy1 = max(uy1, vis_bb[3])
        core_bb = alpha_ch.point(_CORE_ALPHA_LUT).getbbox()
        if core_bb:
            bx0 = min(bx0, core_bb[0])
            by0 = min(by0, core_bb[1])
            bx1 = max(bx1, core_bb[2])
            by1 = max(by1, core_bb[3])
            foot_ys.append(core_bb[3])

    if ux1 <= ux0 or uy1 <= uy0:
        ux0, uy0, ux1, uy1 = 0, 0, fw0, fh0
    if bx1 <= bx0 or by1 <= by0:
        bx0, by0, bx1, by1 = ux0, uy0, ux1, uy1
    foot_ys.sort()
    median_foot_y = foot_ys[len(foot_ys) // 2] if foot_ys else by1
    return {
        "fw": fw0,
        "fh": fh0,
        "ux0": ux0,
        "uy0": uy0,
        "ux1": ux1,
        "uy1": uy1,
        "bx0": bx0,
        "by0": by0,
        "bx1": bx1,
        "by1": by1,
        "foot_y": median_foot_y,
        "interval_s": interval_s,
    }


def _load_metrics_cache_file(cache_path: Path) -> dict:
    try:
        if cache_path.exists():
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _save_metrics_cache_file(cache_path: Path, data: dict) -> None:
    try:
        tmp = cache_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
        tmp.replace(cache_path)
    except Exception:
        pass


def get_cached_3d_metrics(anim_path: Path) -> dict | None:
    try:
        st = anim_path.stat()
    except OSError:
        return None
    mkey = (str(anim_path.resolve()), st.st_size, st.st_mtime_ns)
    if mkey in _METRICS_MEM_CACHE:
        return _METRICS_MEM_CACHE[mkey]
    cache_path = anim_path.parent / ".metrics_cache.json"
    disk = _load_metrics_cache_file(cache_path)
    entry = disk.get(anim_path.name)
    if (
        isinstance(entry, dict)
        and entry.get("size") == st.st_size
        and entry.get("mtime_ns") == st.st_mtime_ns
        and "fw" in entry
    ):
        _METRICS_MEM_CACHE[mkey] = entry
        return entry
    return None


def store_3d_metrics(anim_path: Path, metrics: dict) -> None:
    try:
        st = anim_path.stat()
    except OSError:
        return
    entry = dict(metrics)
    entry["size"] = st.st_size
    entry["mtime_ns"] = st.st_mtime_ns
    mkey = (str(anim_path.resolve()), st.st_size, st.st_mtime_ns)
    _METRICS_MEM_CACHE[mkey] = entry
    cache_path = anim_path.parent / ".metrics_cache.json"
    disk = _load_metrics_cache_file(cache_path)
    disk[anim_path.name] = entry
    _save_metrics_cache_file(cache_path, disk)


def compute_3d_metrics_for_file(anim_path: Path) -> dict:
    cached = get_cached_3d_metrics(anim_path)
    if cached is not None:
        return cached
    im = Image.open(anim_path)
    im.load()
    interval_s = _interval_from_im(im)
    n_frames = max(1, int(getattr(im, "n_frames", 1) or 1))
    fw0, fh0 = im.size
    step = max(1, n_frames // 48)
    ux0, uy0, ux1, uy1 = fw0, fh0, 0, 0
    bx0, by0, bx1, by1 = fw0, fh0, 0, 0
    foot_ys: list[int] = []
    for idx, raw_frame in enumerate(ImageSequence.Iterator(im)):
        if idx % step != 0:
            continue
        fr = _feather_vfx_edges(raw_frame.convert("RGBA"))
        alpha_ch = fr.getchannel("A")
        vis_bb = alpha_ch.point(_VIS_ALPHA_LUT).getbbox()
        if vis_bb:
            ux0 = min(ux0, vis_bb[0])
            uy0 = min(uy0, vis_bb[1])
            ux1 = max(ux1, vis_bb[2])
            uy1 = max(uy1, vis_bb[3])
        core_bb = alpha_ch.point(_CORE_ALPHA_LUT).getbbox()
        if core_bb:
            bx0 = min(bx0, core_bb[0])
            by0 = min(by0, core_bb[1])
            bx1 = max(bx1, core_bb[2])
            by1 = max(by1, core_bb[3])
            foot_ys.append(core_bb[3])
    if ux1 <= ux0 or uy1 <= uy0:
        ux0, uy0, ux1, uy1 = 0, 0, fw0, fh0
    if bx1 <= bx0 or by1 <= by0:
        bx0, by0, bx1, by1 = ux0, uy0, ux1, uy1
    foot_ys.sort()
    median_foot_y = foot_ys[len(foot_ys) // 2] if foot_ys else by1
    metrics = {
        "fw": fw0,
        "fh": fh0,
        "ux0": ux0,
        "uy0": uy0,
        "ux1": ux1,
        "uy1": uy1,
        "bx0": bx0,
        "by0": by0,
        "bx1": bx1,
        "by1": by1,
        "foot_y": median_foot_y,
        "interval_s": interval_s,
    }
    store_3d_metrics(anim_path, metrics)
    return metrics


def _compute_placement(
    metrics: dict,
    is_blue: bool,
    foot_x: float,
    foot_y: float,
    width: int,
    height: int,
) -> tuple[int, int, int, int, bool]:
    fw0 = int(metrics["fw"])
    fh0 = int(metrics["fh"])
    ux0, uy0, ux1, uy1 = int(metrics["ux0"]), int(metrics["uy0"]), int(metrics["ux1"]), int(metrics["uy1"])
    bx0, by0, bx1, by1 = int(metrics["bx0"]), int(metrics["by0"]), int(metrics["bx1"]), int(metrics["by1"])
    median_foot_y = int(metrics["foot_y"])

    if not is_blue:
        ux0, ux1 = fw0 - ux1, fw0 - ux0
        bx0, bx1 = fw0 - bx1, fw0 - bx0

    anchor_x = foot_x
    anchor_y = foot_y + height * 0.045
    body_cx = (bx0 + bx1) * 0.5
    body_h = max(1.0, float(by1 - by0))

    reach_up = max(1.0, float(median_foot_y - uy0))
    reach_down = max(1.0, float(uy1 - median_foot_y))
    reach_left = max(1.0, float(body_cx - ux0))
    reach_right = max(1.0, float(ux1 - body_cx))

    margin = 3.0
    avail_up = max(20.0, anchor_y - margin)
    avail_down = max(8.0, height - anchor_y - margin)
    avail_left = max(20.0, anchor_x - margin)
    avail_right = max(20.0, width - anchor_x - margin)

    desired_scale = (height * 0.62) / body_h
    scale_factor = min(
        desired_scale,
        avail_up / reach_up,
        avail_down / reach_down,
        avail_left / reach_left,
        avail_right / reach_right,
    )

    scaled_w = max(1, int(round(fw0 * scale_factor)))
    scaled_h = max(1, int(round(fh0 * scale_factor)))
    px = int(round(anchor_x - body_cx * scale_factor))
    py = int(round(anchor_y - median_foot_y * scale_factor))
    return scaled_w, scaled_h, px, py, scale_factor > 1.08


def _compose_single_frame(
    fr_rgba: Image.Image,
    stage: Image.Image,
    is_blue: bool,
    scaled_w: int,
    scaled_h: int,
    px: int,
    py: int,
    need_sharpen: bool,
) -> Image.Image:
    fr_scaled = fr_rgba.resize((scaled_w, scaled_h), Image.Resampling.LANCZOS)
    fr_scaled = _feather_vfx_edges(fr_scaled)
    if not is_blue:
        fr_scaled = ImageOps.mirror(fr_scaled)
    if need_sharpen:
        r, g, b, a = fr_scaled.split()
        rgb_sharp = Image.merge("RGB", (r, g, b)).filter(
            ImageFilter.UnsharpMask(radius=0.9, percent=115, threshold=2)
        )
        sr, sg, sb = rgb_sharp.split()
        fr_scaled = Image.merge("RGBA", (sr, sg, sb, a))
    composed = stage.copy()
    sx0 = max(0, -px)
    sy0 = max(0, -py)
    dx0 = max(0, px)
    dy0 = max(0, py)
    cw = min(scaled_w - sx0, composed.width - dx0)
    ch = min(scaled_h - sy0, composed.height - dy0)
    if cw > 0 and ch > 0:
        if sx0 > 0 or sy0 > 0 or (sx0 + cw) < scaled_w or (sy0 + ch) < scaled_h:
            # Ensure clipped hero VFX never creates a straight hard edge along the window border
            sub = fr_scaled.crop((sx0, sy0, sx0 + cw, sy0 + ch))
            sub_a = sub.getchannel("A")
            win_edge = _get_edge_mask(cw, ch, edge_ratio=0.12)
            sub_solid = sub_a.point(_SOLID_ALPHA_LUT)
            sub.putalpha(Image.composite(sub_a, ImageChops.multiply(sub_a, win_edge), sub_solid))
            composed.alpha_composite(sub, (dx0, dy0))
        else:
            composed.alpha_composite(fr_scaled, (dx0, dy0))
    return composed


def _to_premult_bgra(img: Image.Image) -> bytes:
    return img.convert("RGBa").tobytes("raw", "BGRa")


def render_3d_bridge_first_frame_bgra(
    side: str,
    anim_path: Path,
    width: int,
    height: int,
) -> tuple[bytes, float]:
    """Fast first-frame preview (<120ms) for instant side display while full animation streams in."""
    stage, (foot_x, foot_y) = _render_bridge_stage_3d(side, width, height)
    is_blue = side == "blue"
    im = Image.open(anim_path)
    im.load()
    interval_s = _interval_from_im(im)
    fr0 = im.convert("RGBA")
    metrics = get_cached_3d_metrics(anim_path)
    if metrics is None:
        metrics = _metrics_from_frames([_feather_vfx_edges(fr0)], fr0.width, fr0.height, 1, interval_s)
    scaled_w, scaled_h, px, py, need_sharpen = _compute_placement(metrics, is_blue, foot_x, foot_y, width, height)
    composed = _compose_single_frame(fr0, stage, is_blue, scaled_w, scaled_h, px, py, need_sharpen)
    return _to_premult_bgra(composed), interval_s


def render_3d_bridge_all_frames_bgra(
    side: str,
    anim_path: Path,
    width: int,
    height: int,
    cancel_check: Callable[[], bool] | None = None,
) -> tuple[list[bytes], float] | None:
    """Stream-decode and multithread-composite all frames directly to premultiplied BGRA bytes
    with bounded in-flight memory (no full 440x440 raw_frames list held in RAM).
    """
    metrics = compute_3d_metrics_for_file(anim_path)
    if cancel_check and cancel_check():
        return None
    stage, (foot_x, foot_y) = _render_bridge_stage_3d(side, width, height)
    is_blue = side == "blue"
    scaled_w, scaled_h, px, py, need_sharpen = _compute_placement(metrics, is_blue, foot_x, foot_y, width, height)

    im = Image.open(anim_path)
    im.load()
    interval_s = _interval_from_im(im)
    n_total = max(1, int(getattr(im, "n_frames", 1) or 1))
    # Cap decoded BGRA frame buffer (~350MB max) on extreme 1500-3600 frame dances while keeping exact real-time playback speed
    stride = max(1, (n_total + 999) // 1000)
    if stride > 1:
        interval_s *= stride

    def _work(fr: Image.Image) -> bytes:
        return _to_premult_bgra(
            _compose_single_frame(fr, stage, is_blue, scaled_w, scaled_h, px, py, need_sharpen)
        )

    workers = max(2, min(4, os.cpu_count() or 2))
    max_inflight = workers * 3
    frames_bgra: list[bytes] = []
    inflight: list = []

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for idx, raw_frame in enumerate(ImageSequence.Iterator(im)):
            if stride > 1 and (idx % stride) != 0:
                continue
            if cancel_check and cancel_check():
                for f in inflight:
                    f.cancel()
                return None
            fr_rgba = raw_frame.convert("RGBA")
            inflight.append(pool.submit(_work, fr_rgba))
            if len(inflight) >= max_inflight:
                frames_bgra.append(inflight.pop(0).result())
        for fut in inflight:
            if cancel_check and cancel_check():
                return None
            frames_bgra.append(fut.result())

    if not frames_bgra:
        frames_bgra.append(_to_premult_bgra(stage))
    return frames_bgra, interval_s


def render_3d_bridge_dual_frames_bgra(
    anim_path: Path,
    width: int,
    height: int,
    cancel_check: Callable[[], bool] | None = None,
) -> tuple[list[bytes], list[bytes], float] | None:
    """Single-decode dual-side (Blue + Red) streaming builder for preview mode."""
    metrics = compute_3d_metrics_for_file(anim_path)
    if cancel_check and cancel_check():
        return None
    stage_b, (fx_b, fy_b) = _render_bridge_stage_3d("blue", width, height)
    stage_r, (fx_r, fy_r) = _render_bridge_stage_3d("red", width, height)
    pl_b = _compute_placement(metrics, True, fx_b, fy_b, width, height)
    pl_r = _compute_placement(metrics, False, fx_r, fy_r, width, height)

    im = Image.open(anim_path)
    im.load()
    interval_s = _interval_from_im(im)
    n_total = max(1, int(getattr(im, "n_frames", 1) or 1))
    stride = max(1, (n_total + 799) // 800)
    if stride > 1:
        interval_s *= stride

    def _work(fr: Image.Image) -> tuple[bytes, bytes]:
        b_img = _compose_single_frame(fr, stage_b, True, *pl_b)
        r_img = _compose_single_frame(fr, stage_r, False, *pl_r)
        return _to_premult_bgra(b_img), _to_premult_bgra(r_img)

    workers = max(2, min(4, os.cpu_count() or 2))
    max_inflight = workers * 3
    blue_bgra: list[bytes] = []
    red_bgra: list[bytes] = []
    inflight: list = []

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for idx, raw_frame in enumerate(ImageSequence.Iterator(im)):
            if stride > 1 and (idx % stride) != 0:
                continue
            if cancel_check and cancel_check():
                for f in inflight:
                    f.cancel()
                return None
            fr_rgba = raw_frame.convert("RGBA")
            inflight.append(pool.submit(_work, fr_rgba))
            if len(inflight) >= max_inflight:
                b, r = inflight.pop(0).result()
                blue_bgra.append(b)
                red_bgra.append(r)
        for fut in inflight:
            if cancel_check and cancel_check():
                return None
            b, r = fut.result()
            blue_bgra.append(b)
            red_bgra.append(r)

    if not blue_bgra:
        blue_bgra.append(_to_premult_bgra(stage_b))
        red_bgra.append(_to_premult_bgra(stage_r))
    return blue_bgra, red_bgra, interval_s


def render_3d_bridge_frames(
    side: str,
    anim_path: Path,
    width: int,
    height: int,
) -> tuple[list[Image.Image], float]:
    """Composite a looping transparent 3D hero animation standing on the Howling Abyss mini-bridge.

    Blue side: hero stands on bottom-left pedestal facing toward top-right.
    Red side: hero stands on top-right pedestal (horizontally mirrored, facing bottom-left).
    Returns (rgba_frames, frame_interval_seconds).
    """
    metrics = compute_3d_metrics_for_file(anim_path)
    stage, (foot_x, foot_y) = _render_bridge_stage_3d(side, width, height)
    is_blue = side == "blue"
    scaled_w, scaled_h, px, py, need_sharpen = _compute_placement(metrics, is_blue, foot_x, foot_y, width, height)

    im = Image.open(anim_path)
    im.load()
    interval_s = _interval_from_im(im)

    frames: list[Image.Image] = []
    for raw_frame in ImageSequence.Iterator(im):
        fr_rgba = raw_frame.convert("RGBA")
        frames.append(
            _compose_single_frame(fr_rgba, stage, is_blue, scaled_w, scaled_h, px, py, need_sharpen)
        )

    if not frames:
        return [stage], interval_s
    return frames, interval_s


def render_bridge_badge(
    side: str,
    avatar_path: Path | None,
    width: int,
    height: int,
) -> Image.Image:
    """Fallback static 2D Champie medallion badge on the Howling Abyss mini-bridge."""
    ss = 4
    W, H = max(64, int(width) * ss), max(48, int(height) * ss)
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    p_blue = (W * 0.30, H * 0.64)
    p_red = (W * 0.72, H * 0.35)
    p_mid = ((p_blue[0] + p_red[0]) * 0.5, (p_blue[1] + p_red[1]) * 0.5)

    is_blue = side == "blue"
    hero_pos = p_blue if is_blue else p_red
    enemy_pos = p_red if is_blue else p_blue

    if is_blue:
        glow_outer = (10, 175, 245, 115)
        glow_inner = (70, 220, 255, 175)
        ring_tint = (80, 212, 255, 220)
        bridge_near = (22, 54, 82, 230)
        bridge_far = (16, 22, 34, 210)
        enemy_core = (155, 58, 68, 125)
        enemy_ring = (140, 108, 64, 155)
    else:
        glow_outer = (232, 52, 74, 115)
        glow_inner = (255, 108, 120, 175)
        ring_tint = (255, 102, 118, 220)
        bridge_near = (72, 26, 36, 230)
        bridge_far = (16, 22, 34, 210)
        enemy_core = (45, 132, 178, 125)
        enemy_ring = (140, 108, 64, 155)

    dx = p_red[0] - p_blue[0]
    dy = p_red[1] - p_blue[1]
    length = math.hypot(dx, dy)
    nx, ny = -dy / length, dx / length

    bridge_half_w = H * 0.088
    shadow_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow_layer)
    sh_hw = bridge_half_w * 1.45
    sd.polygon(
        [
            (p_blue[0] + nx * sh_hw, p_blue[1] + ny * sh_hw),
            (p_red[0] + nx * sh_hw, p_red[1] + ny * sh_hw),
            (p_red[0] - nx * sh_hw, p_red[1] - ny * sh_hw),
            (p_blue[0] - nx * sh_hw, p_blue[1] - ny * sh_hw),
        ],
        fill=(0, 0, 0, 145),
    )
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=H * 0.045))
    canvas.alpha_composite(shadow_layer)

    bridge_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    bd = ImageDraw.Draw(bridge_layer)
    steps = 18
    for i in range(steps):
        t0, t1 = i / steps, (i + 1) / steps
        tm = (t0 + t1) * 0.5
        dist_t = tm if is_blue else (1.0 - tm)
        col = _lerp_color(bridge_near, bridge_far, dist_t ** 0.85)
        x0, y0 = p_blue[0] + dx * t0, p_blue[1] + dy * t0
        x1, y1 = p_blue[0] + dx * t1, p_blue[1] + dy * t1
        bd.polygon(
            [
                (x0 + nx * bridge_half_w, y0 + ny * bridge_half_w),
                (x1 + nx * bridge_half_w, y1 + ny * bridge_half_w),
                (x1 - nx * bridge_half_w, y1 - ny * bridge_half_w),
                (x0 - nx * bridge_half_w, y0 - ny * bridge_half_w),
            ],
            fill=col,
        )

    bd.line([p_blue, p_red], fill=(200, 170, 110, 72), width=max(2, int(H * 0.015)))
    rail_w = max(2, int(H * 0.018))
    rail_col = (182, 148, 88, 210)
    rail_outer = bridge_half_w * 1.02
    for sign in (1, -1):
        bd.line(
            [
                (p_blue[0] + nx * rail_outer * sign, p_blue[1] + ny * rail_outer * sign),
                (p_red[0] + nx * rail_outer * sign, p_red[1] + ny * rail_outer * sign),
            ],
            fill=rail_col,
            width=rail_w,
        )

    mid_r = H * 0.062
    _draw_diamond(
        bd,
        p_mid[0],
        p_mid[1],
        mid_r,
        mid_r,
        fill=(14, 22, 34, 245),
        outline=(200, 170, 110, 215),
        width=max(2, int(H * 0.014)),
    )
    _draw_diamond(bd, p_mid[0], p_mid[1], mid_r * 0.42, mid_r * 0.42, fill=(208, 178, 120, 185))

    ex, ey = enemy_pos
    er = H * 0.118
    canvas.alpha_composite(bridge_layer)
    ed = ImageDraw.Draw(canvas)
    _draw_diamond(ed, ex, ey, er, er, fill=(14, 20, 30, 235), outline=enemy_ring, width=max(2, int(H * 0.016)))
    _draw_diamond(ed, ex, ey, er * 0.46, er * 0.46, fill=enemy_core)

    hx, hy = hero_pos
    avatar_r = H * 0.255
    glow_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow_layer)
    gd.ellipse((hx - avatar_r * 1.26, hy - avatar_r * 1.26, hx + avatar_r * 1.26, hy + avatar_r * 1.26), fill=glow_outer)
    gd.ellipse((hx - avatar_r * 1.08, hy - avatar_r * 1.08, hx + avatar_r * 1.08, hy + avatar_r * 1.08), fill=glow_inner)
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=avatar_r * 0.22))
    canvas.alpha_composite(glow_layer)

    diam = int(round(avatar_r * 2))
    medallion = Image.new("RGBA", (diam, diam), (0, 0, 0, 0))
    src = None
    if avatar_path and avatar_path.exists():
        try:
            src = Image.open(avatar_path).convert("RGBA")
            sw, sh = src.size
            crop_side = int(min(sw, sh) / 1.08)
            cx0, cy0 = (sw - crop_side) // 2, (sh - crop_side) // 2
            src = src.crop((cx0, cy0, cx0 + crop_side, cy0 + crop_side)).resize((diam, diam), Image.Resampling.LANCZOS)
        except Exception:
            src = None
    if src is None:
        # Built-in zero-asset glowing Hextech crystal emblem (used when no custom avatars are present)
        src = Image.new("RGBA", (diam, diam), (10, 18, 30, 255) if is_blue else (32, 12, 18, 255))
        sd = ImageDraw.Draw(src)
        cm = diam / 2.0
        _draw_diamond(
            sd,
            cm,
            cm,
            diam * 0.28,
            diam * 0.34,
            fill=(70, 215, 255, 240) if is_blue else (255, 96, 114, 240),
            outline=(244, 224, 174, 255),
            width=max(2, int(diam * 0.03)),
        )
        _draw_diamond(
            sd,
            cm,
            cm - diam * 0.03,
            diam * 0.13,
            diam * 0.17,
            fill=(230, 250, 255, 230) if is_blue else (255, 228, 232, 230),
        )

    ring_thick = max(4, int(round(diam * 0.072)))
    inner_clip_r = (diam / 2.0) - ring_thick * 0.72
    circle_mask = Image.new("L", (diam, diam), 0)
    c_mid = diam / 2.0
    ImageDraw.Draw(circle_mask).ellipse(
        (c_mid - inner_clip_r, c_mid - inner_clip_r, c_mid + inner_clip_r, c_mid + inner_clip_r),
        fill=255,
    )
    medallion.paste(src, (0, 0), circle_mask)

    inner_rim = _create_metallic_ring_mask(diam, inner_clip_r + ring_thick * 0.2, inner_clip_r - ring_thick * 0.35)
    medallion.paste(Image.new("RGBA", (diam, diam), (8, 12, 20, 200)), (0, 0), inner_rim)

    gold_mask = _create_metallic_ring_mask(diam, diam / 2.0 - ring_thick * 0.25, inner_clip_r)
    gold_grad = _create_vertical_gradient(diam, (246, 224, 168, 255), (200, 170, 110, 255), (114, 86, 40, 255))
    medallion.paste(gold_grad, (0, 0), gold_mask)

    accent_mask = _create_metallic_ring_mask(diam, diam / 2.0, diam / 2.0 - max(2, ring_thick * 0.32))
    medallion.paste(Image.new("RGBA", (diam, diam), ring_tint), (0, 0), accent_mask)

    canvas.alpha_composite(medallion, (int(round(hx - diam / 2.0)), int(round(hy - diam / 2.0))))
    return canvas.resize((int(width), int(height)), Image.Resampling.LANCZOS)


def _load_ui_font(size_px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for cand in (
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\msyhl.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\segoeui.ttf",
    ):
        if Path(cand).exists():
            try:
                return ImageFont.truetype(cand, size_px)
            except Exception:
                pass
    return ImageFont.load_default()


def render_hextech_menu_states(
    entries: list[tuple[int, str, bool]],
) -> tuple[int, int, list[tuple[int, int, int, int, int]], dict[int, bytes]]:
    """Render a sleek Hextech dark-obsidian & antique-gold floating context menu at 2x SS.

    entries: list of (cmd_id, label, is_danger). Use cmd_id == 0 for a subtle gold separator.
    Returns (width, height, hit_rects[(x0, y0, x1, y1, cmd_id)], bgra_by_hover_cmd_id).
    hover_cmd_id == -1 is the resting state.
    """
    ss = 2
    pad_outer = 10   # space for soft floating shadow
    card_w = 148
    pad_x = 8
    pad_y = 7
    row_h = 30
    sep_h = 9
    radius = 8

    # Compute layout in logical pixels
    cur_y = pad_outer + pad_y
    layout: list[tuple[int, str, bool, int, int]] = []
    hit_rects: list[tuple[int, int, int, int, int]] = []
    for cmd_id, label, is_danger in entries:
        if cmd_id == 0:
            layout.append((0, "", False, cur_y, cur_y + sep_h))
            cur_y += sep_h
        else:
            y0, y1 = cur_y, cur_y + row_h
            layout.append((cmd_id, label, is_danger, y0, y1))
            hit_rects.append((pad_outer + pad_x, y0, pad_outer + card_w - pad_x, y1, cmd_id))
            cur_y += row_h
    card_h = (cur_y - pad_outer) + pad_y
    total_w = card_w + pad_outer * 2
    total_h = card_h + pad_outer * 2

    W, H = total_w * ss, total_h * ss
    po = pad_outer * ss
    cw, ch = card_w * ss, card_h * ss
    rad = radius * ss

    # Pre-render static dark-obsidian glass card + drop shadow + Hextech gold frame
    base = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sh)
    sd.rounded_rectangle(
        (po, po + 2 * ss, po + cw, po + ch + 2 * ss),
        radius=rad,
        fill=(0, 0, 0, 155),
    )
    sh = sh.filter(ImageFilter.GaussianBlur(radius=5 * ss))
    base.alpha_composite(sh)

    cd = ImageDraw.Draw(base)
    cd.rounded_rectangle(
        (po, po, po + cw, po + ch),
        radius=rad,
        fill=(11, 18, 29, 236),
        outline=(200, 170, 110, 195),
        width=max(2, ss),
    )
    # Subtle inner bevel highlight line
    cd.rounded_rectangle(
        (po + ss, po + ss, po + cw - ss, po + ch - ss),
        radius=max(2, rad - ss),
        outline=(240, 224, 180, 38),
        width=1,
    )

    font = _load_ui_font(13 * ss)

    def _build_state(hover_cmd: int) -> bytes:
        img = base.copy()
        d = ImageDraw.Draw(img)
        for cmd_id, label, is_danger, y0, y1 in layout:
            if cmd_id == 0:
                sy = int((y0 + y1) * 0.5 * ss)
                d.line(
                    [(po + 12 * ss, sy), (po + cw - 12 * ss, sy)],
                    fill=(200, 170, 110, 58),
                    width=max(1, ss // 2),
                )
                continue

            rx0 = (pad_outer + pad_x) * ss
            ry0 = y0 * ss
            rx1 = (pad_outer + card_w - pad_x) * ss
            ry1 = y1 * ss
            is_hov = cmd_id == hover_cmd

            if is_hov:
                if is_danger:
                    fill_col = (155, 36, 52, 130)
                    rim_col = (255, 110, 126, 175)
                    txt_col = (255, 226, 230, 255)
                else:
                    fill_col = (200, 170, 110, 56)
                    rim_col = (218, 188, 128, 155)
                    txt_col = (248, 240, 218, 255)
                d.rounded_rectangle(
                    (rx0, ry0 + ss, rx1, ry1 - ss),
                    radius=5 * ss,
                    fill=fill_col,
                    outline=rim_col,
                    width=max(1, ss // 2),
                )
            else:
                txt_col = (232, 148, 156, 240) if is_danger else (216, 212, 198, 245)

            bbox = d.textbbox((0, 0), label, font=font)
            th = bbox[3] - bbox[1]
            tx = rx0 + 12 * ss
            ty = ry0 + ((ry1 - ry0) - th) // 2 - bbox[1]
            d.text((tx, ty), label, font=font, fill=txt_col)

        down = img.resize((total_w, total_h), Image.Resampling.LANCZOS)
        return _to_premult_bgra(down)

    states: dict[int, bytes] = {-1: _build_state(-1)}
    for _, _, _, _, cmd_id in hit_rects:
        states[cmd_id] = _build_state(cmd_id)
    return total_w, total_h, hit_rects, states
