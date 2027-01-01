// 화면의 메뉴를 차례로 눌러 콘솔 오류, 실패한 요청, 가로 넘침을 찾고 스크린샷을 남깁니다.
//   node screens.cjs <주소> <스크린샷 폴더> [--user 계정] [--storage 키=값] [--desktop]
// --desktop 은 폰 폭을 건너뜁니다. 문제가 있으면 종료 코드 1 입니다. playwright 가 설치된 클라우드 세션에서 실행합니다.
const fs = require("node:fs");
const path = require("node:path");
const { parseArgs } = require("node:util");
const { chromium } = require("playwright");

const { values, positionals } = parseArgs({
  allowPositionals: true,
  options: { user: { type: "string" }, storage: { type: "string" }, desktop: { type: "boolean" } },
});
const [url, out] = positionals;
const WIDTHS = values.desktop ? { desktop: 1440 } : { desktop: 1440, phone: 390 };
// 접고 펴는 버튼(aria-expanded)은 화면을 바꾸지 않으므로 뺍니다. 위쪽 막대의 nav 에는 앞뒤 이동 버튼이 있어 aside 안만 봅니다.
const MENU = ":is(aside nav, nav aside) :is(a, button:not([aria-expanded]):enabled):visible";

// 요청이 0.5초 동안 하나도 없을 때까지 기다리는 함수를 돌려줍니다. 메뉴를 누른 뒤에는 waitForLoadState 가 곧바로 끝납니다.
function trackRequests(page, problems) {
  const pending = new Set();
  let last = Date.now();
  const finish = (request) => {
    pending.delete(request);
    last = Date.now();
  };
  page.on("request", (request) => {
    if (request.resourceType() === "eventsource") return;
    pending.add(request);
    last = Date.now();
  });
  page.on("requestfinished", finish);
  page.on("requestfailed", finish);
  return async () => {
    const limit = Date.now() + 15000;
    while (pending.size || Date.now() - last < 500) {
      if (Date.now() > limit) {
        for (const request of pending) problems.push(`15초 안에 끝나지 않은 요청: ${request.url()}`);
        return;
      }
      await page.waitForTimeout(50);
    }
  };
}

// 화면 틀이 넘친 내용을 잘라 내면 문서 폭은 그대로입니다. 그래서 본문(main)과, 넘친 내용을 잘라 내는 큰 영역도 잽니다.
// 표처럼 일부러 가로로 스크롤하는 영역은 뺍니다.
function measureOverflow() {
  const root = document.documentElement;
  const areas = [...document.body.querySelectorAll("*")].filter((node) => {
    if (node.clientWidth < window.innerWidth / 2 || node.clientHeight < window.innerHeight / 2) return false;
    return node.tagName === "MAIN" || ["hidden", "clip"].includes(getComputedStyle(node).overflowX);
  });
  return Math.max(root.scrollWidth - window.innerWidth, ...areas.map((node) => node.scrollWidth - node.clientWidth));
}

async function visit(page, problems) {
  page.on("console", (message) => message.type() === "error" && problems.push(`콘솔: ${message.text()}`));
  page.on("pageerror", (error) => problems.push(`예외: ${error.message}`));
  page.on("response", (response) => response.status() >= 400 && problems.push(`${response.status()} ${response.url()}`));

  const settle = trackRequests(page, problems);
  await page.goto(url);
  await settle();
  // 주소의 # 뒤만 바뀌는 앱은 goto 로 옮기면 화면이 바뀌기 전에 지나갑니다. 메뉴를 누르고 기다립니다.
  const count = Math.max(await page.locator(MENU).count(), 1);
  for (let index = 0; index < count; index += 1) {
    const link = page.locator(MENU).nth(index);
    let label = "첫 화면";
    if (await link.count()) {
      label = (await link.innerText()).replace(/\s+/g, " ").trim() || `메뉴 ${index}`;
      await link.click({ timeout: 3000 }).catch(() => problems.push(`누를 수 없는 메뉴: ${label}`));
    }
    await settle();
    // 폰 폭에서는 메뉴가 접히므로 넓은 폭에서 옮긴 뒤 폭만 줄입니다. 끝나면 넓은 폭으로 돌아옵니다.
    for (const [name, width] of [...Object.entries(WIDTHS), ["", WIDTHS.desktop]]) {
      await page.setViewportSize({ width, height: 900 });
      await page.waitForTimeout(300);
      await settle();
      if (!name) continue;
      const overflow = await page.evaluate(measureOverflow);
      if (overflow > 1) problems.push(`가로 넘침 ${overflow}px: ${label} (${name})`);
      const file = path.join(out, `${index}-${name}.png`);
      await page.screenshot({ path: file });
      console.log(`${label}\t${name}\t글자 ${(await page.innerText("body")).length}\t${file}`);
    }
  }
}

(async () => {
  if (!url || !out) throw new Error("사용법: node screens.cjs <주소> <스크린샷 폴더> [--user 계정] [--storage 키=값] [--desktop]");
  fs.mkdirSync(out, { recursive: true });
  const browser = await chromium.launch();
  const context = await browser.newContext({ extraHTTPHeaders: values.user ? { "X-Remote-User": values.user } : {} });
  if (values.storage) {
    const [key, ...rest] = values.storage.split("=");
    await context.addInitScript(([k, v]) => localStorage.setItem(k, v), [key, rest.join("=")]);
  }
  const page = await context.newPage();
  await page.setViewportSize({ width: WIDTHS.desktop, height: 900 });
  const problems = [];
  await visit(page, problems);
  await browser.close();
  problems.forEach((problem) => console.log(problem));
  console.log(problems.length ? `문제 ${problems.length}건` : "문제 없음");
  process.exitCode = problems.length ? 1 : 0;
})();
