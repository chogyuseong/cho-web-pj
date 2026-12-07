// Builds the HTML the Worker serves while the container is asleep (see edge.mjs).
// wrangler.jsonc runs this before every `wrangler deploy` and `wrangler dev` ("build"), so the
// pages always come from the same checkout as the container image and the static assets.
//
// Same output as datemate/app/static_pages.py versioned_page(): every /static/*.js|css
// address gets ?v=<first 12 hex of the file's SHA-256>, so a deploy changes the addresses.
// It also writes the JS bundles (static/bundles/*.js, see "JS 묶기" below) and the comment-stripped CSS copies
// (static/min/*.css, see "CSS 주석 빼고 보내기") before building the pages; the pages then point at those files.
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { parse, tokTypes } from "./vendor/acorn.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
export const DATEMATE_ROOT = path.join(HERE, "..", "datemate");
export const OUTPUT = path.join(HERE, "generated", "edge-pages.mjs");
// Request path -> file in datemate/static, as the app routes them (main.py, sharing.py).
// "404" is not a route: it is the HTML not-found page (static_pages.NOT_FOUND_PAGE) that edge.mjs notFound() sends
// to browser page requests, as the app's http_error handler does.
export const EDGE_PAGE_FILES = Object.freeze({ "/": "index.html", "/shared": "shared.html", "404": "not-found.html" });

// ── JS 묶기(QA-14, 2026-11-27) ──────────────────────────────────────────────────────────────
// 왜: 첫 화면이 defer 스크립트 46개를 따로 받는데, 브라우저는 낮은 우선순위 요청을 몇 개씩만 동시에 보내
//     파일마다 1ms 면 끝나는 응답이 왕복 대기(운영 측정 약 0.35~0.4초)를 열 번 가까이 쌓았다
//     (운영 측정: DOMContentLoaded 약 4.4초, 느린 4G·CPU 4배 9.5초). 하나로 묶으면 그 대기가 한 번이 된다.
// 무엇을: 페이지 안에서 공백만 사이에 두고 이어진 <script src="/static/X.js" defer></script> 2개 이상 덩어리를
//     static/bundles/<페이지 이름>.js 하나로 이어 붙이고, 페이지에는 그 태그 하나만 남긴다.
//     원본 HTML(index.html·shared.html)과 원본 JS 는 그대로다 — 사람이 고치는 곳은 계속 원본이다.
// 오래된 묶음 막기: 묶음 맨 위에 원본 파일별 내용 해시를 적는다(bundleHeader). 페이지를 만들 때 그 머리가
//     지금 원본과 글자까지 같을 때만 묶음 태그로 바꾸고, 다르거나 없으면 예전처럼 파일 46개를 그대로 둔다.
//     앱(datemate/app/static_pages.py bundled_page)도 같은 규칙이라, 두 쪽 페이지가 같다(tests 가 비교).
// 함께 바꿀 것: SCRIPT_RUN·SCRIPT_SRC 정규식, 머리 글(BUNDLE_HEADER_FIRST_LINE), 파일 사이 구분(bundleSource)은
//     static_pages.py 의 _SCRIPT_RUN·_SCRIPT_SRC·BUNDLE_HEADER_FIRST_LINE 과 똑같아야 한다.
// 묶음 안의 동작 차이(일부러 둔 것):
//   · 파일 맨 위 'use strict' 는 묶음의 첫 파일이 아니면 무시된다(그 파일들은 엄격하지 않은 모드로 돈다 —
//     엄격 모드는 오류를 더 내는 쪽이라 정상 동작은 같다).
//   · 한 파일의 맨 위 코드가 실행 중 오류를 내면 그 뒤 파일도 멈춘다(예전엔 그 파일만). 테스트 전체로 확인한다.
//   · 파일 사이에 줄바꿈과 ';' 를 넣어 앞 파일 끝과 뒤 파일 첫 줄이 한 문장으로 붙지 않게 하고(세미콜론 자동
//     삽입 함정), 파일 맨 앞 BOM(U+FEFF)은 뺀다.
// 덩어리가 둘인 페이지(QA-19, 2026-11-28): 첫 화면(index.html)은 바로 받는 덩어리(→ bundles/index.js)와, <template id="later-scripts">
//     안에 적어 둔 덩어리(→ bundles/index-2.js, 둘째부터는 이름에 -2, -3 …)가 있다. template 안의 script 는 브라우저가 받지 않고,
//     첫 묶음의 static/later-scripts.js 가 DOMContentLoaded 뒤에 그 주소(묶음이면 하나, 원본 태그면 여러 개)를 순서대로 붙인다.
//     여기 로직은 덩어리가 어디 있는지 모른다 — 덩어리마다 따로 묶고, 따로 오래됐는지 보고, 아래 versionedPage 가 template 안 주소에도 ?v= 를 붙인다.
//     각 묶음의 첫 파일(ko-text.js, parking.js)에는 'use strict' 를 두지 않는다. 설계·되돌리는 법: datemate/docs/QA-19-js-split-design.ko.md
// 묶지 않으려면: static/bundles/ 를 지우면 된다(페이지가 원본 태그로 돌아간다). 기능을 아예 끄려면
//     writeEdgePages 의 writeBundles 호출과 static_pages.versioned_page 의 bundled_page 호출을 뺀다.
// 주석·공백 빼고 묶기(2026-11-30, perf/strip-js-comments): 묶음 전송량의 3분의 1 가까이가 개발자용 설명 주석이었다.
//     acorn 8.15.0(JS 파서, MIT, cloudflare/vendor/acorn.mjs = npm 배포본 그대로 — 설치 없이 CI·테스트·배포가 같은 것을 씀)으로 파일을 읽어 토큰은 글자 그대로 두고 토큰 사이만 줄인다: 줄바꿈이 있었으면(여러 줄 주석 안 포함)
//     줄바꿈 하나(세미콜론 자동 삽입이 같게), 공백·주석이 있었으면 공백 하나, 없었으면 없음. 문자열·정규식·템플릿은 토큰이라 그대로다.
//     줄인 글을 다시 읽어 토큰이 하나라도 다르면 빌드(=배포)를 멈춘다. 문법 오류가 있어도 멈춘다.
//     esbuild 를 쓰지 않은 까닭: 공백 줄이기만 켜도 지역 이름·undefined·템플릿 글자를 고쳐 쓴다(구문 트리를 견줘 확인).
//     머리 첫 줄을 바꿔 예전(줄이지 않은) 묶음은 오래된 것으로 본다. 검사: tests/test_js_bundle.py.
const JS_NEWLINE = /[\n\r\u2028\u2029]/;

