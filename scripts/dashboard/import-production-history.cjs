// Bounded production-only operator Job. Credentials and actor-level facts never
// reach logs. A failed page is replayable; each creator commits atomically.
const {spawnSync}=require('node:child_process');
const {readFileSync}=require('node:fs');
// The operator mounts this driver outside the application tree. Resolve the
// existing application dependency from its image working directory.
const mysql=require(require.resolve('mysql2/promise',{paths:[process.cwd()]}));
async function main(){
 if(process.env.ANALYTICS_ENVIRONMENT!=='production'||process.env.DASHBOARD_PRODUCTION_HISTORY_MIGRATION_ENABLED!=='true'||process.env.DB_HOST!=='production.c78qaw6caikt.eu-west-1.rds.amazonaws.com'||process.env.DB_USERNAME!=='dashboard_production_history')throw Error('HISTORY_SCOPE_INVALID');
 const db=await mysql.createConnection({host:process.env.DB_HOST,port:3306,database:'flightcontrol',user:process.env.DB_USERNAME,password:process.env.DB_PASSWORD,connectTimeout:5000,ssl:{ca:readFileSync(process.env.DASHBOARD_HISTORY_SOURCE_CA_FILE,'utf8'),rejectUnauthorized:true,verifyIdentity:true}});
 let after=Number(process.env.HISTORY_AFTER_OWNER||0),complete=0;
 if(!Number.isSafeInteger(after)||after<0)throw Error('HISTORY_PAGE_INVALID');
 try{
  for(;;){
   const [rows]=await db.query(`SET STATEMENT max_statement_time=0.5 FOR SELECT owner_id FROM (
     (SELECT b.user_id AS owner_id FROM byte_videos b JOIN users u ON u.user_id=b.user_id WHERE b.user_id>? AND u.is_active=0 AND u.is_deleted='0' GROUP BY b.user_id ORDER BY b.user_id LIMIT 20)
     UNION (SELECT a.article_author AS owner_id FROM read_articles a JOIN users u ON u.user_id=a.article_author WHERE a.article_author>? AND u.is_active=0 AND u.is_deleted='0' GROUP BY a.article_author ORDER BY a.article_author LIMIT 20)
     UNION (SELECT c.course_author AS owner_id FROM courses c JOIN users u ON u.user_id=c.course_author WHERE c.course_author>? AND u.is_active=0 AND u.is_deleted='0' GROUP BY c.course_author ORDER BY c.course_author LIMIT 20)
    ) candidates ORDER BY owner_id LIMIT 20`,[after,after,after]);
   if(!rows.length){console.log(JSON.stringify({environment:'production',history_import_complete:true,creators_this_run:complete,after_owner:after}));break;}
   const owners=rows.map(r=>Number(r.owner_id));
   if(owners.some(id=>!Number.isSafeInteger(id)||id<=after))throw Error('HISTORY_PAGE_INVALID');
   const child=spawnSync(process.execPath,['dist/creator-dashboard/retained-history-migration.main.js','--owners='+owners.join(','),'--run'],{env:process.env,encoding:'utf8',timeout:900000,maxBuffer:1024*1024});
   const records=(child.stdout||'').trim().split('\n').filter(Boolean).map(line=>JSON.parse(line));
   for(const row of records)if(row.status==='import_incomplete')console.log(JSON.stringify({owner:row.owner,status:row.status,code:/^[A-Z_]{3,64}$/.test(row.code)?row.code:'HISTORY_IMPORT_FAILED'}));
   const result=records.findLast(row=>Object.hasOwn(row,'admitted'));
   if(child.error||child.status!==0||!result||result.admitted!==owners.length||result.complete!==owners.length||result.failed!==0)throw Error('HISTORY_PAGE_INCOMPLETE');
   after=Math.max(...owners);complete+=owners.length;
   console.log(JSON.stringify({environment:'production',after_owner:after,creators_this_run:complete,page_ms:result.elapsed_ms,max_rss_kib:result.max_rss_kib}));
   await new Promise(resolve=>setTimeout(resolve,250));
  }
 }finally{await db.end();}
}
main().catch(e=>{console.error(JSON.stringify({error_code:/^[A-Z][A-Z_]{2,63}$/.test(e.code||'')?e.code:/^HISTORY_[A-Z_]+$/.test(e.message||'')?e.message:'HISTORY_IMPORT_UNAVAILABLE'}));process.exitCode=1;});
