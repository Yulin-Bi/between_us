// Pair with the read-only DB inventory JSON. Never generate DROP statements.
import { readFileSync, readdirSync, existsSync } from 'node:fs';
import { join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(fileURLToPath(new URL('..', import.meta.url)));
function* walk(dir) {
  if (!existsSync(dir)) return;
  for (const entry of readdirSync(dir,{withFileTypes:true})) {
    const path = join(dir,entry.name);
    if (entry.isDirectory() && !/^(tests?|__tests__|__pycache__|node_modules|build|dist)$/.test(entry.name)) yield* walk(path);
    if (!entry.isFile() || /\.(test|spec)\.|^test[_-]|^table-inventory\./i.test(entry.name)) continue;
    if (!/\.(ts|tsx|mjs|js|java|kt|py|sql|sh|ps1)$/i.test(entry.name)) continue;
    yield {path:relative(root,path).split('\\').join('/'),body:readFileSync(path,'utf8')};
  }
}
function classifyTable(table, sourceFiles) {
  const name = table.name;
  // Include REST endpoints, SDK table names, export lists, worker SQL and maintenance scripts.
  // References in tests or historical migrations don't by themselves count as runtime use.
  const escaped = name.replace(/[.*+?^$()|[\]\\{}]/g, '\\$&');
  const token = new RegExp('(?:^|[^a-zA-Z0-9_])' + escaped + '(?:$|[^a-zA-Z0-9_])', 'i');
  const refs = sourceFiles.filter(file => token.test(file.body)).map(file => file.path).sort();
  const anchors = ['function_refs','bound_functions','inbound_fk','views','external_policies','publications'];
  const dependencies = anchors.filter(k => table[k]?.length > 0);
  const writes = ['inserted','updated','deleted'].reduce((sum,k) => sum + (table[k] || 0), 0);
  const scans = (table.seq_scan || 0) + (table.idx_scan || 0);
  let state;
  if (refs.length || dependencies.length) state = 'referenced';
  else if (writes || scans) state = 'activity-needs-attribution';
  else if (['approx_rows','inserted','updated','deleted','seq_scan',...anchors].some(k => table[k] == null)) state = 'unknown';
  else if (table.approx_rows || table.triggers?.length || table.outbound_fk?.length || table.access_roles?.length) state = 'review-retention-and-callers';
  else state = 'inspect-for-retirement';
  return {name: table.ns+'.'+table.name, state, refs, dependencies, scans, writes};
}
const inventory = JSON.parse(readFileSync(0,'utf8').replace(/^\uFEFF/,''));
if (!Array.isArray(inventory?.tables) || !inventory.tables.length) throw new Error('Missing table inventory');
const files = ['src','agent-server/app','agent-server/scripts','android/app/src/main/java','supabase/functions','infra/supabase-selfhost/scripts','scripts'].flatMap(d=> Array.from(walk(join(root,d))));
const status = inventory.tables.map(row=>classifyTable(row,files));
console.log(JSON.stringify({stats_reset:inventory.stats_reset, collected_at: inventory.collected_at, files:files.length, tables:status},null,2));
