// Copies the drawn objects of the visual-explanation skill into the application.
//
//   node scripts/export_scene_objects.mjs <folder of the skill>
//
// The skill (Networkdog/csa, .github/skills/visual-explanation) is where the objects are designed.
// The application cannot run its kit, which needs Node, so the objects are stored as SVG templates
// with open colors: {f:400,600,90} is a gradient of the object's own hue, {i:300} a fixed gray.
// Run this again after the skill has improved its objects and look at the previews.
import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const GLYPH_NAMES = [
  'ask', 'bell', 'bolt', 'book', 'building', 'calendar', 'cert', 'chart', 'chat', 'check', 'checklist',
  'chip', 'clock', 'cloud', 'code', 'coin', 'cross', 'db', 'disk', 'doc', 'flask', 'folder', 'funnel',
  'gauge', 'gear', 'globe', 'idcard', 'key', 'laptop', 'lens', 'link', 'lock', 'mail', 'package',
  'person', 'plug', 'rack', 'robot', 'router', 'shield', 'spark', 'sync', 'table', 'threat', 'trash',
  'warning', 'window', 'wrench',
];

const skill = process.argv[2];
if (!skill) {
  console.error('usage: node scripts/export_scene_objects.mjs <folder of the visual-explanation skill>');
  process.exit(2);
}
const kit = resolve(skill, 'scripts', 'scenekit.mjs');
const { GLYPHS, MARKS } = await import(pathToFileURL(kit).href);

const gradient = (stops, angle = 90) => {
  const list = stops.map((stop, index) => (
    Array.isArray(stop) ? stop : [index / (stops.length - 1), stop]
  ));
  return `{lin:${angle};${list.map(([at, tone, alpha = 1]) => `${at} ${tone} ${alpha}`).join(';')}}`;
};
const open = {
  f: (from, to, angle = 90) => `{f:${from},${to},${angle}}`,
  fi: (from, to, angle = 90) => `{fi:${from},${to},${angle}}`,
  c: shade => `{c:${shade}}`,
  i: shade => `{i:${shade}}`,
  k: shade => `~.${shade}`,
  paper: '{paper}',
  ball: '{ball}',
  s: { lin: gradient },
};

// [floor, center, half width of the shadow] of the objects that stand on the ground.
const table = readFileSync(kit, 'utf8').match(/const FOOT = (\{[^;]+\});/);
const feet = Function(`return ${table[1]}`)();

const glyphs = Object.fromEntries(GLYPH_NAMES.map(name => {
  if (!GLYPHS[name]) throw new Error(`the skill has no object named ${name}`);
  return [name, { svg: GLYPHS[name](open), ...(feet[name] ? { foot: feet[name] } : {}) }];
}));
const marks = Object.fromEntries(Object.entries(MARKS).map(([name, drawing]) => {
  const [line, solid = ''] = [drawing].flat();
  return [name, [line, solid]];
}));

const target = join(dirname(fileURLToPath(import.meta.url)), '..', 'src', 'illustration', 'assets', 'objects.json');
writeFileSync(target, `${JSON.stringify({ glyphs, marks }, null, 1)}\n`);
console.log(`${target}: ${GLYPH_NAMES.length} objects, ${Object.keys(marks).length} marks`);
