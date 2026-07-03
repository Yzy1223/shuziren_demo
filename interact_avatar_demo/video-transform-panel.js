/*!
 * video-transform-panel.js
 * ------------------------------------------------------------
 * 三层视频变换控制浮层：
 *   ① 视频画面层 (mediaSelector)  —— 作用于 <video>/<canvas>
 *       scale / translateX / translateY       （画面内容缩放位移）
 *   ② 视频窗口层 (boxSelector)    —— 作用于视频外框容器
 *       偏左/偏右/偏上/偏下 + 整体缩放           （窗口和内容一起移动）
 *   ③ 画面/窗口层 (innerSelector) —— 作用于播放层（窗口内）
 *       innerScale / innerX / innerY           （画面在窗口里大小）
 *
 * 使用示例：
 *   VideoTransformPanel.mount({
 *     mediaSelector: '#player-container video, #player-container canvas',
 *     boxSelector:   '#video-wrap',
 *     innerSelector: '#player-wrap, #trtcplayer-wrap',
 *     // 可选：把某些变量持久挂到 window，业务代码若需要读取可用
 *     exposeWindowKeys: {
 *       avatarScale:      'AVATAR_LOCK_SCALE',
 *       avatarTranslateX: 'AVATAR_LOCK_TRANSLATE_X',
 *       avatarTranslateY: 'AVATAR_LOCK_TRANSLATE_Y'
 *     },
 *     // 可选：默认初值
 *     defaults: { avatarScale: 1.8, avatarTranslateY: 38 },
 *     // 可选：抗 SDK 覆盖的轮询频率（ms），0 关闭
 *     repaintInterval: 200
 *   });
 *
 * 全部 URL 参数均可覆盖默认：
 *   avatarScale, avatarTranslateX, avatarTranslateY,
 *   boxLeft, boxRight, boxTop, boxBottom, boxScale,
 *   innerScale, innerX, innerY
 * ------------------------------------------------------------
 */
