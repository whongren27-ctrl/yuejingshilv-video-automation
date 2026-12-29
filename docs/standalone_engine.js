// 越境食旅 AI 视频自动化 · 双模驱动引擎
// 1. 若检测到本机 Mac mini 后台 (http://127.0.0.1:8788) 在线，自动直连本机完整自动化能力；
// 2. 若在其他设备/未开后台时从 GitHub Pages 打开，自动无缝切换为纯浏览器可交互独立模式（localStorage 断点续传 + Canvas 模拟图 + 任务包下载）。
(() => {
  const LS_KEY = 'yjsl_standalone_projects_v1';
  const STATUS_LABELS = {
    pending: '待选题审核',
    prompt_ready: '待生分镜图',
    image_prompt_filled: '已填图词·待生成',
    image_submitted: '生图中·待下载',
    image_downloaded: '图已落盘·待审图',
    image_approved: '图已过审·待生视频',
    image_rejected: '图已驳回·待重绘',
    video_prompt_filled: '已填视频词·待生成',
    video_submitted: '生视频中·待下载',
    video_downloaded: '本镜视频就绪',
  };

  const GPT_PROMPT_TEMPLATE = `请为【越境食旅】短视频栏目策划一期 60 秒 9:16 竖屏美食科普脚本，并严格输出为一个 \`json\` 代码块（方便直接导入自动化控制台）。

选题方向：【请在此填入本期食材或饮食文化选题，例如：为什么日本宇治抹茶这么贵，和普通绿茶粉有什么区别？】

请严格按以下 JSON 字段结构输出：
\`\`\`json
{
  "project_name": "越境食旅｜本期标题",
  "project_code": "ep05_matcha",
  "topic_summary": "一句话核心反常识钩子与科普主线",
  "visual_style": "9:16竖屏，1080x1920构图，越境食旅暖调手绘科普插画结合微距纪实质感，无文字水印，底部预留18%字幕安全区",
  "shots": [
    {
      "shot_id": "S01",
      "duration_sec": 5.0,
      "scene_title": "开场反常识悬念对比",
      "narration": "这一碗翠绿的茶汤是抹茶，而常见抹茶味零食用的可能只是绿茶粉。",
      "highlight_keywords": ["抹茶", "绿茶粉"],
      "image_prompt": "9:16竖屏，木质茶桌上左右对比：左侧黑乐茶碗盛放翠绿细腻泡沫抹茶，右侧小碟装暗黄绿茶粉，温暖侧光，无文字水印",
      "video_prompt": "5秒，9:16竖屏，以首帧图片为参考缓慢推进，竹茶筅轻提，抹茶微泡细腻闪烁，无文字水印"
    }
  ],
  "post_production": {
    "aspect_ratio": "9:16",
    "resolution": "1080x1920",
    "fps": 30,
    "voice_name": "zh-CN-XiaoxiaoNeural",
    "subtitle_style": "底部安全区双行字幕 + 关键词芥末黄高亮，同时导出无字幕纯净版"
  }
}
\`\`\``;

  const BUILTIN_EXAMPLES = {
    'ep05_matcha_gpt_task.json': JSON.stringify({
      project_name: '越境食旅｜你喝的抹茶，可能只是绿茶粉？',
      project_code: 'ep05_matcha',
      topic_summary: '拆解真正日本宇治碾茶抹茶与普通绿茶粉在遮光栽培、蒸汽杀青与石磨研磨上的三大本质差异。',
      visual_style: 'Vertical 9:16 (1080x1920), YueJingShiLv signature warm editorial food documentary illustration blended with tactile macro realism, clean bottom 18% safe zone for subtitles',
      shots: [
        {
          shot_id: 'S01',
          duration_sec: 5.0,
          scene_title: '翠绿抹茶与暗黄绿茶粉反差开场',
          narration: '你平时吃的抹茶味甜点，里面加的可能根本不是抹茶，而是绿茶粉。',
          highlight_keywords: ['抹茶', '绿茶粉'],
          image_prompt: 'Vertical 9:16 split food editorial shot on aged cypress wood table: left side black Raku tea bowl filled with vivid emerald ceremonial matcha with micro-foam; right side small ceramic dish of dull yellowish-green culinary green tea powder, warm side lighting, clean bottom 18% subtitle area',
          video_prompt: 'Slow macro push-in across the two bowls, gentle steam rising from the emerald matcha foam while fine powder particles shimmer softly under warm side light, 5s'
        },
        {
          shot_id: 'S02',
          duration_sec: 5.0,
          scene_title: '宇治茶园采摘前二十天遮光覆盖',
          narration: '真正的抹茶，在采摘前二十多天就要搭起黑网遮蔽阳光。',
          highlight_keywords: ['二十多天', '遮蔽阳光'],
          image_prompt: 'Vertical 9:16 editorial illustration of Uji Kyoto tea plantation covered with dark shading canopies, tender glowing emerald tea shoots underneath, misty morning mountains, clean bottom 18% safe zone',
          video_prompt: 'Gentle camera pan from shaded canopy down to tender emerald tea leaves swaying softly in morning breeze, dappled golden rays filtering at the edge, 5s'
        },
        {
          shot_id: 'S03',
          duration_sec: 5.0,
          scene_title: '叶绿素与茶氨酸凝聚不苦涩',
          narration: '避光生长让茶叶积累大量叶绿素与茶氨酸，色泽翠绿，鲜甜不苦。',
          highlight_keywords: ['叶绿素', '茶氨酸', '鲜甜不苦'],
          image_prompt: 'Vertical 9:16 macro botanical cross-section illustration of a fresh shaded tea leaf glowing with emerald chlorophyll and golden L-theanine droplets, warm cream parchment style, bottom 18% clean space',
          video_prompt: 'Smooth macro zoom into the glowing emerald leaf veins as subtle golden amino acid particles flow gently inside the leaf structure, 5s'
        },
        {
          shot_id: 'S04',
          duration_sec: 5.0,
          scene_title: '花岗岩石磨慢速研磨成微米细粉',
          narration: '剔除叶脉制成碾茶后，再用石磨每小时仅四十克慢速研磨。',
          highlight_keywords: ['碾茶', '石磨', '四十克'],
          image_prompt: 'Vertical 9:16 close-up of traditional Japanese granite stone mill slowly grinding tencha leaves into ultra-fine vibrant emerald matcha powder collecting around the stone groove, warm workshop light',
          video_prompt: 'Top granite millstone rotating slowly counter-clockwise with ultra-fine emerald matcha powder cascading gently onto the wooden tray, 5s'
        }
      ],
      post_production: {
        aspect_ratio: '9:16',
        resolution: '1080x1920',
        fps: 30,
        voice_name: 'zh-CN-XiaoxiaoNeural',
        subtitle_style: '底部安全区双行字幕 + 关键词芥末黄高亮，同时导出无字幕纯净版'
      }
    }, null, 2),
    'ep06_tempura_gpt_task.md': `# 项目名称：越境食旅｜天妇罗的面衣为什么能薄如蝉翼？
- 项目代号：ep06_tempura
- 视觉风格：9:16 竖屏（1080x1920），越境食旅暖调手绘科普结合微距料理纪实光影，底部预留 18% 字幕安全区。

## 镜头 01：金黄薄脆天妇罗大虾开场
- 时长：5秒
- 口播：为什么顶级天妇罗的面衣能薄如蝉翼，咬下去却酥得掉渣？
- 高亮词：薄如蝉翼、酥得掉渣
- 图片提示词：Vertical 9:16 macro food shot of freshly fried Japanese kuruma ebi tempura resting on handmade washi paper, translucent lace-like golden batter coat, warm izakaya lighting
- 视频提示词：Slow macro camera glide along the translucent golden crispy tempura crust as delicate heat shimmer rises, 5s

## 镜头 02：冰水与筷子点戳拌粉抑制面筋
- 时长：5秒
- 口播：秘密不在油锅，而在面糊：必须用冰水，还要刻意留着干粉颗粒不搅匀。
- 高亮词：冰水、不搅匀
- 图片提示词：Vertical 9:16 overhead illustration of stainless bowl sitting in crushed ice bath, wooden chopsticks lightly poking cold batter with visible floating flour lumps
- 视频提示词：Wooden chopsticks gently figure-eight tapping the ice-cold batter with ice cubes glistening around the outer bowl, 5s

## 镜头 03：油锅中水分瞬间汽化形成酥孔
- 时长：5秒
- 口播：入锅瞬间，冰冷面衣里的水分剧烈汽化冲出微孔，虾肉则在内部被温柔蒸熟。
- 高亮词：剧烈汽化、温柔蒸熟
- 图片提示词：Vertical 9:16 cutaway culinary science diagram blended with golden sesame oil frying: microscopic steam bubbles escaping batter forming lacy honeycomb pores
- 视频提示词：Dynamic micro-bubbles streaming upward from golden tempura batter in shimmering amber oil while cutaway reveals juicy shrimp cooking gently inside, 5s`
  };

  const memoryBlobs = {};
  const nowIso = () => new Date().toISOString().replace(/\.\d+Z$/, 'Z');

  function loadStore() {
    try {
      const raw = localStorage.getItem(LS_KEY);
      if (raw) return JSON.parse(raw);
    } catch (_) {}
    return {};
  }

  function saveStore(store) {
    try {
      localStorage.setItem(LS_KEY, JSON.stringify(store));
    } catch (_) {}
  }

  function parseTaskInBrowser(rawText) {
    let text = (rawText || '').trim();
    if (!text) throw new Error('导入内容为空');
    const fence = text.match(/```(?:json)?\s*\n([\s\S]*?)```/i);
    const candidate = fence ? fence[1].trim() : text;

    let data = null;
    if (candidate.startsWith('{')) {
      try { data = JSON.parse(candidate); } catch (_) {}
    }

    if (!data) {
      // Markdown 解析
      const lines = text.split(/\r?\n/);
      let project_name = '越境食旅新选题';
      let project_code = 'yjsl_web';
      let visual_style = '9:16竖屏，越境食旅暖调手绘科普结合微距纪实质感';
      const shots = [];
      let cur = null;
      for (const raw of lines) {
        const line = raw.trim();
        if (!line) continue;
        const mShot = line.match(/^#{2,4}\s*(?:镜头|分镜|Shot|S)\s*0*(\d+)\s*(?:[：:|｜\-—]\s*(.*))?$/i);
        if (mShot) {
          if (cur) shots.push(cur);
          cur = { shot_id: 'S' + String(mShot[1]).padStart(2, '0'), scene_title: (mShot[2] || '').trim(), duration_sec: 5 };
          continue;
        }
        if (line.startsWith('# ')) {
          project_name = line.replace(/^#\s*(?:项目名称[：:]\s*)?/, '').trim();
          continue;
        }
        const kv = line.replace(/^[-*•]\s*/, '').match(/^\*{0,2}([^：:*]+)\*{0,2}\s*[：:]\s*(.+)$/);
        if (kv) {
          const k = kv[1].trim().toLowerCase(), v = kv[2].trim();
          if (!cur) {
            if (k.includes('代号') || k.includes('code')) project_code = v;
            else if (k.includes('风格') || k.includes('style')) visual_style = v;
            else if (k.includes('名称') || k.includes('标题')) project_name = v;
          } else {
            if (k.includes('图片提示词') || k.includes('生图')) cur.image_prompt = v;
            else if (k.includes('视频提示词') || k.includes('图生视频')) cur.video_prompt = v;
            else if (k.includes('口播') || k.includes('旁白')) cur.narration = v;
            else if (k.includes('高亮')) cur.highlight_keywords = v.split(/[、，,/|]+/).map(s => s.trim()).filter(Boolean);
            else if (k.includes('时长')) cur.duration_sec = parseFloat(v) || 5;
          }
        }
      }
      if (cur) shots.push(cur);
      if (!shots.length) throw new Error('未能识别分镜结构，请粘贴 JSON 代码块或包含 `## 镜头 01` 的 Markdown。');
      data = { project_name, project_code, visual_style, shots };
    }

    const projMeta = (data.project && typeof data.project === 'object') ? data.project : {};
    const brand = (projMeta.brand || '').trim();
    const nTitle = (projMeta.title || '').trim();
    const fullNested = (brand && nTitle && !nTitle.includes(brand)) ? `${brand}｜${nTitle}` : nTitle;
    const project_name = data.project_name || data.title || fullNested || '越境食旅新项目';
    const rawCode = data.project_code || data.slug || projMeta.code || 'ep_web';
    const project_code = String(rawCode).replace(/[^a-zA-Z0-9]+/g, '_').toLowerCase().replace(/^_|_$/g, '') || 'yjsl_ep';
    const dateTag = new Date().toISOString().slice(0, 10).replace(/-/g, '');
    const project_id = `${dateTag}_${project_code}_${Math.floor(Math.random() * 90 + 10)}`;

    let visual_style = '9:16竖屏，越境食旅科普手绘结合微距光影';
    if (typeof data.visual_style === 'string') visual_style = data.visual_style;
    else if (data.visual_style && typeof data.visual_style === 'object') {
      visual_style = data.visual_style.shared_image_prompt || data.visual_style.name || visual_style;
    }

    const rawShots = data.shots || data.scenes || data.storyboard || [];
    if (!rawShots.length) throw new Error('未找到镜头列表 (shots / scenes)');

    const shots = rawShots.map((item, i) => {
      const idx = i + 1;
      const m = String(item.shot_id || item.id || idx).match(/\d+/);
      const shot_id = 'S' + String(m ? parseInt(m[0], 10) : idx).padStart(2, '0');
      const narration = String(item.narration || item.voiceover || item.口播 || '').trim();
      return {
        shot_id,
        index: idx,
        duration_sec: Number(item.duration_sec || item.duration_seconds || 5),
        scene_title: String(item.scene_title || item.title || `分镜 ${idx}`),
        narration,
        tts_text: String(item.tts_text || ''),
        subtitle_lines: item.subtitle_lines || narration.split(/[，,；;：:]+/).filter(Boolean).slice(0, 2),
        highlight_keywords: Array.isArray(item.highlight_keywords) ? item.highlight_keywords : [],
        image_prompt: String(item.image_prompt || '').trim(),
        video_prompt: String(item.video_prompt || '').trim(),
        camera_transition: String(item.camera_transition || ''),
        status: 'pending',
        image_version: 0,
        video_version: 0,
        image_file: null,
        video_file: null,
        updated_at: nowIso(),
      };
    });

    const pr = data.post_production || {};
    return {
      project_id,
      project_code,
      project_name,
      topic_summary: String(data.topic_summary || ''),
      visual_style,
      flow_project_url: 'https://flow.google.com/',
      created_at: nowIso(),
      updated_at: nowIso(),
      last_checkpoint_action: `完成 GPT 任务导入（共 ${shots.length} 镜），等待【选题人工审核】`,
      review_gates: {
        topic_review: { status: 'pending_review', note: '', reviewed_at: null },
        images_review: { status: 'pending_review', note: '', reviewed_at: null },
        final_video_review: { status: 'pending_review', note: '', reviewed_at: null },
      },
      safety: {
        first_live_generation_confirmed: true,
        flow_submission_mode: 'fill_only',
      },
      post_requirements: {
        aspect_ratio: pr.aspect_ratio || '9:16',
        resolution: pr.resolution || '1080x1920',
        fps: pr.fps || 30,
        voice_name: pr.voice_name || 'zh-CN-XiaoxiaoNeural',
        subtitle_style: pr.subtitle_style || '底部安全区双行字幕 + 关键词芥末黄高亮，同时导出无字幕纯净版',
      },
      post_job: {
        package_generated: false,
        submission_status: 'not_submitted',
        last_message: '纯网页模式：点击上方按钮可直接生成并下载完整 Antigravity 后期任务书 (.md + .json)',
        preview_sub_file: null,
      },
      shots,
    };
  }

  function computeResume(p) {
    const total = p.shots.length;
    const imgsApproved = p.shots.filter(s => ['image_approved', 'video_prompt_filled', 'video_submitted', 'video_downloaded'].includes(s.status)).length;
    const vidsReady = p.shots.filter(s => !!s.video_file).length;
    let next = '本项目流程已就绪';
    if (p.review_gates.topic_review.status !== 'approved') {
      next = '人工审核节点 1：请先审阅并通过【选题与分镜脚本】';
    } else if (p.review_gates.images_review.status !== 'approved') {
      next = '请一键复制整套生图词到 Google Flow 生成图片，完成后点【审核节点 2：确认分镜图已过审】';
    } else if (vidsReady < total) {
      next = '请一键复制整套图生视频词到 Google Flow 生成视频，或点击【零积分：生成模拟素材】演练';
    } else {
      next = '全部镜头已齐备：点击【环节 3】一键生成并下载 Antigravity 后期任务包';
    }
    return {
      next_action_label: next,
      progress: { total_shots: total, images_approved: imgsApproved, videos_ready: vidsReady },
    };
  }

  function renderMockCanvasDataUrl(projectCode, shot) {
    const c = document.createElement('canvas');
    c.width = 540;
    c.height = 960;
    const ctx = c.getContext('2d');
    const grad = ctx.createLinearGradient(0, 0, 0, 960);
    grad.addColorStop(0, '#16362b');
    grad.addColorStop(1, '#2d6a4f');
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, 540, 960);

    ctx.fillStyle = '#facc15';
    ctx.fillRect(42, 42, 265, 36);
    ctx.fillStyle = '#111815';
    ctx.font = 'bold 16px -apple-system, "PingFang SC", sans-serif';
    ctx.fillText('MOCK 零积分网页模拟分镜图', 56, 66);

    ctx.strokeStyle = 'rgba(255,255,255,0.65)';
    ctx.lineWidth = 2;
    ctx.strokeRect(36, 96, 468, 670);

    ctx.fillStyle = '#facc15';
    ctx.font = 'bold 40px -apple-system, "PingFang SC", sans-serif';
    ctx.fillText(`${projectCode.toUpperCase()} · ${shot.shot_id}`, 56, 155);

    ctx.fillStyle = '#ffffff';
    ctx.font = 'bold 26px -apple-system, "PingFang SC", sans-serif';
    ctx.fillText((shot.scene_title || '').slice(0, 15), 56, 205);

    ctx.fillStyle = '#d1fae5';
    ctx.font = '18px -apple-system, "PingFang SC", sans-serif';
    const nar = shot.narration || '';
    for (let i = 0; i < Math.ceil(nar.length / 20) && i < 4; i++) {
      ctx.fillText(nar.slice(i * 20, (i + 1) * 20), 56, 265 + i * 28);
    }

    ctx.fillStyle = 'rgba(255,255,255,0.78)';
    ctx.font = '15px monospace';
    const ip = shot.image_prompt || '';
    for (let i = 0; i < Math.ceil(ip.length / 32) && i < 9; i++) {
      ctx.fillText(ip.slice(i * 32, (i + 1) * 32), 56, 410 + i * 24);
    }

    ctx.strokeStyle = '#facc15';
    ctx.beginPath();
    ctx.moveTo(36, 790);
    ctx.lineTo(504, 790);
    ctx.stroke();
    ctx.fillStyle = '#facc15';
    ctx.font = '16px -apple-system, "PingFang SC", sans-serif';
    ctx.fillText('▼ 底部 18% 越境食旅双行字幕安全区', 56, 825);
    return c.toDataURL('image/png');
  }

  function downloadTextFile(filename, content) {
    const blob = new Blob([content], { type: 'text/plain;charset=utf-8' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => a.remove(), 500);
  }

  function buildPayload(p) {
    return {
      project: p,
      project_dir: `browser://localStorage/${p.project_id}`,
      resume_plan: computeResume(p),
      status_labels: STATUS_LABELS,
      agy_log_excerpt: '',
    };
  }

  // 初始化时若无项目，自动放入抹茶示例供打开即点即试
  function ensureSeedProject() {
    const store = loadStore();
    if (Object.keys(store).length === 0) {
      const seeded = parseTaskInBrowser(BUILTIN_EXAMPLES['ep05_matcha_gpt_task.json']);
      store[seeded.project_id] = seeded;
      saveStore(store);
    }
    return store;
  }

  async function standaloneApi(url, opts = {}) {
    const method = (opts.method || 'GET').toUpperCase();
    const bodyObj = (opts.body && typeof opts.body === 'string') ? JSON.parse(opts.body) : {};
    const store = ensureSeedProject();

    if (url === '/api/env') {
      return {
        chrome: { installed: true, version: 'GitHub Pages 网页模式' },
        chatgpt_desktop_installed: true,
        codex_installed: false,
        antigravity: { agy_cli: { available: true, version: '网页生成任务书模式' } },
      };
    }
    if (url === '/api/ext/status') {
      return {
        direct_control_ready: false,
        standalone_web: true,
        batch_queue: { running: false, total_target: 0, completed_count: 0, last_message: '空闲' },
      };
    }
    if (url === '/api/gpt-template') {
      return { prompt_template: GPT_PROMPT_TEMPLATE, examples: Object.keys(BUILTIN_EXAMPLES) };
    }
    if (url.startsWith('/api/examples/')) {
      const fname = decodeURIComponent(url.split('/').pop());
      return { filename: fname, content: BUILTIN_EXAMPLES[fname] || BUILTIN_EXAMPLES['ep05_matcha_gpt_task.json'] };
    }
    if (url === '/api/projects') {
      const list = Object.values(store).sort((a, b) => (b.updated_at || '').localeCompare(a.updated_at || '')).map(p => {
        const r = computeResume(p);
        return {
          project_id: p.project_id,
          project_code: p.project_code,
          project_name: p.project_name,
          updated_at: p.updated_at,
          shot_count: p.shots.length,
          ready_videos: p.shots.filter(s => !!s.video_file).length,
          next_step: r.next_action_label,
        };
      });
      return { projects: list };
    }
    if (url === '/api/projects/import' && method === 'POST') {
      const p = parseTaskInBrowser(bodyObj.raw_text);
      store[p.project_id] = p;
      saveStore(store);
      return buildPayload(p);
    }
    if (url === '/api/projects/import-file' && method === 'POST') {
      const file = opts.body.get('file');
      const text = await file.text();
      const p = parseTaskInBrowser(text);
      store[p.project_id] = p;
      saveStore(store);
      return buildPayload(p);
    }
    if (url === '/api/flow/probe') {
      window.open(bodyObj.target_url || 'https://flow.google.com/', '_blank');
      return {
        mode: 'web_standalone',
        auth_status: 'opened_new_tab',
        input_area_detected: false,
        summary: '已在新标签页打开 Google Flow！当前为 GitHub Pages 纯网页模式，点下方『★ 整套 12 镜打包』会自动复制完整指令到剪贴板供直接粘贴（在你的 Mac mini 上双击启动本地服务后刷新本页，即可自动升级为免粘贴直连模式）。',
        dom: { current_url: 'https://flow.google.com/', prompt_inputs: [], file_inputs: [] },
      };
    }

    const mProj = url.match(/^\/api\/projects\/([^/]+)(.*)$/);
    if (mProj) {
      const pid = decodeURIComponent(mProj[1]);
      const rest = mProj[2] || '';
      const p = store[pid];
      if (!p) throw new Error('未找到该项目: ' + pid);

      if (rest === '' && method === 'GET') {
        return buildPayload(p);
      }
      const mGate = rest.match(/^\/gates\/([^/]+)$/);
      if (mGate && method === 'POST') {
        const g = mGate[1];
        p.review_gates[g].status = bodyObj.status;
        p.review_gates[g].reviewed_at = nowIso();
        if (g === 'topic_review' && bodyObj.status === 'approved') {
          p.shots.forEach(s => { if (s.status === 'pending') s.status = 'prompt_ready'; });
        }
        p.updated_at = nowIso();
        p.last_checkpoint_action = `已更新审核节点 ${g} -> ${bodyObj.status}`;
        saveStore(store);
        return buildPayload(p);
      }
      if (rest === '/shots/approve-all-images' && method === 'POST') {
        p.shots.forEach(s => { if (s.status !== 'video_downloaded') s.status = 'image_approved'; });
        p.review_gates.images_review.status = 'approved';
        p.updated_at = nowIso();
        p.last_checkpoint_action = '已确认全部分镜图过审，解锁图生视频';
        saveStore(store);
        return buildPayload(p);
      }
      const mShotEdit = rest.match(/^\/shots\/([^/]+)$/);
      if (mShotEdit && method === 'PUT') {
        const shot = p.shots.find(x => x.shot_id === mShotEdit[1]);
        if (shot) {
          if (bodyObj.narration !== undefined) shot.narration = bodyObj.narration;
          if (bodyObj.image_prompt !== undefined) shot.image_prompt = bodyObj.image_prompt;
          if (bodyObj.video_prompt !== undefined) shot.video_prompt = bodyObj.video_prompt;
        }
        p.updated_at = nowIso();
        p.last_checkpoint_action = `已保存 ${mShotEdit[1]} 修改`;
        saveStore(store);
        return buildPayload(p);
      }
      const mRevImg = rest.match(/^\/shots\/([^/]+)\/review-image$/);
      if (mRevImg && method === 'POST') {
        const shot = p.shots.find(x => x.shot_id === mRevImg[1]);
        if (shot) shot.status = bodyObj.decision === 'approve' ? 'image_approved' : 'image_rejected';
        p.updated_at = nowIso();
        saveStore(store);
        return buildPayload(p);
      }
      const mCopy = rest.match(/^\/shots\/([^/]+)\/copy-prompt$/);
      if (mCopy && method === 'POST') {
        const shot = p.shots.find(x => x.shot_id === mCopy[1]);
        const txt = bodyObj.stage === 'video' ? shot.video_prompt : shot.image_prompt;
        await navigator.clipboard.writeText(txt).catch(() => {});
        return { ok: true, prompt: txt };
      }
      const mPrep = rest.match(/^\/shots\/([^/]+)\/flow-prepare$/);
      if (mPrep && method === 'POST') {
        if (p.review_gates.topic_review.status !== 'approved') throw new Error('请先通过【审核节点 1：选题与脚本】');
        const shot = p.shots.find(x => x.shot_id === mPrep[1]);
        if (bodyObj.stage === 'video' && p.review_gates.images_review.status !== 'approved' && shot.status !== 'image_approved') {
          throw new Error('请先通过【审核节点 2：分镜图片审核】');
        }
        const txt = bodyObj.stage === 'video' ? shot.video_prompt : shot.image_prompt;
        await navigator.clipboard.writeText(txt).catch(() => {});
        shot.status = bodyObj.stage === 'video' ? 'video_prompt_filled' : 'image_prompt_filled';
        saveStore(store);
        window.open(p.flow_project_url || 'https://flow.google.com/', '_blank');
        const out = buildPayload(p);
        out.flow_result = { ok: true, message: `已将 ${shot.shot_id} 提示词复制到剪贴板并打开 Google Flow，直接 Cmd+V 粘贴即可！` };
        return out;
      }
      if (rest === '/flow/send-agent-pack' && method === 'POST') {
        if (p.review_gates.topic_review.status !== 'approved') throw new Error('请先通过【审核节点 1：选题与脚本】');
        if (bodyObj.stage === 'video' && p.review_gates.images_review.status !== 'approved') {
          throw new Error('请先在上方【审核节点 2】点击确认分镜图已过审');
        }
        const header = bodyObj.stage === 'image'
          ? `请为《${p.project_name}》按顺序生成以下共 ${p.shots.length} 个镜头的 9:16 竖屏分镜首帧图片（严禁文字水印）：\n\n`
          : `请基于当前项目中刚生成的各分镜图片作为对应首帧参考，按顺序为《${p.project_name}》生成以下共 ${p.shots.length} 段 5 秒 9:16 竖屏动画视频：\n\n`;
        const pack = header + p.shots.map(s => `【${s.shot_id}｜${s.scene_title}】\n${bodyObj.stage === 'image' ? s.image_prompt : s.video_prompt}\n`).join('\n');
        await navigator.clipboard.writeText(pack).catch(() => {});
        window.open(p.flow_project_url || 'https://flow.google.com/', '_blank');
        const out = buildPayload(p);
        out.flow_result = { ok: true, message: `已将整套 ${p.shots.length} 镜指令复制到剪贴板并打开 Google Flow，按 Cmd+V 粘贴点 1 次生成即可！` };
        return out;
      }
      if (rest === '/mock/generate' && method === 'POST') {
        if (p.review_gates.topic_review.status !== 'approved') throw new Error('请先通过【审核节点 1：选题与脚本】');
        const gen = [];
        const targets = bodyObj.shot_id ? p.shots.filter(s => s.shot_id === bodyObj.shot_id) : p.shots;
        if (bodyObj.target.includes('image')) {
          targets.forEach(s => {
            s.image_version += 1;
            const key = `blob_${p.project_id}_${s.shot_id}_img_${s.image_version}`;
            memoryBlobs[key] = renderMockCanvasDataUrl(p.project_code, s);
            s.image_file = `mem://${key}/${p.project_code}_${s.shot_id}_img_v0${s.image_version}.png`;
            s.status = 'image_downloaded';
            gen.push({ shot_id: s.shot_id });
          });
        } else {
          if (p.review_gates.images_review.status !== 'approved' && targets.some(s => s.status !== 'image_approved')) {
            throw new Error('请先通过【审核节点 2：分镜图片审核】后再生成模拟视频');
          }
          throw new Error('纯网页独立模式已支持 Canvas 模拟分镜图；合成 MP4 视频与 Edge-TTS 配音请在 Mac mini 上启动本地后台运行。');
        }
        p.updated_at = nowIso();
        p.last_checkpoint_action = `已在浏览器生成 ${gen.length} 张零积分模拟分镜图`;
        saveStore(store);
        const out = buildPayload(p);
        out.mock_generated = gen;
        return out;
      }
      const mUpload = rest.match(/^\/shots\/([^/]+)\/upload-asset$/);
      if (mUpload && method === 'POST') {
        const shot = p.shots.find(x => x.shot_id === mUpload[1]);
        const file = opts.body.get('file');
        const isVid = file.type.startsWith('video/');
        const key = `blob_${Date.now()}_${Math.random().toString(36).slice(2)}`;
        memoryBlobs[key] = URL.createObjectURL(file);
        if (isVid) {
          shot.video_version += 1;
          shot.video_file = `mem://${key}/${p.project_code}_${shot.shot_id}_vid_v0${shot.video_version}.mp4`;
          shot.status = 'video_downloaded';
        } else {
          shot.image_version += 1;
          shot.image_file = `mem://${key}/${p.project_code}_${shot.shot_id}_img_v0${shot.image_version}.png`;
          shot.status = 'image_downloaded';
        }
        saveStore(store);
        const out = buildPayload(p);
        out.bind_result = { saved_as: shot[isVid ? 'video_file' : 'image_file'].split('/').pop() };
        return out;
      }
      if (rest === '/post/submit' && method === 'POST') {
        const md = `# 越境食旅 AI 后期合成任务书：${p.project_name}\n\n- 项目代号：\`${p.project_code}\`\n- 画幅：\`${p.post_requirements.aspect_ratio} (${p.post_requirements.resolution})\`\n- 配音：\`${p.post_requirements.voice_name}\`\n- 字幕要求：${p.post_requirements.subtitle_style}\n\n## 分镜口播清单\n\n` +
          p.shots.map(s => `### ${s.shot_id}｜${s.scene_title} (${s.duration_sec}s)\n- 口播：${s.narration}\n- 视频文件：\`02_videos/${p.project_code}_${s.shot_id}_vid_v01.mp4\`\n`).join('\n');
        downloadTextFile(`${p.project_code}_ANTIGRAVITY_POST_TASK.md`, md);
        downloadTextFile(`${p.project_code}_post_manifest.json`, JSON.stringify(p, null, 2));
        p.post_job.package_generated = true;
        p.post_job.submission_status = 'package_ready';
        p.post_job.last_message = '已生成并下载 ANTIGRAVITY_POST_TASK.md 与 post_manifest.json 后期任务包！';
        saveStore(store);
        const out = buildPayload(p);
        out.submit_result = { message: p.post_job.last_message };
        return out;
      }
      if (rest === '/downloads/scan') {
        return { candidates: [] };
      }
      throw new Error('该功能需连接本机 Mac mini 后台（双击项目内 启动越境食旅自动化.command 后刷新本网页即可自动连通）。');
    }
    throw new Error('纯网页模式暂不支持此本地磁盘调用，请在 Mac mini 启动本地后台后刷新页面。');
  }

  window.YJSL_RESOLVE_MEDIA = (projectId, relPath, cacheBust) => {
    if (!relPath) return '';
    if (relPath.startsWith('mem://')) {
      const key = relPath.slice(6).split('/')[0];
      return memoryBlobs[key] || '';
    }
    const base = window.YJSL_API_BASE || '';
    return `${base}/api/projects/${projectId}/media/${relPath}?v=${cacheBust}`;
  };

  window.YJSL_INIT_BACKEND = async () => {
    const host = window.location.hostname;
    if (host === '127.0.0.1' || host === 'localhost') {
      window.YJSL_API_BASE = '';
      window.YJSL_MODE = 'local_backend';
      return;
    }
    // 在 GitHub Pages (https://*.github.io) 打开时，自动探测本机 Mac mini 127.0.0.1:8788 是否在线
    try {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 1600);
      const res = await fetch('http://127.0.0.1:8788/api/env', { signal: ctrl.signal });
      clearTimeout(timer);
      if (res.ok) {
        window.YJSL_API_BASE = 'http://127.0.0.1:8788';
        window.YJSL_MODE = 'local_backend';
        return;
      }
    } catch (_) {}
    window.YJSL_API_BASE = null;
    window.YJSL_MODE = 'browser_standalone';
  };

  window.YJSL_STANDALONE_API = standaloneApi;
})();
