"use strict";
// Runs every tests/js/*.test.js. Lists files explicitly so it works on Node 20/22 and Windows shells.
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const files = fs.readdirSync(__dirname).filter((f) => f.endsWith(".test.js")).sort().map((f) => path.join(__dirname, f));
if (!files.length) {
  console.error("no tests/js/*.test.js files found");
  process.exit(1);
}
const r = spawnSync(process.execPath, ["--test", ...files], { stdio: "inherit" });
process.exit(r.status === null ? 1 : r.status);
