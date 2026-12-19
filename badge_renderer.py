import math
from pathlib import Path
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps, ImageSequence

_VIGNETTE_MASK_CACHE: dict[tuple[int, int], Image.Image] = {}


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


def _render_bridge_stage_3d(side: str, width: int, height: int) -> tuple[Image.Image, tuple[float, float]]:
    """Render the Howling Abyss diagonal mini-bridge with an isometric glowing rune pedestal
    for a standing 3D hero. Returns (stage_rgba, hero_foot_center_xy).
    """
    ss = 4
    W, H = max(80, int(width) * ss), max(60, int(height) * ss)
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    # Diagonal bridge endpoints (generous headroom & side margins so jumping heroes never clip!)
    p_blue = (W * 0.30, H * 0.82)
    p_red = (W * 0.72, H * 0.57)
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


def _get_edge_mask(w: int, h: int) -> Image.Image:
    key = (w, h)
    cached = _VIGNETTE_MASK_CACHE.get(key)
    if cached is not None:
        return cached
    edge = max(12, int(min(w, h) * 0.14))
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
    """Fast C-level edge feathering for semi-transparent VFX fog so wide auras never form a hard box."""
    w, h = fr.size
    alpha = fr.getchannel("A")
    # Quick check: only feather if border actually has non-zero alpha
    if alpha.getpixel((0, h // 2)) == 0 and alpha.getpixel((w // 2, 0)) == 0 and alpha.getpixel((w - 1, h // 2)) == 0 and alpha.getpixel((w // 2, h - 1)) == 0:
        return fr
    edge_mask = _get_edge_mask(w, h)
    # Keep solid core pixels (alpha >= 195) sharp, feather semi-transparent VFX fog cleanly to 0
    feathered = ImageChops.multiply(alpha, edge_mask)
    solid_mask = alpha.point(lambda a: 255 if a >= 195 else 0)
    final_alpha = Image.composite(alpha, feathered, solid_mask)
    out = fr.copy()
    out.putalpha(final_alpha)
    return out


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
    stage, (foot_x, foot_y) = _render_bridge_stage_3d(side, width, height)
    is_blue = side == "blue"

    im = Image.open(anim_path)
    im.load()
    raw_ms = int(im.info.get("duration", 17) or 17)
    if 15 <= raw_ms <= 18:
        interval_s = 1.0 / 60.0
    elif 7 <= raw_ms <= 9:
        interval_s = 1.0 / 120.0
    else:
        interval_s = max(1.0 / 120.0, min(0.12, raw_ms / 1000.0))

    # Load all frames first so we can auto-measure exact opaque body bounds & foot baseline
    raw_frames: list[Image.Image] = []
    for raw_frame in ImageSequence.Iterator(im):
        fr = _feather_vfx_edges(raw_frame.convert("RGBA"))
        if not is_blue:
            # Mirror horizontally on Red side so hero faces down-left along the bridge
            fr = ImageOps.mirror(fr)
        raw_frames.append(fr)

    if not raw_frames:
        return [stage], interval_s

    fw0, fh0 = raw_frames[0].size
    # Sample densely across the full motion cycle to guarantee ZERO clipping even at jump apex
    step = max(1, len(raw_frames) // 48)
    ux0, uy0, ux1, uy1 = fw0, fh0, 0, 0   # full visible union (ears/stars/weapons, alpha >= 48)
    bx0, by0, bx1, by1 = fw0, fh0, 0, 0   # solid core body (alpha >= 200)
    foot_ys: list[int] = []
    for fr in raw_frames[::step]:
        alpha_ch = fr.getchannel("A")
        vis_bb = alpha_ch.point(lambda a: 255 if a >= 48 else 0).getbbox()
        if vis_bb:
            ux0 = min(ux0, vis_bb[0])
            uy0 = min(uy0, vis_bb[1])
            ux1 = max(ux1, vis_bb[2])
            uy1 = max(uy1, vis_bb[3])
        core_bb = alpha_ch.point(lambda a: 255 if a >= 200 else 0).getbbox()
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

    # Anchor point inside the glowing oval pedestal
    anchor_x = foot_x
    anchor_y = foot_y + height * 0.045
    body_cx = (bx0 + bx1) * 0.5
    body_h = max(1.0, float(by1 - by0))

    # Distances from (body_cx, median_foot_y) to all 4 extremes of full animation union
    reach_up = max(1.0, float(median_foot_y - uy0))
    reach_down = max(1.0, float(uy1 - median_foot_y))
    reach_left = max(1.0, float(body_cx - ux0))
    reach_right = max(1.0, float(ux1 - body_cx))

    margin = 3.0
    avail_up = max(16.0, anchor_y - margin)
    avail_down = max(8.0, height - anchor_y - margin)
    avail_left = max(16.0, anchor_x - margin)
    avail_right = max(16.0, width - anchor_x - margin)

    # Ideal body height (~48% of badge) clamped strictly so NO frame ever clips any edge
    desired_scale = (height * 0.48) / body_h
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

    frames: list[Image.Image] = []
    for fr in raw_frames:
        fr_scaled = fr.resize((scaled_w, scaled_h), Image.Resampling.LANCZOS)
        composed = stage.copy()
        # Safe alpha_composite supporting slight negative/overflow offsets via crop
        sx0 = max(0, -px)
        sy0 = max(0, -py)
        dx0 = max(0, px)
        dy0 = max(0, py)
        cw = min(scaled_w - sx0, composed.width - dx0)
        ch = min(scaled_h - sy0, composed.height - dy0)
        if cw > 0 and ch > 0:
            composed.alpha_composite(fr_scaled, (dx0, dy0), (sx0, sy0, sx0 + cw, sy0 + ch))
        frames.append(composed)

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
