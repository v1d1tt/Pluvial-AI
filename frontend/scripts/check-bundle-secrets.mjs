// Fails if any key value appears in the built browser bundle (.next/static).
//
// Key values come from two places: the environment the build ran in (CI sets
// canary values for LLM_API_KEY and MIREYE_API_KEY_1 before `npm run build`)
// and ../backend/.env when it exists (the owner's real keys on the Mac).
// The script never prints a value, only the variable name and the file.
import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";

const KEY_NAME = /(KEY|TOKEN|SECRET|PASSWORD)/;
const STATIC_DIR = ".next/static";

function envFileValues(path) {
  if (!existsSync(path)) return [];
  return readFileSync(path, "utf8")
    .split("\n")
    .map((line) => line.match(/^\s*([A-Z0-9_]+)\s*=\s*(.*)\s*$/))
    .filter(Boolean)
    .map(([, name, value]) => [name, value.replace(/^["']|["']$/g, "")]);
}

const secrets = [
  ...Object.entries(process.env),
  ...envFileValues("../backend/.env"),
].filter(([name, value]) => KEY_NAME.test(name) && value && value.length >= 12);

if (!existsSync(STATIC_DIR)) {
  console.error(`no ${STATIC_DIR}: run npm run build first`);
  process.exit(2);
}

function* files(dir) {
  for (const entry of readdirSync(dir)) {
    const path = join(dir, entry);
    if (statSync(path).isDirectory()) yield* files(path);
    else yield path;
  }
}

let leaks = 0;
let scanned = 0;
for (const file of files(STATIC_DIR)) {
  const text = readFileSync(file, "utf8");
  scanned += 1;
  for (const [name, value] of secrets) {
    if (text.includes(value)) {
      console.error(`LEAK: the value of ${name} is in ${file}`);
      leaks += 1;
    }
  }
}

if (secrets.length === 0) {
  console.error("no key values to check: set a canary (for example LLM_API_KEY) before the build");
  process.exit(2);
}
console.log(`checked ${secrets.length} key value(s) against ${scanned} bundle file(s): ${leaks} leak(s)`);
process.exit(leaks ? 1 : 0);
