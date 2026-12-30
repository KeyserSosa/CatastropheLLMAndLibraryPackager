// Run with node --test tests/compose-panel.mjs; no browser or server required.
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {test} from 'node:test';
import assert from 'node:assert/strict';

const html = readFileSync(new URL('../panel/compose.html', import.meta.url), 'utf8');
const script = html.split('<script>')[1].split('</script>')[0];

class Element {
  children = [];
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
}

async function finishDownload() {
  const elements = Object.fromEntries(Array.from(html.matchAll(/id="([^"]+)"/g), m => [m[1], new Element()]));
  const boxes = () => elements.collections.children.map(label => label.children[0]);
  const lines = ['!! book_: not found', ...Array(20).fill('OK other')];
  const responses = {
    '/api/library': {items: [{id:'book', selected:true}, {id:'other', selected:false}]},
    '/api/status': {models:[]}, '/api/jobs': [{key:'library', id:'abc'}],
    '/api/jobs/abc': {title:'Download', status:'running', lines}
  };
  const page = {
    document: {getElementById: id => elements[id], createElement: () => new Element(),
      querySelectorAll: selector => {
        assert.equal(selector, '#collections :checked');
        return boxes().filter(box => box.checked);
      }},
    fetch: async path => ({ok:true, json:async () => responses[path]}),
    Option: Element, setTimeout() {}
  };
  runInNewContext(script, page);
  await new Promise(resolve => setImmediate(resolve));
  boxes()[0].checked = false;
  boxes()[1].checked = true;
  responses['/api/jobs/abc'].status = 'failed';
  await page.jobsLoop();
  return {elements, boxes:boxes(), lines};
}

test('job completion preserves both unsaved checkbox changes', async () => {
  const {boxes} = await finishDownload();
  assert.deepEqual(boxes.map(box => box.checked), [false, true]);
});

test('early collection failures stay in the summary and complete log', async () => {
  const {elements, lines} = await finishDownload();
  assert.equal(elements.progress.textContent, lines.join('\n'));
  assert.match(elements.job.textContent, /book_/);
  assert.match(elements.job.textContent, /retry/i);
});
