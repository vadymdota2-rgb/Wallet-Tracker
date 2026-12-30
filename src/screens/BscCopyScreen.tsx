/**
 * «Копирование BSC» — закрытая вкладка владельца (правило владельца
 * 27.12.2026: «чтобы я добавлял кошельки и всё, что нужно, видел»).
 *
 * Как и «Автоторговлю», видит её только владелец: остальным сервер отвечает
 * 404. Тексты — по-русски и в словарь не вынесены: экран одного человека.
 * Покупает и продаёт служба whale-bsccopy (WhaleScanner); ключа кошелька
 * здесь нет — он вводится только на сервере.
 */
import { Fragment, useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Frame } from "./Screen";
import { Action, Card, Row, SectionTitle, Segmented, Skeleton } from "../components/ui";
import { bcAlive, bcFree, bcHis, bcNet, bcNumber, bcPrices, bcRoom, bcUsd, bcWallet, type BcDeal, type BcLeader, type BcSetName,
  type BscCopyFail, type BscCopyReply } from "../lib/bsccopy";
import { bscCopyDo, fetchBscCopy } from "../lib/api";
import { shortAddr } from "../lib/format";
import { toast } from "../components/Toast";
import { LoadFailed, LostRow, when } from "./autotradeUi";

const REFRESH_MS = 10_000;
/** Полный путь: команда работает из любой папки. */
const INSTALL = "sudo bash /home/vadymdota2/WhaleScanner/tools/bsccopy-install.sh";
const ERRORS: Record<string, string> = {
  no_service: "Служба на сервере не отвечает — команда могла не дойти",
  bad_wallet: "Это не адрес кошелька BSC (0x и 40 знаков)",
  bad: "Служба не приняла: проверьте значение; свой же кошелёк трейдером не добавить",
};
type Tone = { tone?: "up" | "dn" };
const tone = (v: number): Tone => (Math.abs(v) < 0.005 ? {} : { tone: v > 0 ? "up" : "dn" });
const at = (sec: number) => when(sec * 1000);

/** Свежее состояние раз в REFRESH_MS, пока вкладка на экране; сбой прежних данных не стирает.
 *  Ответ на команду главнее обновления, начатого до неё. */
function useBscCopy(n: number, onWallets: (w: number[]) => void) {
  const [st, setSt] = useState<BscCopyReply | null>(null);
  const [fail, setFail] = useState<BscCopyFail | "net" | null>(null);
  const [lost, setLost] = useState(0);
  const turn = useRef(0);
  const take = useCallback((r: BscCopyReply | BscCopyFail | null) => {
    turn.current += 1;
    if (r) onWallets(r.wallets);
    if (r?.ok) {
      setSt(r);
      setFail(null);
      setLost(0);
    } else {
      setFail(r ?? "net");
      setLost(Date.now());
    }
  }, [onWallets]);
  const load = useCallback(() => {
    const mine = turn.current;
    void fetchBscCopy(n).then((r) => { if (mine === turn.current) take(r); });
  }, [n, take]);
  useEffect(() => {
    load();
    const tick = () => { if (!document.hidden) load(); };
    const id = setInterval(tick, REFRESH_MS);
    document.addEventListener("visibilitychange", tick);
    return () => {
      turn.current += 1;
      clearInterval(id);
      document.removeEventListener("visibilitychange", tick);
    };
  }, [load]);
  return { st, fail, lost, load, take };
}

type Do = (op: "start" | "stop" | "add" | "remove" | "set", body: Record<string, string | number>, done: string) => Promise<boolean>;

/** Имя монеты: буквы из её контракта (их пишет кто угодно), рядом всегда адрес. */
const coin = (d: BcDeal): string => (d.sym ? `${d.sym} · ${shortAddr(d.token)}` : shortAddr(d.token));

/** Цены: наши покупка и продажа, под ними — вход трейдера; каждая своей строкой. */
const Prices = ({ d }: { d: BcDeal }) => <>{[bcPrices(d), bcHis(d)].map((s, i) => s ? <Fragment key={i}>{s}<br /></Fragment> : null)}</>;

