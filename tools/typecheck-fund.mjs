/*
 * Перекосы фандинга — в самом строгом режиме TypeScript: npm run typecheck:fund.
 *
 * Флаги строже общих (exactOptionalPropertyTypes, noImplicitOverride,
 * noPropertyAccessFromIndexSignature, noImplicitReturns). Остальное
 * приложение под них ещё не переведено, поэтому смотрим только файлы модуля:
 * любая ошибка в них — провал.
 */
import { spawnSync } from "node:child_process";

const MODULE = [
  "src/lib/fund.ts", "src/screens/FundingScreen.tsx",
  "tests/fund.test.ts", "tests/fund.props.test.ts", "tests/e2e/fund.e2e.test.ts",
];
const FLAGS = ["--exactOptionalPropertyTypes", "--noImplicitOverride", "--noPropertyAccessFromIndexSignature", "--noImplicitReturns"];

let bad = [];
for (const project of ["tsconfig.json", "tsconfig.tests.json"]) {
  const r = spawnSync("npx", ["tsc", "--noEmit", "-p", project, ...FLAGS], { encoding: "utf8" });
  bad = bad.concat(r.stdout.split("\n").filter((l) => MODULE.some((f) => l.startsWith(f))));
}
if (bad.length) {
  console.error(bad.join("\n"));
  process.exit(1);
}
console.log(`Перекосы фандинга: строгий TypeScript — без ошибок (${MODULE.length} файлов)`);
