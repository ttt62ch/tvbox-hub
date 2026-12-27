// l3_js_runner.js -- 在 Node vm 中执行 drpy 规则 JS，输出 rule 的关键字段
// 用法: node l3_js_runner.js <rule.js>
const fs = require('fs');
const vm = require('vm');

const file = process.argv[2];
if (!file) {
  console.log(JSON.stringify({ ok: false, error: 'no file' }));
  process.exit(0);
}
const code = fs.readFileSync(file, 'utf8');
const noop = function () { return ''; };
const sandbox = {
  console: { log: noop, warn: noop, error: noop },
  req: noop, fetch: noop, pdfh: noop, pdfa: noop, pd: noop,
  base64: { encode: noop, decode: noop },
  base64Encode: noop, base64Decode: noop, md5: noop,
  getProxy: noop, getProxyUrl: noop, getHost: noop, getUrl: noop,
  joinUrl: function (a, b) { return String(b || ''); },
  batchFetch: noop, local: {}, print: noop, log: noop,
  MOBILE_UA: 'Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Mobile Safari/537.36',
  PC_UA: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36',
  UA: 'Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Mobile Safari/537.36',
  module: { exports: {} }, exports: {},
  setTimeout: function (fn) { try { fn(); } catch (e) {} return 0; },
  clearTimeout: noop, setInterval: function () { return 0; }, clearInterval: noop,
  Buffer: Buffer, URL: URL, URLSearchParams: URLSearchParams,
  encodeURIComponent: encodeURIComponent, decodeURIComponent: decodeURIComponent,
  JSON: JSON, Math: Math, Date: Date, RegExp: RegExp,
};
sandbox.globalThis = sandbox;
sandbox.window = sandbox;
let rule = null;
let err = '';
try {
  const src = code.replace(/^\s*import\s+.*$/gm, '').replace(/^\s*export\s+/gm, '');
  vm.createContext(sandbox);
  vm.runInContext(src, sandbox, { timeout: 3000 });
  rule = sandbox.rule || (sandbox.module && sandbox.module.exports && sandbox.module.exports.rule) || null;
  if (!rule && sandbox.module && sandbox.module.exports && typeof sandbox.module.exports === 'object') {
    const ex = sandbox.module.exports;
    if (ex.host || ex.homeUrl || ex.url) rule = ex;
  }
} catch (e) {
  err = String(e && e.message || e).slice(0, 200);
}
function pick(o) {
  if (!o || typeof o !== 'object') return null;
  const out = {};
  for (const k of ['title', 'host', 'homeUrl', 'url', 'class_name', 'class_url',
                   'detailUrl', 'searchUrl', 'headers', 'header', 'timeout']) {
    if (o[k] !== undefined && o[k] !== null) out[k] = o[k];
  }
  return out;
}
let r = pick(rule);
if (!r || (!r.host && !r.homeUrl && !r.url)) {
  // 回退：从源码中提取 host / homeUrl / url 字符串
  const grab = (key) => {
    const m = code.match(new RegExp(key + "\\s*:\\s*['\"`]([^'\"`]+)['\"`]"));
    return m ? m[1] : '';
  };
  r = { title: grab('title'), host: grab('host'), homeUrl: grab('homeUrl'), url: grab('url') };
  if (!r.host && !r.homeUrl && !r.url) {
    console.log(JSON.stringify({ ok: false, error: err || 'no rule fields' }));
    process.exit(0);
  }
}
console.log(JSON.stringify({ ok: true, rule: r, error: err }));
