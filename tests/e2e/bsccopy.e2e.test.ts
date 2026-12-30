/*
 * «Копирование BSC» — закрытая вкладка владельца в настоящем браузере:
 * видит её только владелец; кошелёк добавляется и убирается, «Старт»/«Стоп»
 * и настройки уходят на сервер; служба молчит — экран так и говорит.
 */
import { after, before, describe, test } from "node:test";
import assert from "node:assert/strict";
import { createServer, type Server } from "node:http";
import { readFile } from "node:fs/promises";
import { extname, join, normalize } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium, type Browser, type BrowserContext, type Page } from "playwright";

const HTML = fileURLToPath(new URL("../../html/", import.meta.url));
const TYPES: Record<string, string> = {
  ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml",
  ".png": "image/png", ".webp": "image/webp", ".json": "application/json", ".woff2": "font/woff2", ".ttf": "font/ttf", ".ico": "image/x-icon",
};
const T = 1_800_001_008;

let server: Server;
let base = "";
let browser: Browser;

before(async () => {
  server = createServer(async (req, res) => {
    const path = normalize(decodeURIComponent((req.url ?? "/").split("?")[0]!)).replace(/^(\.\.[/\\])+/, "");
    const file = join(HTML, path.endsWith("/") ? "index.html" : path);
    try {
      const body = await readFile(file.startsWith(HTML) ? file : join(HTML, "index.html"));
      res.writeHead(200, { "Content-Type": TYPES[extname(file)] ?? "application/octet-stream" }).end(body);
    } catch {
      res.writeHead(200, { "Content-Type": TYPES[".html"] }).end(await readFile(join(HTML, "index.html")));
    }
  });
  await new Promise<void>((ok) => server.listen(0, "127.0.0.1", ok));
  const addr = server.address();
  base = `http://127.0.0.1:${typeof addr === "object" && addr ? addr.port : 0}`;
  browser = await chromium.launch();
});

after(async () => {
  await browser?.close();
  await new Promise((ok) => server?.close(ok));
});

type Any = Record<string, unknown>;
const TAB = await readFile(new URL("../fixtures/bsccopy_tab.json", import.meta.url), "utf8");
const HE = "0x" + "a1".repeat(20), NEW = "0xd0a5eff0d988997bbef7aa3f58f5c2d46513b8a6";

async function open(o: { owner?: boolean; width?: number; wallets?: number[]; reply?: (st: Any, n: number) => Any | null } = {}):
  Promise<{ ctx: BrowserContext; page: Page; errors: string[]; asked: string[]; st: Any }> {
  const ctx = await browser.newContext({ viewport: { width: o.width ?? 360, height: 1400 }, timezoneId: "UTC" });
  const page = await ctx.newPage();
  const errors: string[] = [], asked: string[] = [];
  const st = { ...(JSON.parse(TAB) as Any), wallets: o.wallets ?? [1] } as Any;
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.clock.install({ time: T * 1000 });
  await ctx.route((url) => !url.href.startsWith(base), (r) => r.abort());
  await ctx.route(`${base}/api/**`, (r) => r.fulfill({ contentType: "application/json", body: '{"ok":false}' }));
  await ctx.route(`${base}/api/bootstrap`, (r) => r.fulfill({ contentType: "application/json",
    body: JSON.stringify({ ok: true, live: true, me: { plan: "premium", ...(o.owner === false ? {} : { owner: true }) }, wallets: [] }) }));
  await ctx.route(/\/api\/owner\/bsccopy/, (r) => {
    const [op = "", query = ""] = (r.request().url().split("/bsccopy")[1] ?? "").split("?");
    const body = JSON.parse(r.request().postData() ?? "{}") as Any;
    if (r.request().method() === "POST") asked.push(`${op} ${JSON.stringify(body)}`);
    else asked.push("GET");
    const n = Number(body["n"] ?? query.replace("n=", ""));
    const list = st["leaders"] as Any[];
    if (op === "/start") st["on"] = true;
    if (op === "/stop") st["on"] = false;
    if (op === "/add") list.push({ ...list[1], addr: body["wallet"] });
    if (op === "/remove") st["leaders"] = list.map((x) => (x["addr"] === body["wallet"] ? { ...x, active: false } : x));
    if (op === "/set") (st["set"] as Record<string, Any>)[String(body["name"])]!["v"] = body["value"];
    const out = o.reply ? o.reply(st, n) : st;
    return out ? r.fulfill({ contentType: "application/json", body: JSON.stringify(out) }) : r.abort();
  });
  await page.addInitScript(() => {
    if (window !== window.top || sessionStorage.getItem("e2e")) return;
    sessionStorage.setItem("e2e", "1");
    localStorage.clear();
    localStorage.setItem("wt-miniapp-v7", JSON.stringify({ state: { lang: "ru", langPinned: true }, version: 9 }));
  });
  await page.goto(`${base}/#tgWebAppData=${encodeURIComponent(`user=${encodeURIComponent('{"id":1}')}&hash=x`)}`);
  await page.evaluate(() => document.fonts.ready);
  await page.addStyleTag({ content: "#sp{display:none!important}" });
  await page.locator(".burger").click();
  await page.locator(".drawer-row").first().waitFor();
  return { ctx, page, errors, asked, st };
}