function OpenDeal({ d }: { d: BcDeal }) {
  const v = bcNet(d);
  const live = d.state !== "BUYING";
  const what = d.state === "BUYING" ? "покупаем"
    : d.state === "SELLING" ? "продаём"
      : d.moved ? "он перевёл монету — продадим, как только без убытка" : "держим, пока он не продаст";
  return (
    <Row wrap title={coin(d)}
         sub={`${what} · ${d.bought ? `куплено ${at(d.bought)}` : `сигнал ${at(d.sig)}`} · потрачено ${bcUsd(d.cost)}`
           + (live ? ` · сейчас дадут ${d.mark > 0 ? bcUsd(d.mark) : "0 $: продажа не проходит"}` : "")}
         sub2={<><Prices d={d} />{`за ${shortAddr(d.leader)}${d.why ? ` · ${d.why}` : ""}`}</>}
         value={live ? bcUsd(v, true) : "—"} {...(live ? tone(v) : {})} />
  );
}

/** Список сделок: первые 10, остальное — по кнопке. */
function Deals({ title, rows, empty, row }: { title: string; rows: BcDeal[]; empty: string; row: (d: BcDeal) => ReactNode }) {
  const [all, setAll] = useState(false);
  return (
    <>
      <SectionTitle>{title}</SectionTitle>
      <Card pad={false}>
        {rows.length ? (all ? rows : rows.slice(0, 10)).map((d) => <div key={d.id}>{row(d)}</div>) : <Row title={empty} wrap />}
        {rows.length > 10 && !all ? <Action kind="ghost" onClick={() => setAll(true)}>{`Показать все (${rows.length})`}</Action> : null}
      </Card>
    </>
  );
}

function Wallets({ list, busy, act }: { list: BcLeader[]; busy: boolean; act: Do }) {
  const [text, setText] = useState("");
  const [arm, setArm] = useState("");
  useEffect(() => {
    if (!arm) return;
    const id = setTimeout(() => setArm(""), 5000);
    return () => clearTimeout(id);
  }, [arm]);
  const w = bcWallet(text);
  const known = list.some((x) => x.addr === w && x.active);
  return (
    <>
      <SectionTitle>Кошельки, за которыми повторяем</SectionTitle>
      <Card pad={false}>
        {list.length ? list.map((x) => (
          <div key={x.addr} className="at-cand">
            <Row wrap title={<span className="at-addr">{x.addr}</span>}
                 sub={(x.active ? "копируем" : "новых покупок нет, открытое продадим вслед за ним")
                   + ` · открыто ${x.live} · закрыто ${x.closed}, в плюс ${x.wins} · пропущено ${x.skipped}`}
                 value={bcUsd(bcNet(x), true)} {...tone(bcNet(x))} />
            {x.active ? (
              <div className="at-acts">
                <Action kind={arm === x.addr ? "danger" : "ghost"} disabled={busy}
                        onClick={() => {
                          if (arm !== x.addr) return setArm(x.addr);
                          setArm("");
                          void act("remove", { wallet: x.addr }, "Кошелёк убран: новых покупок за ним не будет");
                        }}>
                  {arm === x.addr ? "Точно убрать?" : "Убрать"}
                </Action>
              </div>
            ) : null}
          </div>
        )) : <Row title="Кошельков нет" wrap sub="добавьте адрес — без него покупать не за кем" />}
        <div className="at-add">
          <input className="find" placeholder="0x… адрес кошелька" aria-label="Адрес кошелька" maxLength={60}
                 autoCapitalize="none" autoCorrect="off" spellCheck={false} value={text} onChange={(e) => setText(e.target.value)} />
          <Action kind="primary" disabled={busy || !w || known}
                  onClick={() => { void act("add", { wallet: w }, "Кошелёк добавлен").then((ok) => { if (ok) setText(""); }); }}>
            Добавить
          </Action>
        </div>
        {text.trim() && !w ? <Row title="Нужен полный адрес: 0x и 40 знаков" tone="dn" wrap /> : null}
        {known ? <Row title="Этот кошелёк уже копируем" wrap /> : null}
      </Card>
    </>
  );
}

