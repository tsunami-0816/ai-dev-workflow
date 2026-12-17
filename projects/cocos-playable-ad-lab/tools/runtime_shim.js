/* 单文件 playable 运行时垫片：把所有相对路径请求重定向到 window.__EMBEDDED_FILES__ 内嵌资源
   必须在 polyfills / system.bundle / import-map 之前执行 */
(function () {
  // 轻量化：Playable 试玩广告按 1x 渲染（限制 DPR），避免高分屏 4 倍像素填充拖垮低端机帧率
  try {
    var __dpr0 = window.devicePixelRatio || 1;
    Object.defineProperty(window, 'devicePixelRatio', {
      configurable: true,
      enumerable: true,
      get: function () { return Math.min(__dpr0, 1); }
    });
  } catch (e) { /* 忽略：不支持重定义时使用浏览器默认 DPR */ }
  var FILES = window.__EMBEDDED_FILES__ || {};
  var baseHref = location.href.split('#')[0].split('?')[0];
  var baseDir = baseHref.substring(0, baseHref.lastIndexOf('/') + 1);
  window.__SHIM_DEBUG__ = { baseDir: baseDir, href: location.href, appended: [], fetches: [], xhr: [], missed: [], xhrMissed: [], skipped: [] };

  // 未内嵌的可选引擎 WASM 模块（bullet/spine/meshopt）：返回永不 resolve 的 Promise，
  // 引擎在 onPostInfrastructureInitDelegate 中只是预加载它们，不会阻塞启动
  function isOptionalModule(u) { return false; }

  function resolveKey(u) {
    if (!u) return null;
    u = String(u).split('#')[0].split('?')[0];
    if (/^(data:|blob:)/i.test(u)) return null;
    var abs;
    try { abs = new URL(u, baseDir).href.split('#')[0].split('?')[0]; } catch (e) { return null; }
    if (abs.indexOf(baseDir) !== 0) return null;
    var key;
    try { key = decodeURIComponent(abs.substring(baseDir.length)); } catch (e) { key = abs.substring(baseDir.length); }
    if (Object.prototype.hasOwnProperty.call(FILES, key)) return key;
    if (Object.prototype.hasOwnProperty.call(FILES, './' + key)) return './' + key;
    return null;
  }

  var textDecoder = new TextDecoder();
  function toBytes(f) {
    if (f.t === 'b64') {
      var bin = atob(f.d), len = bin.length, arr = new Uint8Array(len);
      for (var i = 0; i < len; i++) arr[i] = bin.charCodeAt(i);
      return arr;
    }
    return new TextEncoder().encode(f.d);
  }

  // ---- fetch 拦截 ----
  var origFetch = window.fetch ? window.fetch.bind(window) : null;
  window.fetch = function (input, init) {
    var u = typeof input === 'string' ? input : (input && input.url) || '';
    if (isOptionalModule(u)) { window.__SHIM_DEBUG__.skipped.push(String(u)); return new Promise(function () {}); }
    var key = resolveKey(u);
    if (key) {
      window.__SHIM_DEBUG__.fetches.push(key);
      var f = FILES[key];
      var bytes = toBytes(f);
      return Promise.resolve(new Response(bytes, { status: 200, headers: { 'Content-Type': f.m } }));
    }
    if (origFetch) return origFetch(input, init);
    window.__SHIM_DEBUG__.missed.push(u);
    return Promise.reject(new Error('fetch unavailable: ' + u));
  };

  // ---- XMLHttpRequest 拦截 ----
  var XHR = XMLHttpRequest.prototype;
  var origOpen = XHR.open, origSend = XHR.send;
  XHR.open = function (method, url) { this.__ekUrl = url; return origOpen.apply(this, arguments); };
  XHR.send = function () {
    if (isOptionalModule(this.__ekUrl)) { window.__SHIM_DEBUG__.skipped.push(String(this.__ekUrl)); return; }
    var key = resolveKey(this.__ekUrl);
    if (!key) { window.__SHIM_DEBUG__.xhrMissed.push(String(this.__ekUrl)); return origSend.apply(this, arguments); }
    window.__SHIM_DEBUG__.xhr.push(key);
    var self = this, f = FILES[key], bytes = toBytes(f);
    setTimeout(function () {
      var rt = self.responseType;
      var resp, text = null;
      if (rt === 'arraybuffer') resp = bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength);
      else if (rt === 'blob') resp = new Blob([bytes], { type: f.m });
      else if (rt === 'json') { try { resp = JSON.parse(textDecoder.decode(bytes)); } catch (e) { resp = null; } }
      else { text = textDecoder.decode(bytes); resp = text; }
      try { Object.defineProperty(self, 'readyState', { value: 4, configurable: true }); } catch (e) {}
      try { Object.defineProperty(self, 'status', { value: 200, configurable: true }); } catch (e) {}
      try { Object.defineProperty(self, 'statusText', { value: 'OK', configurable: true }); } catch (e) {}
      try { Object.defineProperty(self, 'response', { value: resp, configurable: true }); } catch (e) {}
      if (rt === '' || rt === 'text') { try { Object.defineProperty(self, 'responseText', { value: text, configurable: true }); } catch (e) {} }
      try { Object.defineProperty(self, 'responseURL', { value: String(self.__ekUrl), configurable: true }); } catch (e) {}
      try { Object.defineProperty(self, 'getAllResponseHeaders', { value: function () { return 'content-type: ' + f.m + '\r\ncontent-length: ' + bytes.length + '\r\n'; }, configurable: true }); } catch (e) {}
      try { Object.defineProperty(self, 'getResponseHeader', { value: function (n) { return String(n).toLowerCase() === 'content-type' ? f.m : null; }, configurable: true }); } catch (e) {}
      self.dispatchEvent(new Event('readystatechange'));
      var pe = typeof ProgressEvent === 'function' ? new ProgressEvent('load', { lengthComputable: true, loaded: bytes.length, total: bytes.length }) : new Event('load');
      self.dispatchEvent(pe);
      var pe2 = typeof ProgressEvent === 'function' ? new ProgressEvent('loadend', { lengthComputable: true, loaded: bytes.length, total: bytes.length }) : new Event('loadend');
      self.dispatchEvent(pe2);
    }, 0);
  };

  // ---- SystemJS 用 <script src> 加载模块：把脚本 src 替换为内联源码 ----
  function materializeScript(node) {
    if (!node || node.tagName !== 'SCRIPT' || !node.src) return;
    var key = resolveKey(node.src);
    window.__SHIM_DEBUG__.appended.push([node.src, key]);
    if (!key) return;
    // 用 Blob URL 替换 src：外部脚本才会触发 load 事件，内联脚本不会
    node.src = URL.createObjectURL(new Blob([toBytes(FILES[key])], { type: 'application/javascript' }));
  }
  var origAppendChild = Node.prototype.appendChild;
  Node.prototype.appendChild = function (child) {
    materializeScript(child);
    return origAppendChild.call(this, child);
  };
  var origInsertBefore = Node.prototype.insertBefore;
  Node.prototype.insertBefore = function (child, ref) {
    materializeScript(child);
    return origInsertBefore.call(this, child, ref);
  };

  // ---- <img>/<audio> 的 src 拦截（若引擎用 DOM 元素加载图片/音频）----
  var blobCache = {};
  function patchSrc(Proto) {
    if (!Proto) return;
    var desc = Object.getOwnPropertyDescriptor(Proto, 'src');
    if (!desc || !desc.set) return;
    Object.defineProperty(Proto, 'src', {
      configurable: true,
      enumerable: desc.enumerable,
      get: function () { return desc.get.call(this); },
      set: function (v) {
        var key = resolveKey(v);
        if (key) {
          if (!blobCache[key]) blobCache[key] = URL.createObjectURL(new Blob([toBytes(FILES[key])], { type: FILES[key].m }));
          v = blobCache[key];
        }
        desc.set.call(this, v);
      },
    });
  }
  patchSrc(window.HTMLImageElement && HTMLImageElement.prototype);
  patchSrc(window.HTMLAudioElement && HTMLAudioElement.prototype);
})();