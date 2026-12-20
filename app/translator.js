/* LinearCN Desktop — Windows 运行时汉化脚本（注入 Linear 预加载脚本 out/preload/index.js）
 *
 * 原理：在渲染进程预加载阶段注入，使用 MutationObserver 监听 DOM 变化，
 * 将界面中的英文文案按词库替换为中文；不修改任何网络请求与用户数据。
 * 词库与规则由工具在打包补丁时注入到 __LINEARCN_DICT__ / __LINEARCN_RULES__ 占位符处。
 */
(function () {
  'use strict';
  try {
    var host = location.hostname || '';
    if (!/^(?:[a-z0-9-]+\.)?linear\.app$/i.test(host)) return;

    var DICT = __LINEARCN_DICT__;
    var RULE_DEFS = __LINEARCN_RULES__;

    var map = new Map();
    Object.keys(DICT).forEach(function (k) { map.set(k, DICT[k]); });
    var rules = [];
    (RULE_DEFS || []).forEach(function (r) {
      try { rules.push({ re: new RegExp(r.re, r.flags || ''), to: r.to }); } catch (e) {}
    });

    var ATTRS = ['placeholder', 'aria-label', 'title', 'data-label', 'alt'];
    var SKIP_TAGS = /^(SCRIPT|STYLE|NOSCRIPT|TEXTAREA|CODE|PRE|KBD|SAMP)$/;
    var SKIP_SELECTOR = '[contenteditable="true"],[contenteditable=""],[data-lexical-editor="true"],.ProseMirror,.variable_name--root,[data-linear-cn-ignore]';

    // 诊断计数（供排查；对运行无影响）
    try { window.__lcnDbg = window.__lcnDbg || { scans: 0, obs: false, muts: 0, errs: 0, tr: 0, lastErr: '' }; } catch (e) {}

    function translateValue(raw) {
      if (!raw) return null;
      var hit = map.get(raw);
      if (hit !== undefined) return hit;
      if (raw.indexOf('Settings › ') === 0) {
        var rest = raw.slice('Settings › '.length);
        var sec = map.get(rest);
        return '设置 › ' + (sec !== undefined ? sec : rest);
      }
      if (raw.length > 160) return null;
      // 规则可多轮串联（最多 3 轮），例如 "you created Dec 15, 22:23:50" → "你创建于 12月15日, 22:23:50"
      var cur = raw;
      for (var pass = 0; pass < 3; pass++) {
        var changed = false;
        for (var i = 0; i < rules.length; i++) {
          var r = rules[i];
          if (r.re.test(cur)) {
            r.re.lastIndex = 0;
            var out = cur.replace(r.re, r.to);
            if (out !== cur) { cur = out; changed = true; }
          }
        }
        if (!changed) break;
      }
      return cur !== raw ? cur : null;
    }

    function isSkipped(el) {
      if (!el || el.nodeType !== 1) return false;
      if (SKIP_TAGS.test(el.tagName)) return true;
      try { if (el.closest && el.closest(SKIP_SELECTOR)) return true; } catch (e) {}
      return false;
    }

    function translateTextNode(node) {
      var v = node.nodeValue;
      if (!v || !/\S/.test(v)) return;
      var parent = node.parentElement;
      if (parent && isSkipped(parent)) return;
      var hit = map.get(v);
      if (hit !== undefined) {
        if (hit !== v && node.nodeValue === v) node.nodeValue = hit;
        return;
      }
      var trimmed = v.trim();
      if (!trimmed || trimmed === v) {
        var r = translateValue(v);
        if (r !== null && node.nodeValue === v) node.nodeValue = r;
        return;
      }
      var r2 = translateValue(trimmed);
      if (r2 !== null) {
        var lead = v.slice(0, v.indexOf(trimmed));
        var tail = v.slice(v.indexOf(trimmed) + trimmed.length);
        if (node.nodeValue === v) node.nodeValue = lead + r2 + tail;
      }
    }

    function translateAttrs(el) {
      if (!el || el.nodeType !== 1) return;
      if (isSkipped(el)) return;
      for (var i = 0; i < ATTRS.length; i++) {
        var name = ATTRS[i];
        var val = el.getAttribute(name);
        if (!val) continue;
        var r = translateValue(val);
        if (r === null) {
          var trimmed = val.trim();
          if (trimmed && trimmed !== val) {
            var rt = translateValue(trimmed);
            if (rt !== null) r = val.replace(trimmed, rt);
          }
        }
        if (r !== null && r !== val) el.setAttribute(name, r);
      }
    }

    function scanAttrs(root) {
      if (!root || root.nodeType !== 1) return;
      translateAttrs(root);
      var list;
      try { list = root.querySelectorAll('[placeholder],[aria-label],[title],[data-label],[alt]'); } catch (e) { return; }
      for (var i = 0; i < list.length; i++) translateAttrs(list[i]);
    }

    function scanTree(root) {
      if (!root) return;
      if (root.nodeType === 3) { translateTextNode(root); return; }
      if (root.nodeType !== 1 && root.nodeType !== 9 && root.nodeType !== 11) return;
      try { window.__lcnDbg.scans++; } catch (e) {}
      scanAttrs(root.nodeType === 1 ? root : document.body);
      var walker;
      try {
        walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
      } catch (e) { return; }
      var n;
      var budget = 0;
      while ((n = walker.nextNode())) {
        translateTextNode(n);
        if (++budget > 40000) break;
      }
    }

    function translateTitle() {
      try {
        var t = document.title;
        if (!t) return;
        var r = translateValue(t);
        if (r !== null && r !== t) document.title = r;
      } catch (e) {}
    }

    var scheduled = false;
    function scheduleFullScan(delay) {
      if (scheduled) return;
      scheduled = true;
      setTimeout(function () {
        scheduled = false;
        try { if (document.body) scanTree(document.body); translateTitle(); } catch (e) {}
      }, delay || 120);
    }

    var observer = null;
    function onMutations(muts) {
      for (var i = 0; i < muts.length; i++) {
        try { window.__lcnDbg.muts++; } catch (e) {}
        try {
          var m = muts[i];
          if (m.type === 'childList') {
            var added = m.addedNodes;
            for (var j = 0; j < added.length; j++) {
              var node = added[j];
              if (node.nodeType === 3) translateTextNode(node);
              else if (node.nodeType === 1) scanTree(node);
            }
          } else if (m.type === 'characterData') {
            translateTextNode(m.target);
          } else if (m.type === 'attributes') {
            translateAttrs(m.target);
          }
        } catch (e) {
          try { window.__lcnDbg.errs++; window.__lcnDbg.lastErr = String(e); } catch (_) {}
        }
      }
    }

    function startObserver() {
      if (observer || !document.documentElement) return;
      observer = new MutationObserver(onMutations);
      try {
        observer.observe(document.documentElement, {
          childList: true,
          subtree: true,
          characterData: true,
          attributes: true,
          attributeFilter: ATTRS
        });
        try { window.__lcnDbg.obs = true; } catch (e) {}
      } catch (e) {}
    }

    // 路由变化（SPA）或页面标题变化时同步刷新
    var lastHref = location.href;
    var lastTitle = document.title;
    var lastSafetyScan = Date.now();
    setInterval(function () {
      if (location.href !== lastHref) {
        lastHref = location.href;
        scheduleFullScan(260);
      }
      if (document.title !== lastTitle) {
        lastTitle = document.title;
        translateTitle();
        lastTitle = document.title;
      }
      // 兜底自愈：观察器尚未挂上时补挂；并每 2.6s 做一次轻量全量重扫，防止漏网或框架回写英文
      if (!observer) startObserver();
      if (Date.now() - lastSafetyScan > 2600) {
        lastSafetyScan = Date.now();
        scheduleFullScan(40);
      }
    }, 400);
    window.addEventListener('popstate', function () { scheduleFullScan(260); });
    window.addEventListener('hashchange', function () { scheduleFullScan(260); });

    var START_DELAY_MS = 3200;
    function boot() {
      // 等待页面完成加载与 React 水合后再开始汉化，避免干扰首屏水合
      try {
        startObserver();
        scheduleFullScan(80);
        setTimeout(function () { scheduleFullScan(900); }, 1400);
      } catch (e) {}
    }
    function scheduleBoot() {
      setTimeout(boot, START_DELAY_MS);
    }
    if (document.readyState === 'complete') {
      scheduleBoot();
    } else {
      window.addEventListener('load', scheduleBoot, { once: true });
      // 兜底：若 load 事件尚未触发但页面已可交互
      setTimeout(function () {
        if (!observer) boot();
      }, START_DELAY_MS + 6000);
    }
    console.log('[LinearCN] 汉化脚本已加载，词条 ' + map.size + '，规则 ' + rules.length);
  } catch (e) {
    try { console.log('[LinearCN] 初始化失败: ' + e); } catch (_) {}
  }
})();