const SETS: { name: BcSetName; title: string; unit: string; sub: string }[] = [
  { name: "amount_usd", title: "На одну монету", unit: "$", sub: "сколько тратим на новую монету, без пропорций" },
  { name: "max_above_pct", title: "Не покупать, если выше его цены на", unit: "%", sub: "0 — не проверять" },
];

function Settings({ st, busy, act }: { st: BscCopyReply; busy: boolean; act: Do }) {
  const [edit, setEdit] = useState<{ name: BcSetName; text: string } | null>(null);
  return (
    <>
      <SectionTitle>Настройки</SectionTitle>
      <Card pad={false}>
        {SETS.map((s) => {
          const l = st.set[s.name];
          const v = edit?.name === s.name ? bcNumber(edit.text, l) : null;
          return (
            <div key={s.name}>
              <Row wrap title={s.title} sub={`${s.sub} · от ${l.lo} до ${l.hi}`} value={`${l.v} ${s.unit}`}
                   onClick={() => setEdit(edit?.name === s.name ? null : { name: s.name, text: String(l.v) })} />
              {edit?.name === s.name ? (
                <div className="at-add">
                  <input className="find" inputMode="decimal" aria-label={s.title} maxLength={8} value={edit.text}
                         onChange={(e) => setEdit({ name: s.name, text: e.target.value })} />
                  <Action kind="primary" disabled={busy || v === null || v === l.v}
                          onClick={() => {
                            if (v !== null) void act("set", { name: s.name, value: v }, "Сохранено").then((ok) => { if (ok) setEdit(null); });
                          }}>
                    Сохранить
                  </Action>
                </div>
              ) : null}
            </div>
          );
        })}
      </Card>
    </>
  );
}

function Body({ st, busy, act }: { st: BscCopyReply; busy: boolean; act: Do }) {
  const alive = bcAlive(st), room = bcRoom(st), t = st.total, net = bcNet(t);
  return (
    <>
      <Card pad={false}>
        <Row title="Копирование" wrap value={!alive ? "не отвечает" : st.on ? "покупает" : "покупки выключены"}
             tone={alive && st.on ? "up" : "dn"}
             sub={!alive ? (st.me ? `служба молчит с ${at(st.beat)}: ни покупок, ни продаж` : "на сервере ещё нет ключа кошелька")
               : st.on ? "новые монеты покупаем вслед за кошельками, продаём вслед за ними"
                 : "новых покупок нет; купленное продаём вслед за ними, как обычно"} />
        <Row title="Деньги" wrap value={st.bnb === null ? "—" : `${st.bnb.toFixed(4)} BNB`}
             {...(room === 0 ? { tone: "dn" as const } : {})}
             valueSub={st.bnb !== null && st.bnb_usd !== null ? `≈ ${bcUsd(st.bnb * st.bnb_usd)}` : undefined}
             sub={room === null ? "служба ещё не прочитала остаток" : room === 0 ? "на новую покупку не хватает: ждём его продажи или пополнения"
               : `хватит на покупок: примерно ${room}, запас на комиссию отложен`} />
        <Row title="Наш кошелёк" wrap sub={st.me ? <span className="at-addr">{st.me}</span> : "ключа на сервере нет"} />
        <div className="at-acts">
          <Action kind="primary" disabled={busy || st.on} onClick={() => { void act("start", {}, "Покупки включены"); }}>Старт</Action>
          <Action kind="danger" disabled={busy || !st.on} onClick={() => { void act("stop", {}, "Новых покупок не будет"); }}>Стоп</Action>
        </div>
      </Card>

      <SectionTitle>Итог</SectionTitle>
      <Card pad={false}>
        <Row title="Всего с открытыми" value={bcUsd(net, true)} {...tone(net)} wrap
             sub={`потрачено ${bcUsd(t.cost)} · получено ${bcUsd(t.got)} · за открытые сейчас дадут ${bcUsd(t.mark)}; комиссии учтены`} />
        <Row title="По закрытым" value={bcUsd(t.closed_net, true)} {...tone(t.closed_net)} wrap
             sub={`закрыто ${t.closed}, в плюс ${t.wins} · открыто ${t.live} · пропущено ${t.skipped}`} />
      </Card>

      <Wallets list={st.leaders} busy={busy} act={act} />
      <Deals title="Открытые монеты" rows={st.open} empty="Открытых монет нет" row={(d) => <OpenDeal d={d} />} />
      <Deals title="Закрытые сделки" rows={st.closed} empty="Закрытых сделок ещё нет" row={(d) => (
        <Row wrap title={coin(d)} value={bcUsd(bcNet(d), true)} {...tone(bcNet(d))}
             sub={`${at(d.bought || d.sig)} → ${at(d.closed)} · потрачено ${bcUsd(d.cost)}, получено ${bcUsd(d.got)}`}
             sub2={<><Prices d={d} />{`за ${shortAddr(d.leader)}${d.why ? ` · ${d.why}` : ""}`}</>} />
      )} />
      <Deals title="Пропущенные покупки" rows={st.skipped} empty="Пропущенных покупок нет" row={(d) => (
        <Row wrap title={coin(d)} sub={`${at(d.sig)} · ${d.why}`} sub2={`за ${shortAddr(d.leader)}`} />
      )} />
      <Settings st={st} busy={busy} act={act} />
    </>
  );
}

