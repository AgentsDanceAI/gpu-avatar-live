// ==UserScript==
// @name         数字人开播台 · 读抖音公屏
// @namespace    https://github.com/AgentsDanceAI/gpu-avatar-live
// @version      0.2.0
// @description  把抖音网页直播间公屏上的评论 / 礼物报给数字人开播台 (studio.py 的 /api/ingest)
// @match        https://live.douyin.com/*
// @grant        GM_xmlhttpRequest
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        GM_registerMenuCommand
// @connect      *
// @run-at       document-idle
// ==/UserScript==

/* 怎么用 (开播电脑上的 Chrome, 装 Tampermonkey 后打开开播台页面上「装读公屏脚本」的链接):
     1. 开播台开播后, 复制「上报地址」(每场都会变)。
     2. 用这个浏览器打开自己的直播间网页 live.douyin.com/<房间号>, 点 Tampermonkey 菜单里的「填上报地址」粘进去。
        第一次上报时 Tampermonkey 会问「是否允许连接到 <你的开播台域名>」, 选总是允许。
     3. 右下角出现「读公屏 · 已报 N 条」就是在干活。没填地址时这个脚本什么都不做。
   原理: 只读这个页面上已经显示出来的公屏 (抖音网页自己收到的弹幕), 不调抖音接口、不抓包、不登录任何账号;
   盯着公屏区域 `.webcast-chatroom` 的变化, 每多一行就读「昵称：内容」, 分成评论 / 礼物 (点赞、进场、关注不报), 每秒打包上报。
   抖音网页一改版 (类名变了) 就得跟着改 parse。礼物那一行的写法以实际直播为准: 认不出来的行会记在控制台 (F12)。 */
(() => {
  "use strict";
  const KEY = "ingest_url";
  let url = GM_getValue(KEY, "");
  GM_registerMenuCommand("填上报地址", () => {
    const v = prompt("开播台上的「读公屏脚本的上报地址」(留空 = 停用)", url) ;
    if (v === null) return;
    url = v.trim(); GM_setValue(KEY, url); location.reload();
  });
  if (!url) return;

  const badge = document.createElement("div");
  badge.style.cssText = "position:fixed;right:12px;bottom:12px;z-index:99999;background:rgba(0,0,0,.72);color:#fff;font:12px/1.6 sans-serif;padding:4px 10px;border-radius:999px;pointer-events:none";
  document.body.append(badge);
  let sent = 0, stopped = "";
  const show = () => { badge.textContent = stopped ? "读公屏 · 已停: " + stopped : `读公屏 · 已报 ${sent} 条`; };
  show();

  // 这一页只是拿来读字的: 把它静音, 免得和开播的声音串在一起
  setInterval(() => document.querySelectorAll("video,audio").forEach((m) => { m.muted = true; }), 1500);

  const parse = (row) => {
    const text = (row.innerText || "").replace(/\s+/g, " ").trim();
    if (!text || /^欢迎来到直播间/.test(text)) return null;
    const m = text.match(/^(.{1,40}?)[：:]\s*(.*)$/);
    if (!m) return /送/.test(text) ? { kind: "unparsed", text: text.slice(0, 80) } : null;
    const user = m[1].trim(), body = m[2].trim();
    if (!body || /为主播点赞了|关注了主播|分享了直播间|^来了$|加入了直播间/.test(body)) return null;      // 只有表情 / 点赞 / 进场: 不报
    const g = body.match(/^送出了?\s*(.*?)\s*[×xX＊*]\s*(\d+)/) || (/^送出了?/.test(body) ? [0, body.replace(/^送出了?\s*/, ""), "1"] : null);
    if (g) {
      const alt = [...row.querySelectorAll("img[alt]")].map((i) => i.alt).filter(Boolean).pop() || "";
      return { kind: "gift", user, gift: (g[1] || alt || "礼物").slice(0, 20), count: Math.max(1, parseInt(g[2], 10) || 1) };
    }
    if (/送/.test(body) && /[×xX＊*]\s*\d+/.test(body)) return { kind: "unparsed", text: text.slice(0, 80) };
    return { kind: "comment", user, text: body.slice(0, 200) };
  };

  const seen = new Map(), buf = [];
  const keyOf = (ev) => ev.kind + "|" + (ev.user || "") + "|" + (ev.text || ev.gift + "x" + ev.count || "");
  const take = (row, quiet) => {
    if (!(row instanceof HTMLElement) || !/(^|\s)webcast-chatroom___item(\s|$)/.test(row.className || "")) return;
    const ev = parse(row);
    if (!ev) return;
    const key = row.getAttribute("data-id") || keyOf(ev);
    if (row.__k === key) return;                 // 同一行重画 (列表会复用节点, 内容没变就不是新的一条)
    row.__k = key;
    const now = Date.now();
    if (quiet || (seen.has(key) && now - seen.get(key) < 3000)) return;
    seen.set(key, now);
    if (seen.size > 2000) for (const [k, t] of seen) { if (now - t > 60000) seen.delete(k); }
    if (ev.kind === "unparsed") { console.warn("[读公屏] 没认出来的一行:", ev.text); return; }
    buf.push(ev);
  };
  const rowOf = (n) => (n instanceof HTMLElement ? n : n && n.parentElement)?.closest?.(".webcast-chatroom___item");

  const start = (root) => {
    root.querySelectorAll(".webcast-chatroom___item").forEach((r) => take(r, true));      // 进来之前就在公屏上的不报
    new MutationObserver((ms) => {
      const rows = new Set();
      for (const m of ms) {
        const r0 = rowOf(m.target); if (r0) rows.add(r0);
        for (const n of m.addedNodes) { const r = rowOf(n); if (r) rows.add(r); if (n instanceof HTMLElement) n.querySelectorAll(".webcast-chatroom___item").forEach((x) => rows.add(x)); }
      }
      rows.forEach((r) => take(r, false));
    }).observe(root, { childList: true, subtree: true, characterData: true });
  };
  const wait = setInterval(() => { const root = document.querySelector(".webcast-chatroom"); if (root) { clearInterval(wait); start(root); } }, 1000);

  setInterval(() => {
    if (stopped || !buf.length) return;
    const events = buf.splice(0, 50);
    GM_xmlhttpRequest({
      method: "POST", url, headers: { "Content-Type": "application/json" }, data: JSON.stringify({ events }), timeout: 10000,
      onload: (r) => { if (r.status === 200) sent += events.length; else if (r.status === 403) stopped = "这场已结束或地址不对"; show(); },
      onerror: () => { show(); }, ontimeout: () => { show(); },
    });
  }, 1000);
})();
