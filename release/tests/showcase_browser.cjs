const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {pathToFileURL} = require("node:url");
const {chromium} = require("playwright");

async function verify() {
  const release = path.resolve(__dirname, "..");
  const capture = process.argv.includes("--capture");
  const media = path.join(release, "huggingface/media");
  const browser = await chromium.launch({executablePath: process.env.CHROMIUM_PATH || undefined});
  try {
    const page = await browser.newPage({viewport: {width: 1200, height: 880}, deviceScaleFactor: 1.5, reducedMotion: "reduce"});
    const errors = [], external = [];
    page.on("pageerror", error => errors.push(error.message));
    page.on("request", request => { if (/^https?:/.test(request.url())) external.push(request.url()); });
    await page.goto(pathToFileURL(path.join(release, "huggingface/studio/index.html")).href);
    await page.evaluate(() => document.fonts.ready);
    if (capture) {
      fs.mkdirSync(media, {recursive: true});
      await page.locator("#cover").screenshot({path: path.join(media, "cover.png"), style: ".actions, nav > a:last-child {display:none!important}"});
      await page.locator("#bench").screenshot({path: path.join(media, "proof.png")});
    }
    const examples = JSON.parse(fs.readFileSync(path.join(release, "showcase/samples.json"), "utf8")).examples;
    for (const sample of examples) {
      await page.locator(`[data-case="${sample.id}"]`).click();
      assert.equal(await page.locator("#before").textContent(), sample.source);
      assert.equal(await page.locator("#after").textContent(), sample.output);
      assert(await page.locator("del,ins").count() > 0);
      await page.locator("#changes").uncheck();
      assert.equal(await page.locator("del,ins").count(), 0);
      assert.equal(await page.locator("#after").textContent(), sample.output);
      await page.locator("#changes").check();
    }
    for (const [split, count] of [["validation", "926"], ["test", "929"], ["train", "6,801"]]) {
      await page.locator(`[data-split="${split}"]`).click();
      assert.equal(await page.locator("#split-count").textContent(), count);
      assert.equal(await page.locator("#bars progress").count(), 5);
    }
    await page.locator('[data-case="custom"]').click();
    await page.locator('[type="submit"]').click();
    assert.match(await page.locator("#form-status").textContent(), /请在两栏/);
    const source = "<b>12%</b> 的结论仍有待验证。";
    await page.locator("#draft").fill(source); await page.locator("#revision").fill("<b>112%</b> 不能代表结论。");
    await page.locator('[type="submit"]').click();
    assert.equal(await page.locator("#before").textContent(), source);
    assert.equal(await page.locator("#before b,#after b").count(), 0);
    assert.match(await page.locator(".missing").textContent(), /12%/);
    await page.locator("#revision").fill(source);
    assert(await page.locator("#sheets").isHidden());
    await page.locator('[type="submit"]').click();
    assert.match(await page.locator("#form-status").textContent(), /完全相同/);
    await page.evaluate(() => Object.defineProperty(navigator, "clipboard", {configurable:true, value:{writeText: async text => { window.copied = text; }}}));
    await page.locator("#handoff").click(); assert((await page.evaluate(() => window.copied)).endsWith(source));
    await page.locator("#copy").click(); assert.match(await page.evaluate(() => window.copied), /https:\/\/github.com\/zjunlp\/HumanTalk/);
    await page.evaluate(() => Object.defineProperty(navigator, "clipboard", {value:undefined}));
    await page.locator("#copy").click(); assert.equal(await page.locator("#copy-status textarea").count(), 1);
    await page.locator('[type="reset"]').click(); assert.equal(await page.locator("#draft").inputValue(), "");
    await page.reload(); assert.equal(await page.locator("#draft").inputValue(), "");
    for (const width of [390, 320]) {
      await page.setViewportSize({width, height: 844});
      for (const sample of ["academic", "readme", "skill", "custom"]) {
        await page.locator(`[data-case="${sample}"]`).click();
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${sample}, ${width}px`);
      }
    }
    assert.deepEqual(errors, []); assert.deepEqual(external, []);
    console.log("Passed: three verbatim replays, diffs, split counts, private comparison, clipboard paths, 320/390 px and no network requests.");
    if (process.env.TEST_LIVE_PAGE) {
      const origin = "https://showcase-test.invalid";
      const calls = []; let errorResponse = false;
      await page.route(`${origin}/**`, async route => {
        if (route.request().url() === `${origin}/`) return route.fulfill({contentType:"text/html", path:process.env.TEST_LIVE_PAGE});
        assert.equal(route.request().url(), `${origin}/api/polish`);
        calls.push(route.request().postDataJSON());
        return route.fulfill({status:errorResponse ? 503 : 200, json:errorResponse ? {error:"测试不可用"} : {checkpoint:1704, output:"接口模拟改稿。"}});
      });
      await page.goto(origin);
      assert.equal(calls.length, 0);
      await page.locator("#live-draft").fill("接口模拟原稿。"); await page.locator("#generate").click();
      await page.waitForFunction(() => !document.getElementById("compare-live").disabled);
      assert.equal(await page.locator("#live-result").inputValue(), "接口模拟改稿。");
      await page.locator("#compare-live").click(); assert.equal(await page.locator("#after").textContent(), "接口模拟改稿。");
      errorResponse = true;
      await page.locator("#generate").click(); await page.waitForFunction(() => document.getElementById("live-status").textContent.includes("未生成"));
      assert.equal(await page.locator("#live-result").inputValue(), "");
      assert.equal(await page.locator("#live-draft").inputValue(), "接口模拟原稿。");
      assert.deepEqual(calls, [{text:"接口模拟原稿。"},{text:"接口模拟原稿。"}]);
      assert.deepEqual(errors, []);
      console.log("Passed: optional live Space frontend with intercepted API, explicit submit, compare handoff and no fallback on error. No model invoked.");
    }
  } finally { await browser.close(); }
}
verify().catch(error => { console.error(error); process.exitCode = 1; });
