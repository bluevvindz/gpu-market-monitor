// Pins the copy lint both ways: the tells it must catch, and analyst phrasing it must leave alone.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { lint, visibleText } from './copy-lint.mjs';

const rules = (s) => lint(s).map((h) => h.rule);

test('catches the tells', () => {
  for (const [text, rule] of [
    ['Memory prices rose — sharply — in 2026.', 'em-dash'],
    ['Let us delve into the data.', 'banned-word'],
    ['The GPU landscape is shifting.', 'banned-word'],
    ['This is a crucial signal.', 'banned-word'],
    ['Notably, Micron outearned NVIDIA.', 'banned-word'],
    ['This underscores the shortage.', 'banned-word'],
    ["In today's market, memory is scarce.", 'throat-clearing'],
    ["It's worth noting that guidance beat.", 'throat-clearing'],
    ["It's not a demand story, it's a supply story.", 'not-x-but-y'],
    ["This isn't about gaming. It's about memory.", 'not-x-but-y'],
    ['Not just prices, but volumes too.', 'not-x-but-y'],
    ['The gap may potentially close.', 'hedge-stack'],
  ]) assert.ok(rules(text).includes(rule), `${rule} missed: ${text}`);
});

test('leaves analyst phrasing alone', () => {
  for (const text of [
    'The result is robust to dropping any one quarter, and significant at p = 0.011.',
    'Prices ranged 5–23 cards, Q3 2013 to Q2 2015.',
    'Read this as one signal, not a verdict.',
    'It is context for the level, not a quarter-to-quarter predictor.',
    'A correlation is not proof of cause.',
    'Few buyers is a demand-side lever, not a supply limit.',
    'Guidance may be conservative; the gap could close.',
    'The comprehensive list of filings is in the CSV.',
    'Memory prices remain elevated, and operating leverage lifted the margin.',
  ]) assert.deepEqual(rules(text), [], text);
});

test('skips quoted source text and empty table cells', () => {
  const html = '<p>Our text.</p><blockquote>A crucial — quote</blockquote><a data-verbatim href="#">Unlocking the landscape</a><table><tr><td>—</td></tr></table><span class="v"> — </span>';
  assert.deepEqual(lint(visibleText(html)), []);
  assert.ok(rules(visibleText('<p>A crucial point</p>')).includes('banned-word'));
});