(function (global) {
    'use strict';

    const PANEL_ID = 'vtp-ctrl-panel';
    const STYLE_ID = 'vtp-ctrl-style';

    const CSS = `
        #${PANEL_ID} {
            position: fixed; top: 12px; right: 12px;
            z-index: 2147483647;
            width: 320px; max-height: calc(100vh - 24px);
            overflow: auto;
            background: rgba(10, 10, 20, 0.95);
            color: #eee;
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
            border: 1px solid #2a2a4a; border-radius: 10px;
            padding: 10px 12px; box-sizing: border-box;
            box-shadow: 0 8px 30px rgba(0, 0, 0, 0.5);
            backdrop-filter: blur(4px);
        }
        #${PANEL_ID} summary {
            cursor: pointer; font-weight: 600; font-size: 13px;
            padding: 2px 0; color: #00e676;
            list-style: none; user-select: none;
        }
        #${PANEL_ID} summary::-webkit-details-marker { display: none; }
        #${PANEL_ID} summary::before { content: '▼ '; font-size: 10px; color: #888; }
        #${PANEL_ID}:not([open]) summary::before { content: '▶ '; }
        #${PANEL_ID} h4 {
            margin: 12px 0 4px; font-size: 11px; color: #888; font-weight: 600;
            text-transform: uppercase; letter-spacing: 1px;
            border-top: 1px solid #222; padding-top: 10px;
        }
        #${PANEL_ID} h4:first-of-type { border-top: none; padding-top: 0; }
        #${PANEL_ID} .vtp-row {
            display: grid; grid-template-columns: 90px 1fr 54px 30px;
            align-items: center; gap: 6px;
            margin: 6px 0; font-size: 11px;
        }
        #${PANEL_ID} .vtp-label {
            color: #bbb; font-family: 'SF Mono', 'Fira Code', monospace;
        }
        #${PANEL_ID} input[type="range"] {
            width: 100%; accent-color: #00c853; height: 4px;
        }
        #${PANEL_ID} input[type="number"] {
            background: #1a1a1a; border: 1px solid #2a2a4a; border-radius: 5px;
            padding: 3px 5px; color: #eee;
            font-family: 'SF Mono', 'Fira Code', monospace; font-size: 11px;
            width: 100%; text-align: right;
            -moz-appearance: textfield;
        }
        #${PANEL_ID} input[type="number"]::-webkit-outer-spin-button,
        #${PANEL_ID} input[type="number"]::-webkit-inner-spin-button {
            -webkit-appearance: none; margin: 0;
        }
        #${PANEL_ID} input[type="number"]:focus { outline: none; border-color: #00c853; }
        #${PANEL_ID} .vtp-unit {
            color: #666; font-size: 10px; font-family: 'SF Mono', monospace;
            text-align: left;
        }
        #${PANEL_ID} .vtp-preset {
            display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px;
        }
        #${PANEL_ID} .vtp-preset button {
            flex: 1 1 auto; min-width: 0;
            padding: 5px 8px; font-size: 11px;
            background: #1a1a1a; color: #eee;
            border: 1px solid #2a2a4a; border-radius: 6px;
            cursor: pointer; font-weight: 500;
        }
        #${PANEL_ID} .vtp-preset button:hover {
            border-color: #00c853; color: #00c853;
        }
        #${PANEL_ID} .vtp-actions {
            display: flex; gap: 8px; margin-top: 12px;
        }
        #${PANEL_ID} .vtp-actions button {
            flex: 1; padding: 6px 10px; font-size: 12px; font-weight: 600;
            border: none; border-radius: 6px; cursor: pointer;
        }
        #${PANEL_ID} .vtp-btn-primary { background: #00c853; color: #000; }
        #${PANEL_ID} .vtp-btn-primary:hover { background: #00e676; }
        #${PANEL_ID} .vtp-btn-ghost {
            background: transparent; color: #888;
            border: 1px solid #2a2a4a !important;
        }
        #${PANEL_ID} .vtp-btn-ghost:hover { color: #fff; border-color: #444 !important; }
        #${PANEL_ID} .vtp-tip {
            margin-top: 10px; font-size: 10px; color: #555; line-height: 1.5;
        }
        #${PANEL_ID} code {
            background: #1a1a1a; color: #ffc107; padding: 1px 4px;
            border-radius: 3px; font-size: 10px;
        }
        #${PANEL_ID} .vtp-bg-row {
            display: flex; gap: 6px; align-items: center; margin: 6px 0;
        }
        #${PANEL_ID} .vtp-bg-row input[type="text"] {
            flex: 1; background: #1a1a1a; border: 1px solid #2a2a4a; border-radius: 5px;
            padding: 5px 8px; color: #eee;
            font-family: 'SF Mono', 'Fira Code', monospace; font-size: 11px;
        }
        #${PANEL_ID} .vtp-bg-row input[type="text"]:focus { outline: none; border-color: #00c853; }
        #${PANEL_ID} .vtp-bg-row input[type="text"]::placeholder { color: #555; }
        #${PANEL_ID} .vtp-bg-actions {
            display: flex; gap: 6px; margin-top: 6px; flex-wrap: wrap;
        }
        #${PANEL_ID} .vtp-bg-actions button {
            padding: 5px 10px; font-size: 11px;
            background: #1a1a1a; color: #eee;
            border: 1px solid #2a2a4a; border-radius: 6px;
            cursor: pointer; font-weight: 500;
        }
        #${PANEL_ID} .vtp-bg-actions button:hover {
            border-color: #00c853; color: #00c853;
        }
        #${PANEL_ID} .vtp-bg-actions .vtp-bg-clear {
            color: #f44336; border-color: #4a2a2a;
        }
        #${PANEL_ID} .vtp-bg-actions .vtp-bg-clear:hover {
            border-color: #f44336; color: #ff5252;
        }
        #${PANEL_ID} .vtp-bg-preview {
            margin-top: 6px; font-size: 10px; color: #666;
            word-break: break-all; line-height: 1.4;
        }
        #${PANEL_ID} .vtp-bg-preview.active { color: #00c853; }
    `;

    const HTML = `
        <summary>🎛️ 视频变换控制</summary>

        <h4>① 视频画面（translate + scale）</h4>
        <div class="vtp-row">
            <span class="vtp-label">scale 放大</span>
            <input id="vtp-scale-range" type="range" min="0.5" max="3" step="0.05" value="1">
            <input id="vtp-scale-num"   type="number" min="0.1" max="10" step="0.05" value="1">
            <span class="vtp-unit">倍</span>
        </div>
        <div class="vtp-row">
            <span class="vtp-label">translateX</span>
            <input id="vtp-tx-range" type="range" min="-80" max="80" step="1" value="0">
            <input id="vtp-tx-num"   type="number" min="-500" max="500" step="1" value="0">
            <span class="vtp-unit">%</span>
        </div>
        <div class="vtp-row">
            <span class="vtp-label">translateY</span>
            <input id="vtp-ty-range" type="range" min="-50" max="80" step="1" value="0">
            <input id="vtp-ty-num"   type="number" min="-500" max="500" step="1" value="0">
            <span class="vtp-unit">%</span>
        </div>
        <div class="vtp-preset">
            <button type="button" data-media="head">头部特写</button>
            <button type="button" data-media="bust">半身</button>
            <button type="button" data-media="full">全身</button>
        </div>

        <h4>② 视频窗口（相对自身偏移+缩放）</h4>
        <div class="vtp-tip" style="margin:0 0 6px; color:#666;">
            起点＝窗口默认位置。四值单位 px，互相抵消。
        </div>
        <div class="vtp-row">
            <span class="vtp-label">← 偏左</span>
            <input id="vtp-left-range" type="range" min="0" max="800" step="1" value="0">
            <input id="vtp-left-num"   type="number" min="0" max="4000" step="1" value="0">
            <span class="vtp-unit">px</span>
        </div>
        <div class="vtp-row">
            <span class="vtp-label">偏右 →</span>
            <input id="vtp-right-range" type="range" min="0" max="800" step="1" value="0">
            <input id="vtp-right-num"   type="number" min="0" max="4000" step="1" value="0">
            <span class="vtp-unit">px</span>
        </div>
        <div class="vtp-row">
            <span class="vtp-label">↑ 偏上</span>
            <input id="vtp-top-range" type="range" min="0" max="800" step="1" value="0">
            <input id="vtp-top-num"   type="number" min="0" max="4000" step="1" value="0">
            <span class="vtp-unit">px</span>
        </div>
        <div class="vtp-row">
            <span class="vtp-label">偏下 ↓</span>
            <input id="vtp-bottom-range" type="range" min="0" max="800" step="1" value="0">
            <input id="vtp-bottom-num"   type="number" min="0" max="4000" step="1" value="0">
            <span class="vtp-unit">px</span>
        </div>
        <div class="vtp-row">
            <span class="vtp-label">缩放</span>
            <input id="vtp-boxscale-range" type="range" min="0.2" max="3" step="0.05" value="1">
            <input id="vtp-boxscale-num"   type="number" min="0.1" max="5" step="0.05" value="1">
            <span class="vtp-unit">倍</span>
        </div>
        <div class="vtp-preset">
            <button type="button" data-box="left-big">向左大移</button>
            <button type="button" data-box="right-big">向右大移</button>
            <button type="button" data-box="up-big">向上大移</button>
            <button type="button" data-box="down-big">向下大移</button>
            <button type="button" data-box="shrink">缩小60%</button>
            <button type="button" data-box="enlarge">放大140%</button>
        </div>

        <h4>③ 画面 / 窗口（画面在窗口内的大小）</h4>
        <div class="vtp-tip" style="margin:0 0 6px; color:#666;">
            窗口外框大小不变，只改画面占窗口比例。1.0=填满；&lt;1=四周留空；&gt;1=画面被裁。
        </div>
        <div class="vtp-row">
            <span class="vtp-label">画面/窗口</span>
            <input id="vtp-innerscale-range" type="range" min="0.2" max="3" step="0.05" value="1">
            <input id="vtp-innerscale-num"   type="number" min="0.1" max="5" step="0.05" value="1">
            <span class="vtp-unit">倍</span>
        </div>
        <div class="vtp-row">
            <span class="vtp-label">画面 ↔ 水平</span>
            <input id="vtp-innerx-range" type="range" min="-100" max="100" step="1" value="0">
            <input id="vtp-innerx-num"   type="number" min="-500" max="500" step="1" value="0">
            <span class="vtp-unit">%</span>
        </div>
        <div class="vtp-row">
            <span class="vtp-label">画面 ↕ 垂直</span>
            <input id="vtp-innery-range" type="range" min="-100" max="100" step="1" value="0">
            <input id="vtp-innery-num"   type="number" min="-500" max="500" step="1" value="0">
            <span class="vtp-unit">%</span>
        </div>
        <div class="vtp-preset">
            <button type="button" data-inner="fit">画面=窗口</button>
            <button type="button" data-inner="small">缩到70%</button>
            <button type="button" data-inner="big">放到1.3</button>
            <button type="button" data-inner="reset">居中复位</button>
        </div>

        <div class="vtp-actions">
            <button type="button" class="vtp-btn-primary" id="vtp-reset">重置全部</button>
            <button type="button" class="vtp-btn-ghost" id="vtp-clear-box">仅重置窗口</button>
        </div>

        <h4>④ 容器背景图</h4>
        <div class="vtp-tip" style="margin:0 0 6px; color:#666;">
            设置背景图后，透明区域会显示该图片（cover 填充）。
        </div>
        <div class="vtp-bg-row">
            <input id="vtp-bg-url" type="text" placeholder="粘贴图片 URL…">
        </div>
        <div class="vtp-bg-actions">
            <button type="button" id="vtp-bg-apply">应用链接</button>
            <button type="button" id="vtp-bg-upload">上传本地图片</button>
            <button type="button" id="vtp-bg-clear" class="vtp-bg-clear">清除背景</button>
        </div>
        <input type="file" id="vtp-bg-file" accept="image/*" style="display:none;">
        <div id="vtp-bg-status" class="vtp-bg-preview"></div>

        <div class="vtp-tip">
            URL 参数：<code>avatarScale</code> <code>avatarTranslateX</code> <code>avatarTranslateY</code>
            <code>boxLeft</code> <code>boxRight</code> <code>boxTop</code> <code>boxBottom</code>
            <code>boxScale</code> <code>innerScale</code> <code>innerX</code> <code>innerY</code>
            <code>bgImage</code>
        </div>
    `;

    function injectStyle() {
        if (document.getElementById(STYLE_ID)) return;
        const s = document.createElement('style');
        s.id = STYLE_ID;
        s.textContent = CSS;
        document.head.appendChild(s);
    }

    function injectPanel() {
        let el = document.getElementById(PANEL_ID);
        if (el) return el;
        el = document.createElement('details');
        el.id = PANEL_ID;
        el.setAttribute('open', '');
        el.innerHTML = HTML;
        (document.body || document.documentElement).appendChild(el);
        return el;
    }

    /**
     * 启动三层视频变换控制面板。
     * @param {Object} opts
     * @param {string} opts.mediaSelector  第①层：<video>/<canvas> 的 CSS selector（可用逗号合并多选）
     * @param {string} opts.boxSelector    第②层：窗口外框容器
     * @param {string} [opts.innerSelector] 第③层：播放层（窗口内、紧贴 inset:0 的层）
     * @param {Object<string,string>} [opts.exposeWindowKeys] 把某些参数值挂到 window，如 { avatarScale: 'AVATAR_LOCK_SCALE' }
     * @param {Object} [opts.defaults] 默认值 { avatarScale, avatarTranslateX, avatarTranslateY, boxLeft, boxRight, boxTop, boxBottom, boxScale, innerScale, innerX, innerY }
     * @param {number} [opts.repaintInterval=200] 轮询重绘 ms，抵抗 SDK observer 覆盖；0=关闭
     * @param {boolean} [opts.showPanel=true] 是否注入可视面板；false 时可靠 applyAll/setValues 纯编程控制
     * @param {boolean|string} [opts.lockInteractive=true] 锁死视频区域的鼠标交互（避免 TRTC SDK 自带的拖动/滚轮缩放）
     *   - true（默认）：锁 boxSelector 整个视频框
     *   - 字符串 selector：锁指定层
     *   - false：保留 SDK 原生交互
     * @returns {{ applyAll: Function, setValues: Function, getValues: Function, destroy: Function, panel: HTMLElement }}
     */
    function mount(opts) {
        const o = opts || {};
        const mediaSelector = o.mediaSelector || '';
        const boxSelector   = o.boxSelector   || '';
        const innerSelector = o.innerSelector || '';
        const exposeKeys    = o.exposeWindowKeys || null;
        const defaults      = Object.assign({
            avatarScale: 1, avatarTranslateX: 0, avatarTranslateY: 0,
            boxLeft: 0, boxRight: 0, boxTop: 0, boxBottom: 0, boxScale: 1,
            innerScale: 1, innerX: 0, innerY: 0
        }, o.defaults || {});
        const repaintInterval = o.repaintInterval == null ? 200 : o.repaintInterval;
        const showPanel = o.showPanel !== false;
        const lockInteractive = o.lockInteractive == null ? true : o.lockInteractive;

        injectStyle();
        const panel = showPanel ? injectPanel() : document.createElement('div');
        if (!showPanel) {
            panel.innerHTML = HTML;
            panel.id = PANEL_ID + '-headless';
            panel.style.display = 'none';
            document.body.appendChild(panel);
        }

        const q = (id) => panel.querySelector('#' + id);
        // 第一层
        const scaleR = q('vtp-scale-range'), scaleN = q('vtp-scale-num');
        const txR    = q('vtp-tx-range'),    txN    = q('vtp-tx-num');
        const tyR    = q('vtp-ty-range'),    tyN    = q('vtp-ty-num');
        // 第二层
        const edges = ['left', 'right', 'top', 'bottom'].map(k => ({
            key: k, range: q(`vtp-${k}-range`), num: q(`vtp-${k}-num`)
        }));
        const boxScaleR = q('vtp-boxscale-range'), boxScaleN = q('vtp-boxscale-num');
        // 第三层
        const innerScaleR = q('vtp-innerscale-range'), innerScaleN = q('vtp-innerscale-num');
        const innerXR = q('vtp-innerx-range'), innerXN = q('vtp-innerx-num');
        const innerYR = q('vtp-innery-range'), innerYN = q('vtp-innery-num');

        // ---------- 写初值 ----------
        const setPair = (r, n, v) => { if (r && n) { r.value = v; n.value = v; } };
        setPair(scaleR, scaleN, defaults.avatarScale);
        setPair(txR, txN, defaults.avatarTranslateX);
        setPair(tyR, tyN, defaults.avatarTranslateY);
        setPair(edges[0].range, edges[0].num, defaults.boxLeft);
        setPair(edges[1].range, edges[1].num, defaults.boxRight);
        setPair(edges[2].range, edges[2].num, defaults.boxTop);
        setPair(edges[3].range, edges[3].num, defaults.boxBottom);
        setPair(boxScaleR, boxScaleN, defaults.boxScale);
        setPair(innerScaleR, innerScaleN, defaults.innerScale);
        setPair(innerXR, innerXN, defaults.innerX);
        setPair(innerYR, innerYN, defaults.innerY);

        // ---------- URL 覆盖 ----------
        const urlp = new URLSearchParams(location.search);
        function loadUrlNum(key, r, n) {
            const raw = urlp.get(key); if (raw == null) return;
            const m = String(raw).match(/^(-?\d+(?:\.\d+)?)/);
            if (m) setPair(r, n, m[1]);
        }
        loadUrlNum('avatarScale',      scaleR, scaleN);
        loadUrlNum('avatarTranslateX', txR,    txN);
        loadUrlNum('avatarTranslateY', tyR,    tyN);
        loadUrlNum('boxLeft',   edges[0].range, edges[0].num);
        loadUrlNum('boxRight',  edges[1].range, edges[1].num);
        loadUrlNum('boxTop',    edges[2].range, edges[2].num);
        loadUrlNum('boxBottom', edges[3].range, edges[3].num);
        loadUrlNum('boxScale',  boxScaleR, boxScaleN);
        loadUrlNum('innerScale', innerScaleR, innerScaleN);
        loadUrlNum('innerX',     innerXR, innerXN);
        loadUrlNum('innerY',     innerYR, innerYN);

        // ---------- 三层应用函数 ----------
        function applyMedia() {
            if (!mediaSelector) return;
            const s  = parseFloat(scaleN.value) || 1;
            const tx = (parseFloat(txN.value) || 0) + '%';
            const ty = (parseFloat(tyN.value) || 0) + '%';

            if (exposeKeys) {
                if (exposeKeys.avatarScale)      global[exposeKeys.avatarScale]      = s;
                if (exposeKeys.avatarTranslateX) global[exposeKeys.avatarTranslateX] = tx;
                if (exposeKeys.avatarTranslateY) global[exposeKeys.avatarTranslateY] = ty;
            }

            document.querySelectorAll(mediaSelector).forEach(n => {
                n.style.setProperty('transform', `translate(${tx}, ${ty}) scale(${s})`, 'important');
                n.style.setProperty('transform-origin', 'center top', 'important');
                n.style.setProperty('will-change', 'transform', 'important');
            });
        }

        function applyBox() {
            if (!boxSelector) return;
            const bs = parseFloat(boxScaleN.value) || 1;
            const L  = parseFloat(edges[0].num.value) || 0;
            const R  = parseFloat(edges[1].num.value) || 0;
            const T  = parseFloat(edges[2].num.value) || 0;
            const B  = parseFloat(edges[3].num.value) || 0;
            const dx = R - L, dy = B - T;
            const hasScale = Math.abs(bs - 1) > 0.001;
            const hasShift = dx !== 0 || dy !== 0;

            document.querySelectorAll(boxSelector).forEach(wrap => {
                if (!hasScale && !hasShift) {
                    wrap.style.removeProperty('transform');
                    wrap.style.removeProperty('transform-origin');
                } else {
                    wrap.style.setProperty('transform', `translate(${dx}px, ${dy}px) scale(${bs})`, 'important');
                    wrap.style.setProperty('transform-origin', 'center center', 'important');
                }
            });
        }

        function applyInner() {
            if (!innerSelector) return;
            const is = parseFloat(innerScaleN.value) || 1;
            const ix = parseFloat(innerXN.value) || 0;
            const iy = parseFloat(innerYN.value) || 0;
            const active = Math.abs(is - 1) > 0.001 || ix !== 0 || iy !== 0;

            document.querySelectorAll(innerSelector).forEach(el => {
                if (!active) {
                    el.style.removeProperty('transform');
                    el.style.removeProperty('transform-origin');
                } else {
                    el.style.setProperty('transform', `translate(${ix}%, ${iy}%) scale(${is})`, 'important');
                    el.style.setProperty('transform-origin', 'center center', 'important');
                }
            });
        }

        const applyAll = () => { applyMedia(); applyBox(); applyInner(); };

        // ---------- 绑定：滑块 ↔ 数字 双向同步 ----------
        function bindPair(r, n) {
            if (!r || !n) return;
            const sync = (src, dst) => { dst.value = src.value; applyAll(); };
            r.addEventListener('input',  () => sync(r, n));
            n.addEventListener('input',  () => sync(n, r));
            n.addEventListener('change', () => sync(n, r));
        }
        bindPair(scaleR, scaleN);
        bindPair(txR, txN);
        bindPair(tyR, tyN);
        edges.forEach(e => bindPair(e.range, e.num));
        bindPair(boxScaleR, boxScaleN);
        bindPair(innerScaleR, innerScaleN);
        bindPair(innerXR, innerXN);
        bindPair(innerYR, innerYN);

        // ---------- 预设 ----------
        const mediaPresets = {
            head: { scale: 2.2, tx: 0, ty: 55 },
            bust: { scale: 1.8, tx: 0, ty: 38 },
            full: { scale: 1.0, tx: 0, ty: 0 }
        };
        panel.querySelectorAll('[data-media]').forEach(btn => {
            btn.addEventListener('click', () => {
                const p = mediaPresets[btn.dataset.media]; if (!p) return;
                setPair(scaleR, scaleN, p.scale);
                setPair(txR, txN, p.tx);
                setPair(tyR, tyN, p.ty);
                applyAll();
            });
        });
        const boxPresets = {
            'left-big':  { left: 200, right: 0,   top: 0,   bottom: 0,   scale: 1 },
            'right-big': { left: 0,   right: 200, top: 0,   bottom: 0,   scale: 1 },
            'up-big':    { left: 0,   right: 0,   top: 150, bottom: 0,   scale: 1 },
            'down-big':  { left: 0,   right: 0,   top: 0,   bottom: 150, scale: 1 },
            'shrink':    { left: 0,   right: 0,   top: 0,   bottom: 0,   scale: 0.6 },
            'enlarge':   { left: 0,   right: 0,   top: 0,   bottom: 0,   scale: 1.4 }
        };
        panel.querySelectorAll('[data-box]').forEach(btn => {
            btn.addEventListener('click', () => {
                const p = boxPresets[btn.dataset.box]; if (!p) return;
                edges.forEach(e => setPair(e.range, e.num, p[e.key]));
                setPair(boxScaleR, boxScaleN, p.scale);
                applyAll();
            });
        });
        const innerPresets = {
            'fit':   { scale: 1.0, x: 0, y: 0 },
            'small': { scale: 0.7, x: 0, y: 0 },
            'big':   { scale: 1.3, x: 0, y: 0 },
            'reset': { scale: 1.0, x: 0, y: 0 }
        };
        panel.querySelectorAll('[data-inner]').forEach(btn => {
            btn.addEventListener('click', () => {
                const p = innerPresets[btn.dataset.inner]; if (!p) return;
                setPair(innerScaleR, innerScaleN, p.scale);
                setPair(innerXR, innerXN, p.x);
                setPair(innerYR, innerYN, p.y);
                applyAll();
            });
        });

        // ---------- 操作按钮 ----------
        q('vtp-reset').addEventListener('click', () => {
            setPair(scaleR, scaleN, defaults.avatarScale);
            setPair(txR, txN, defaults.avatarTranslateX);
            setPair(tyR, tyN, defaults.avatarTranslateY);
            edges.forEach(e => setPair(e.range, e.num, 0));
            setPair(boxScaleR, boxScaleN, 1);
            setPair(innerScaleR, innerScaleN, 1);
            setPair(innerXR, innerXN, 0);
            setPair(innerYR, innerYN, 0);
            applyAll();
        });
        q('vtp-clear-box').addEventListener('click', () => {
            edges.forEach(e => setPair(e.range, e.num, 0));
            setPair(boxScaleR, boxScaleN, 1);
            setPair(innerScaleR, innerScaleN, 1);
            setPair(innerXR, innerXN, 0);
            setPair(innerYR, innerYN, 0);
            applyAll();
        });

        // ---------- 触发初次 + 轮询 ----------
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', applyAll);
        } else {
            applyAll();
        }
        window.addEventListener('load', applyAll);
        let timer = null;
        if (repaintInterval > 0) timer = setInterval(applyAll, repaintInterval);

        // ---------- 锁死视频交互（避免 TRTC SDK 自带的拖拽/滚轮缩放等行为） ----------
        // TRTC Web SDK v5 会自己在 canvas / 容器上挂载鼠标拖动平移 + 滚轮缩放的交互，
        // 这里在捕获阶段吃掉相关事件，且把画面层标记为 pointer-events:none。
        const LOCK_STYLE_ID = PANEL_ID + '-lock-style';
        const LOCK_EVENTS = [
            'mousedown', 'mousemove', 'mouseup', 'click', 'dblclick',
            'contextmenu', 'wheel', 'dragstart', 'drag', 'dragend',
            'touchstart', 'touchmove', 'touchend', 'pointerdown', 'pointermove', 'pointerup',
            'gesturestart', 'gesturechange', 'gestureend'
        ];
        const lockListeners = []; // { el, type, fn }
        const lockObservers = []; // MutationObserver

        function resolveLockSelector() {
            if (lockInteractive === false) return '';
            if (typeof lockInteractive === 'string' && lockInteractive) return lockInteractive;
            return boxSelector; // 默认锁外框
        }

        function injectLockStyle() {
            if (document.getElementById(LOCK_STYLE_ID)) return;
            const sel = mediaSelector;
            if (!sel) return;
            const s = document.createElement('style');
            s.id = LOCK_STYLE_ID;
            // 画面层（video/canvas）彻底屏蔽鼠标事件、拖拽与手势
            s.textContent = `
                ${sel} {
                    pointer-events: none !important;
                    touch-action: none !important;
                    user-select: none !important;
                    -webkit-user-select: none !important;
                    -webkit-user-drag: none !important;
                    -webkit-touch-callout: none !important;
                }
            `;
            document.head.appendChild(s);
        }

        function stopEvent(e) {
            // 只拦截视频区域内的鼠标/触摸/手势交互，不影响页面其它滚动或控件
            if (e.cancelable) e.preventDefault();
            e.stopPropagation();
            if (typeof e.stopImmediatePropagation === 'function') e.stopImmediatePropagation();
        }

        function bindLockOn(el) {
            if (!el || el.__vtpLocked) return;
            el.__vtpLocked = true;
            // 让 DOM 本身 HTML5 拖动失效
            try { el.setAttribute('draggable', 'false'); } catch (_) {}
            LOCK_EVENTS.forEach(type => {
                const fn = function (e) { stopEvent(e); };
                // wheel/touch* 必须 passive:false 才能 preventDefault
                const opts = { capture: true, passive: false };
                el.addEventListener(type, fn, opts);
                lockListeners.push({ el: el, type: type, fn: fn, opts: opts });
            });
        }

        function applyLockNow() {
            const lockSel = resolveLockSelector();
            if (!lockSel) return;
            document.querySelectorAll(lockSel).forEach(bindLockOn);
        }

        function setupLock() {
            if (lockInteractive === false) return;
            injectLockStyle();
            applyLockNow();
            // SDK 可能晚于我们创建内部节点，这里监听 DOM 变更补绑
            const lockSel = resolveLockSelector();
            if (!lockSel) return;
            const mo = new MutationObserver(() => applyLockNow());
            mo.observe(document.body || document.documentElement, { childList: true, subtree: true });
            lockObservers.push(mo);
        }
        setupLock();

        function teardownLock() {
            lockListeners.forEach(({ el, type, fn, opts }) => {
                try { el.removeEventListener(type, fn, opts); } catch (_) {}
                try { delete el.__vtpLocked; } catch (_) {}
            });
            lockListeners.length = 0;
            lockObservers.forEach(mo => { try { mo.disconnect(); } catch (_) {} });
            lockObservers.length = 0;
            const s = document.getElementById(LOCK_STYLE_ID);
            if (s) s.remove();
        }

        // ---------- 背景图功能 ----------
        const bgUrlInput  = q('vtp-bg-url');
        const bgApplyBtn  = q('vtp-bg-apply');
        const bgUploadBtn = q('vtp-bg-upload');
        const bgClearBtn  = q('vtp-bg-clear');
        const bgFileInput = q('vtp-bg-file');
        const bgStatus    = q('vtp-bg-status');

        function applyBgImage(url) {
            if (!boxSelector || !url) return;
            document.querySelectorAll(boxSelector).forEach(el => {
                el.style.setProperty('background-image', `url("${url}")`, 'important');
                el.style.setProperty('background-size', 'cover', 'important');
                el.style.setProperty('background-position', 'center center', 'important');
                el.style.setProperty('background-repeat', 'no-repeat', 'important');
            });
            bgStatus.textContent = '✓ 背景已设置';
            bgStatus.className = 'vtp-bg-preview active';
        }

        function clearBgImage() {
            if (!boxSelector) return;
            document.querySelectorAll(boxSelector).forEach(el => {
                el.style.removeProperty('background-image');
                el.style.removeProperty('background-size');
                el.style.removeProperty('background-position');
                el.style.removeProperty('background-repeat');
            });
            bgUrlInput.value = '';
            bgStatus.textContent = '';
            bgStatus.className = 'vtp-bg-preview';
        }

        bgApplyBtn.addEventListener('click', () => {
            const url = bgUrlInput.value.trim();
            if (!url) { bgStatus.textContent = '⚠ 请输入图片链接'; return; }
            applyBgImage(url);
        });

        bgUploadBtn.addEventListener('click', () => { bgFileInput.click(); });

        bgFileInput.addEventListener('change', () => {
            const file = bgFileInput.files[0];
            if (!file) return;
            const reader = new FileReader();
            reader.onload = (e) => {
                const dataUrl = e.target.result;
                bgUrlInput.value = '(本地文件) ' + file.name;
                applyBgImage(dataUrl);
            };
            reader.readAsDataURL(file);
        });

        bgClearBtn.addEventListener('click', clearBgImage);

        // URL 参数支持 bgImage
        const bgFromUrl = urlp.get('bgImage');
        if (bgFromUrl) {
            bgUrlInput.value = bgFromUrl;
            // 延迟到 DOM 容器存在后应用
            const tryApplyBg = () => {
                if (document.querySelector(boxSelector)) {
                    applyBgImage(bgFromUrl);
                } else {
                    setTimeout(tryApplyBg, 200);
                }
            };
            tryApplyBg();
        }

        // ---------- 编程接口 ----------
        function getValues() {
            return {
                avatarScale:      parseFloat(scaleN.value),
                avatarTranslateX: parseFloat(txN.value),
                avatarTranslateY: parseFloat(tyN.value),
                boxLeft:   parseFloat(edges[0].num.value),
                boxRight:  parseFloat(edges[1].num.value),
                boxTop:    parseFloat(edges[2].num.value),
                boxBottom: parseFloat(edges[3].num.value),
                boxScale:  parseFloat(boxScaleN.value),
                innerScale: parseFloat(innerScaleN.value),
                innerX:    parseFloat(innerXN.value),
                innerY:    parseFloat(innerYN.value)
            };
        }
        function setValues(v) {
            v = v || {};
            if (v.avatarScale      != null) setPair(scaleR, scaleN, v.avatarScale);
            if (v.avatarTranslateX != null) setPair(txR, txN, v.avatarTranslateX);
            if (v.avatarTranslateY != null) setPair(tyR, tyN, v.avatarTranslateY);
            if (v.boxLeft   != null) setPair(edges[0].range, edges[0].num, v.boxLeft);
            if (v.boxRight  != null) setPair(edges[1].range, edges[1].num, v.boxRight);
            if (v.boxTop    != null) setPair(edges[2].range, edges[2].num, v.boxTop);
            if (v.boxBottom != null) setPair(edges[3].range, edges[3].num, v.boxBottom);
            if (v.boxScale  != null) setPair(boxScaleR, boxScaleN, v.boxScale);
            if (v.innerScale != null) setPair(innerScaleR, innerScaleN, v.innerScale);
            if (v.innerX    != null) setPair(innerXR, innerXN, v.innerX);
            if (v.innerY    != null) setPair(innerYR, innerYN, v.innerY);
            applyAll();
        }
        function destroy() {
            if (timer) clearInterval(timer);
            teardownLock();
            panel.remove();
            const s = document.getElementById(STYLE_ID); if (s) s.remove();
        }

        return { applyAll, setValues, getValues, destroy, panel, applyBgImage, clearBgImage };
    }

    const VideoTransformPanel = { mount };
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = VideoTransformPanel;
    }
    global.VideoTransformPanel = VideoTransformPanel;
})(typeof window !== 'undefined' ? window : globalThis);
