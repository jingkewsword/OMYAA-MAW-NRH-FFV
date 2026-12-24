// Only read the known baseline from Git. Use the working tree for the candidate.
// Loading and compilation are outside the timed section. Run from the repo root.
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';

export function editorModule(path, baseline) {
  const name = 'web/editor/' + path;
  const source = baseline
    ? execFileSync('git', ['show', baseline + ':' + name], { encoding: 'utf8' })
    : readFileSync(name, 'utf8');
  return source.replace(/^import .*$/gm, '');
}
