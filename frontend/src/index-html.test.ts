import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

// frontend/index.html is plain HTML/inline-script, not a React
// component, so it can't be exercised through React Testing Library.
// These tests load the raw file content instead and assert on the
// markup/script text directly.
const indexHtml = readFileSync(resolve(__dirname, '../index.html'), 'utf-8');

describe('frontend/index.html', () => {
  it('sets a specific app title instead of the Vite default', () => {
    expect(indexHtml).toContain('<title>Aviara Relay</title>');
    expect(indexHtml).not.toContain('<title>frontend</title>');
  });

  it('runs an inline theme-bootstrap script, before the module script, that sets data-theme from localStorage', () => {
    const scriptIndex = indexHtml.indexOf('setInitialTheme');
    const moduleScriptIndex = indexHtml.indexOf('src="/src/main.tsx"');

    // The bootstrap script must exist and run before the module script
    // tag that loads the React app, so it executes pre-paint and closes
    // the dark-mode flash-of-wrong-theme gap.
    expect(scriptIndex).toBeGreaterThan(-1);
    expect(moduleScriptIndex).toBeGreaterThan(-1);
    expect(scriptIndex).toBeLessThan(moduleScriptIndex);

    // It must not be a module/deferred script — it has to block parsing
    // and run synchronously before first paint.
    const scriptTagStart = indexHtml.lastIndexOf('<script', scriptIndex);
    const scriptTag = indexHtml.slice(scriptTagStart, indexHtml.indexOf('>', scriptTagStart) + 1);
    expect(scriptTag).not.toMatch(/type=["']module["']/);
    expect(scriptTag).not.toMatch(/\bdefer\b/);
    expect(scriptTag).not.toMatch(/\basync\b/);

    // It must read localStorage.getItem('theme') and set data-theme on
    // <html> accordingly, mirroring theme.js's original IIFE exactly.
    expect(indexHtml).toMatch(/localStorage\.getItem\(["']theme["']\)/);
    expect(indexHtml).toMatch(
      /document\.documentElement\.setAttribute\(\s*["']data-theme["']\s*,\s*saved === ["']dark["'] \? ["']dark["'] : ["']light["']\s*\)/,
    );
  });
});
