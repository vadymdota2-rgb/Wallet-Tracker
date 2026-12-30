/**
 * Подписи источников макро-глобуса — так, как просят их условия (ревизия
 * прав 31.12.2026): ОЭСР и Всемирный банк — CC BY 4.0 (имя, ссылка на
 * лицензию, отметка об изменениях — «наш расчёт» в mg_src); Евростат — код
 * набора и дата получения, отметка о пересчёте и что он за расчёт не
 * отвечает; МОТ (ILOSTAT) — CC BY 4.0, без логотипа; Natural Earth —
 * общественное достояние. Ссылки — только эти,
 * открываются браузером Telegram (openExternal), приложение остаётся
 * открытым. Ничего не загружается само.
 */
import { Fragment } from "react";
import { openExternal } from "../lib/telegram";

export const SOURCE_LINKS: readonly (readonly [string, string])[] = [
  ["OECD Data Explorer", "https://data-explorer.oecd.org/"],
  ["Eurostat", "https://ec.europa.eu/eurostat/web/main/data/database"],
  ["The World Bank: Global Economic Monitor", "https://datacatalog.worldbank.org/search/dataset/0037798"],
  ["ILOSTAT (ILO)", "https://ilostat.ilo.org/"],
  ["CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/"],
  ["Natural Earth", "https://www.naturalearthdata.com/"],
];

export function MacroSources() {
  return (
    <p className="lq-src mg-links">
      {SOURCE_LINKS.map(([name, url], i) => (
        <Fragment key={url}>
          {i ? " · " : ""}
          <a href={url} rel="noopener noreferrer" onClick={(e) => { e.preventDefault(); openExternal(url); }}>{name}</a>
        </Fragment>
      ))}
    </p>
  );
}
