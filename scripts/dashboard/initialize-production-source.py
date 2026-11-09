"""Inspect by default; provision only the two production TLS source identities.

Core administration credentials stay inside the existing production API pod.
No application row, database setting, RDS exposure or existing password is changed.
"""
import argparse
import importlib.util
import json
import logging
import secrets
from pathlib import Path
import subprocess
from urllib.parse import quote
import boto3

logging.disable(logging.CRITICAL)
ROOT = Path(__file__).resolve().parents[2]
CONTEXT = "arn:aws:eks:eu-west-1:851725225123:cluster/reab"
HOST = "production.c78qaw6caikt.eu-west-1.rds.amazonaws.com"
spec = importlib.util.spec_from_file_location("secret_initializer", Path(__file__).with_name("initialize-secrets.py"))
publisher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publisher)
JS = r'''
const mysql=require('mysql2/promise');let data='';
process.stdin.on('data',c=>data+=c);process.stdin.on('end',async()=>{
 let admin,runtime;
 try {
  const p=JSON.parse(data), policy=expectedSourcePolicy(p.role);
  if(!['inspect','apply'].includes(p.mode)||process.env.DB_DATABASE!=='flightcontrol'||!/^[A-Za-z0-9_-]{32,}$/.test(p.password))throw Error('SOURCE_SCOPE_INVALID');
  const username=p.role==='relay'?'dashboard_production_outbox':p.role==='progress-cutover'?'dashboard_progress_cutover':'dashboard_production_history';
  const ssl={ca:p.ca,rejectUnauthorized:true,verifyIdentity:true};
  const target={host:'production.c78qaw6caikt.eu-west-1.rds.amazonaws.com',port:3306,database:'flightcontrol',ssl,connectTimeout:5000};
  admin=await mysql.createConnection({...target,user:process.env.DB_USERNAME,password:process.env.DB_PASSWORD});
  await admin.query('SET SESSION lock_wait_timeout=2');
  const [users]=await admin.query('SELECT Host AS host,ssl_type FROM mysql.user WHERE User=?',[username]);
  if(users.length>1||(users.length&&users[0].host!=='%'))throw Error('SOURCE_IDENTITY_HOST_INVALID');
  if(p.mode==='inspect'){console.log(JSON.stringify({environment:'production',role:p.role,identity_exists:users.length===1,read_only:true}));return;}
  if(!users.length)await admin.query("CREATE USER ?@'%' IDENTIFIED BY ? REQUIRE SSL",[username,p.password]);
  else if(!users[0].ssl_type)throw Error('SOURCE_IDENTITY_TLS_REQUIRED');
  // Authentication comes before grants, including an interrupted first setup.
  // Authenticate before granting access; a new USAGE-only user cannot select
  // flightcontrol as its default database until those scoped grants exist.
  const {database: sourceDatabase,...authenticationTarget}=target;
  runtime=await mysql.createConnection({...authenticationTarget,user:username,password:p.password});
  const [[tls]]=await runtime.query("SHOW STATUS LIKE 'Ssl_cipher'");if(!tls.Value)throw Error('SOURCE_TLS_REQUIRED');
  const grantee=`'${username}'@'%'`;
  async function inspect(){
   const [global]=await admin.query('SELECT PRIVILEGE_TYPE AS permission,IS_GRANTABLE AS grantable FROM information_schema.USER_PRIVILEGES WHERE GRANTEE=?',[grantee]);
   const [schemas]=await admin.query('SELECT * FROM information_schema.SCHEMA_PRIVILEGES WHERE GRANTEE=?',[grantee]);
   const [tables]=await admin.query('SELECT TABLE_SCHEMA AS schema_name,TABLE_NAME AS table_name,PRIVILEGE_TYPE AS permission,IS_GRANTABLE AS grantable FROM information_schema.TABLE_PRIVILEGES WHERE GRANTEE=?',[grantee]);
   const [columns]=await admin.query('SELECT TABLE_SCHEMA AS schema_name,TABLE_NAME AS table_name,COLUMN_NAME AS column_name,PRIVILEGE_TYPE AS permission,IS_GRANTABLE AS grantable FROM information_schema.COLUMN_PRIVILEGES WHERE GRANTEE=?',[grantee]);
   const [rows]=await admin.query("SHOW GRANTS FOR ?@'%'",[username]);
   return {global,schemas,tables,columns,grants:rows.map(r=>String(Object.values(r)[0]))};
  }
  validateSourcePrivileges(policy,await inspect());
  for(const [table,actions]of Object.entries(policy.tables))
   await admin.query(`GRANT ${actions.join(',')} ON ??.?? TO ?@'%'`,['flightcontrol',table,username]);
  for(const [table,actions]of Object.entries(policy.columns))for(const [action,columns]of Object.entries(actions))
   await admin.query(`GRANT ${action} (${columns.map(c=>'`'+c+'`').join(',')}) ON ??.?? TO ?@'%'`,['flightcontrol',table,username]);
  validateSourcePrivileges(policy,await inspect(),true);
  await runtime.changeUser({database:sourceDatabase});
  await runtime.query(p.role==='relay'?'SELECT COUNT(*) AS n FROM analytics_domain_outbox WHERE 1=0':p.role==='progress-cutover'?'SELECT mode FROM byte_progress_authority LIMIT 0':'SELECT user_id FROM users LIMIT 0');
  if(p.role==='progress-cutover')for(const sql of ['SELECT password FROM users LIMIT 0','UPDATE byte_watched SET bonus_booked=0 WHERE 1=0']){
   let denied=false;try{await runtime.query(sql);}catch(e){denied=['ER_TABLEACCESS_DENIED_ERROR','ER_COLUMNACCESS_DENIED_ERROR'].includes(e.code);}if(!denied)throw Error('SOURCE_DENY_PROBE_FAILED');
  }
  console.log(JSON.stringify({environment:'production',role:p.role,sql_identity_ready:true,verified_tls:true}));
 }catch(e){console.error(JSON.stringify({error_code:['ER_ACCESS_DENIED_ERROR','ENOTFOUND','EAI_AGAIN','ETIMEDOUT','ER_TABLEACCESS_DENIED_ERROR','ER_COLUMNACCESS_DENIED_ERROR'].includes(e.code)?e.code:'PRODUCTION_SOURCE_SETUP_FAILED'}));process.exitCode=1;}
 finally{for(const client of [runtime,admin])if(client)try{await client.end();}catch{}}
});
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--progress-only", action="store_true", help="Prepare only the dedicated progress cutover identity; never changes authority")
    args = parser.parse_args()
    credentials = json.loads(subprocess.check_output(["aws", "configure", "export-credentials", "--format", "process"]))
    session = boto3.Session(aws_access_key_id=credentials["AccessKeyId"], aws_secret_access_key=credentials["SecretAccessKey"],
                           aws_session_token=credentials.get("SessionToken"), region_name="eu-west-1")
    if session.client("sts").get_caller_identity()["Account"] != "851725225123":
        raise RuntimeError("Wrong AWS account")
    store = session.client("secretsmanager")
    script = Path(__file__).with_name("production-source-policy.cjs").read_text() + "\n" + JS
    ca = (ROOT / "manifests/analytics-pilot/base/config/rds-ca.pem").read_text()
    for role in (["progress-cutover"] if args.progress_only else ["relay", "history"]):
        key = "production/dashboard/api" if role == "progress-cutover" else f"production/dashboard/{role}"
        original = store.get_secret_value(SecretId=key)
        values = json.loads(original["SecretString"])
        if role == "progress-cutover":
            password = values.setdefault("DASHBOARD_PROGRESS_CORE_PASSWORD", secrets.token_urlsafe(48))
            # Persist before SQL creation so interrupted setup resumes with the
            # identical credential. Existing fields and credentials are preserved.
            if args.execute:
                publisher.publish_version(store, key, values, original["VersionId"])
        else:
            password = values["ANALYTICS_OUTBOX_DB_PASSWORD" if role == "relay" else "DB_PASSWORD"]
        result = subprocess.run(["kubectl", "--context", CONTEXT, "-n", "production", "exec", "-i", "deployment/backend", "-c", "backend", "--", "node", "-e", script],
                                input=json.dumps({"role": role, "mode": "apply" if args.execute else "inspect", "password": password, "ca": ca}),
                                text=True, capture_output=True, timeout=60)
        if result.returncode:
            raise RuntimeError("Production SQL identity setup failed; no credentials printed")
        report = json.loads(result.stdout)
        if args.execute and role == "relay":
            values["ANALYTICS_OUTBOX_DB_URL"] = f"mysql://dashboard_production_outbox:{quote(password, safe='')}@{HOST}:3306/flightcontrol"
            publisher.publish_version(store, key, values, original["VersionId"])
        print(json.dumps(report))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit("Production source setup incomplete; existing credentials and application rows preserved. Inspect privately.") from None
