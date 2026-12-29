"""ChatGPT 结构化任务解析器（支持 JSON / YAML / Markdown 代码块 / 结构化 Markdown 文本）。

不依赖 OpenAI 收费 API，适配从网页版 ChatGPT 或桌面端 ChatGPT.app 导出/复制的任务内容。
"""
from __future__ import annotations

import json
import re
from typing import Any
import yaml

from app.models import (
    PostProductionRequirements,
    ProjectState,
    ShotRecord,
    now_iso,
)


def slugify_code(raw: str, fallback: str = "yj_project") -> str:
    """生成用于统一文件命名的安全短代号（保留英数与下划线，过滤特殊字符）。"""
    ascii_part = re.sub(r"[^a-zA-Z0-9]+", "_", raw).strip("_").lower()
    if len(ascii_part) >= 3:
        return ascii_part[:28]
    return fallback


def split_subtitle_lines(narration: str) -> list[str]:
    """自动将单句口播按中文标点拆分为 1~2 行易读字幕。"""
    clean = narration.strip()
    if not clean:
        return []
    parts = [
        p.strip()
        for p in re.split(r"[，,；;：:—–]+", clean)
        if p.strip()
    ]
    if len(parts) <= 1:
        return [clean]
    if len(parts) == 2:
        return [parts[0], parts[1].rstrip("。.") if not parts[1].endswith(("？", "?", "！", "!")) else parts[1]]
    mid = len(parts) // 2
    line1 = "，".join(parts[:mid])
    line2 = "，".join(parts[mid:])
    return [line1, line2]


def normalize_shot_id(raw_id: Any, idx: int) -> str:
    if raw_id is None:
        return f"S{idx:02d}"
    s = str(raw_id).strip().upper()
    m = re.search(r"(\d+)", s)
    if m:
        return f"S{int(m.group(1)):02d}"
    return f"S{idx:02d}"