function Wallet({ n, onWallets }: { n: number; onWallets: (w: number[]) => void }) {
  const { st, fail, lost, load, take } = useBscCopy(n, onWallets);
  const [busy, setBusy] = useState(false);
  const act: Do = async (op, body, done) => {
    setBusy(true);
    const r = await bscCopyDo(n, op, body);
    setBusy(false);
    if (!r?.ok) {
      toast((r && ERRORS[r.error]) ?? "Нет связи с сервером", "err");
      return false;
    }
    take(r);
    toast(done);
    return true;
  };
  const off = fail !== null && fail !== "net" && fail.error === "no_service";
  return (
    <>
      {off ? (
        <Card pad={false}>
          <Row title="Служба на сервере не отвечает" tone="dn" wrap
               sub={"пока она не работает, нет ни покупок, ни продаж. Ещё не поставлена — на сервере: "
                 + `${INSTALL} key${n > 1 ? ` ${n}` : ""}`} />
        </Card>
      ) : null}
      {st ? (
        <>
          {off ? null : <LostRow at={lost} />}
          <Body st={st} busy={busy} act={act} />
        </>
      ) : off ? <Action kind="ghost" onClick={load}>Повторить</Action>
        : fail ? <LoadFailed retry={load} /> : <Skeleton rows={6} />}
    </>
  );
}

/** Свои кошельки: у каждого своя служба, деньги, трейдеры и «Старт». key — чтобы данные одного не показались под именем другого. */
export function BscCopyScreen() {
  const [pick, setN] = useState(1);
  const [list, setList] = useState<number[]>([1]);
  const n = list.includes(pick) ? pick : 1;      // кошелёк убрали с сервера — не застреваем на пустом месте
  const free = bcFree(list);
  const rows = [list.slice(0, 5), list.slice(5)].filter((x) => x.length > 0);      // десять в одну строку не помещаются
  return (
    <Frame title="Копирование BSC" sub="Спот, реальные деньги">
      {list.length > 1 ? rows.map((row) => (
        <Segmented key={row[0]} wrap tight={list.length > 3} value={String(n)} onChange={(x) => setN(Number(x))}
                   options={row.map((x) => ({ id: String(x), label: list.length > 3 ? `№ ${x}` : `Кошелёк ${x}` }))} />
      )) : null}
      <Wallet key={n} n={n} onWallets={setList} />
      {free ? (
        <>
          <SectionTitle>Ещё один свой кошелёк</SectionTitle>
          <Card pad={false}>
            <Row title="Торгует одновременно с этим, на свои деньги" wrap
                 sub={`ключ вводится только на сервере: ${INSTALL} key ${free}`} />
          </Card>
        </>
      ) : null}
    </Frame>
  );
}