function jsTokens(text) {
  const tokens = [];
  parse(text, { ecmaVersion: "latest", sourceType: "script", onToken: (token) => { if (token.type !== tokTypes.eof) tokens.push(token); } });
  return tokens;
}

export function stripJs(text) {
  const tokens = jsTokens(text);
  let out = "";
  let end = 0;
  for (const token of tokens) {
    const gap = text.slice(end, token.start);
    if (end) out += JS_NEWLINE.test(gap) ? "\n" : gap ? " " : "";
    out += text.slice(token.start, token.end);
    end = token.end;
  }
  const again = jsTokens(out);
  if (again.length !== tokens.length || again.some((token, i) => token.type !== tokens[i].type
    || out.slice(token.start, token.end) !== text.slice(tokens[i].start, tokens[i].end))) throw new Error("stripJs changed a token");
  return out + "\n";
}
export const BUNDLE_DIR = "bundles";
export const BUNDLE_HEADER_FIRST_LINE = "/* datemate bundle (comments stripped): generated by cloudflare/build-edge-pages.mjs; do not edit, not committed.";
const SCRIPT_RUN = /<script src="\/static\/[^"?]+\.js" defer><\/script>(?:\s*<script src="\/static\/[^"?]+\.js" defer><\/script>)+/g;
const SCRIPT_SRC = /<script src="\/static\/([^"?]+\.js)" defer><\/script>/g;

function sourceHash(root, name) {
  const file = path.join(root, "static", ...name.split("/"));
  if (!existsSync(file) || !statSync(file).isFile()) return null;
  return createHash("sha256").update(readFileSync(file)).digest("hex").slice(0, 12);
}

// 묶음 맨 위 두 줄. 원본 하나라도 없으면 null(그 덩어리는 묶지 않는다).
export function bundleHeader(names, root = DATEMATE_ROOT) {
  const parts = [];
  for (const name of names) {
    const hash = sourceHash(root, name);
    if (!hash) return null;
    parts.push(`${name}=${hash}`);
  }
  return `${BUNDLE_HEADER_FIRST_LINE}\n   sources: ${parts.join(" ")} */\n`;
}

