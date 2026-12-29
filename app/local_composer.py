"""内置零收费 API 本地配音、字幕与样片合成引擎（Edge-TTS / macOS say + Pillow 中文字幕渲染 + 静态 FFmpeg）。

用途：
1. 在提交给 Antigravity 深度精修前，或在不消耗任何积分的模拟验收中，一键生成包含中文口播、双行高亮字幕、水印、SRT/ASS 字幕文件及无字幕纯净版的 1080x1920 MP4 样片。
2. 使用 Pillow 直接调用 macOS 系统苹方字体渲染透明字幕图层并通过 FFmpeg overlay 叠加，彻底规避静态 FFmpeg 缺少 libass 导致中文字幕乱码的问题。
"""
from __future__ import annotations

import asyncio
import math
import struct
import subprocess
import wave
from pathlib import Path
from typing import Any

import edge_tts
import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

from app.antigravity_bridge import generate_post_production_package
from app.models import ProjectState, ShotRecord, now_iso
from app.storage import get_project_dir, save_project_state


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for p in (
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
    ):
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _format_srt_time(sec: float) -> str:
    ms = int(round(max(0.0, sec) * 1000))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _format_ass_time(sec: float) -> str:
    cs = int(round(max(0.0, sec) * 100))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _probe_audio_duration(ffmpeg_bin: str, audio_path: Path, fallback: float = 4.0) -> float:
    """用 ffmpeg 解码为 pcm 统计精确时长，不依赖外部 ffprobe。"""
    try:
        res = subprocess.run(
            [ffmpeg_bin, "-v", "error", "-i", str(audio_path), "-f", "s16le", "-ac", "1", "-ar", "24000", "-"],
            capture_output=True,
            check=True,
        )
        samples = len(res.stdout) // 2
        if samples > 0:
            return round(samples / 24000.0, 3)
    except Exception:
        pass
    return fallback


def _write_fallback_tone_wav(wav_path: Path, duration_sec: float = 3.5) -> None:
    """极端离线且无系统语音时的柔和提示音轨兜底，保证测试永不失败。"""
    sr = 24000
    n = int(sr * duration_sec)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(n):
            t = i / sr
            env = min(1.0, t / 0.15) * min(1.0, (duration_sec - t) / 0.25)
            val = int(2200 * env * math.sin(2 * math.pi * 440.0 * t))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))


async def _synthesize_shot_voiceover(
    ffmpeg_bin: str,
    text: str,
    voice: str,
    rate: str,
    out_wav: Path,
    prefer_offline_mock: bool = False,
    fallback_duration: float = 4.5,
) -> tuple[float, str]:
    """优先使用免费 edge-tts 合成中文旁白；若离线或指定 mock 则回退至 macOS say 或静音轻音轨。"""
    clean_text = text.strip()
    if not clean_text:
        _write_fallback_tone_wav(out_wav, duration_sec=fallback_duration)
        return fallback_duration, "silent_placeholder"

    if not prefer_offline_mock:
        tmp_mp3 = out_wav.with_suffix(".mp3")
        try:
            comm = edge_tts.Communicate(clean_text, voice=voice, rate=rate)
            await asyncio.wait_for(comm.save(str(tmp_mp3)), timeout=20)
            subprocess.run(
                [ffmpeg_bin, "-y", "-v", "error", "-i", str(tmp_mp3), "-ar", "48000", "-ac", "2", str(out_wav)],
                check=True,
            )
            dur = _probe_audio_duration(ffmpeg_bin, out_wav, fallback=fallback_duration)
            return dur, f"edge_tts:{voice}"
        except Exception:
            pass

    # 回退至 macOS 原生 /usr/bin/say
    tmp_aiff = out_wav.with_suffix(".aiff")
    try:
        subprocess.run(
            ["/usr/bin/say", "-o", str(tmp_aiff), clean_text],
            check=True,
            capture_output=True,
            timeout=15,
        )
        subprocess.run(
            [ffmpeg_bin, "-y", "-v", "error", "-i", str(tmp_aiff), "-ar", "48000", "-ac", "2", str(out_wav)],
            check=True,
        )
        tmp_aiff.unlink(missing_ok=True)
        dur = _probe_audio_duration(ffmpeg_bin, out_wav, fallback=fallback_duration)
        return dur, "macos_say"
    except Exception:
        tmp_aiff.unlink(missing_ok=True)
        _write_fallback_tone_wav(out_wav, duration_sec=fallback_duration)
        return fallback_duration, "offline_mock_audio"


