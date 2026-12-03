import { copyFile, mkdir } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const source = resolve(root, "node_modules/htmx.org/dist/htmx.min.js");
const destination = resolve(root, "static/vendor/htmx.min.js");

await mkdir(dirname(destination), { recursive: true });
await copyFile(source, destination);
