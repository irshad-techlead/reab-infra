"""Provision the staging relay's TLS-only, single-table SQL identity.

Uses the existing staging application credentials only inside its pod, and
stores the new runtime URL in the existing relay Secret. Never rotates keys,
changes production, enables capture, or edits security groups.
"""

import argparse
import json
import logging
import secrets
import subprocess
import uuid
from urllib.parse import quote, unquote, urlparse

import boto3

logging.disable(logging.CRITICAL)
CONTEXT = "arn:aws:eks:eu-west-1:851725225123:cluster/reab"
ACCOUNT = "851725225123"
USERNAME = "dashboard_staging_outbox"
SECRET = "staging/dashboard/relay"
FIELD = "ANALYTICS_OUTBOX_DB_URL"

SQL = r"""
const mysql = require('mysql2/promise');
let input=''; process.stdin.on('data', c=>input+=c);
process.stdin.on('end', async()=>{
 let admin, runtime;
 try {
  const p=JSON.parse(input), database=process.env.DB_DATABASE;
  if (database!=='flightcontrol' || p.username!=='dashboard_staging_outbox' ||
      !/^staging\.[a-z0-9]+\.eu-west-1\.rds\.amazonaws\.com$/.test(p.host))
    throw new Error('Unexpected staging target');
  const ssl={ca:p.ca,rejectUnauthorized:true,verifyIdentity:true};
  admin=await mysql.createConnection({host:p.host,port:3306,
    user:process.env.DB_USERNAME,password:process.env.DB_PASSWORD,database,ssl,
    connectTimeout:5000});
  const [[tables]]=await admin.query("SELECT COUNT(*) AS n FROM information_schema.tables WHERE table_schema=? AND table_name='analytics_domain_outbox'",[database]);
  if(Number(tables.n)!==1) throw new Error('Missing outbox');
  const [[user]]=await admin.query('SELECT COUNT(*) AS n FROM mysql.user WHERE user=?',[p.username]);
  if(p.mode==='inspect') {console.log(JSON.stringify({database,user_exists:Number(user.n)>0}));return;}
  if(Number(user.n)>1) throw new Error('Unexpected identity hosts');
  if(Number(user.n)===0) {
    await admin.query("CREATE USER ?@'%' IDENTIFIED BY ? REQUIRE SSL",[p.username,p.password]);
  }
  let [grants]=await admin.query("SHOW GRANTS FOR ?@'%'",[p.username]);
  // Authenticate the stored credential before granting anything on a resumed
  // setup. A same-name account with another password must receive no privilege.
  runtime=await mysql.createConnection({host:p.host,port:3306,user:p.username,
    password:p.password,ssl,connectTimeout:5000});
  const [[cipher]]=await runtime.query("SHOW STATUS LIKE 'Ssl_cipher'");
  if(!cipher.Value)throw new Error('TLS missing');
  // Resume an interrupted CREATE-before-GRANT without changing a password or
  // accepting any pre-existing broad privilege. The managed credential exists.
  if(grants.length===1 && /^GRANT USAGE ON \*\.\* TO /.test(String(Object.values(grants[0])[0])) &&
     String(Object.values(grants[0])[0]).includes('REQUIRE SSL')) {
    await admin.query("GRANT SELECT,UPDATE,DELETE ON ??.?? TO ?@'%'",[database,'analytics_domain_outbox',p.username]);
    [grants]=await admin.query("SHOW GRANTS FOR ?@'%'",[p.username]);
  }
  const allowed=[/^GRANT USAGE ON \*\.\* TO /,/^GRANT SELECT, UPDATE, DELETE ON `flightcontrol`\.`analytics_domain_outbox` TO /];
  const lines=grants.map(g=>String(Object.values(g)[0]));
  if(lines.length!==2 || !lines.every(g=>allowed.some(a=>a.test(g))) ||
     lines.some(g=>/WITH GRANT OPTION/.test(g)) ||
     !lines.some(g=>g.includes('REQUIRE SSL'))) throw new Error('Unexpected grants');
  await runtime.query('USE ??',[database]);
  await runtime.query('SELECT event_id FROM analytics_domain_outbox LIMIT 1');
  await runtime.query('UPDATE analytics_domain_outbox SET attempts=attempts WHERE 1=0');
  await runtime.query('DELETE FROM analytics_domain_outbox WHERE 1=0');
  let denied=false;
  try {await runtime.query('SELECT user_id FROM users LIMIT 1');}
  catch(e){if(e.errno!==1142)throw e;denied=true;}
  if(!denied)throw new Error('Unexpected application access');
  console.log(JSON.stringify({tls:true,outbox_only:true,unrelated_read_denied:true}));
 } catch {console.error('Staging outbox identity operation failed');process.exitCode=1;}
 finally {await Promise.allSettled([runtime?.end(),admin?.end()]);}
});
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    auth = json.loads(
        subprocess.check_output(
            ["aws", "configure", "export-credentials", "--format", "process"]
        )
    )
    session = boto3.Session(
        aws_access_key_id=auth["AccessKeyId"],
        aws_secret_access_key=auth["SecretAccessKey"],
        aws_session_token=auth.get("SessionToken"),
        region_name="eu-west-1",
    )
    if session.client("sts").get_caller_identity()["Account"] != ACCOUNT:
        raise RuntimeError("Unexpected AWS account")
    host = session.client("rds").describe_db_instances(DBInstanceIdentifier="staging")[
        "DBInstances"
    ][0]["Endpoint"]["Address"]
    store = session.client("secretsmanager")
    original = store.get_secret_value(SecretId=SECRET)
    values = json.loads(original["SecretString"])
    kube = ["kubectl", "--context", CONTEXT]
    relay = json.loads(
        subprocess.check_output(
            kube
            + [
                "-n",
                "dashboard-analytics-staging",
                "get",
                "deployment",
                "relay",
                "-o",
                "json",
            ]
        )
    )
    config_name = next(
        v["configMap"]["name"]
        for v in relay["spec"]["template"]["spec"]["volumes"]
        if v["name"] == "rds-ca"
    )
    config = json.loads(
        subprocess.check_output(
            kube
            + [
                "-n",
                "dashboard-analytics-staging",
                "get",
                "configmap",
                config_name,
                "-o",
                "json",
            ]
        )
    )
    payload = {
        "host": host,
        "username": USERNAME,
        "ca": config["data"]["rds-ca.pem"],
        "mode": "inspect",
    }

    def sql(data):
        result = subprocess.run(
            kube
            + [
                "-n",
                "staging",
                "exec",
                "-i",
                "deployment/backend",
                "-c",
                "backend",
                "--",
                "node",
                "-e",
                SQL,
            ],
            input=json.dumps(data),
            text=True,
            capture_output=True,
        )
        if result.returncode:
            raise RuntimeError(
                "Staging SQL/TLS preflight failed; no secret values are logged"
            )
        return json.loads(result.stdout)

    inspection = sql(payload)
    if inspection["user_exists"] and FIELD not in values:
        raise RuntimeError("Existing SQL identity has no matching managed credential")
    if not args.execute:
        print(
            json.dumps(
                {
                    "dry_run": True,
                    "staging_only": True,
                    "credential_exists": FIELD in values,
                    **inspection,
                }
            )
        )
        return
    if FIELD in values:
        url = urlparse(values[FIELD])
        if (
            url.scheme != "mysql"
            or url.hostname != host
            or url.username != USERNAME
            or url.path != "/flightcontrol"
            or url.port != 3306
            or url.query
            or url.fragment
            or not url.password
        ):
            raise RuntimeError("Existing outbox target differs; refusing rotation")
        password = unquote(url.password or "")
    else:
        password = secrets.token_urlsafe(48)
        # Store first so retries can resume without rotating a created SQL user.
        values[FIELD] = (
            f"mysql://{USERNAME}:{quote(password, safe='')}@"
            f"{host}:3306/flightcontrol"
        )
        stage = "dashboard-outbox-" + uuid.uuid4().hex
        candidate = store.put_secret_value(
            SecretId=SECRET, SecretString=json.dumps(values), VersionStages=[stage]
        )
        try:
            # The old version must still own AWSCURRENT. A concurrent writer
            # causes this compare-and-move to fail without replacing its values.
            store.update_secret_version_stage(
                SecretId=SECRET,
                VersionStage="AWSCURRENT",
                MoveToVersionId=candidate["VersionId"],
                RemoveFromVersionId=original["VersionId"],
            )
        finally:
            store.update_secret_version_stage(
                SecretId=SECRET,
                VersionStage=stage,
                RemoveFromVersionId=candidate["VersionId"],
            )
    result = sql({**payload, "password": password, "mode": "provision"})
    print(json.dumps({"staging_outbox_identity_ready": True, **result}))


if __name__ == "__main__":
    main()