// 페이지 하나의 묶음 덩어리들: [{ file: "bundles/index.js", names: ["a.js", ...], tag: 원래 태그들 }]
export function pageBundles(name, html) {
  const stem = path.basename(name, path.extname(name));
  return [...html.matchAll(SCRIPT_RUN)].map((match, index) => ({
    file: `${BUNDLE_DIR}/${stem}${index ? `-${index + 1}` : ""}.js`,
    names: [...match[0].matchAll(SCRIPT_SRC)].map((m) => m[1]),
    tag: match[0],
  }));
}

function bundleSource(names, root) {
  const header = bundleHeader(names, root);
  if (!header) return null;
  return header + names.map((name) => {
    const text = readFileSync(path.join(root, "static", ...name.split("/")), "utf8").replace(/^﻿/, "");
    return `/* ---- ${name} ---- */\n${stripJs(text)}\n;\n`;
  }).join("");
}

// 배포 때 묶음 파일을 쓴다(writeEdgePages 가 페이지보다 먼저 부른다). 쓴 파일 경로 목록을 돌려준다.
export function writeBundles(root = DATEMATE_ROOT) {
  const written = [];
  for (const name of Object.values(EDGE_PAGE_FILES)) {
    const page = path.join(root, "static", name);
    if (!existsSync(page)) continue; // 시험용 폴더처럼 일부 페이지만 있는 경우
    const html = readFileSync(page, "utf8").replace(/\r\n?/g, "\n");
    for (const bundle of pageBundles(name, html)) {
      const source = bundleSource(bundle.names, root);
      if (!source) continue;
      const file = path.join(root, "static", ...bundle.file.split("/"));
      mkdirSync(path.dirname(file), { recursive: true });
      writeFileSync(file, source);
      written.push(bundle.file);
    }
  }
  return written;
}

// 디스크의 묶음 머리가 지금 원본과 같을 때만 그 덩어리를 묶음 태그 하나로 바꾼다.
export function bundledPage(name, html, root = DATEMATE_ROOT) {
  for (const [index, bundle] of pageBundles(name, html).entries()) {
    const header = bundleHeader(bundle.names, root);
    const file = path.join(root, "static", ...bundle.file.split("/"));
    if (!header || !existsSync(file)) continue;
    if (!readFileSync(file).subarray(0, Buffer.byteLength(header)).equals(Buffer.from(header))) continue;
    // 첫 묶음만 글꼴보다 먼저 받는다(app/static_pages.bundled_page 와 같게).
    const priority = index ? "" : ' fetchpriority="high"';
    html = html.replace(bundle.tag, `<script src="/static/${bundle.file}" defer${priority}></script>`);
  }
  return html;
}

