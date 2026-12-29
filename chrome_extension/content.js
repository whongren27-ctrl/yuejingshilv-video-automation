// 越境食旅 Google Flow 页面桥接脚本（仅操作提示词输入框，绝不读取任何 Cookie/密码/令牌）
(() => {
  const queryAllDeep = (selector, root = document, acc = []) => {
    try {
      root.querySelectorAll(selector).forEach((el) => acc.push(el));
      root.querySelectorAll('*').forEach((el) => {
        if (el.shadowRoot) {
          queryAllDeep(selector, el.shadowRoot, acc);
        }
      });
    } catch (_) {}
    return acc;
  };

  const isVisible = (el) => {
    if (!el || !el.getBoundingClientRect) return false;
    const rect = el.getBoundingClientRect();
    const style = window.getComputedStyle(el);
    return rect.width > 12 && rect.height > 12 && style.visibility !== 'hidden' && style.display !== 'none';
  };

  const summarizeEl = (el) => {
    const rect = el.getBoundingClientRect();
    const tag = (el.tagName || '').toLowerCase();
    const aria = el.getAttribute('aria-label') || '';
    const placeholder = el.getAttribute('placeholder') || '';
    const role = el.getAttribute('role') || '';
    const text = tag === 'input' ? '' : ((el.innerText || el.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 60));
    return {
      tag,
      aria_label: aria,
      placeholder,
      role,
      text_preview: text,
      width: Math.round(rect.width),
      height: Math.round(rect.height),
      area: Math.round(rect.width * rect.height),
    };
  };

  const findPromptCandidates = () => {
    const raw = queryAllDeep('div.ProseMirror[contenteditable="true"], div[contenteditable="true"][role="textbox"], textarea:not(.g-recaptcha-response)');
    return raw.filter(isVisible);
  };

  const probeDom = () => {
    const inputs = findPromptCandidates().map(summarizeEl);
    const fileInputs = queryAllDeep('input[type="file"]').map((el) => ({
      accept: el.getAttribute('accept') || '*',
      multiple: el.hasAttribute('multiple'),
    }));
    const buttons = queryAllDeep('button, [role="tab"], [role="button"]')
      .filter(isVisible)
      .map(summarizeEl)
      .filter((b) => b.aria_label || b.text_preview)
      .slice(0, 25);

    const url = window.location.href;
    const landingSignals = ['使用 Google Flow 创建', 'Create with Google Flow', 'Create with Flow', 'Try Google Flow', 'Sign in', '登录'];
    const hasLandingCta = buttons.some((b) =>
      landingSignals.some((sig) => (b.aria_label || '').includes(sig) || (b.text_preview || '').includes(sig))
    );
    const isLanding = url.includes('/about') || url.includes('accounts.google.com') || (hasLandingCta && inputs.length === 0);

    return {
      current_url: url,
      page_title: document.title,
      is_landing_or_login: isLanding,
      prompt_inputs: inputs.slice(0, 10),
      file_inputs: fileInputs.slice(0, 6),
      notable_controls: buttons,
    };
  };

  const showFloatingNotice = (msg, isWarn = false) => {
    let box = document.getElementById('__yjsl_flow_toast');
    if (!box) {
      box = document.createElement('div');
      box.id = '__yjsl_flow_toast';
      Object.assign(box.style, {
        position: 'fixed',
        top: '18px',
        right: '18px',
        zIndex: '2147483647',
        padding: '12px 18px',
        borderRadius: '10px',
        fontSize: '13px',
        fontWeight: '600',
        fontFamily: '-apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif',
        boxShadow: '0 10px 28px rgba(0,0,0,0.45)',
        transition: 'opacity 0.25s',
      });
      document.body.appendChild(box);
    }
    box.style.background = isWarn ? '#78350f' : '#064e3b';
    box.style.border = isWarn ? '1px solid #facc15' : '1px solid #34d399';
    box.style.color = '#ffffff';
    box.textContent = msg;
    box.style.opacity = '1';
    clearTimeout(window.__yjslToastTimer);
    window.__yjslToastTimer = setTimeout(() => {
      if (box) box.style.opacity = '0';
    }, 6000);
  };

  const fillPromptIntoPage = (promptText, shotId, stage, autoSubmit) => {
    const candidates = findPromptCandidates();
    if (!candidates.length) {
      showFloatingNotice(`越境食旅：当前页面未找到可见提示词输入框，请先打开具体 Flow 项目（${shotId} 提示词已在剪贴板，可直接 Cmd+V）`, true);
      return { ok: false, reason: 'NO_VISIBLE_INPUT', dom: probeDom() };
    }

    const target = candidates[0];
    target.scrollIntoView({ behavior: 'smooth', block: 'center' });
    target.focus();

    const tag = target.tagName.toLowerCase();
    if (tag === 'textarea' || tag === 'input') {
      const proto = tag === 'textarea' ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
      const nativeSetter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
      if (nativeSetter) {
        nativeSetter.call(target, promptText);
      } else {
        target.value = promptText;
      }
      target.dispatchEvent(new Event('input', { bubbles: true, composed: true }));
      target.dispatchEvent(new Event('change', { bubbles: true, composed: true }));
    } else {
      // ProseMirror ClipboardEvent paste transaction (updates internal EditorState.doc even in background)
      const clearBtn = document.querySelector('button.clear-button');
      if (clearBtn && !clearBtn.disabled) clearBtn.click();
      const sel = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(target);
      sel.removeAllRanges();
      sel.addRange(range);
      const dt = new DataTransfer();
      dt.setData('text/plain', promptText);
      target.dispatchEvent(new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData: dt }));
    }

    // 绿色高亮边框提示用户已填入位置
    const oldOutline = target.style.outline;
    target.style.outline = '3px solid #34d399';
    setTimeout(() => { target.style.outline = oldOutline; }, 3500);

    let clickedGenerate = false;
    if (autoSubmit) {
      const excludeWords = ['快速流程', '新建项目', '上传', 'add', 'close', 'delete', 'more_vert'];
      const genKeywords = ['开始生成', 'arrow_forward', 'arrow_upward', 'generate', '生成', 'send', '发送'];
      const btns = queryAllDeep('button, [role="button"]').filter(isVisible);
      for (const btn of btns) {
        if (btn.disabled || btn.getAttribute('aria-disabled') === 'true') continue;
        const label = ((btn.getAttribute('aria-label') || '') + ' ' + (btn.innerText || '')).toLowerCase();
        if (excludeWords.some((w) => label.includes(w))) continue;
        if (genKeywords.some((k) => label.includes(k))) {
          btn.click();
          clickedGenerate = true;
          break;
        }
      }
    }

    const stageName = stage === 'video' ? '图生视频' : '分镜图片';
    showFloatingNotice(
      clickedGenerate
        ? `越境食旅：已填入并提交 ${shotId} ${stageName}提示词！`
        : `越境食旅：已自动填入 ${shotId} ${stageName}提示词，请核对画幅/参考图后点击生成`
    );

    return {
      ok: true,
      filled_input: summarizeEl(target),
      clicked_generate: clickedGenerate,
      dom: probeDom(),
    };
  };

  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (msg?.type === 'YJSL_PROBE') {
      sendResponse({ ok: true, dom: probeDom() });
      return true;
    }
    if (msg?.type === 'YJSL_FILL_PROMPT') {
      const res = fillPromptIntoPage(msg.prompt, msg.shot_id, msg.stage, msg.auto_submit);
      sendResponse(res);
      return true;
    }
    return false;
  });

  // 页面活跃时每 2.5 秒向 background 发送一次心跳以同步最新 DOM 状态并拉取待填词指令
  const tick = () => {
    try {
      chrome.runtime.sendMessage({ type: 'YJSL_CONTENT_TICK', dom: probeDom() }, () => {
        void chrome.runtime.lastError;
      });
    } catch (_) {}
  };
  tick();
  setInterval(tick, 2500);
})();
