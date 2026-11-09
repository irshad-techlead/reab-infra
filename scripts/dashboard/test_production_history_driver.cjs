const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const os=require('node:os');
const path=require('node:path');
const {spawnSync}=require('node:child_process');
function run(mode,extra={}){
 const root=fs.mkdtempSync(path.join(os.tmpdir(),'dashboard-history-driver-'));
 try{
  const app=path.join(root,'app'),mount=path.join(root,'mounted');
  for(const p of [app+'/node_modules/mysql2',app+'/dist/creator-dashboard',mount])fs.mkdirSync(p,{recursive:true});
  fs.copyFileSync(path.join(__dirname,'import-production-history.cjs'),mount+'/import.cjs');
  fs.writeFileSync(mount+'/ca.pem','owned-public-ca-fixture');
  fs.writeFileSync(app+'/node_modules/mysql2/promise.js',`let page=0;exports.createConnection=async options=>{
   if(options.host!=='production.c78qaw6caikt.eu-west-1.rds.amazonaws.com'||options.user!=='dashboard_production_history'||!options.ssl.rejectUnauthorized||!options.ssl.verifyIdentity)throw Error('TLS_SCOPE_INVALID');
   return{end:async()=>{},query:async(sql,params)=>{
    if(process.env.FIXTURE_MODE==='source-failure')throw Object.assign(Error('password=owned-fixture-secret'),{code:'ER_ACCESS_DENIED_ERROR'});
    if(!sql.startsWith('SET STATEMENT max_statement_time=0.5 FOR SELECT'))throw Error('UNBOUNDED_SOURCE_QUERY');
    return[page++===0?[{owner_id:7},{owner_id:9}]:[]];}};};`);
  fs.writeFileSync(app+'/dist/creator-dashboard/retained-history-migration.main.js',`
   if(process.argv[2]!=='--owners=7,9'||process.argv[3]!=='--run')process.exit(2);
   const bad=process.env.FIXTURE_MODE==='partial-page';
   console.log(JSON.stringify({admitted:2,complete:bad?1:2,failed:bad?1:0,elapsed_ms:1,max_rss_kib:1}));
   if(bad)process.exitCode=1;`);
  return spawnSync(process.execPath,[mount+'/import.cjs'],{cwd:app,encoding:'utf8',timeout:10000,env:{...process.env,
   ANALYTICS_ENVIRONMENT:'production',DASHBOARD_PRODUCTION_HISTORY_MIGRATION_ENABLED:'true',
   DB_HOST:'production.c78qaw6caikt.eu-west-1.rds.amazonaws.com',DB_USERNAME:'dashboard_production_history',
   DB_PASSWORD:'owned-fixture-secret',DASHBOARD_HISTORY_SOURCE_CA_FILE:mount+'/ca.pem',FIXTURE_MODE:mode,...extra}});
 }finally{fs.rmSync(root,{recursive:true,force:true});}
}
test('an externally mounted driver uses app dependencies and completes committed pages',()=>{
 const r=run('success');assert.equal(r.status,0,r.stderr);
 const rows=r.stdout.trim().split('\n').map(JSON.parse);
 assert.equal(rows.at(-1).history_import_complete,true);
 assert.equal(rows.at(-1).creators_this_run,2);assert.equal(rows.at(-1).after_owner,9);
});
test('a partial page fails without publishing an advanced page checkpoint',()=>{
 const r=run('partial-page');assert.equal(r.status,1);assert.match(r.stderr,/HISTORY_PAGE_INCOMPLETE/);
 assert.doesNotMatch(r.stdout,/after_owner|history_import_complete/);
});
test('source errors expose only a safe code',()=>{
 const r=run('source-failure');assert.equal(r.status,1);assert.match(r.stderr,/ER_ACCESS_DENIED_ERROR/);
 assert.doesNotMatch(r.stdout+r.stderr,/owned-fixture-secret|password=/);
});
test('wrong environment and invalid resume checkpoints cannot start an import',()=>{
 for(const env of [{ANALYTICS_ENVIRONMENT:'staging'},{HISTORY_AFTER_OWNER:'-1'}]){
  const r=run('success',env);assert.equal(r.status,1);assert.doesNotMatch(r.stdout,/history_import_complete/);
 }
});