def extract_fenced_block(text: str) -> tuple[str | None, str]:
    """从 ChatGPT 回复中提取 ```json ... ``` 或 ```yaml ... ``` 代码块。"""
    m = re.search(r"```(json|yaml|yml)\s*\n(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
    if m:
        return m.group(1).lower(), m.group(2).strip()
    return None, text.strip()


def parse_markdown_task(md_text: str) -> dict[str, Any]:
    """解析 ChatGPT 输出的结构化 Markdown 剧本任务。"""
    lines = md_text.splitlines()
    project_name = ""
    project_code = ""
    topic_summary = ""
    visual_style = ""
    post_notes: list[str] = []
    voice_name = "zh-CN-XiaoxiaoNeural"
    bgm_style = ""
    subtitle_style = ""
    aspect_ratio = "9:16"
    target_duration = 60.0

    # 切分章节：头部元信息 / 各镜头块 / 后期要求块
    shot_heading_re = re.compile(
        r"^#{2,4}\s*(?:镜头|分镜|Shot|Scene|S)\s*[-_#]?\s*(\d+)\s*(?:[：:|｜\-—]\s*(.*))?$",
        re.IGNORECASE,
    )
    post_heading_re = re.compile(r"^#{1,3}\s*.*(?:后期|组合|配音|合成|Post[- ]?Production).*", re.IGNORECASE)

    mode = "header"
    current_shot: dict[str, Any] | None = None
    shots_raw: list[dict[str, Any]] = []

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue

        m_shot = shot_heading_re.match(line)
        if m_shot:
            if current_shot:
                shots_raw.append(current_shot)
            current_shot = {
                "shot_id": f"S{int(m_shot.group(1)):02d}",
                "scene_title": (m_shot.group(2) or "").strip(),
            }
            mode = "shot"
            continue

        if post_heading_re.match(line):
            if current_shot:
                shots_raw.append(current_shot)
                current_shot = None
            mode = "post"
            continue

        # 去掉前缀列表符号 - / * / 1. 及粗体 **
        clean_item = re.sub(r"^[-*•]\s*", "", line)
        kv_match = re.match(r"^\*{0,2}([^：:*]+)\*{0,2}\s*[：:]\s*(.+)$", clean_item)

        if mode == "header":
            if line.startswith("# ") and not project_name:
                project_name = re.sub(r"^#\s*(?:项目名称[：:]\s*)?", "", line).strip()
                continue
            if kv_match:
                k, v = kv_match.group(1).strip().lower(), kv_match.group(2).strip()
                if any(w in k for w in ("项目名称", "标题", "选题", "project_name", "title")):
                    project_name = v
                elif any(w in k for w in ("项目代号", "英文代号", "slug", "project_code", "code")):
                    project_code = v
                elif any(w in k for w in ("核心主题", "摘要", "选题说明", "summary", "topic")):
                    topic_summary = v
                elif any(w in k for w in ("风格", "视觉", "画风", "style")):
                    visual_style = v
                elif any(w in k for w in ("比例", "画幅", "aspect")):
                    aspect_ratio = v
                elif any(w in k for w in ("总时长", "时长", "duration")):
                    m_num = re.search(r"(\d+(?:\.\d+)?)", v)
                    if m_num:
                        target_duration = float(m_num.group(1))
        elif mode == "shot" and current_shot is not None:
            if kv_match:
                k, v = kv_match.group(1).strip().lower(), kv_match.group(2).strip()
                if any(w in k for w in ("图片提示词", "生图提示词", "首帧提示词", "画面提示词", "image_prompt", "image prompt")):
                    current_shot["image_prompt"] = v
                elif any(w in k for w in ("视频提示词", "图生视频", "动态提示词", "运动提示词", "video_prompt", "video prompt")):
                    current_shot["video_prompt"] = v
                elif any(w in k for w in ("旁白", "口播", "配音", "台词", "解说", "narration", "voiceover")):
                    current_shot["narration"] = v
                elif any(w in k for w in ("发音校准", "tts_text", "tts")):
                    current_shot["tts_text"] = v
                elif any(w in k for w in ("高亮", "关键词", "keywords")):
                    current_shot["highlight_keywords"] = [
                        x.strip() for x in re.split(r"[、，,/|]+", v) if x.strip()
                    ]
                elif any(w in k for w in ("时长", "秒数", "duration")):
                    m_num = re.search(r"(\d+(?:\.\d+)?)", v)
                    if m_num:
                        current_shot["duration_sec"] = float(m_num.group(1))
                elif any(w in k for w in ("转场", "运镜", "音效", "备注", "后期", "camera", "transition", "sfx")):
                    current_shot["camera_transition"] = v
                elif any(w in k for w in ("镜头简述", "画面描述", "场景", "scene")):
                    current_shot["scene_title"] = v
        elif mode == "post":
            post_notes.append(clean_item)
            if kv_match:
                k, v = kv_match.group(1).strip().lower(), kv_match.group(2).strip()
                if any(w in k for w in ("音色", "配音", "voice")):
                    voice_name = v
                elif any(w in k for w in ("音乐", "bgm")):
                    bgm_style = v
                elif any(w in k for w in ("字幕", "subtitle")):
                    subtitle_style = v
                elif any(w in k for w in ("比例", "画幅", "aspect")):
                    aspect_ratio = v

    if current_shot:
        shots_raw.append(current_shot)

    if not shots_raw:
        raise ValueError(
            "未能在文本中识别到结构化镜头信息。请使用 JSON/YAML 格式，或在 Markdown 中使用 `## 镜头 01` 标题及 `- 图片提示词：...` 字段。"
        )

    return {
        "project_name": project_name or "越境食旅未命名选题",
        "project_code": project_code,
        "topic_summary": topic_summary,
        "visual_style": visual_style,
        "shots": shots_raw,
        "post_production": {
            "aspect_ratio": aspect_ratio,
            "target_duration_sec": target_duration,
            "voice_name": voice_name if "Neural" in voice_name else "zh-CN-XiaoxiaoNeural",
            "bgm_style": bgm_style or "日式复古轻爵士/自然环境声，旁白出现时自动闪避",
            "subtitle_style": subtitle_style or "底部安全区双行字幕 + 关键词高亮",
            "extra_notes": "\n".join(post_notes),
        },
    }


def parse_gpt_task_content(raw_text: str, project_id_prefix: str | None = None) -> ProjectState:
    """将 GPT 输出内容（JSON / YAML / Markdown）统一解析为 ProjectState。"""
    if not raw_text or not raw_text.strip():
        raise ValueError("导入内容为空，请粘贴或上传 ChatGPT 输出的任务内容。")

    fence_lang, candidate = extract_fenced_block(raw_text)
    source_format = "markdown"
    data: dict[str, Any] | None = None

    # 1. 尝试 JSON 解析
    if fence_lang == "json" or candidate.lstrip().startswith("{"):
        try:
            data = json.loads(candidate)
            source_format = "json"
        except json.JSONDecodeError:
            data = None

    # 2. 尝试 YAML 解析
    if data is None and (fence_lang in ("yaml", "yml") or "shots:" in candidate or "镜头列表:" in candidate):
        try:
            parsed_yaml = yaml.safe_load(candidate)
            if isinstance(parsed_yaml, dict) and any(
                k in parsed_yaml for k in ("shots", "scenes", "镜头", "镜头列表", "storyboard")
            ):
                data = parsed_yaml
                source_format = "yaml"
        except Exception:
            data = None

    # 3. 回退到结构化 Markdown 解析
    if data is None:
        data = parse_markdown_task(raw_text)
        source_format = "markdown"

    # 兼容中英文键名映射及嵌套 project 对象（如 {"project": {"brand": "越境食旅", "title": "鱼子酱..."}}）
    proj_meta = data.get("project") if isinstance(data.get("project"), dict) else {}
    brand_prefix = str(proj_meta.get("brand") or "").strip()
    nested_title = str(proj_meta.get("title") or "").strip()
    if brand_prefix and nested_title and brand_prefix not in nested_title:
        nested_full_title = f"{brand_prefix}｜{nested_title}"
    else:
        nested_full_title = nested_title

    project_name = (
        data.get("project_name")
        or data.get("title")
        or nested_full_title
        or data.get("项目名称")
        or data.get("选题名称")
        or "越境食旅新项目"
    )
    raw_code = (
        data.get("project_code")
        or data.get("slug")
        or proj_meta.get("slug")
        or proj_meta.get("code")
        or data.get("项目代号")
        or project_name
    )
    date_tag = project_id_prefix or now_iso()[:10].replace("-", "")
    project_code = slugify_code(str(raw_code), fallback=f"yjsl_{date_tag[-4:]}")
    project_id = f"{date_tag}_{project_code}"

    raw_vs = (
        data.get("visual_style")
        or data.get("style")
        or data.get("风格")
        or data.get("视觉风格")
    )
    shared_img_prefix = ""
    shared_vid_prefix = ""
    if isinstance(raw_vs, dict):
        shared_img_prefix = str(raw_vs.get("shared_image_prompt") or "").strip()
        shared_vid_prefix = str(raw_vs.get("shared_video_prompt") or "").strip()
        vs_name = str(raw_vs.get("name") or "").strip()
        visual_style = shared_img_prefix or vs_name or "越境食旅科普插画风格"
    elif isinstance(raw_vs, str) and raw_vs.strip():
        visual_style = raw_vs.strip()
    else:
        visual_style = "越境食旅标志性暖调手绘科普插画结合电影级微距纪实光影，9:16 竖屏构图，底部预留 18% 字幕安全区"
    topic_summary = (
        data.get("topic_summary")
        or data.get("summary")
        or data.get("选题摘要")
        or ""
    )

    raw_shots = (
        data.get("shots")
        or data.get("scenes")
        or data.get("storyboard")
        or data.get("镜头")
        or data.get("镜头列表")
        or []
    )
    if not isinstance(raw_shots, list) or len(raw_shots) == 0:
        raise ValueError("任务数据中未找到有效的镜头列表（shots）。")

    shots: list[ShotRecord] = []
    for idx, item in enumerate(raw_shots, start=1):
        if not isinstance(item, dict):
            continue
        shot_id = normalize_shot_id(
            item.get("shot_id") or item.get("id") or item.get("镜头编号") or idx,
            idx,
        )
        narration = str(
            item.get("narration")
            or item.get("voiceover")
            or item.get("旁白")
            or item.get("口播")
            or ""
        ).strip()
        sub_lines = item.get("subtitle_lines") or item.get("字幕分行")
        if not isinstance(sub_lines, list) or not sub_lines:
            sub_lines = split_subtitle_lines(narration)

        keywords = item.get("highlight_keywords") or item.get("高亮词") or []
        if isinstance(keywords, str):
            keywords = [x.strip() for x in re.split(r"[、，,/|]+", keywords) if x.strip()]

        shot = ShotRecord(
            shot_id=shot_id,
            index=idx,
            duration_sec=float(
                item.get("duration_sec")
                or item.get("duration_seconds")
                or item.get("duration")
                or item.get("时长")
                or proj_meta.get("scene_duration_seconds")
                or 5.0
            ),
            scene_title=str(item.get("scene_title") or item.get("title") or item.get("镜头简述") or f"分镜 {idx}"),
            narration=narration,
            tts_text=str(item.get("tts_text") or item.get("发音校准") or "").strip(),
            subtitle_lines=[str(x) for x in sub_lines],
            highlight_keywords=[str(x) for x in keywords],
            image_prompt=str(
                item.get("image_prompt")
                or item.get("图片提示词")
                or item.get("生图提示词")
                or ""
            ).strip(),
            video_prompt=str(
                item.get("video_prompt")
                or item.get("图生视频提示词")
                or item.get("视频提示词")
                or ""
            ).strip(),
            camera_transition=str(
                item.get("camera_transition")
                or item.get("后期备注")
                or item.get("运镜转场")
                or ""
            ).strip(),
            status="pending",
        )
        shot.record_event("imported", f"从 {source_format.upper()} 导入镜头 {shot_id}")
        shots.append(shot)

    post_raw = (
        data.get("post_production")
        or data.get("post_requirements")
        or data.get("后期要求")
        or data.get("后期组合要求")
        or {}
    )
    if isinstance(post_raw, str):
        post_req = PostProductionRequirements(extra_notes=post_raw)
    elif isinstance(post_raw, dict):
        post_req = PostProductionRequirements(
            aspect_ratio=str(post_raw.get("aspect_ratio") or post_raw.get("画幅比例") or "9:16"),
            resolution=str(post_raw.get("resolution") or post_raw.get("分辨率") or "1080x1920"),
            fps=int(post_raw.get("fps") or 30),
            target_duration_sec=float(
                post_raw.get("target_duration_sec")
                or post_raw.get("总时长")
                or sum(s.duration_sec for s in shots)
            ),
            voice_name=str(post_raw.get("voice_name") or post_raw.get("配音音色") or "zh-CN-XiaoxiaoNeural"),
            voice_rate=str(post_raw.get("voice_rate") or post_raw.get("语速") or "-4%"),
            bgm_style=str(
                post_raw.get("bgm_style")
                or post_raw.get("背景音乐")
                or "日式复古轻爵士/自然环境声，旁白出现时自动闪避（Ducking）"
            ),
            subtitle_style=str(
                post_raw.get("subtitle_style")
                or post_raw.get("字幕样式")
                or "底部安全区双行字幕 + 关键词芥末黄高亮，同步导出无字幕纯净版"
            ),
            brand_watermark=str(
                post_raw.get("brand_watermark")
                or post_raw.get("品牌水印")
                or "越境食旅轮换防盗水印 + 片尾居中 LOGO"
            ),
            preferred_engine=(
                "antigravity_remotion"
                if "remotion" in str(post_raw.get("preferred_engine", "")).lower()
                else "antigravity_python_ffmpeg"
            ),
            extra_notes=str(post_raw.get("extra_notes") or post_raw.get("其他要求") or ""),
        )
    else:
        post_req = PostProductionRequirements()

    return ProjectState(
        project_id=project_id,
        project_code=project_code,
        project_name=str(project_name),
        topic_summary=str(topic_summary),
        visual_style=str(visual_style),
        source_format=source_format,
        last_checkpoint_action=f"完成 GPT 任务导入（共 {len(shots)} 个镜头），等待【选题人工审核】",
        post_requirements=post_req,
        shots=shots,
    )


def get_chatgpt_prompt_template() -> str:
    """供用户一键复制到 ChatGPT 网页版或桌面端生成标准结构化任务的提示词模板。"""
    return """请为【越境食旅】短视频栏目策划一期 60 秒 9:16 竖屏美食科普脚本，并严格输出为一个 `json` 代码块（方便我直接导入本地自动化程序）。

选题方向：【请在此填入你的本期食材或饮食文化选题，例如：为什么日本宇治抹茶这么贵，和普通绿茶粉有什么区别？】

请严格按以下 JSON 字段结构输出（不要遗漏字段）：
```json
{
  "project_name": "越境食旅｜本期标题",
  "project_code": "ep05_matcha",
  "topic_summary": "一句话核心反常识钩子与科普主线",
  "visual_style": "9:16 vertical format (1080x1920), warm editorial food documentary illustration blended with tactile macro textures, clean bottom 18% safe zone for subtitles, consistent color palette",
  "shots": [
    {
      "shot_id": "S01",
      "duration_sec": 5.0,
      "scene_title": "开场反常识悬念对比",
      "narration": "这一碗翠绿的茶汤是抹茶，而你平时吃的抹茶味零食，用的可能只是绿茶粉。",
      "tts_text": "",
      "subtitle_lines": ["这一碗翠绿的茶汤是抹茶", "而常见零食用的可能只是绿茶粉"],
      "highlight_keywords": ["抹茶", "绿茶粉"],
      "image_prompt": "Vertical 9:16 composition, split comparison on warm wooden chashitsu table: left side vibrant emerald ceremonial matcha whisked with fine micro-foam in black Raku bowl, right side dull yellowish-green culinary green tea powder, soft natural side light, bottom 18% clean space",
      "video_prompt": "Subtle slow push-in camera movement, bamboo chasen whisk gently lifting from emerald matcha foam while fine powder settles on the right, realistic steam and lighting, 5 seconds",
      "camera_transition": "缓慢推镜，竹茶筅轻提音效，硬切入下一镜"
    }
  ],
  "post_production": {
    "aspect_ratio": "9:16",
    "resolution": "1080x1920",
    "fps": 30,
    "target_duration_sec": 60.0,
    "voice_name": "zh-CN-XiaoxiaoNeural",
    "voice_rate": "-4%",
    "bgm_style": "静谧京都和风木吉他与轻爵士律动，口播时自动闪避（Ducking）",
    "subtitle_style": "底部安全区双行字幕 + 重点词芥末黄高亮，同时输出无字幕纯净版",
    "brand_watermark": "越境食旅轮换水印 + 片尾居中 LOGO",
    "extra_notes": "注意画面切换与口播气口对齐，生僻字标注在 tts_text 中校准发音。"
  }
}
```"""
