/*
 * Копирование спота на BSC — в самом строгом режиме TypeScript: npm run typecheck:bsccopy.
 * Те же флаги, что у карточки халвинга (tools/typecheck-halving.mjs):
 * exactOptionalPropertyTypes, noImplicitOverride,
 * noPropertyAccessFromIndexSignature, noImplicitReturns — только файлы модуля.
 */
import { spawnSync } from "node:child_process";

const MODULE = [
  "src/lib/bsccopy.ts", "src/screens/BscCopyScreen.tsx", "tests/bsccopy.test.ts", "tests/bsccopy.props.test.ts", "tests/e2e/bsccopy.e2e.test.ts",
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
console.log(`копирование BSC: строгий TypeScript — без ошибок (${MODULE.length} файлов)`);
