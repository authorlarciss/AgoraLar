// Проверка без сети: обязательные маркеры контракта и API-базы на месте.
import { readFile } from 'node:fs/promises';

const app = await readFile('static/app.js', 'utf8');
const html = await readFile('index.html', 'utf8');

const required = [
  ['/api/v1', app],
  ['AGORALAR_API_BASE', app],
  ['artifactRawUrl', app],
  ['/static/app.js', html],
  ['/static/style.css', html],
];
for (const [marker, text] of required) {
  if (!text.includes(marker)) {
    console.error(`ui: нет маркера ${marker}`);
    process.exit(1);
  }
}
console.log('ui: проверки пройдены');
