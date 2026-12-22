import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import * as esbuild from 'esbuild';

const here = dirname(fileURLToPath(import.meta.url));
const outHtml = resolve(here, '..', 'plugin', 'ui', 'app.html');

const result = await esbuild.build({
  entryPoints: [resolve(here, 'app.ts')],
  bundle: true,
  format: 'iife',
  minify: true,
  write: false,
});

const js = result.outputFiles[0].text.replaceAll('</script>', '<\\/script>');
const template = readFileSync(resolve(here, 'template.html'), 'utf8');
const html = template.replace('<!-- INLINE_BUNDLE -->', () => `<script>${js}</script>`);

mkdirSync(dirname(outHtml), { recursive: true });
writeFileSync(outHtml, html, 'utf8');
console.log(`Built ${outHtml} (${html.length} bytes)`);
