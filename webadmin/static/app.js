/* 真寻 AI · 管理台 前端 v3（零构建 Vue 3 / 真实头像 / 动效增强） */
(function () {
  'use strict';

  var Vue = window.Vue;
  var tg = (window.Telegram && window.Telegram.WebApp) || null;
  var THEME_KEY = 'adm_theme';
  var reduceMotion = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);

  // ---------------------------------------------------------------- 主题
  var savedTheme = 'dark';
  try { savedTheme = localStorage.getItem(THEME_KEY) || 'dark'; } catch (e) { /* ignore */ }
  var theme = Vue.ref(savedTheme === 'light' ? 'light' : 'dark');

  function applyTheme() {
    var dark = theme.value !== 'light';
    document.documentElement.setAttribute('data-theme', dark ? 'dark' : 'light');
    var bg = dark ? '#090909' : '#f3f0ea';
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', bg);
    try {
      if (tg) {
        if (tg.setHeaderColor) tg.setHeaderColor(bg);
        if (tg.setBackgroundColor) tg.setBackgroundColor(bg);
        if (tg.setBottomBarColor) tg.setBottomBarColor(bg);
      }
    } catch (e) { /* ignore */ }
  }
  applyTheme();

  // ---------------------------------------------------------------- 工具
  function haptic(type) {
    try { if (tg && tg.HapticFeedback) tg.HapticFeedback.impactOccurred(type || 'light'); } catch (e) { /* ignore */ }
  }
  function sel(type) {
    try { if (tg && tg.HapticFeedback && tg.HapticFeedback.selectionChanged) tg.HapticFeedback.selectionChanged(); } catch (e) { /* ignore */ }
    if (type) haptic(type);
  }

  function applyInsets() {
    try {
      var root = document.documentElement;
      var s = (tg && tg.safeAreaInset) || {};
      var c = (tg && tg.contentSafeAreaInset) || {};
      if (typeof s.top === 'number') root.style.setProperty('--tg-sat', s.top + 'px');
      if (typeof s.bottom === 'number') root.style.setProperty('--tg-sab', s.bottom + 'px');
      if (typeof c.top === 'number') root.style.setProperty('--tg-ctop', c.top + 'px');
      if (typeof c.bottom === 'number') root.style.setProperty('--tg-cbot', c.bottom + 'px');
    } catch (e) { /* ignore */ }
  }

  async function api(path, opts) {
    opts = opts || {};
    var ctl = new AbortController();
    var timer = setTimeout(function () { ctl.abort(); }, opts.timeout || 15000);
    var headers = { 'X-AW': '1' };
    if (opts.body) headers['Content-Type'] = 'application/json';
    try {
      var res = await fetch(path, {
        method: opts.method || 'GET',
        headers: headers,
        body: opts.body ? JSON.stringify(opts.body) : undefined,
        credentials: 'same-origin',
        signal: ctl.signal
      });
      var data = {};
      try { data = await res.json(); } catch (e) { /* ignore */ }
      if (!res.ok || !data.ok) {
        var err = new Error(data.error || ('请求失败（HTTP ' + res.status + '）'));
        err.status = res.status;
        err.code = data.code || '';
        throw err;
      }
      return data.data;
    } catch (e) {
      if (e && e.name === 'AbortError') {
        var t = new Error('请求超时，请检查网络后重试');
        t.timeout = true;
        throw t;
      }
      throw e;
    } finally {
      clearTimeout(timer);
    }
  }

  async function apiUpload(path, formData) {
    var ctl = new AbortController();
    var timer = setTimeout(function () { ctl.abort(); }, 180000);
    try {
      var res = await fetch(path, {
        method: 'POST',
        headers: { 'X-AW': '1' },
        body: formData,
        credentials: 'same-origin',
        signal: ctl.signal
      });
      var data = {};
      try { data = await res.json(); } catch (e) { /* ignore */ }
      if (!res.ok || !data.ok) {
        var err = new Error(data.error || ('上传失败（HTTP ' + res.status + '）'));
        err.status = res.status;
        err.code = data.code || '';
        throw err;
      }
      return data.data;
    } catch (e) {
      if (e && e.name === 'AbortError') throw new Error('上传超时，请换小一点的文件或检查网络');
      throw e;
    } finally {
      clearTimeout(timer);
    }
  }

  var TABS = [
    { id: 'ov', name: '概览', icon: 'M3 3h7v7H3zM14 3h7v7h-7zM14 14h7v7h-7zM3 14h7v7H3z' },
    { id: 'us', name: '用户', icon: 'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75' },
    { id: 'or', name: '订单', icon: 'M6 2h9l5 5v15H6zM15 2v5h5M9 13h6M9 17h4' },
    { id: 'sv', name: '服务', icon: 'M3 12h4l2-7 4 14 2-7h6' },
    { id: 'op', name: '运营', icon: 'M4 9v6l12 5V4L4 9zM16 8a4 4 0 0 1 0 8M7 14v5' },
    { id: 'pr', name: '提示词', icon: 'M8 6l-5 6 5 6M16 6l5 6-5 6M13.5 4l-3 16' },
    { id: 'tk', name: '工单', icon: 'M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z' },
    { id: 'md', name: '模式', icon: 'M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6' },
    { id: 'gr', name: '灰度', icon: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 3v18' },
    { id: 'ch', name: '渠道', icon: 'M18 8a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM6 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM18 22a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM8.6 13.5l6.8 4M15.4 6.5l-6.8 4' },
    { id: 'pl', name: '号池', icon: 'M12 8c4.4 0 8-1.3 8-3s-3.6-3-8-3-8 1.3-8 3 3.6 3 8 3zM4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3' },
    { id: 'ml', name: '模型', icon: 'M9 3v3M15 3v3M9 18v3M15 18v3M3 9h3M3 15h3M18 9h3M18 15h3M7 7h10v10H7z' }
  ];

  var ORDER_TABS = [
    { k: 'all', n: '全部' }, { k: 'pending', n: '待支付' },
    { k: 'paid', n: '已支付' }, { k: 'expired', n: '已关闭' }
  ];
  var USER_FILTERS = [
    { k: 'all', n: '全部' }, { k: 'banned', n: '封禁' },
    { k: 'debt', n: '有欠款' }, { k: 'zero', n: '零余额' }
  ];

  var STATUS_CN = { paid: '已支付', pending: '待支付', expired: '已关闭' };
  var STATE_CN = {
    active: '运行中', reloading: '重载中', inactive: '已停止', failed: '异常',
    activating: '启动中', deactivating: '停止中', unknown: '未知'
  };

  // ---------------------------------------------------------------- 真实头像
  var XAva = {
    props: {
      uid: { type: [Number, String], default: 0 },
      name: { type: String, default: '' },
      size: { type: String, default: '' }
    },
    setup: function (props) {
      var st = Vue.ref('load');
      var txt = Vue.computed(function () {
        var s = String(props.name || '').trim();
        return s ? s.slice(0, 1).toUpperCase() : '?';
      });
      var cls = Vue.computed(function () { return 'c' + (Math.abs(Number(props.uid) || 0) % 4); });
      var imgEl = Vue.ref(null);
      Vue.onMounted(function () {
        var im = imgEl.value;
        if (im && im.complete) st.value = im.naturalWidth ? 'ok' : 'err';
      });
      return { st: st, txt: txt, cls: cls, imgEl: imgEl };
    },
    template:
      '<span class="ava" :class="[cls, size]" :data-st="st">' +
      '<img v-if="st!==\'err\'" ref="imgEl" :src="\'/api/avatar/\' + uid" alt="" loading="lazy" decoding="async" ' +
      '@load="st=\'ok\'" @error="st=\'err\'">' +
      '<i class="ava-txt">{{ txt }}</i>' +
      '<span class="ava-shine" aria-hidden="true"></span>' +
      '</span>'
  };

  // ---------------------------------------------------------------- 数字滚动
  var XNum = {
    props: { value: { default: 0 }, dec: { type: Number, default: 0 } },
    setup: function (props) {
      var cur = Vue.ref(0);
      var raf = 0;
      var reduce = reduceMotion;

      function run(to) {
        to = Number(to) || 0;
        cancelAnimationFrame(raf);
        if (reduce) { cur.value = to; return; }
        var from = Number(cur.value) || 0;
        var start = performance.now();
        var dur = 720;
        function step(t) {
          var p = Math.min(1, (t - start) / dur);
          var e = 1 - Math.pow(1 - p, 4);
          cur.value = from + (to - from) * e;
          if (p < 1) raf = requestAnimationFrame(step);
          else cur.value = to;
        }
        raf = requestAnimationFrame(step);
      }

      Vue.watch(function () { return Number(props.value) || 0; }, run, { immediate: true });
      Vue.onBeforeUnmount(function () { cancelAnimationFrame(raf); });

      var text = Vue.computed(function () {
        return Number(cur.value).toLocaleString('zh-CN', {
          minimumFractionDigits: props.dec,
          maximumFractionDigits: props.dec
        });
      });
      return { text: text };
    },
    template: '<span class="xnum">{{ text }}</span>'
  };

  // ---------------------------------------------------------------- 水波
  function installRipple() {
    var down = null;
    document.addEventListener('pointerdown', function (e) {
      var el = e.target && e.target.closest && e.target.closest('.row,.btn,.tabs button,.seg button,.icon-btn,.mini-row.tap');
      if (!el) return;
      down = { x: e.clientX, y: e.clientY, el: el, dead: false };
    }, { passive: true });
    document.addEventListener('pointermove', function (e) {
      if (!down) return;
      if (Math.hypot(e.clientX - down.x, e.clientY - down.y) > 12) down.dead = true;
    }, { passive: true });
    document.addEventListener('pointerup', function (e) {
      var d = down;
      down = null;
      if (!d || d.dead) return;
      var el = d.el;
      var r = el.getBoundingClientRect();
      var size = Math.max(r.width, r.height) * 1.25;
      var s = document.createElement('span');
      s.className = 'ripple';
      s.style.width = s.style.height = size + 'px';
      s.style.left = (e.clientX - r.left - size / 2) + 'px';
      s.style.top = (e.clientY - r.top - size / 2) + 'px';
      el.appendChild(s);
      setTimeout(function () { if (s.parentNode) s.parentNode.removeChild(s); }, 640);
    }, { passive: true });
    document.addEventListener('pointercancel', function () { down = null; }, { passive: true });
  }

  // ---------------------------------------------------------------- 指针光斑（桌面）
  function installGlow() {
    if (!window.matchMedia || !window.matchMedia('(hover: hover) and (pointer: fine)').matches) return;
    document.addEventListener('pointermove', function (e) {
      var el = e.target && e.target.closest && e.target.closest('.card,.kpi');
      if (!el) return;
      var r = el.getBoundingClientRect();
      el.style.setProperty('--mx', (e.clientX - r.left) + 'px');
      el.style.setProperty('--my', (e.clientY - r.top) + 'px');
    }, { passive: true });
  }

  function perfProbe() {
    var q = '';
    try { q = new URLSearchParams(location.search).get('perf') || ''; } catch (e) { /* ignore */ }
    if (q === 'lite') { document.documentElement.classList.add('perf-lite'); return; }
    if (q === 'full') return;
    if (document.hidden) return;
    setTimeout(function () {
      var frames = 0;
      var t0 = performance.now();
      function tick(t) {
        frames += 1;
        if (t - t0 < 1400) requestAnimationFrame(tick);
        else {
          var fps = frames / ((t - t0) / 1000);
          // 只在真的明显掉帧时才降级，别把入场动画误杀
          if (fps < 30) document.documentElement.classList.add('perf-lite');
        }
      }
      requestAnimationFrame(tick);
    }, 2200);
  }

  // ---------------------------------------------------------------- 应用
  var app = Vue.createApp({
    setup: function () {
      var ready = Vue.ref(false);
      var booting = Vue.ref(true);
      var needTg = Vue.ref(false);
      var authErr = Vue.ref('');
      var authCode = Vue.ref('');
      var me = Vue.ref(null);
      var tab = Vue.ref('ov');
      var weekMode = Vue.ref('calls');

      var ov = Vue.reactive({ loading: false, error: '', data: null });
      var users = Vue.reactive({ loading: false, error: '', rows: [], total: 0, q: '', filter: 'all', page: 0 });
      var orders = Vue.reactive({ loading: false, error: '', rows: [], total: 0, q: '', state: 'all', page: 0 });
      var svc = Vue.reactive({ loading: false, error: '', data: null });
      var pr = Vue.reactive({ loading: false, error: '', info: null, text: '', backups: [] });
      var cast = Vue.reactive({
        loading: false, error: '', counts: {}, scopes: {
          all: '全部用户', active: '近 30 天活跃', paid: '付过费的用户'
        }, tasks: [], scope: 'all', text: '',
        mode: 'text', file: null, fileName: '', fileSize: 0, filePreview: ''
      });
      var codes = Vue.reactive({ loading: false, error: '', rows: [] });
      var inv = Vue.reactive({ loading: false, error: '', stats: {}, recent: [] });
      var pay = Vue.reactive({ loading: false, error: '', data: null });
      var codeResult = Vue.ref(null);
      var audit = Vue.reactive({ loading: false, error: '', rows: [] });
      var ticketTabs = [{ k: 'open', n: '待处理' }, { k: 'processing', n: '处理中' },
        { k: 'resolved', n: '已解决' }, { k: 'closed', n: '已关闭' }];
      var poolTabs = [{ k: 'all', n: '全部' }, { k: 'ok', n: '正常' }, { k: 'pending', n: '待审' },
        { k: 'revoked', n: '已撤回' }, { k: 'ghost', n: '幽灵' }];
      var tk = Vue.reactive({ loading: false, error: '', status: 'open', counts: {}, rows: [], total: 0, page: 0, busy: false });
      var md = Vue.reactive({ loading: false, error: '', rows: [], total: 0, on: 0 });
      var gr = Vue.reactive({ loading: false, error: '', loaded: false, enabled: false, uids: [] });
      var ch = Vue.reactive({ loading: false, error: '', rows: [], default: '' });
      var pl = Vue.reactive({ loading: false, error: '', state: 'ok', q: '', accounts: [], total: 0, stats: null, page: 1, busy: false });
      var ml = Vue.reactive({ loading: false, error: '', channels: [], peak: '' });
      var tkReply = Vue.ref('');
      var tkBusy = Vue.ref(false);
      var modeEdit = Vue.reactive({ name: '', intro: '', prompt: '', price_type: 'free', price_value: 0 });
      var modeBusy = Vue.ref(false);
      var newModeName = Vue.ref('');
      var grayBusy = Vue.ref(false);
      var grayAdd = Vue.ref('');
      var chBusy = Vue.ref(false);
      var chTest = Vue.ref('');
      var sheet = Vue.ref(null);
      var dlg = Vue.ref(null);
      var editor = Vue.ref(null);
      var diffBox = Vue.ref(null);

      var dir = Vue.ref('fwd');
      var prevTab = 0;
      var scrolled = Vue.ref(false);
      var pull = Vue.ref(0);
      var toastMsg = Vue.ref(null);
      var prog = Vue.ref(0);
      var progOn = Vue.ref(false);
      var dragY = Vue.ref(0);
      var dragging = Vue.ref(false);

      var searchTimer = null;
      var orderTimer = null;
      var toastTimer = 0;
      var progTimer = 0;
      var castTimer = 0;
      var dragStart = 0;
      var pullStart = 0;
      var pullTracking = false;

      var tabIndex = Vue.computed(function () {
        for (var i = 0; i < TABS.length; i++) if (TABS[i].id === tab.value) return i;
        return 0;
      });
      var orderIndex = Vue.computed(function () {
        for (var i = 0; i < ORDER_TABS.length; i++) if (ORDER_TABS[i].k === orders.state) return i;
        return 0;
      });
      var ticketTabIndex = Vue.computed(function () {
        for (var i = 0; i < ticketTabs.length; i++) if (ticketTabs[i].k === tk.status) return i;
        return 0;
      });
      var poolTabIndex = Vue.computed(function () {
        for (var i = 0; i < poolTabs.length; i++) if (poolTabs[i].k === pl.state) return i;
        return 0;
      });

      var busy = Vue.computed(function () {
        if (sheet.value && sheet.value.loading) return true;
        if (tab.value === 'ov') return ov.loading;
        if (tab.value === 'us') return users.loading;
        if (tab.value === 'or') return orders.loading;
        if (tab.value === 'sv') return svc.loading;
        if (tab.value === 'op') return cast.loading || codes.loading || inv.loading || pay.loading;
        if (tab.value === 'pr') return pr.loading;
        if (tab.value === 'tk') return tk.loading;
        if (tab.value === 'md') return md.loading;
        if (tab.value === 'gr') return gr.loading;
        if (tab.value === 'ch') return ch.loading;
        if (tab.value === 'pl') return pl.loading;
        if (tab.value === 'ml') return ml.loading;
        return false;
      });

      var overlayOpen = Vue.computed(function () {
        return !!(sheet.value || dlg.value || editor.value || diffBox.value);
      });
      var editorDirty = Vue.computed(function () {
        return !!(editor.value && editor.value.text !== pr.text);
      });

      // 顶部进度条：忙的时候爬到 88%，闲下来冲满再淡出
      Vue.watch(busy, function (v) {
        clearInterval(progTimer);
        if (v) {
          progOn.value = true;
          prog.value = Math.max(6, prog.value);
          progTimer = setInterval(function () {
            prog.value = Math.min(88, prog.value + Math.max(0.8, (88 - prog.value) * 0.12));
          }, 170);
        } else if (progOn.value) {
          prog.value = 100;
          progTimer = setTimeout(function () {
            progOn.value = false;
            prog.value = 0;
          }, 360);
        }
      });

      function toast(text, kind) {
        toastMsg.value = { text: text, kind: kind || 'ok' };
        clearTimeout(toastTimer);
        toastTimer = setTimeout(function () { toastMsg.value = null; }, 2400);
      }

      function n(v) { return Number(v || 0).toLocaleString('zh-CN'); }
      function money(v) { return Number(v || 0).toFixed(2); }
      function when(ts) {
        if (!ts) return '—';
        try {
          return new Date(Number(ts) * 1000).toLocaleString('zh-CN', {
            timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit',
            hour: '2-digit', minute: '2-digit', hour12: false
          }).replace(/\//g, '-');
        } catch (e) { return '—'; }
      }
      function day(ts) {
        if (!ts) return '—';
        try {
          return new Date(Number(ts) * 1000).toLocaleDateString('zh-CN', {
            timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit'
          }).replace(/\//g, '-');
        } catch (e) { return '—'; }
      }
      function uptime(s) {
        s = Number(s || 0);
        var d = Math.floor(s / 86400);
        var h = Math.floor((s % 86400) / 3600);
        var m = Math.floor((s % 3600) / 60);
        return d ? (d + ' 天 ' + h + ' 小时') : (h + ' 小时 ' + m + ' 分');
      }
      function gb(b) { return (Number(b || 0) / 1073741824).toFixed(1); }
      function statusCn(s) { return STATUS_CN[s] || s || '—'; }
      function stateCn(s) { return STATE_CN[s] || s || '—'; }
      function avatar(u) {
        var name = String((u && (u.first_name || u.username)) || '?').trim();
        return name ? name.slice(0, 1).toUpperCase() : '?';
      }

      function pct(a, b) {
        a = Number(a) || 0; b = Number(b) || 0;
        if (!b) return a ? 100 : 0;
        return Math.round(((a - b) / b) * 100);
      }
      function trendText(v) {
        if (!v) return '—';
        return (v > 0 ? '▲ ' : '▼ ') + Math.abs(Math.round(v)) + '%';
      }
      function trendClass(v) { return v > 0 ? 'up' : (v < 0 ? 'down' : 'flat'); }

      var incomeTrend = Vue.computed(function () {
        var t = ov.data && ov.data.today;
        return t ? pct(t.income, t.income_y) : 0;
      });
      var newTrend = Vue.computed(function () {
        var u = ov.data && ov.data.users;
        return u ? pct(u.new_today, u.new_yday) : 0;
      });
      var activeTrend = Vue.computed(function () {
        var u = ov.data && ov.data.users;
        return u ? pct(u.active_today, u.active_yday) : 0;
      });

      var incomeMax = Vue.computed(function () {
        var w = (ov.data && ov.data.week) || [];
        var m = 1;
        for (var i = 0; i < w.length; i++) m = Math.max(m, Number(w[i].income) || 0);
        return m;
      });
      var weekMax = Vue.computed(function () {
        var w = (ov.data && ov.data.week) || [];
        var m = 1;
        for (var i = 0; i < w.length; i++) m = Math.max(m, Number(weekMode.value === 'calls' ? w[i].calls : w[i].income) || 0);
        return m;
      });
      var monthMax = Vue.computed(function () {
        var w = (ov.data && ov.data.month) || [];
        var m = 1;
        for (var i = 0; i < w.length; i++) m = Math.max(m, Number(w[i].income) || 0);
        return m;
      });
      function barH(v, max) {
        var p = (Number(v) || 0) / (Number(max) || 1) * 100;
        return Math.max(7, Math.round(p));
      }

      async function loadOv() {
        ov.loading = true; ov.error = '';
        try { ov.data = await api('/api/overview'); }
        catch (e) { ov.error = e.message; }
        finally { ov.loading = false; }
      }

      async function loadUsers(reset) {
        if (reset) { users.page = 0; users.rows = []; }
        users.loading = true; users.error = '';
        try {
          var d = await api('/api/users?q=' + encodeURIComponent(users.q) +
            '&filter=' + encodeURIComponent(users.filter) + '&page=' + users.page);
          users.total = d.total;
          users.rows = reset ? d.rows : users.rows.concat(d.rows);
        } catch (e) {
          users.error = e.message;
        } finally {
          users.loading = false;
        }
      }

      async function loadOrders(reset) {
        if (reset) { orders.page = 0; orders.rows = []; }
        orders.loading = true; orders.error = '';
        try {
          var d = await api('/api/orders?state=' + orders.state + '&q=' +
            encodeURIComponent(orders.q) + '&page=' + orders.page);
          orders.total = d.total;
          orders.rows = reset ? d.rows : orders.rows.concat(d.rows);
        } catch (e) {
          orders.error = e.message;
        } finally {
          orders.loading = false;
        }
      }

      async function loadSvc() {
        svc.loading = true; svc.error = '';
        try { svc.data = await api('/api/services'); }
        catch (e) { svc.error = e.message; }
        finally { svc.loading = false; }
      }

      async function loadPrompt() {
        pr.loading = true; pr.error = '';
        try {
          var d = await api('/api/prompt');
          pr.info = d.info; pr.text = d.text; pr.backups = d.backups || [];
        } catch (e) {
          pr.error = e.message;
        } finally {
          pr.loading = false;
        }
      }

      async function loadAudit() {
        audit.loading = true; audit.error = '';
        try {
          var d = await api('/api/audit?limit=8');
          audit.rows = d.rows || [];
        } catch (e) {
          audit.error = e.message;
        } finally {
          audit.loading = false;
        }
      }

      async function loadCast(silent) {
        if (!silent) cast.loading = true;
        if (!silent) cast.error = '';
        try {
          var d = await api('/api/cast');
          cast.counts = d.counts || {};
          if (d.scopes) cast.scopes = d.scopes;
          cast.tasks = d.tasks || [];
          cast.error = '';
        } catch (e) {
          if (!silent) cast.error = e.message;
        } finally {
          if (!silent) cast.loading = false;
        }
      }

      async function loadCodes() {
        codes.loading = true; codes.error = '';
        try {
          var d = await api('/api/codes?limit=12');
          codes.rows = d.rows || [];
        } catch (e) {
          codes.error = e.message;
        } finally {
          codes.loading = false;
        }
      }

      async function loadInvite() {
        inv.loading = true; inv.error = '';
        try {
          var d = await api('/api/invite');
          inv.stats = d.stats || {};
          inv.recent = d.recent || [];
        } catch (e) {
          inv.error = e.message;
        } finally {
          inv.loading = false;
        }
      }

      async function loadPay() {
        pay.loading = true; pay.error = '';
        try {
          pay.data = await api('/api/payments');
        } catch (e) {
          pay.error = e.message;
        } finally {
          pay.loading = false;
        }
      }

      async function loadOps() {
        await Promise.all([loadCast(false), loadCodes(), loadInvite(), loadPay()]);
      }

      function startCastPoll() {
        clearInterval(castTimer);
        castTimer = setInterval(function () {
          if (tab.value !== 'op') return;
          var active = false;
          for (var i = 0; i < cast.tasks.length; i++) {
            var st = cast.tasks[i].state;
            if (st === 'running' || st === 'pending') { active = true; break; }
          }
          if (active) loadCast(true);
        }, 4000);
      }

      function stopCastPoll() {
        clearInterval(castTimer);
        castTimer = 0;
      }

      function scrollTabIntoView(smooth) {
        try {
          var nav = document.querySelector('.tabs');
          if (!nav) return;
          var btn = nav.querySelectorAll('button')[tabIndex.value];
          if (!btn) return;
          var left = btn.offsetLeft - (nav.clientWidth - btn.offsetWidth) / 2;
          var max = nav.scrollWidth - nav.clientWidth;
          if (left < 0) left = 0;
          if (left > max) left = max;
          if (smooth === false || !nav.scrollTo) nav.scrollLeft = left;
          else nav.scrollTo({ left: left, behavior: 'smooth' });
        } catch (e) { /* ignore */ }
      }

      function go(id) {
        if (tab.value === id) return;
        if (id !== 'op') stopCastPoll();
        var ni = 0;
        for (var i = 0; i < TABS.length; i++) if (TABS[i].id === id) ni = i;
        dir.value = ni > prevTab ? 'fwd' : 'back';
        prevTab = ni;
        sel();
        tab.value = id;
        scrollTabIntoView(true);
        try { window.scrollTo(0, 0); } catch (e) { /* ignore */ }
        if (id === 'ov' && !ov.data) loadOv();
        if (id === 'us' && !users.rows.length && !users.error) loadUsers(true);
        if (id === 'or' && !orders.rows.length && !orders.error) loadOrders(true);
        if (id === 'sv' && !svc.data && !svc.error) loadSvc();
        if (id === 'sv') loadAudit();
        if (id === 'pr' && !pr.info && !pr.error) loadPrompt();
        if (id === 'op') { loadOps(); startCastPoll(); }
        if (id === 'tk') { tk.page = 0; loadTk(false); }
        if (id === 'md') loadMd();
        if (id === 'gr') loadGr();
        if (id === 'ch') loadCh();
        if (id === 'pl') { pl.page = 1; loadPl(false); }
        if (id === 'ml') loadMl();
      }

      function refresh() {
        sel();
        var p = null;
        if (tab.value === 'ov') p = loadOv();
        else if (tab.value === 'us') p = loadUsers(true);
        else if (tab.value === 'or') p = loadOrders(true);
        else if (tab.value === 'sv') { p = loadSvc(); loadAudit(); }
        else if (tab.value === 'op') p = loadOps();
        else if (tab.value === 'pr') p = loadPrompt();
        else if (tab.value === 'tk') { tk.page = 0; p = loadTk(false); }
        else if (tab.value === 'md') p = loadMd();
        else if (tab.value === 'gr') p = loadGr();
        else if (tab.value === 'ch') p = loadCh();
        else if (tab.value === 'pl') { pl.page = 1; p = loadPl(false); }
        else if (tab.value === 'ml') p = loadMl();
        if (p && p.then) p.then(function () {
          var err2 = tab.value === 'ov' ? ov.error : (tab.value === 'us' ? users.error :
            (tab.value === 'or' ? orders.error : (tab.value === 'sv' ? svc.error :
              (tab.value === 'op' ? (cast.error || codes.error || inv.error || pay.error) :
                (tab.value === 'pr' ? pr.error : (tab.value === 'tk' ? tk.error :
                  (tab.value === 'md' ? md.error : (tab.value === 'gr' ? gr.error :
                    (tab.value === 'ch' ? ch.error : (tab.value === 'pl' ? pl.error : ml.error))))))))));
          if (err2) { toast('刷新失败', 'err'); return; }
          toast('已刷新', 'ok');
          try { if (tg && tg.HapticFeedback) tg.HapticFeedback.notificationOccurred('success'); } catch (e) { /* ignore */ }
        }).catch(function () { /* loader 自己显示错误 */ });
      }

      function onSearch() {
        clearTimeout(searchTimer);
        searchTimer = setTimeout(function () { loadUsers(true); }, 350);
      }
      function onOrderSearch() {
        clearTimeout(orderTimer);
        orderTimer = setTimeout(function () { loadOrders(true); }, 350);
      }
      function moreUsers() { users.page += 1; loadUsers(false); }
      function moreOrders() { orders.page += 1; loadOrders(false); }
      function setUserFilter(k) {
        if (users.filter === k) return;
        sel();
        users.filter = k;
        loadUsers(true);
      }
      function setOrderState(k) {
        if (orders.state === k) return;
        sel();
        orders.state = k;
        loadOrders(true);
      }
      function setWeekMode(m) {
        if (weekMode.value === m) return;
        sel();
        weekMode.value = m;
      }

      function openUser(u) {
        var uid = u && u.user_id;
        if (!uid) return;
        sel();
        sheet.value = { kind: 'user', title: '用户 ' + uid, loading: true, error: '', payload: u };
        api('/api/user/' + uid).then(function (d) {
          if (sheet.value && sheet.value.kind === 'user' && sheet.value.payload.user_id === uid) {
            sheet.value.data = d;
            sheet.value.loading = false;
          }
        }).catch(function (e) {
          if (sheet.value) { sheet.value.error = e.message; sheet.value.loading = false; }
        });
      }

      function openOrder(o) {
        var no = o && o.out_trade_no;
        if (!no) return;
        sel();
        sheet.value = { kind: 'order', title: '订单', loading: true, error: '', payload: o };
        api('/api/order/' + encodeURIComponent(no)).then(function (d) {
          if (sheet.value && sheet.value.kind === 'order' && sheet.value.payload.out_trade_no === no) {
            sheet.value.data = d;
            sheet.value.loading = false;
          }
        }).catch(function (e) {
          if (sheet.value) { sheet.value.error = e.message; sheet.value.loading = false; }
        });
      }

      function reloadSheet() {
        if (!sheet.value) return;
        if (sheet.value.kind === 'user') openUser(sheet.value.payload);
        else openOrder(sheet.value.payload);
      }
      function closeSheet() {
        sheet.value = null;
        if (tab.value === 'tk') loadTk(false);
        else if (tab.value === 'md') loadMd();
        else if (tab.value === 'gr') loadGr();
        else if (tab.value === 'ch') loadCh();
        else if (tab.value === 'pl') loadPl(false);
        else if (tab.value === 'ml') loadMl();
      }

      // ------------------------------------------------------------ 更多：工单 / 模式 / 灰度 / 渠道 / 号池 / 模型
      // ------------------------------------------------------------ 工单 / 模式 / 灰度 / 渠道 / 号池 / 模型
      async function loadTk(append) {
        tk.error = '';
        if (!append) tk.loading = true;
        tk.busy = true;
        try {
          var d = await api('/api/tickets?status=' + encodeURIComponent(tk.status) + '&page=' + (tk.page || 0));
          tk.rows = append ? tk.rows.concat(d.rows || []) : (d.rows || []);
          tk.counts = d.counts || {};
          tk.total = d.total || 0;
        } catch (e) { tk.error = e.message; }
        finally { tk.loading = false; tk.busy = false; }
      }
      function switchTicketStatus(k) {
        if (tk.status === k) return;
        sel();
        tk.status = k; tk.page = 0;
        loadTk(false);
      }
      function moreTk() {
        if (tk.busy) return;
        tk.page = (tk.page || 0) + 1;
        loadTk(true);
      }
      function openTicket(tid) {
        sel();
        sheet.value = { kind: 'ticket', title: '工单 #' + tid, loading: true, error: '' };
        tkReply.value = '';
        api('/api/ticket/' + tid).then(function (d) {
          if (sheet.value && sheet.value.kind === 'ticket') { sheet.value.data = d; sheet.value.loading = false; }
        }).catch(function (e) {
          if (sheet.value && sheet.value.kind === 'ticket') { sheet.value.error = e.message; sheet.value.loading = false; }
        });
      }
      function sendTicketReply() {
        if (!sheet.value || sheet.value.kind !== 'ticket' || tkBusy.value) return;
        var text = (tkReply.value || '').trim();
        if (!text) return;
        tkBusy.value = true;
        api('/api/ticket/' + sheet.value.data.ticket.id + '/reply', { method: 'POST', body: { body: text } })
          .then(function (d) {
            tkBusy.value = false; tkReply.value = '';
            if (sheet.value && sheet.value.kind === 'ticket') sheet.value.data = d;
            toast('已回复用户', 'ok'); hapticResult(true);
          }).catch(function (e) { tkBusy.value = false; toast(e.message || '回复失败', 'err'); hapticResult(false); });
      }
      function setTicketStatus(st) {
        if (!sheet.value || sheet.value.kind !== 'ticket' || tkBusy.value) return;
        tkBusy.value = true;
        api('/api/ticket/' + sheet.value.data.ticket.id + '/status', { method: 'POST', body: { status: st } })
          .then(function (d) {
            tkBusy.value = false;
            if (sheet.value && sheet.value.kind === 'ticket') sheet.value.data = d;
            toast('状态已更新', 'ok'); hapticResult(true);
          }).catch(function (e) { tkBusy.value = false; toast(e.message || '操作失败', 'err'); hapticResult(false); });
      }

      async function loadMd() {
        md.loading = true; md.error = '';
        try {
          var d = await api('/api/modes');
          md.rows = d.rows || []; md.total = d.total || 0; md.on = d.on || 0;
        } catch (e) { md.error = e.message; }
        finally { md.loading = false; }
      }
      function openMode(mid) {
        sel();
        sheet.value = { kind: 'mode', title: '模式 #' + mid, loading: true, error: '' };
        api('/api/mode/' + mid).then(function (d) {
          if (sheet.value && sheet.value.kind === 'mode') {
            sheet.value.data = d; sheet.value.loading = false;
            modeEdit.name = d.mode.name; modeEdit.intro = d.mode.intro;
            modeEdit.prompt = d.mode.prompt; modeEdit.price_type = d.mode.price_type;
            modeEdit.price_value = d.mode.price_value;
          }
        }).catch(function (e) {
          if (sheet.value && sheet.value.kind === 'mode') { sheet.value.error = e.message; sheet.value.loading = false; }
        });
      }
      function modePatch(body, okMsg) {
        if (!sheet.value || sheet.value.kind !== 'mode' || modeBusy.value) return;
        modeBusy.value = true;
        api('/api/mode/' + sheet.value.data.mode.id + '/update', { method: 'POST', body: body })
          .then(function (d) {
            modeBusy.value = false;
            if (sheet.value && sheet.value.kind === 'mode') sheet.value.data = d;
            toast(okMsg || '已保存', 'ok'); hapticResult(true);
          }).catch(function (e) { modeBusy.value = false; toast(e.message || '保存失败', 'err'); hapticResult(false); });
      }
      function saveModeMeta() { modePatch({ name: modeEdit.name, intro: modeEdit.intro }, '名称与简介已保存'); }
      function saveModePrompt() { modePatch({ prompt: modeEdit.prompt }, '提示词已保存'); }
      function saveModePrice() {
        var v = Number(modeEdit.price_value) || 0;
        modePatch({ price_type: modeEdit.price_type, price_value: v }, '收费已保存');
      }
      function toggleMode() {
        if (!sheet.value || sheet.value.kind !== 'mode' || modeBusy.value) return;
        modeBusy.value = true;
        api('/api/mode/' + sheet.value.data.mode.id + '/toggle', { method: 'POST', body: { confirm: true } })
          .then(function (d) {
            modeBusy.value = false;
            if (sheet.value && sheet.value.kind === 'mode') sheet.value.data = d;
            toast(d.mode.enabled ? '已上架' : '已下架', 'ok');
          }).catch(function (e) { modeBusy.value = false; toast(e.message || '操作失败', 'err'); });
      }
      function deleteMode() {
        if (!sheet.value || sheet.value.kind !== 'mode' || modeBusy.value) return;
        if (!window.confirm('删除这个模式？用户端会立刻看不到它。')) return;
        modeBusy.value = true;
        api('/api/mode/' + sheet.value.data.mode.id + '/delete', { method: 'POST', body: { confirm: true } })
          .then(function () { modeBusy.value = false; toast('已删除', 'ok'); sheet.value = null; loadMd(); })
          .catch(function (e) { modeBusy.value = false; toast(e.message || '删除失败', 'err'); });
      }
      function createMode() {
        var name = (newModeName.value || '').trim();
        if (!name) return;
        api('/api/modes', { method: 'POST', body: { name: name, confirm: true } })
          .then(function (d) {
            newModeName.value = '';
            toast('已建草稿 #' + d.mode.id, 'ok');
            loadMd();
            openMode(d.mode.id);
          }).catch(function (e) { toast(e.message || '创建失败', 'err'); });
      }

      async function loadGr() {
        gr.loading = true; gr.error = '';
        try {
          var d = await api('/api/gray');
          gr.enabled = !!d.enabled; gr.uids = d.uids || []; gr.loaded = true;
        } catch (e) { gr.error = e.message; }
        finally { gr.loading = false; }
      }
      function grayPost(body, okMsg) {
        if (grayBusy.value) return;
        grayBusy.value = true;
        api('/api/gray', { method: 'POST', body: body }).then(function (d) {
          grayBusy.value = false;
          gr.enabled = !!d.enabled; gr.uids = d.uids || [];
          toast(okMsg || '已保存', 'ok'); hapticResult(true);
        }).catch(function (e) { grayBusy.value = false; toast(e.message || '操作失败', 'err'); hapticResult(false); });
      }
      function grayAction(act) { grayPost({ action: act }, act === 'toggle' ? '已切换' : '已清空'); }
      function grayAddUids() {
        var v = (grayAdd.value || '').trim();
        if (!v) return;
        grayPost({ action: 'add', uids: v }, '已加入名单');
        grayAdd.value = '';
      }
      function grayRemove(uid) { grayPost({ action: 'remove', uid: uid }, '已移除'); }

      async function loadCh() {
        ch.loading = true; ch.error = '';
        try {
          var d = await api('/api/channels');
          ch.rows = d.rows || []; ch.default = d.default || '';
        } catch (e) { ch.error = e.message; }
        finally { ch.loading = false; }
      }
      function openChannel(key) {
        sel();
        sheet.value = { kind: 'channel', title: '渠道 ' + key, loading: true, error: '' };
        chTest.value = '';
        api('/api/channel/' + encodeURIComponent(key)).then(function (d) {
          if (sheet.value && sheet.value.kind === 'channel') { sheet.value.data = d; sheet.value.loading = false; }
        }).catch(function (e) {
          if (sheet.value && sheet.value.kind === 'channel') { sheet.value.error = e.message; sheet.value.loading = false; }
        });
      }
      function channelAction(act) {
        if (!sheet.value || sheet.value.kind !== 'channel' || chBusy.value) return;
        chBusy.value = true;
        api('/api/channel/' + encodeURIComponent(sheet.value.data.channel.key) + '/action',
          { method: 'POST', body: { action: act, confirm: true } })
          .then(function (d) {
            chBusy.value = false;
            if (!sheet.value || sheet.value.kind !== 'channel') return;
            if (act === 'test') { chTest.value = d.text || ''; }
            else { sheet.value.data = d; toast('已保存', 'ok'); }
          }).catch(function (e) { chBusy.value = false; toast(e.message || '操作失败', 'err'); });
      }
      function channelModelToggle(m) {
        if (!sheet.value || sheet.value.kind !== 'channel' || chBusy.value) return;
        chBusy.value = true;
        api('/api/channel/' + encodeURIComponent(sheet.value.data.channel.key) + '/action',
          { method: 'POST', body: { action: 'model_toggle', model: m.name } })
          .then(function (d) {
            chBusy.value = false;
            if (sheet.value && sheet.value.kind === 'channel') sheet.value.data = d;
            toast(m.enabled ? '已停用' : '已启用', 'ok');
          }).catch(function (e) { chBusy.value = false; toast(e.message || '操作失败', 'err'); });
      }

      async function loadPl(append) {
        pl.error = '';
        if (!append) pl.loading = true;
        pl.busy = true;
        try {
          var d = await api('/api/pool?state=' + encodeURIComponent(pl.state) +
            '&page=' + (pl.page || 1) + '&q=' + encodeURIComponent(pl.q || ''));
          var dd = d.data || {};
          pl.accounts = append ? pl.accounts.concat(dd.accounts || []) : (dd.accounts || []);
          pl.total = dd.total || 0; pl.stats = dd.stats || null;
        } catch (e) { pl.error = e.message; }
        finally { pl.loading = false; pl.busy = false; }
      }
      function switchPoolState(k) {
        if (pl.state === k) return;
        sel();
        pl.state = k; pl.page = 1;
        loadPl(false);
      }
      function doPoolSearch() { pl.page = 1; loadPl(false); }
      function morePool() {
        if (pl.busy) return;
        pl.page = (pl.page || 1) + 1;
        loadPl(true);
      }
      function openPoolItem(pid) {
        sel();
        sheet.value = { kind: 'poolitem', title: '号池 #' + pid, loading: true, error: '' };
        api('/api/pool/' + pid).then(function (d) {
          if (sheet.value && sheet.value.kind === 'poolitem') { sheet.value.data = d; sheet.value.loading = false; }
        }).catch(function (e) {
          if (sheet.value && sheet.value.kind === 'poolitem') { sheet.value.error = e.message; sheet.value.loading = false; }
        });
      }
      function poolAction(act) {
        if (!sheet.value || sheet.value.kind !== 'poolitem' || chBusy.value) return;
        chBusy.value = true;
        api('/api/pool/' + sheet.value.data.item.id + '/action', { method: 'POST', body: { action: act, confirm: true } })
          .then(function () {
            chBusy.value = false;
            toast('已处理', 'ok');
            openPoolItem(sheet.value.data.item.id);
          }).catch(function (e) { chBusy.value = false; toast(e.message || '操作失败', 'err'); });
      }
      function poolStateCn(s) {
        return ({ ok: '正常', pending: '待审', revoked: '已撤回', ghost: '幽灵' })[s] || s || '—';
      }

      async function loadMl() {
        ml.loading = true; ml.error = '';
        try {
          var d = await api('/api/models');
          ml.channels = d.channels || []; ml.peak = d.peak || '';
        } catch (e) { ml.error = e.message; }
        finally { ml.loading = false; }
      }

      // ------------------------------------------------------------ 写操作
      function hapticResult(ok) {
        try {
          if (tg && tg.HapticFeedback) tg.HapticFeedback.notificationOccurred(ok ? 'success' : 'error');
        } catch (e) { /* ignore */ }
      }

      function matchesUserFilter(u) {
        if (users.filter === 'banned') return !!u.banned;
        if (users.filter === 'debt') return Number(u.debt || 0) > 0;
        if (users.filter === 'zero') return Number(u.credits || 0) <= 0;
        return true;
      }

      function applyUser(u) {
        if (!u || !u.user_id) return;
        for (var i = 0; i < users.rows.length; i++) {
          if (users.rows[i].user_id === u.user_id) {
            Object.assign(users.rows[i], u);
            if (!matchesUserFilter(u)) {
              users.rows.splice(i, 1);
              users.total = Math.max(0, users.total - 1);
            }
            break;
          }
        }
        if (sheet.value && sheet.value.data && sheet.value.data.user &&
            sheet.value.data.user.user_id === u.user_id) {
          sheet.value.data.user = Object.assign({}, sheet.value.data.user, u);
        }
        ov.data = null;
      }

      function applyOrder(o) {
        if (!o || !o.out_trade_no) return;
        for (var i = 0; i < orders.rows.length; i++) {
          if (orders.rows[i].out_trade_no === o.out_trade_no) Object.assign(orders.rows[i], o);
        }
        if (sheet.value && sheet.value.data && sheet.value.data.order &&
            sheet.value.data.order.out_trade_no === o.out_trade_no) {
          sheet.value.data.order = Object.assign({}, sheet.value.data.order, o);
        }
        ov.data = null;
      }

      function pushLog(action, target, detail) {
        if (!sheet.value || !sheet.value.data) return;
        var cur = sheet.value.kind === 'user'
          ? 'user:' + (sheet.value.data.user && sheet.value.data.user.user_id)
          : (sheet.value.data.order ? 'order:' + sheet.value.data.order.out_trade_no : '');
        if (cur !== target) return;
        var arr = (sheet.value.data.admin_logs || []).slice();
        arr.unshift({ id: Date.now(), ts: Math.floor(Date.now() / 1000), action: action, target: target, detail: detail });
        sheet.value.data.admin_logs = arr.slice(0, 8);
      }

      function creditNew(d) {
        if (!d || !d.user) return 0;
        var amt = Math.abs(Math.round(Number(d.amount) || 0));
        var cur = Number(d.user.credits) || 0;
        var debt = Math.max(0, Number(d.user.debt) || 0);
        if (d.sign < 0) return Math.max(0, cur - amt);
        return cur + amt - Math.min(debt, amt);
      }

      function openCredit(u, sign) {
        if (!u || !u.user_id) return;
        sel();
        dlg.value = {
          kind: 'credit', title: sign > 0 ? '增加积分' : '扣除积分',
          user: u, sign: sign, amount: sign > 0 ? 100 : 10, reason: '',
          danger: sign < 0, okText: sign > 0 ? '确认增加' : '确认扣除',
          submitting: false, error: ''
        };
      }

      function openBan(u) {
        if (!u || !u.user_id) return;
        sel();
        var target = !u.banned;
        dlg.value = {
          kind: 'ban', title: target ? '封禁账号' : '解封账号',
          user: u, banned: target, reason: '',
          danger: target, okText: target ? '确认封禁' : '确认解封',
          submitting: false, error: ''
        };
      }

      function openFix(o, u) {
        if (!o || !o.out_trade_no) return;
        sel();
        dlg.value = {
          kind: 'fix', title: '手动补单', order: o, user: u || {},
          danger: false, okText: '确认补单', submitting: false, error: ''
        };
      }

      function openVoid(o) {
        if (!o || !o.out_trade_no) return;
        sel();
        dlg.value = {
          kind: 'void', title: '作废订单', order: o,
          danger: true, okText: '确认作废', submitting: false, error: ''
        };
      }

      function closeDlg() {
        if (dlg.value && dlg.value.submitting) return;
        dlg.value = null;
      }

      async function submitDlg() {
        var d = dlg.value;
        if (!d || d.submitting) return;
        d.submitting = true; d.error = '';
        try {
          if (d.kind === 'credit') {
            var amt = Math.abs(Math.round(Number(d.amount) || 0));
            if (!amt) throw new Error('请输入积分数量');
            if (amt > 1000000) throw new Error('单次最多调整 1000000 积分');
            var delta = amt * d.sign;
            var r = await api('/api/user/' + d.user.user_id + '/credit', {
              method: 'POST', body: { delta: delta, reason: d.reason || '', confirm: true }
            });
            applyUser(r.user);
            if (sheet.value && sheet.value.data && sheet.value.data.user &&
                sheet.value.data.user.user_id === r.user.user_id) {
              sheet.value.data.available = r.available;
            }
            pushLog('credit', 'user:' + d.user.user_id,
              (delta > 0 ? '+' : '') + delta + ' 积分｜' + (d.reason || '手动调整') +
              '｜余额 ' + (r.user.credits || 0));
            toast('积分已' + (delta > 0 ? '增加' : '扣除') + ' ' + amt, 'ok');
          } else if (d.kind === 'ban') {
            var rb = await api('/api/user/' + d.user.user_id + '/ban', {
              method: 'POST', body: { banned: d.banned, reason: d.reason || '', confirm: true }
            });
            applyUser(rb.user);
            pushLog(d.banned ? 'ban' : 'unban', 'user:' + d.user.user_id,
              d.reason || (d.banned ? '封禁' : '解封'));
            toast(d.banned ? '已封禁该账号' : '已解封该账号', 'ok');
          } else if (d.kind === 'fix') {
            var rf = await api('/api/order/' + encodeURIComponent(d.order.out_trade_no) + '/fix', {
              method: 'POST', body: { confirm: true }
            });
            applyOrder(rf.order);
            if (rf.user) applyUser(rf.user);
            pushLog('order_fix', 'order:' + d.order.out_trade_no,
              'uid=' + d.order.uid + ' +' + d.order.credits + ' 积分 ¥' + money(d.order.money));
            toast('补单成功，已入账 ' + n(d.order.credits) + ' 积分', 'ok');
          } else if (d.kind === 'void') {
            var rv = await api('/api/order/' + encodeURIComponent(d.order.out_trade_no) + '/void', {
              method: 'POST', body: { confirm: true }
            });
            applyOrder(rv.order);
            pushLog('order_void', 'order:' + d.order.out_trade_no,
              'uid=' + d.order.uid + ' 作废 ¥' + money(d.order.money));
            toast('订单已作废', 'ok');
          } else if (d.kind === 'restore') {
            var rr = await api('/api/prompt/restore', {
              method: 'POST', body: { backup: d.backup.name, confirm: true }
            });
            pr.info = rr.info; pr.text = rr.text; pr.backups = rr.backups || [];
            if (editor.value) {
              editor.value.text = rr.text;
              editor.value.base = rr.info.mtime;
              editor.value.info = rr.info;
            }
            toast('已恢复并热生效', 'ok');
          } else if (d.kind === 'cast') {
            var payload = {
              scope: d.scope, text: d.text, confirm: true, kind: d.castKind || 'text'
            };
            if (payload.kind !== 'text') {
              var fd = new FormData();
              fd.append('kind', payload.kind);
              fd.append('file', d.file);
              var up = await apiUpload('/api/cast/media', fd);
              payload.file_id = up.file_id;
              payload.file_name = d.fileName || up.name || '';
            }
            var rc = await api('/api/cast', { method: 'POST', body: payload });
            updateCastTask(rc.task);
            cast.text = '';
            clearCastFile();
            loadCast(true);
            var cname = payload.kind === 'text' ? '群发已开始：' :
              (payload.kind === 'photo' ? '图片群发已开始：' : '文件群发已开始：');
            toast(cname + d.count + ' 人', 'ok');
          } else if (d.kind === 'cast_stop') {
            var rs = await api('/api/cast/' + d.task.id + '/stop', {
              method: 'POST', body: { confirm: true }
            });
            updateCastTask(rs.task);
            toast('已下发中止，当前这条发完就停', 'ok');
          } else if (d.kind === 'cast_resume') {
            var rr2 = await api('/api/cast/' + d.task.id + '/resume', {
              method: 'POST', body: { confirm: true }
            });
            updateCastTask(rr2.task);
            toast('已继续发送', 'ok');
          } else if (d.kind === 'cast_retry') {
            var rr3 = await api('/api/cast/' + d.task.id + '/retry', {
              method: 'POST', body: { confirm: true }
            });
            updateCastTask(rr3.task);
            loadCast(true);
            toast('补发任务已开始', 'ok');
          } else if (d.kind === 'codes') {
            var rcg = await api('/api/codes', {
              method: 'POST', body: { credits: d.credits, count: d.count, confirm: true }
            });
            codeResult.value = { codes: rcg.codes, credits: rcg.credits, count: rcg.count };
            await loadCodes();
            toast('已生成 ' + rcg.codes.length + ' 张兑换码', 'ok');
          } else if (d.kind === 'invite_settle') {
            var ri = await api('/api/invite/settle', {
              method: 'POST', body: { confirm: true }
            });
            inv.stats = ri.stats || {};
            loadInvite();
            toast('结算完成：' + ri.settled + ' 笔，作废 ' + ri.voided + ' 笔', 'ok');
          }
          dlg.value = null;
          hapticResult(true);
        } catch (e) {
          d.submitting = false;
          d.error = e.message;
          hapticResult(false);
        }
      }

      var ACTION_CN = {
        credit: '积分调整', ban: '封禁账号', unban: '解封账号',
        order_fix: '手动补单', order_void: '作废订单',
        prompt_save: '保存提示词', prompt_restore: '恢复提示词',
        code_gen: '生成兑换码', cast_start: '开始群发',
        cast_stop: '中止群发', cast_resume: '继续群发', cast_retry: '补发失败',
        invite_settle: '结算邀请'
      };
      function actionCn(a) { return ACTION_CN[a] || a || '—'; }

      // ------------------------------------------------------------ 提示词编辑器
      function openEditor() {
        if (!pr.info) { loadPrompt(); return; }
        sel();
        editor.value = { text: pr.text, base: pr.info.mtime, info: pr.info };
      }

      function closeEditor() {
        if (!editor.value) return;
        if (diffBox.value) { diffBox.value = null; return; }
        if (editorDirty.value && !window.confirm('放弃未保存的修改？')) return;
        editor.value = null;
      }

      function closeDiff() {
        if (diffBox.value && !diffBox.value.saving) diffBox.value = null;
      }

      function revertEditor() {
        if (!editor.value) return;
        editor.value.text = pr.text;
        toast('已撤回本次修改', 'ok');
      }

      function reloadPrompt() {
        diffBox.value = null;
        editor.value = null;
        pr.info = null; pr.text = ''; pr.backups = [];
        loadPrompt();
      }

      async function previewPrompt() {
        var e = editor.value;
        if (!e) return;
        if (e.text === pr.text) { toast('内容没有变化', 'ok'); return; }
        diffBox.value = {
          loading: true, diff: '', added: 0, removed: 0, truncated: false,
          error: '', text: e.text, mtime: e.base, saving: false
        };
        try {
          var d = await api('/api/prompt/preview', { method: 'POST', body: { text: e.text } });
          if (!diffBox.value) return;
          diffBox.value.loading = false;
          diffBox.value.diff = d.diff;
          diffBox.value.added = d.added;
          diffBox.value.removed = d.removed;
          diffBox.value.truncated = d.truncated;
          diffBox.value.old_chars = d.old_chars;
          diffBox.value.new_chars = d.new_chars;
        } catch (e2) {
          if (diffBox.value) { diffBox.value.loading = false; diffBox.value.error = e2.message; }
        }
      }

      async function confirmSave() {
        var d = diffBox.value;
        if (!d || d.loading || d.saving) return;
        d.saving = true; d.error = '';
        try {
          var r = await api('/api/prompt/save', {
            method: 'POST', body: { text: d.text, mtime: d.mtime, confirm: true }
          });
          pr.info = r.info;
          if (typeof r.text === 'string') pr.text = r.text;
          if (r.backups && r.backups.length) pr.backups = r.backups;
          diffBox.value = null;
          editor.value = null;
          toast(r.noop ? '文件没有变化' : '已保存并热生效', 'ok');
          hapticResult(true);
        } catch (e) {
          d.saving = false;
          d.error = e.message;
          hapticResult(false);
        }
      }

      function openRestore(b) {
        if (!b) return;
        sel();
        dlg.value = {
          kind: 'restore', title: '恢复历史备份', backup: b,
          desc: '恢复到 ' + when(b.ts) + ' 的版本？当前内容会先自动备份。',
          danger: true, okText: '确认恢复', submitting: false, error: ''
        };
      }

      function diffClass(line) {
        if (line.indexOf('+++') === 0 || line.indexOf('---') === 0) return 'meta';
        if (line.indexOf('@@') === 0) return 'hunk';
        if (line.charAt(0) === '+') return 'add';
        if (line.charAt(0) === '-') return 'del';
        return '';
      }

      // ------------------------------------------------------------ 运营：群发 / 兑换码
      var CAST_STATE = { pending: '排队中', running: '发送中', paused: '已暂停', stopped: '已中止', done: '已完成' };
      function castStateCn(s) { return CAST_STATE[s] || s || '—'; }
      var INVITE_STATE = { active: '生效', pending: '待激活', frozen: '核验中', void: '作废' };
      function inviteStateCn(s) { return INVITE_STATE[s] || s || '—'; }

      function updateCastTask(t) {
        if (!t || !t.id) return;
        for (var i = 0; i < cast.tasks.length; i++) {
          if (cast.tasks[i].id === t.id) { Object.assign(cast.tasks[i], t); return; }
        }
        cast.tasks.unshift(t);
        cast.tasks = cast.tasks.slice(0, 8);
      }

      function switchCastMode(m) {
        if (cast.mode === m) return;
        sel();
        cast.mode = m;
        cast.text = '';
        clearCastFile();
      }

      function clearCastFile() {
        if (cast.filePreview) {
          try { URL.revokeObjectURL(cast.filePreview); } catch (e) { /* ignore */ }
        }
        cast.file = null; cast.fileName = ''; cast.fileSize = 0; cast.filePreview = '';
      }

      function fmtSize(b) {
        b = Number(b || 0);
        if (b >= 1048576) return (b / 1048576).toFixed(1) + ' MB';
        if (b >= 1024) return Math.round(b / 1024) + ' KB';
        return b + ' B';
      }

      function onCastFile(e) {
        var input = e.target;
        var f = input.files && input.files[0];
        try { input.value = ''; } catch (err) { /* ignore */ }
        if (!f) return;
        if (f.size > 8 * 1024 * 1024) { toast('文件超过 8MB 上限', 'err'); return; }
        if (cast.mode === 'photo' && !/^image\//.test(f.type || '')) {
          toast('图片模式只能选图片文件', 'err');
          return;
        }
        clearCastFile();
        cast.file = f;
        cast.fileName = f.name || 'upload';
        cast.fileSize = f.size;
        if (/^image\//.test(f.type || '')) {
          try { cast.filePreview = URL.createObjectURL(f); } catch (err) { /* ignore */ }
        }
        sel();
      }

      function openCast() {
        var text = (cast.text || '').trim();
        var kind = cast.mode || 'text';
        if (kind === 'text') {
          if (!text) { toast('先写正文', 'err'); return; }
        } else if (!cast.file) {
          toast(kind === 'photo' ? '先选一张图片' : '先选一个文件', 'err');
          return;
        }
        var n = Number(cast.counts[cast.scope] || 0);
        if (!n) { toast('这个范围没有可达用户', 'err'); return; }
        sel();
        dlg.value = {
          kind: 'cast', title: kind === 'text' ? '确认群发' : (kind === 'photo' ? '确认发送图片' : '确认发送文件'),
          castKind: kind, scope: cast.scope,
          scopeCn: cast.scopes[cast.scope] || cast.scope, count: n, text: text,
          file: cast.file, fileName: cast.fileName, fileSize: cast.fileSize,
          filePreview: cast.filePreview,
          danger: false, okText: kind === 'text' ? '开始群发' : '开始发送',
          submitting: false, error: ''
        };
      }

      function openCastStop(t) {
        if (!t) return;
        sel();
        dlg.value = {
          kind: 'cast_stop', title: '中止群发', task: t,
          danger: true, okText: '确认中止', submitting: false, error: ''
        };
      }

      function openCastResume(t) {
        if (!t) return;
        sel();
        dlg.value = {
          kind: 'cast_resume', title: '继续群发', task: t,
          danger: false, okText: '继续发送', submitting: false, error: ''
        };
      }

      function openCastFail(t) {
        if (!t) return;
        sel();
        dlg.value = {
          kind: 'cast_fail', title: '失败明细 #' + t.id, task: t,
          rows: [], loading: true, error: '', submitting: false
        };
        api('/api/cast/' + t.id).then(function (d) {
          if (dlg.value && dlg.value.kind === 'cast_fail' && dlg.value.task.id === t.id) {
            dlg.value.rows = d.fails || [];
            dlg.value.loading = false;
          }
        }).catch(function (e) {
          if (dlg.value && dlg.value.kind === 'cast_fail') {
            dlg.value.loading = false;
            dlg.value.error = e.message;
          }
        });
      }

      function openCastRetry(t) {
        if (!t) return;
        sel();
        dlg.value = {
          kind: 'cast_retry', title: '补发失败名单', task: t,
          danger: false, okText: '确认补发', submitting: false, error: ''
        };
      }

      function openCodes() {
        sel();
        dlg.value = {
          kind: 'codes', title: '生成兑换码', credits: 100, count: 1,
          danger: false, okText: '确认生成', submitting: false, error: ''
        };
      }

      function openInviteSettle() {
        sel();
        dlg.value = {
          kind: 'invite_settle', title: '结算邀请奖励',
          stats: inv.stats || {}, danger: false, okText: '立即结算',
          submitting: false, error: ''
        };
      }

      function fallbackCopy(text, done) {
        try {
          var ta = document.createElement('textarea');
          ta.value = text;
          ta.setAttribute('readonly', '');
          ta.style.position = 'fixed';
          ta.style.top = '-1000px';
          ta.style.opacity = '0';
          document.body.appendChild(ta);
          ta.select();
          ta.setSelectionRange(0, ta.value.length);
          var ok = false;
          try { ok = document.execCommand('copy'); } catch (e) { /* ignore */ }
          document.body.removeChild(ta);
          if (ok) done(); else toast('复制失败，请长按选择', 'err');
        } catch (e) {
          toast('复制失败，请长按选择', 'err');
        }
      }

      function copyText(text) {
        var done = function () { toast('已复制', 'ok'); };
        try {
          if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text).then(done, function () { fallbackCopy(text, done); });
          } else {
            fallbackCopy(text, done);
          }
        } catch (e) {
          fallbackCopy(text, done);
        }
      }

      function copyAllCodes() {
        if (!codeResult.value || !codeResult.value.codes.length) return;
        copyText(codeResult.value.codes.join('\n'));
      }

      // 弹层下滑关闭
      function sheetDown(e) {
        if (e.target && e.target.closest && e.target.closest('.icon-btn')) return;
        if (e.pointerType === 'mouse' && e.button !== 0) return;
        dragging.value = true;
        dragStart = e.clientY;
        dragY.value = 0;
        document.addEventListener('pointermove', sheetMove, { passive: false });
        document.addEventListener('pointerup', sheetUp);
        document.addEventListener('pointercancel', sheetUp);
      }
      function sheetMove(e) {
        if (!dragging.value) return;
        var d = e.clientY - dragStart;
        dragY.value = d > 0 ? Math.min(d * 0.92, 460) : Math.max(d * 0.25, -18);
        if (e.cancelable) e.preventDefault();
      }
      function sheetUp() {
        document.removeEventListener('pointermove', sheetMove);
        document.removeEventListener('pointerup', sheetUp);
        document.removeEventListener('pointercancel', sheetUp);
        if (!dragging.value) return;
        var d = dragY.value;
        dragging.value = false;
        if (d > 110) {
          haptic('light');
          closeSheet();
        } else {
          var from = dragY.value;
          dragY.value = 0;
          if (from > 2) {
            try {
              var el = document.querySelector('.sheet');
              if (el && el.animate) {
                el.animate([
                  { transform: 'translateY(' + from + 'px)' },
                  { transform: 'translateY(0)' }
                ], { duration: 420, easing: 'cubic-bezier(.32, 1.24, .52, 1)' });
              }
            } catch (e) { /* ignore */ }
          }
        }
      }

      function toggleTheme(ev) {
        haptic('soft');
        var next = theme.value === 'dark' ? 'light' : 'dark';
        var x = ev && ev.clientX ? ev.clientX : (window.innerWidth - 34);
        var y = ev && ev.clientY ? ev.clientY : 56;
        function flip() {
          theme.value = next;
          try { localStorage.setItem(THEME_KEY, theme.value); } catch (e) { /* ignore */ }
          applyTheme();
        }
        try {
          if (document.startViewTransition && !reduceMotion) {
            document.documentElement.style.setProperty('--vx', x + 'px');
            document.documentElement.style.setProperty('--vy', y + 'px');
            document.startViewTransition(flip);
            return;
          }
        } catch (e) { /* ignore */ }
        flip();
        document.documentElement.classList.add('theme-anim');
        setTimeout(function () { document.documentElement.classList.remove('theme-anim'); }, 340);
      }

      // 顶部状态
      function onScroll() {
        var top = window.scrollY || document.documentElement.scrollTop || 0;
        scrolled.value = top > 6;
      }

      // 下拉刷新（仅在页面顶部、单指）
      function onTouchStart(e) {
        if (e.touches.length !== 1 || sheet.value || booting.value || !ready.value) return;
        var top = window.scrollY || document.documentElement.scrollTop || 0;
        if (top > 0) return;
        pullStart = e.touches[0].clientY;
        pullTracking = true;
      }
      function onTouchMove(e) {
        if (!pullTracking) return;
        var top = window.scrollY || document.documentElement.scrollTop || 0;
        if (top > 0) { pullTracking = false; pull.value = 0; return; }
        var dy = e.touches[0].clientY - pullStart;
        if (dy <= 0) { pull.value = 0; return; }
        pull.value = Math.min(82, Math.pow(dy, 0.86) * 1.85);
        if (pull.value > 5 && e.cancelable) e.preventDefault();
      }
      function onTouchEnd() {
        if (!pullTracking) return;
        pullTracking = false;
        var d = pull.value;
        pull.value = 0;
        if (d >= 54) {
          haptic('soft');
          refresh();
        }
      }

      async function boot() {
        booting.value = true; needTg.value = false; authErr.value = ''; authCode.value = ''; ready.value = false;

        if (tg) {
          try { tg.ready(); tg.expand(); } catch (e) { /* ignore */ }
          try { if (tg.disableVerticalSwipes) tg.disableVerticalSwipes(); } catch (e) { /* ignore */ }
          applyTheme();
          applyInsets();
        }

        var initData = (tg && tg.initData) || '';
        if (initData) {
          try {
            me.value = await api('/api/auth', { method: 'POST', body: { initData: initData } });
          } catch (e) {
            authErr.value = e.message;
            authCode.value = e.code || '';
            booting.value = false;
            return;
          }
        }
        try {
          var info = await api('/api/me');
          var prev = me.value || {};
          me.value = Object.assign({}, prev, info, {
            first_name: info.first_name || prev.first_name || '',
            username: info.username || prev.username || ''
          });
        } catch (e) {
          if (e.status === 401) needTg.value = true;
          else { authErr.value = e.message; authCode.value = e.code || ''; }
          booting.value = false;
          return;
        }
        ready.value = true;
        booting.value = false;
        scrollTabIntoView(false);
        if (!ov.data) loadOv();
      }

      function backAction() {
        if (diffBox.value) {
          if (!diffBox.value.saving) diffBox.value = null;
          return;
        }
        if (dlg.value) {
          if (!dlg.value.submitting) dlg.value = null;
          return;
        }
        if (editor.value) { closeEditor(); return; }
        if (sheet.value) closeSheet();
      }

      Vue.watch(overlayOpen, function (v) {
        document.body.classList.toggle('locked', !!v);
        try {
          if (!tg || !tg.BackButton) return;
          if (v) tg.BackButton.show(); else tg.BackButton.hide();
        } catch (e) { /* ignore */ }
      });

      Vue.onMounted(function () {
        installRipple();
        installGlow();
        perfProbe();
        onScroll();
        window.addEventListener('scroll', onScroll, { passive: true });
        document.addEventListener('touchstart', onTouchStart, { passive: true });
        document.addEventListener('touchmove', onTouchMove, { passive: false });
        document.addEventListener('touchend', onTouchEnd, { passive: true });
        document.addEventListener('touchcancel', onTouchEnd, { passive: true });
        if (tg) {
          try { tg.onEvent('backButtonClicked', backAction); } catch (e) { /* ignore */ }
          try { tg.onEvent('viewportChanged', applyInsets); } catch (e) { /* ignore */ }
        }
        boot();
      });

      Vue.onBeforeUnmount(function () {
        window.removeEventListener('scroll', onScroll);
        document.removeEventListener('touchstart', onTouchStart);
        document.removeEventListener('touchmove', onTouchMove);
        document.removeEventListener('touchend', onTouchEnd);
        document.removeEventListener('touchcancel', onTouchEnd);
        clearInterval(progTimer);
        clearInterval(castTimer);
        clearTimeout(toastTimer);
      });

      return {
        theme: theme, toggleTheme: toggleTheme,
        ready: ready, booting: booting, needTg: needTg, authErr: authErr, authCode: authCode,
        me: me, tab: tab, tabs: TABS, orderTabs: ORDER_TABS, userFilters: USER_FILTERS,
        tabIndex: tabIndex, orderIndex: orderIndex, dir: dir, scrolled: scrolled,
        ov: ov, users: users, orders: orders, svc: svc, sheet: sheet, busy: busy,
        pr: pr, audit: audit, dlg: dlg, editor: editor, diffBox: diffBox,
        cast: cast, codes: codes, inv: inv, pay: pay, codeResult: codeResult,
        overlayOpen: overlayOpen, editorDirty: editorDirty,
        weekMode: weekMode, setWeekMode: setWeekMode,
        incomeTrend: incomeTrend, newTrend: newTrend, activeTrend: activeTrend,
        incomeMax: incomeMax, weekMax: weekMax, monthMax: monthMax, barH: barH,
        n: n, money: money, when: when, day: day, uptime: uptime, gb: gb,
        statusCn: statusCn, stateCn: stateCn, avatar: avatar,
        trendText: trendText, trendClass: trendClass,
        loadOv: loadOv, loadUsers: loadUsers, loadOrders: loadOrders, loadSvc: loadSvc,
        loadPrompt: loadPrompt, loadAudit: loadAudit,
        loadCast: loadCast, loadCodes: loadCodes, loadOps: loadOps,
        loadInvite: loadInvite, loadPay: loadPay,
        castStateCn: castStateCn, openCast: openCast, openCastStop: openCastStop,
        openCastResume: openCastResume, openCastFail: openCastFail, openCastRetry: openCastRetry,
        switchCastMode: switchCastMode, onCastFile: onCastFile, clearCastFile: clearCastFile,
        fmtSize: fmtSize, inviteStateCn: inviteStateCn, openInviteSettle: openInviteSettle,
        openCodes: openCodes,
        copyText: copyText, copyAllCodes: copyAllCodes,
        go: go, refresh: refresh, onSearch: onSearch, onOrderSearch: onOrderSearch,
        moreUsers: moreUsers, moreOrders: moreOrders, setOrderState: setOrderState,
        setUserFilter: setUserFilter,
        openUser: openUser, openOrder: openOrder, reloadSheet: reloadSheet, closeSheet: closeSheet,
        tk: tk, loadTk: loadTk, switchTicketStatus: switchTicketStatus, moreTk: moreTk,
        ticketTabs: ticketTabs, ticketTabIndex: ticketTabIndex,
        openTicket: openTicket, sendTicketReply: sendTicketReply, setTicketStatus: setTicketStatus,
        tkReply: tkReply, tkBusy: tkBusy,
        md: md, loadMd: loadMd, openMode: openMode, modeEdit: modeEdit, modeBusy: modeBusy,
        saveModeMeta: saveModeMeta, saveModePrompt: saveModePrompt, saveModePrice: saveModePrice,
        toggleMode: toggleMode, deleteMode: deleteMode, createMode: createMode, newModeName: newModeName,
        gr: gr, loadGr: loadGr, grayAction: grayAction, grayAddUids: grayAddUids, grayRemove: grayRemove,
        grayBusy: grayBusy, grayAdd: grayAdd,
        ch: ch, loadCh: loadCh, openChannel: openChannel, channelAction: channelAction,
        channelModelToggle: channelModelToggle, chBusy: chBusy, chTest: chTest,
        pl: pl, loadPl: loadPl, poolTabs: poolTabs, poolTabIndex: poolTabIndex,
        switchPoolState: switchPoolState, doPoolSearch: doPoolSearch, morePool: morePool,
        openPoolItem: openPoolItem, poolAction: poolAction, poolStateCn: poolStateCn,
        ml: ml, loadMl: loadMl,
        openCredit: openCredit, openBan: openBan, openFix: openFix, openVoid: openVoid,
        closeDlg: closeDlg, submitDlg: submitDlg, creditNew: creditNew,
        actionCn: actionCn, hapticResult: hapticResult,
        openEditor: openEditor, closeEditor: closeEditor, revertEditor: revertEditor,
        previewPrompt: previewPrompt, confirmSave: confirmSave, reloadPrompt: reloadPrompt,
        openRestore: openRestore, diffClass: diffClass, closeDiff: closeDiff,
        pull: pull, toastMsg: toastMsg, prog: prog, progOn: progOn,
        dragging: dragging, dragY: dragY, sheetDown: sheetDown,
        boot: boot
      };
    }
  });

  app.component('x-num', XNum);
  app.component('x-ava', XAva);
  app.mount('#app');
})();