// ── CSS 주석 빼고 보내기(2026-11-30, perf/strip-css-comments) ─────────────────────────────────────────
// 왜: 첫 화면 CSS 13개(원본 약 360KB)의 절반 가까이가 개발자용 한국어 설명 주석이라, 압축해도 전송량(gzip 약 97KB)의 절반이 주석이었다.
//     느린 회선에서는 CSS 를 다 받아야 화면이 그려지므로(렌더링 차단) 그만큼 첫 화면이 늦다. 측정: 배포-이어가기.txt 의 perf/strip-css-comments.
// 무엇을: static/ 바로 아래 *.css 마다 주석을 빼고 공백 덩어리를 한 칸(줄바꿈이 있었으면 줄바꿈 하나)으로 줄인 사본을
//     static/min/<이름>.css 에 쓴다(writeStrippedCss). 페이지를 만들 때 /static/<이름>.css 주소를 그 사본 주소로 바꾼다.
//     원본 CSS 는 그대로다 — 사람이 고치고 테스트가 읽는 곳은 계속 원본이다. 사본은 커밋하지 않는다(.gitignore).
// 줄이는 규칙(stripCss): CSS Syntax Level 3 의 토큰 경계를 따라 토큰 줄이 원본과 같게 한다 — 주석은 토큰을 나누기만 하고,
//     공백 덩어리는 길이와 상관없이 공백 토큰 하나다.
//   · 문자열("…", '…')과 따옴표 없는 url(…) 은 글자 그대로 둔다(그 안의 '/*' 는 주석이 아니다). 역슬래시 이스케이프도 그대로
//     (16진 이스케이프 뒤에 붙은 공백 한 칸은 이스케이프의 일부라 줄이지 않는다).
//   · 주석을 지워 앞뒤 글자가 붙으면 다른 토큰이 될 수 있는 곳(예: a/**/b → ab)에는 빈 주석 '/**/' 를 남긴다.
//   · 사용자 정의 속성(--이름: 값)의 값은 글자 그대로 둔다 — 브라우저가 값 원문을 공백·주석까지 간직해 JS 가 읽는 값이 달라질 수 있다.
//   · { } ; , 둘레 공백까지 빼면 gzip 으로 1KB 남짓 더 줄 뿐이라(주석 빼기 49KB 의 2%) 하지 않았다.
// 결과가 같은지: tests/test_css_strip.py 가 브라우저에서 원본과 사본을 각각 읽어 규칙 목록(cssText)이 모두 같은지 본다.
// 오래된 사본 막기: 사본 맨 위에 원본 내용 해시를 적고(cssHeader), 페이지를 만들 때 그 머리가 지금 원본과 같을 때만 사본 주소를 쓴다.
//     다르거나 없으면 원본 주소 그대로다(개발 중 CSS 를 고쳐도 예전 사본을 보내지 않는다). 앱(static_pages.py minified_css)도 같은 규칙이다.
// 끄려면: static/min/ 을 지우면 원본을 보낸다. 아예 끄려면 writeEdgePages 의 writeStrippedCss 호출을 뺀다.
export const CSS_DIR = "min";
export const CSS_HEADER_FIRST_LINE = "/* datemate css: comments stripped by cloudflare/build-edge-pages.mjs; do not edit, not committed.";
const CSS_WS = /[ \t\n\r\f]/;
const CSS_HEX = /[0-9A-Fa-f]/;
const CSS_NAME = /[A-Za-z0-9_\-\u0080-￿\\]/;
// 주석을 지워도 토큰이 붙지 않는 글자: 이 글자는 늘 혼자 토큰이다. 뒤쪽 글자로는 '(' 를 빼야 한다(이름 + '(' = 함수 토큰).
const CSS_ALONE = "{}()[];,:";
// 선언의 맨 앞에 온 사용자 정의 속성 이름과 ':'(이름 안의 이스케이프 포함).
const CSS_CUSTOM = /^--(?:[A-Za-z0-9_\-\u0080-￿]|\\[^\n\r\f])*[ \t\n\r\f]*:/;

