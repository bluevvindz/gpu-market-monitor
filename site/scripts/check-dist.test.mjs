import { test } from 'node:test';
import assert from 'node:assert/strict';
import { textHits, jsonHits, visibleText } from './check-dist.mjs';

test('flags values that did not render', () => {
  for (const t of ['share NaN%', 'revenue $undefinedB', 'Infinity x', 'a [object Object] b', 'value: null', 'up $B on the year', 'share of + % ', 'rose + pts', 'margin - %'])
    assert.ok(textHits(t).length, t);
});
test('leaves real text alone', () => {
  for (const t of ['Hernandez ran for 90 yards', 'Nantes', '93 % of revenue', '87.5 % ▲ +0.9 pp', 'Share of games (%)', 'the null hypothesis', 'up 5 pts', 'Undefined behaviour', 'non-null'])
    assert.deepEqual(textHits(t), [], t);
});
test('JSON: bare NaN and NaN strings', () => {
  assert.ok(jsonHits('{"a": NaN}').length);
  assert.ok(jsonHits('{"a": "NaN%"}').length);
  assert.deepEqual(jsonHits('{"name": "Hernandez", "v": null}'), []);
});
test('skips scripts and svg', () => {
  assert.deepEqual(textHits(visibleText('<p>ok 5%</p><script>var x = undefined</script><svg><text>NaN</text></svg>')), []);
});