def _render_subtitle_overlay_png(
    shot: ShotRecord,
    brand_title: str,
    out_png: Path,
    width: int = 1080,
    height: int = 1920,
) -> None:
    """用 Pillow 渲染 1080x1920 全透明字幕与越境食旅水印层（支持关键词芥末黄高亮）。"""
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    font_brand = _load_font(28)
    font_sub = _load_font(46)

    # 左上角/右上角轮换半透明防盗品牌水印
    wm_text = "越境食旅 · YUEJING SHILV"
    wm_x = 56 if shot.index % 2 == 1 else width - 410
    draw.rounded_rectangle([wm_x - 16, 68, wm_x + 356, 118], radius=14, fill=(15, 20, 18, 128))
    draw.text((wm_x, 76), wm_text, fill=(255, 250, 240, 220), font=font_brand)

    lines = shot.subtitle_lines or ([shot.narration] if shot.narration else [])
    if not lines:
        canvas.save(out_png, format="PNG")
        return

    # 底部安全区字幕底板与逐段关键词高亮绘制
    base_y = int(height * 0.83)
    line_gap = 64
    keywords = sorted([k for k in shot.highlight_keywords if k], key=len, reverse=True)

    for row_idx, line in enumerate(lines[:2]):
        y = base_y + row_idx * line_gap
        # 切分普通文本与高亮关键词片段
        tokens: list[tuple[str, bool]] = [(line, False)]
        for kw in keywords:
            next_tokens: list[tuple[str, bool]] = []
            for seg_text, is_hl in tokens:
                if is_hl or kw not in seg_text:
                    next_tokens.append((seg_text, is_hl))
                else:
                    parts = seg_text.split(kw)
                    for i_p, part in enumerate(parts):
                        if part:
                            next_tokens.append((part, False))
                        if i_p < len(parts) - 1:
                            next_tokens.append((kw, True))
            tokens = next_tokens

        total_w = sum(int(draw.textlength(t, font=font_sub)) for t, _ in tokens)
        start_x = max(48, (width - total_w) // 2)

        # 半透明圆角暗色衬底增强可读性
        draw.rounded_rectangle(
            [start_x - 24, y - 8, start_x + total_w + 24, y + 56],
            radius=16,
            fill=(12, 16, 15, 175),
        )

        cur_x = start_x
        for seg_text, is_hl in tokens:
            color = (250, 204, 21, 255) if is_hl else (255, 255, 255, 255)
            # 轻微描边阴影
            draw.text((cur_x + 2, y + 2), seg_text, fill=(0, 0, 0, 220), font=font_sub)
            draw.text((cur_x, y), seg_text, fill=color, font=font_sub)
            cur_x += int(draw.textlength(seg_text, font=font_sub))

    canvas.save(out_png, format="PNG")


async def compose_local_preview(
    state: ProjectState,
    prefer_offline_mock_tts: bool = False,
) -> dict[str, Any]:
    """在本地直接完成配音、SRT/ASS 字幕文件生成及带字幕/无字幕双版本 MP4 合成（零收费 API）。"""
    pdir = get_project_dir(state.project_id)
    generate_post_production_package(state)

    missing = [s.shot_id for s in state.shots if not s.video_file or not (pdir / s.video_file).exists()]
    if missing and not state.full_scene_video_file:
        raise ValueError(f"以下镜头尚未归档视频素材，无法合成成片: {', '.join(missing)}")

    ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()
    audio_dir = pdir / "04_post_production" / "audio"
    sub_dir = pdir / "04_post_production" / "subtitles"
    work_dir = pdir / "04_post_production" / "logs" / "compose_work"
    exports_dir = pdir / "05_exports"
    for d in (audio_dir, sub_dir, work_dir, exports_dir):
        d.mkdir(parents=True, exist_ok=True)

    req = state.post_requirements
    srt_entries: list[str] = []
    ass_events: list[str] = []
    seg_sub_mp4s: list[Path] = []
    seg_nosub_mp4s: list[Path] = []
    seg_wavs: list[Path] = []
    tts_backends_used: set[str] = set()

    timeline_cursor = 0.0

    for idx, shot in enumerate(state.shots, start=1):
        tts_input = shot.tts_text or shot.narration
        vo_wav = audio_dir / f"{state.project_code}_{shot.shot_id}_vo.wav"
        vo_dur, backend = await _synthesize_shot_voiceover(
            ffmpeg_bin=ffmpeg_bin,
            text=tts_input,
            voice=req.voice_name,
            rate=req.voice_rate,
            out_wav=vo_wav,
            prefer_offline_mock=prefer_offline_mock_tts,
            fallback_duration=shot.duration_sec,
        )
        tts_backends_used.add(backend)
        shot.vo_file = f"04_post_production/audio/{vo_wav.name}"

        clip_dur = max(float(shot.duration_sec or 4.0), vo_dur + 0.35)
        start_t = timeline_cursor
        end_t = timeline_cursor + clip_dur
        timeline_cursor = end_t

        # 记录 SRT 与 ASS 字幕条目
        sub_lines = shot.subtitle_lines or ([shot.narration] if shot.narration else [])
        if sub_lines:
            srt_entries.append(
                f"{idx}\n{_format_srt_time(start_t + 0.15)} --> {_format_srt_time(end_t - 0.10)}\n"
                + "\n".join(sub_lines)
                + "\n"
            )
            ass_text = "\\N".join(sub_lines)
            for kw in shot.highlight_keywords:
                if kw:
                    ass_text = ass_text.replace(kw, r"{\c&H15CCFA&}" + kw + r"{\c&HFFFFFF&}")
            ass_events.append(
                f"Dialogue: 0,{_format_ass_time(start_t + 0.15)},{_format_ass_time(end_t - 0.10)},Default,,0,0,0,,{ass_text}"
            )

        # 将配音补齐/裁剪到本镜头精确时长 clip_dur
        padded_wav = work_dir / f"seg_{shot.shot_id}_pad.wav"
        subprocess.run(
            [
                ffmpeg_bin, "-y", "-v", "error",
                "-i", str(vo_wav),
                "-af", f"apad=whole_dur={clip_dur:.3f}",
                "-t", f"{clip_dur:.3f}",
                "-ar", "48000", "-ac", "2",
                str(padded_wav),
            ],
            check=True,
        )
        seg_wavs.append(padded_wav)

        # 渲染本镜头透明字幕 PNG
        overlay_png = work_dir / f"sub_{shot.shot_id}.png"
        _render_subtitle_overlay_png(shot, state.project_name, overlay_png)

        src_vid = pdir / str(shot.video_file or state.full_scene_video_file)
        seg_nosub = work_dir / f"seg_{shot.shot_id}_nosub.mp4"
        seg_sub = work_dir / f"seg_{shot.shot_id}_sub.mp4"

        # 统一归一化为 1080x1920 30fps（循环源片段以覆盖配音时长）并混入本镜配音
        base_vf = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30,format=yuv420p"
        subprocess.run(
            [
                ffmpeg_bin, "-y", "-v", "error",
                "-stream_loop", "-1", "-i", str(src_vid),
                "-i", str(padded_wav),
                "-t", f"{clip_dur:.3f}",
                "-vf", base_vf,
                "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
                "-c:a", "aac", "-b:a", "192k",
                "-shortest",
                str(seg_nosub),
            ],
            check=True,
        )
        seg_nosub_mp4s.append(seg_nosub)

        # 叠加透明中文字幕层生成带字幕片段
        subprocess.run(
            [
                ffmpeg_bin, "-y", "-v", "error",
                "-i", str(seg_nosub),
                "-loop", "1", "-i", str(overlay_png),
                "-t", f"{clip_dur:.3f}",
                "-filter_complex", "[0:v][1:v]overlay=0:0:shortest=1,format=yuv420p[v]",
                "-map", "[v]", "-map", "0:a:0",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
                "-c:a", "copy",
                str(seg_sub),
            ],
            check=True,
        )
        seg_sub_mp4s.append(seg_sub)

    # 写出 SRT 与 ASS 文件
    srt_rel = f"04_post_production/subtitles/{state.project_code}.srt"
    ass_rel = f"04_post_production/subtitles/{state.project_code}.ass"
    (pdir / srt_rel).write_text("\n".join(srt_entries), encoding="utf-8")

    ass_header = """[Script Info]
Title: 越境食旅自动字幕
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,PingFang SC,48,&H00FFFFFF,&H0015CCFA,&H00101412,&H960C100F,1,0,0,0,100,100,1,0,1,3,0,2,60,60,220,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    (pdir / ass_rel).write_text(ass_header + "\n".join(ass_events) + "\n", encoding="utf-8")

    # 拼接完整母带配音、带字幕成片与无字幕纯净版
    def _concat_files(paths: list[Path], out_path: Path, copy_streams: bool = True) -> None:
        list_txt = work_dir / f"concat_{out_path.stem}.txt"
        list_txt.write_text(
            "\n".join(f"file '{p.as_posix()}'" for p in paths) + "\n",
            encoding="utf-8",
        )
        cmd = [
            ffmpeg_bin, "-y", "-v", "error",
            "-f", "concat", "-safe", "0",
            "-i", str(list_txt),
        ]
        if copy_streams:
            cmd += ["-c", "copy", str(out_path)]
        else:
            cmd += [
                "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", str(out_path),
            ]
        subprocess.run(cmd, check=True)

    master_vo = audio_dir / f"{state.project_code}_voiceover_master.wav"
    _concat_files(seg_wavs, master_vo, copy_streams=True)

    out_sub_rel = f"05_exports/{state.project_code}_final_sub.mp4"
    out_nosub_rel = f"05_exports/{state.project_code}_final_nosub.mp4"
    _concat_files(seg_sub_mp4s, pdir / out_sub_rel, copy_streams=False)
    _concat_files(seg_nosub_mp4s, pdir / out_nosub_rel, copy_streams=False)

    # 合成完毕后，自动推进至【成片人工审核节点】
    state.post_job.submission_status = "completed"
    state.post_job.submission_channel = f"local_composer ({'+'.join(sorted(tts_backends_used))})"
    state.post_job.preview_sub_file = out_sub_rel
    state.post_job.clean_nosub_file = out_nosub_rel
    state.post_job.srt_file = srt_rel
    state.post_job.ass_file = ass_rel
    state.post_job.last_message = (
        f"本地后期合成完成（总时长 {timeline_cursor:.1f}s，配音引擎：{', '.join(sorted(tts_backends_used))}），请进行【成片人工审核】。"
    )
    state.post_job.updated_at = now_iso()
    if state.review_gates.final_video_review.status == "approved":
        state.review_gates.final_video_review.status = "pending_review"

    save_project_state(state, checkpoint_action="完成本地配音字幕与成片合成，等待【成片人工审核】")
    return {
        "ok": True,
        "duration_sec": round(timeline_cursor, 2),
        "tts_backends": sorted(tts_backends_used),
        "preview_sub_file": out_sub_rel,
        "clean_nosub_file": out_nosub_rel,
        "srt_file": srt_rel,
        "ass_file": ass_rel,
        "message": state.post_job.last_message,
    }
