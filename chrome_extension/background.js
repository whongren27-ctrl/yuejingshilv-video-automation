// 越境食旅本地桥接扩展 Background Service Worker
const SERVER_BASES = ['http://127.0.0.1:8788', 'http://127.0.0.1:8789', 'http://127.0.0.1:8765'];
let activeServerBase = SERVER_BASES[0];

async function postJson(path, payload) {
  for (const base of [activeServerBase, ...SERVER_BASES.filter((b) => b !== activeServerBase)]) {
    try {
      const res = await fetch(`${base}${path}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (res.ok) {
        activeServerBase = base;
        return await res.json();
      }
    } catch (_) {}
  }
  return null;
}

// 接收来自 flow.google.com content.js 的定时心跳，上报 DOM 状态并拉取待执行的填词命令
chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (msg?.type === 'YJSL_CONTENT_TICK' && sender.tab?.id) {
    const tabId = sender.tab.id;
    postJson('/api/ext/sync', {
      tab_id: tabId,
      tab_url: sender.tab.url || '',
      dom: msg.dom,
    }).then((data) => {
      if (data && data.pending_command) {
        const cmd = data.pending_command;
        chrome.tabs.update(tabId, { active: true });
        chrome.tabs.sendMessage(
          tabId,
          {
            type: 'YJSL_FILL_PROMPT',
            command_id: cmd.command_id,
            shot_id: cmd.shot_id,
            stage: cmd.stage,
            prompt: cmd.prompt,
            auto_submit: cmd.auto_submit,
          },
          (execResult) => {
            void chrome.runtime.lastError;
            postJson('/api/ext/ack', {
              command_id: cmd.command_id,
              result: execResult || { ok: false, reason: 'NO_RESPONSE_FROM_TAB' },
            });
          }
        );
      }
      sendResponse({ ok: true });
    });
    return true;
  }
  return false;
});

// 监听用户在正常 Chrome 中从 Google Flow 下载的图片或视频，完成后立即通知本地服务自动匹配重命名
chrome.downloads.onChanged.addListener((delta) => {
  if (!delta.state || delta.state.current !== 'complete') return;
  chrome.downloads.search({ id: delta.id }, (items) => {
    if (!items || !items.length) return;
    const item = items[0];
    const url = (item.url || '') + ' ' + (item.referrer || '');
    if (
      url.includes('flow.google') ||
      url.includes('labs.google') ||
      url.includes('googleusercontent.com')
    ) {
      postJson('/api/ext/download-complete', {
        filename: item.filename || '',
        mime: item.mime || '',
        url_host: 'flow.google.com',
      });
    }
  });
});