const enter = async (page: Page): Promise<void> => {
  await page.locator(".drawer-row", { hasText: /BSC/ }).click();
  await page.locator(".sheet .screen").waitFor();
};
const text = (page: Page): Promise<string> => page.locator(".sheet").innerText();

describe("Копирование BSC", () => {
  test("не владельцу — ни пункта, ни запроса", async () => {
    const { ctx, page, asked } = await open({ owner: false });
    assert.equal(await page.locator(".drawer-row", { hasText: /BSC/ }).count(), 0);
    assert.deepEqual(asked, []);
    await ctx.close();
  });

  test("всё видно: деньги, итог, кошельки, открытые, закрытые, пропущенные", async () => {
    for (const width of [320, 360, 430]) {
      const { ctx, page, errors } = await open({ width });
      await enter(page);
      await page.getByText("PEPE").waitFor();
      const s = await text(page);
      for (const part of ["покупает", "0.0532 BNB", "≈ 26.61 $", "хватит на покупок: примерно 4", "+0.64 $", "−0.85 $", HE, "+1.49 $",
        "сейчас дадут 6.50 $", "CAKECAT", "он продал",
        "куплено по 0.000004000 $ → продано по 0.000003333 $ (−17 %)", "→ сейчас по 0.000002600 $ (+30 %)", "трейдер купил по 0.000001900 $ · мы на 5.3 % дороже", "трейдер купил по 0.000004100 $ · мы на 2.4 % дешевле", "цена уже на 100 % выше его цены", "0x19e7e376e7c213b7e7e7e46cc70a5dd086daff2a", "5 $", "30 %"]) {
        assert.ok(s.includes(part), `${width}: нет «${part}» в\n${s}`);
      }
      const wide = await page.evaluate(() => [...document.querySelectorAll(".sheet *")]
        .filter((e) => e.getBoundingClientRect().right > window.innerWidth + 1).map((e) => e.className));
      assert.deepEqual(wide, [], `${width}: вылезло за край`);
      if (process.env["SHOT"]) await page.screenshot({ path: `${process.env["SHOT"]}-${width}.png`, fullPage: true });
      assert.deepEqual(errors, []);
      await ctx.close();
    }
  });

  test("кошелёк: добавить и убрать вторым нажатием", async () => {
    const { ctx, page, asked } = await open();
    await enter(page);
    const field = page.getByLabel("Адрес кошелька"), add = page.getByRole("button", { name: "Добавить", exact: true });
    await field.fill("0x12");
    assert.equal(await add.isDisabled(), true);
    await field.fill(HE);
    await page.getByText("Этот кошелёк уже копируем").waitFor();
    assert.equal(await add.isDisabled(), true);
    await field.fill(` ${NEW.toUpperCase().replace("0X", "0x")} `);
    await add.click();
    await page.locator(".sheet").getByText(NEW).waitFor();
    assert.equal(await field.inputValue(), "");
    await page.getByRole("button", { name: "Убрать" }).first().click();
    await page.getByRole("button", { name: "Точно убрать?" }).click();
    await page.getByText("новых покупок нет, открытое продадим вслед за ним").waitFor();
    assert.deepEqual(asked.filter((x) => x !== "GET"), [`/add {"wallet":"${NEW}","n":1}`, `/remove {"wallet":"${HE}","n":1}`]);
    await ctx.close();
  });

  test("«Стоп», «Старт» и настройки", async () => {
    const { ctx, page, asked } = await open();
    await enter(page);
    await page.getByRole("button", { name: "Стоп", exact: true }).click();
    await page.getByText("покупки выключены").waitFor();
    await page.getByRole("button", { name: "Старт", exact: true }).click();
    await page.getByText("покупает", { exact: true }).waitFor();
    await page.getByText("На одну монету").click();
    const field = page.getByLabel("На одну монету"), save = page.getByRole("button", { name: "Сохранить" });
    await field.fill("51");
    assert.equal(await save.isDisabled(), true);
    await field.fill("7,5");
    await save.click();
    await page.getByText("7.5 $").waitFor();
    assert.deepEqual(asked.filter((x) => x !== "GET"), ['/stop {"n":1}', '/start {"n":1}', '/set {"name":"amount_usd","value":7.5,"n":1}']);
    await ctx.close();
  });

  test("служба молчит, связи нет, мусор — без цифр и без падения", async () => {
    const no = await open({ reply: () => ({ ok: false, error: "no_service", wallets: [1] }) });
    await enter(no.page);
    await no.page.getByText("Служба на сервере не отвечает").waitFor();
    assert.deepEqual(no.errors, []);
    await no.ctx.close();
    for (const reply of [() => null, (st: Any) => ({ ...st, total: { cost: "5" } })]) {
      const { ctx, page, errors } = await open({ reply });
      await enter(page);
      await page.getByText("Нет доступа или нет связи с сервером").waitFor();
      assert.deepEqual(errors, []);
      await ctx.close();
    }
  });

  test("два своих кошелька: у каждого свои деньги, команда — только выбранному", async () => {
    let dead = false;
    const { ctx, page, asked, errors } = await open({ wallets: [1, 2],
      reply: (st, n) => (n === 1 ? st : dead ? { ok: false, error: "no_service", wallets: [1, 2] } : { ...st, me: "0x" + "b2".repeat(20), bnb: 0.2, on: false, open: [] }) });
    await enter(page);
    await page.getByText("0.0532 BNB").waitFor();
    if (process.env["SHOT"]) await page.screenshot({ path: `${process.env["SHOT"]}-two.png`, fullPage: true });
    await page.getByRole("tab", { name: "Кошелёк 2" }).click();
    await page.getByText("0.2000 BNB").waitFor();
    const s = await text(page);
    assert.ok(s.includes("0x" + "b2".repeat(20)) && s.includes("покупки выключены") && !s.includes("PEPE") && !s.includes("0.0532"), s);
    assert.ok(s.includes("sudo bash /home/vadymdota2/WhaleScanner/tools/bsccopy-install.sh key 3"));
    await page.getByRole("button", { name: "Старт", exact: true }).click();
    await page.getByText("Покупки включены").waitFor();
    assert.deepEqual(asked.filter((x) => x !== "GET"), ['/start {"n":2}']);
    dead = true;                                                        // второй остановлен — остаётся в списке, первый работает
    await page.clock.runFor(10_500);
    await page.getByText("Служба на сервере не отвечает").waitFor();
    await page.getByRole("tab", { name: "Кошелёк 1" }).click();
    await page.getByText("0.0532 BNB").waitFor();
    assert.ok(!(await text(page)).includes("Служба на сервере не отвечает"));
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("выбранный кошелёк убрали с сервера — вкладка возвращается к первому", async () => {
    let gone = false;
    const { ctx, page, errors } = await open({ wallets: [1, 2],
      reply: (st, n) => (!gone ? { ...st, bnb: n / 10 } : n === 1 ? { ...st, bnb: 0.1, wallets: [1] } : { ok: false, error: "bad", wallets: [1] }) });
    await enter(page);
    await page.getByRole("tab", { name: "Кошелёк 2" }).click();
    await page.getByText("0.2000 BNB").waitFor();
    gone = true;
    await page.clock.runFor(10_500);
    await page.getByText("0.1000 BNB").waitFor();
    assert.equal(await page.locator(".sheet").getByRole("tab").count(), 0);
    assert.deepEqual(errors, []);
    await ctx.close();
  });

  test("десять кошельков помещаются на узком экране", async () => {
    const { ctx, page, asked } = await open({ width: 320, wallets: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10] });
    await enter(page);
    await page.getByText("PEPE").waitFor();
    await page.addStyleTag({ content: ".seg button { letter-spacing: 2px }" });   // шрифт на телефоне бывает шире
    const tabs = page.locator(".sheet").getByRole("tab");
    assert.equal(await tabs.count(), 10);
    for (const b of await tabs.all()) {
      const r = await b.boundingBox();
      assert.ok(r && r.x >= 0 && r.x + r.width <= 320 && r.height >= 28 && r.height < 40, JSON.stringify(r));
    }
    if (process.env["SHOT"]) await page.screenshot({ path: `${process.env["SHOT"]}-ten.png` });
    assert.ok(!(await text(page)).includes("Ещё один свой кошелёк"));
    await page.getByRole("tab", { name: "№ 10" }).click();
    await page.getByRole("button", { name: "Стоп", exact: true }).click();
    await page.getByText("покупки выключены").waitFor();
    assert.deepEqual(asked.filter((x) => x !== "GET"), ['/stop {"n":10}']);
    await ctx.close();
  });

  test("обновляется само; связь пропала — прежние данные и предупреждение", async () => {
    let down = false;
    const { ctx, page, st } = await open({ reply: (s) => (down ? null : s) });
    await enter(page);
    await page.getByText("PEPE").waitFor();
    (st["open"] as Any[])[0]!["mark"] = 0;
    await page.clock.runFor(10_500);
    await page.getByText(/0 \$: продажа не проходит/).waitFor();
    down = true;
    await page.clock.runFor(10_500);
    await page.getByText("Нет связи с сервером").waitFor();
    assert.match(await text(page), /PEPE/);
    down = false;
    st["beat"] = Number(st["now"]) - 600;
    await page.clock.runFor(10_500);
    await page.getByText(/служба молчит с/).waitFor();
    await ctx.close();
  });
});
