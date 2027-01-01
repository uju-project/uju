import type { Plugin } from "vite";

export function licenseNotice(options: { pyproject: string; extra?: string[] }): Plugin;
