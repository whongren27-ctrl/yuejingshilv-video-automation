"""零积分模拟素材生成器（仅用于本地全流程功能测试与断点续传演练，不连接外部服务、不消耗任何积分）。"""
from __future__ import annotations

import subprocess
import textwrap
from pathlib import Path
from typing import Any

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

from app.asset_matcher import bind_asset_to_shot
from app.models import ProjectState
from app.storage import find_shot, get_project_dir

PALETTES = [
    ((22, 54, 43), (45, 106, 79), (250, 204, 21)),
    ((48, 38, 28), (120, 82, 48), (253, 224, 71)),
    ((24, 44, 58), (52, 98, 122), (167, 243, 208)),
    ((52, 34, 46), (112, 68, 92), (254, 215, 170)),
]


def _load_cjk_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/Library/Fonts/Arial Unicode.ttf",
    ]
    for c in candidates:
        if Path(c).exists():
            try:
                return ImageFont.truetype(c, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def generate_mock_shot_image(state: ProjectState, shot_id: str) -> dict[str, Any]:
    """生成 1080x1920 竖屏模拟分镜图并归档到 01_images（消耗 0 积分）。"""
    shot = find_shot(state, shot_id)
    pdir = get_project_dir(state.project_id)
    tmp_dir = pdir / "03_inbox"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    w, h = 1080, 1920
    bg_top, bg_bot, accent = PALETTES[(shot.index - 1) % len(PALETTES)]
    img = Image.new("RGB", (w, h), bg_top)
    draw = ImageDraw.Draw(img)

    # 渐变底色与构图网格参考线
    for y in range(0, h, 4):
        ratio = y / h
        r = int(bg_top[0] * (1 - ratio) + bg_bot[0] * ratio)
        g = int(bg_top[1] * (1 - ratio) + bg_bot[1] * ratio)
        b = int(bg_top[2] * (1 - ratio) + bg_bot[2] * ratio)
        draw.rectangle([0, y, w, y + 4], fill=(r, g, b))

    # 模拟画面主视觉框与底部 18% 字幕安全区虚线提示
    draw.rounded_rectangle([72, 180, w - 72, 1480], radius=36, outline=(255, 255, 255), width=3)
    draw.line([60, int(h * 0.82), w - 60, int(h * 0.82)], fill=accent, width=3)

    font_tag = _load_cjk_font(34)
    font_big = _load_cjk_font(86)
    font_title = _load_cjk_font(52)
    font_body = _load_cjk_font(34)

    draw.rounded_rectangle([96, 92, 600, 156], radius=18, fill=accent)
    draw.text((120, 103), "MOCK 素材 · 零积分本地测试", fill=(20, 24, 22), font=font_tag)

    draw.text((116, 250), f"{state.project_code.upper()} · {shot.shot_id}", fill=accent, font=font_big)

    y_cursor = 385
    for line in textwrap.wrap(shot.scene_title or "分镜画面测试", width=15):
        draw.text((116, y_cursor), line, fill=(255, 250, 240), font=font_title)
        y_cursor += 70

    y_cursor += 36
    draw.text((116, y_cursor), "【口播文案】", fill=accent, font=font_body)
    y_cursor += 50
    for line in textwrap.wrap(shot.narration or "（无口播）", width=22)[:4]:
        draw.text((116, y_cursor), line, fill=(238, 242, 238), font=font_body)
        y_cursor += 48

    y_cursor += 36
    draw.text((116, y_cursor), "【Image Prompt 摘要】", fill=accent, font=font_body)
    y_cursor += 50
    for line in textwrap.wrap(shot.image_prompt or "Mock prompt", width=36)[:7]:
        draw.text((116, y_cursor), line, fill=(205, 218, 212), font=font_body)
        y_cursor += 44

    draw.text((90, int(h * 0.82) + 24), "▼ 底部 18% 越境食旅双行字幕安全区", fill=accent, font=font_tag)

    tmp_png = tmp_dir / f"_mock_{shot.shot_id}.png"
    img.save(tmp_png, format="PNG")
    return bind_asset_to_shot(
        state,
        shot_id=shot.shot_id,
        source_path=tmp_png,
        asset_kind="image",
        source_label="mock_zero_credit",
        move_source=True,
    )


def generate_mock_shot_video(state: ProjectState, shot_id: str) -> dict[str, Any]:
    """基于已归档的分镜图使用本地静态 FFmpeg 合成带轻微呼吸推镜的模拟 MP4（消耗 0 积分）。"""
    shot = find_shot(state, shot_id)
    pdir = get_project_dir(state.project_id)
    if not shot.image_file or not (pdir / shot.image_file).exists():
        generate_mock_shot_image(state, shot_id)

    src_img = pdir / str(shot.image_file)
    tmp_mp4 = pdir / "03_inbox" / f"_mock_{shot.shot_id}.mp4"
    dur = max(2.0, min(float(shot.duration_sec or 4.0), 10.0))
    ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()

    # 使用 scale + crop 实现平滑推镜动态效果，编码高速 H.264 MP4
    vf = (
        "scale=1160:2062,"
        f"crop=1080:1920:'40+30*sin(2*PI*t/{dur})':'71-45*(t/{dur})',"
        "format=yuv420p"
    )
    cmd = [
        ffmpeg_bin,
        "-y",
        "-loop", "1",
        "-i", str(src_img),
        "-t", f"{dur:.2f}",
        "-r", "30",
        "-vf", vf,
        "-c:v", "libx264",
        "-preset", "ultrafast",
        "-crf", "23",
        "-pix_fmt", "yuv420p",
        str(tmp_mp4),
    ]
    subprocess.run(cmd, check=True, capture_output=True)

    return bind_asset_to_shot(
        state,
        shot_id=shot.shot_id,
        source_path=tmp_mp4,
        asset_kind="video",
        source_label="mock_zero_credit",
        move_source=True,
    )