export function stripCss(css) {
  const n = css.length;
  let out = "";
  let space = null; // 미뤄 둔 공백: null | " " | "\n"
  let comment = false; // 마지막 글 뒤에 지운 주석이 있음(공백 없이)
  const emit = (text) => {
    if (space !== null) {
      if (out) out += space;
      space = null;
    } else if (comment) {
      const a = out[out.length - 1];
      const b = text[0];
      if (a !== undefined && !CSS_ALONE.includes(a) && !(CSS_ALONE.includes(b) && b !== "(")) out += "/**/";
    }
    comment = false;
    out += text;
  };
  let i = 0;
  while (i < n) {
    const c = css[i];
    if (c === "/" && css[i + 1] === "*") {
      const end = css.indexOf("*/", i + 2);
      i = end < 0 ? n : end + 2;
      if (space === null) comment = true;
      continue;
    }
    if (CSS_WS.test(c)) {
      let j = i;
      let newline = false;
      while (j < n && CSS_WS.test(css[j])) {
        if (css[j] !== " " && css[j] !== "\t") newline = true;
        j++;
      }
      space = newline || space === "\n" ? "\n" : " ";
      comment = false;
      i = j;
      continue;
    }
    let j = i + 1;
    const custom = c === "-" && css[i + 1] === "-" && (!out || "{;(".includes(out[out.length - 1])) ? CSS_CUSTOM.exec(css.slice(i, i + 300)) : null;
    if (custom) {
      // 사용자 정의 속성(--이름: 값): 브라우저가 값의 원문(공백 덩어리·주석까지)을 그대로 간직하고 getPropertyValue 로 돌려주므로
      // 이름부터 그 선언이 끝나는 ';'·'}'·')'(괄호 깊이 0) 바로 앞까지 글자 그대로 둔다. 문자열·주석 안의 ';' 는 끝이 아니다.
      let depth = 0;
      j = i + custom[0].length;
      while (j < n) {
        const d = css[j];
        if (d === "/" && css[j + 1] === "*") {
          const end = css.indexOf("*/", j + 2);
          j = end < 0 ? n : end + 2;
        } else if (d === '"' || d === "'") {
          j++;
          while (j < n && css[j] !== d && css[j] !== "\n") j += css[j] === "\\" ? 2 : 1;
          j++;
        } else if (d === "\\") j += 2;
        else if (d === "(" || d === "[" || d === "{") { depth++; j++; }
        else if (d === ")" || d === "]" || d === "}") {
          if (depth === 0) break;
          depth--;
          j++;
        } else if (d === ";" && depth === 0) break;
        else j++;
      }
      j = Math.min(j, n);
    } else if (c === '"' || c === "'") {
      // 문자열: 같은 따옴표나 (이스케이프 안 된) 줄바꿈까지. 역슬래시는 다음 글자(CRLF 면 둘)와 함께 건너뛴다.
      while (j < n && css[j] !== c && css[j] !== "\n" && css[j] !== "\r" && css[j] !== "\f") {
        j += css[j] === "\\" ? (css[j + 1] === "\r" && css[j + 2] === "\n" ? 3 : 2) : 1;
      }
      if (css[j] === c) j++;
    } else if (c === "\\") {
      if (CSS_HEX.test(css[j] ?? "")) {
        const stop = j + 6;
        while (j < stop && CSS_HEX.test(css[j] ?? "")) j++;
        if (css[j] === "\r" && css[j + 1] === "\n") j += 2;
        else if (CSS_WS.test(css[j] ?? "")) j++;
      } else if (j < n) j++;
    } else if ((c === "u" || c === "U") && /^url\($/i.test(css.slice(i, i + 4)) && !CSS_NAME.test(css[i - 1] ?? " ")) {
      let k = i + 4;
      while (k < n && CSS_WS.test(css[k])) k++;
      if (css[k] !== '"' && css[k] !== "'") {
        // 따옴표 없는 url(…): ')' 까지 그대로(안의 공백·'/*' 도). 역슬래시는 다음 글자와 함께.
        while (k < n && css[k] !== ")") k += css[k] === "\\" ? 2 : 1;
        j = Math.min(k + 1, n);
      } else j = i + 4; // url( + 따옴표 = 함수 토큰 — 'url(' 까지만 내보내고 나머지는 평소처럼
    }
    emit(css.slice(i, j));
    i = j;
  }
  return out + "\n";
}

export function cssHeader(name, root = DATEMATE_ROOT) {
  const hash = sourceHash(root, name);
  return hash ? `${CSS_HEADER_FIRST_LINE}\n   source: ${name}=${hash} */\n` : null;
}

// 글꼴 주소에도 내용 해시를 붙인다(2026-12-07, perf/font-immutable): 전에는 url(/static/fonts/…) 에 ?v= 가 없어 max-age=0 —
// 다시 방문할 때마다 글꼴을 서버에 다시 물었다. 해시가 붙으면 1년 캐시(edge.mjs staticResponse·web_security.py 가 해시를 확인).
// 페이지의 글꼴 preload 도 versionedPage 가 같은 해시를 붙인다(다르면 같은 글꼴을 두 번 받음).
const FONT_URL = /url\((\/static\/fonts\/[^)?\s"']+\.woff2)\)/g;

function fileVersion(url, root) {
  const file = path.join(root, ...url.split("/").filter(Boolean));
  if (!existsSync(file) || !statSync(file).isFile()) return null;
  return createHash("sha256").update(readFileSync(file)).digest("hex").slice(0, 12);
}

export function versionFonts(css, root = DATEMATE_ROOT) {
  return css.replace(FONT_URL, (found, url) => {
    const version = fileVersion(url, root);
    return version ? `url(${url}?v=${version})` : found;
  });
}

// 배포 때 사본을 쓴다(writeEdgePages 가 페이지보다 먼저 부른다). 쓴 파일 경로 목록을 돌려준다.
export function writeStrippedCss(root = DATEMATE_ROOT) {
  const dir = path.join(root, "static");
  if (!existsSync(dir)) return [];
  const written = [];
  for (const name of readdirSync(dir).filter((file) => file.endsWith(".css")).sort()) {
    const header = cssHeader(name, root);
    if (!header) continue;
    const text = readFileSync(path.join(dir, name), "utf8").replace(/^﻿/, "");
    const file = path.join(dir, CSS_DIR, name);
    const copy = header + versionFonts(stripCss(text), root);
    mkdirSync(path.dirname(file), { recursive: true });
    // 같으면 다시 쓰지 않는다(wrangler dev 가 static/ 을 지켜보다 바뀐 파일마다 다시 빌드한다).
    if (!existsSync(file) || readFileSync(file, "utf8") !== copy) writeFileSync(file, copy);
    written.push(`${CSS_DIR}/${name}`);
  }
  return written;
}

// /static/<이름>.css(static 바로 아래) → 머리가 지금 원본과 같은 사본이 있으면 /static/min/<이름>.css, 아니면 그대로.
export function minifiedCss(url, root = DATEMATE_ROOT) {
  const match = /^\/static\/([^/]+\.css)$/.exec(url);
  if (!match) return url;
  const header = cssHeader(match[1], root);
  const file = path.join(root, "static", CSS_DIR, match[1]);
  if (!header || !existsSync(file)) return url;
  if (!readFileSync(file).subarray(0, Buffer.byteLength(header)).equals(Buffer.from(header))) return url;
  return `/static/${CSS_DIR}/${match[1]}`;
}

export function versionedPage(name, root = DATEMATE_ROOT) {
  // Python's read_text() turns \r\n and \r into \n; the hashes use the raw bytes.
  const html = bundledPage(name, readFileSync(path.join(root, "static", name), "utf8").replace(/\r\n?/g, "\n"), root);
  return html.replace(/(\/static\/[^\s"'<>?]+\.(?:js|css|woff2))/g, (found) => {
    const url = minifiedCss(found, root);
    const version = fileVersion(url, root);
    return version ? url + "?v=" + version : url;
  });
}

// 엣지의 버전 목록(edge.mjs assetVersions)은 페이지에 적힌 주소만 읽는다. CSS 사본 안의 글꼴 주소는 페이지에 없으므로
// 페이지 목록에 경로가 아닌 항목 하나로 적어 둔다(404 처럼 경로로 쓰이지 않는다 — 경로는 '/' 로 시작).
export const STATIC_VERSIONS_KEY = "static-versions";

export function staticVersions(root = DATEMATE_ROOT) {
  const dir = path.join(root, "static");
  if (!existsSync(dir)) return "";
  const urls = new Set();
  for (const name of readdirSync(dir).filter((file) => file.endsWith(".css")).sort()) {
    const css = versionFonts(readFileSync(path.join(dir, name), "utf8"), root);
    for (const [found] of css.matchAll(/\/static\/fonts\/[^)?\s"']+\.woff2\?v=[0-9a-f]{12}/g)) urls.add(found);
  }
  return [...urls].sort().join("\n");
}

export function buildEdgePages(root = DATEMATE_ROOT) {
  const pages = Object.fromEntries(Object.entries(EDGE_PAGE_FILES).map(([route, name]) => [route, versionedPage(name, root)]));
  return { ...pages, [STATIC_VERSIONS_KEY]: staticVersions(root) };
}

export function writeEdgePages(output = OUTPUT, root = DATEMATE_ROOT) {
  // 묶음을 먼저 써야 페이지가 묶음 태그(와 그 ?v= 해시)를 쓴다. 묶음은 static/ 아래라 Workers 정적 파일과
  // 컨테이너 이미지(.dockerignore 의 datemate/static/**)에 함께 들어간다 — wrangler 는 이 build 를 docker build 보다 먼저 돌린다.
  // 주석을 뺀 CSS 사본(static/min/)도 같은 까닭으로 페이지보다 먼저 쓴다.
  writeBundles(root);
  writeStrippedCss(root);
  const pages = buildEdgePages(root);
  mkdirSync(path.dirname(output), { recursive: true });
  writeFileSync(output, "// Generated by cloudflare/build-edge-pages.mjs. Do not edit; not committed.\n"
    + `export const EDGE_PAGES = ${JSON.stringify(pages, null, 2)};\n`);
  return pages;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const pages = writeEdgePages();
  console.log(`edge pages: ${Object.keys(pages).join(", ")} -> ${path.relative(process.cwd(), OUTPUT)}`);
}
