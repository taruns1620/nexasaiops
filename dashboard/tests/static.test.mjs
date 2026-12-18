import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
function files(dir) { return readdirSync(dir, { withFileTypes: true }).flatMap(entry => entry.isDirectory() ? files(join(dir, entry.name)) : [join(dir, entry.name)]); }

test('frontend contains no API routes, demo fixtures, local history, model APIs or embedded credentials', () => {
  const paths = files('src');
  assert.equal(paths.some(path => /[\\/]api[\\/]/.test(path)), false, 'remove server API routes from static app');
  const source = paths.filter(p => /\.(tsx?|css)$/.test(p)).map(path => readFileSync(path, 'utf8')).join('\n');
  assert.doesNotMatch(source, /localStorage|starterConversations|starterLeads|simulateIncoming|buildDemoReply|sendHumanMessage|generativelanguage|GEMINI_API_KEY|AIza[\w-]{20,}/);
  assert.match(readFileSync('next.config.ts', 'utf8'), /output:\s*["']export["']/);
  assert.doesNotMatch(readFileSync('src/app/layout.tsx', 'utf8'), /Create Next App|next\/font\/google/);
});

test('dashboard preserves dark violet identity, keyboard focus and mobile navigation', () => {
  const css = readFileSync('src/app/globals.css', 'utf8');
  assert.match(css, /#090b12/);
  assert.match(css, /\.sidebar/);
  assert.match(css, /:focus-visible/);
  assert.match(css, /@media\s*\(max-width/);
});
