#!/usr/bin/env node
// Stdio bridge to the hosted Bulko MCP server (https://bulko.io/mcp) for clients that only run local servers.
// Set BULKO_API_KEY to your Bulko API key (Dashboard, API keys).
import { spawn } from "node:child_process";
import { createRequire } from "node:module";
import path from "node:path";

const require = createRequire(import.meta.url);
const url = process.env.BULKO_MCP_URL || "https://bulko.io/mcp";
const args = [url, "--transport", "http-only"];
if (process.env.BULKO_API_KEY) args.push("--header", `Authorization: Bearer ${process.env.BULKO_API_KEY}`);

const pkgDir = path.dirname(require.resolve("mcp-remote/package.json"));
const bin = require("mcp-remote/package.json").bin;
const entry = path.join(pkgDir, typeof bin === "string" ? bin : bin["mcp-remote"]);
const child = spawn(process.execPath, [entry, ...args], { stdio: "inherit" });
child.on("exit", (code) => process.exit(code ?? 0));
