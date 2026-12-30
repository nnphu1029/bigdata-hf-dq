"""B4.2 host-side receipt and orchestration regression; no live DB writes."""
import copy
import hashlib
import io
import json
import os
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from lakehouse import b42_rule_comparison_v4 as rc
from lakehouse import run_dq_recheck_v4 as recheck
from lakehouse import run_rollback_recheck_v4 as rollback
from lakehouse import run_execution_pipeline_v4 as execution
from lakehouse import recheck_ledger_v4 as ledger
from lakehouse.validation_contract_v4 import digest


def check(ok,label):
    if not ok:
        raise RuntimeError(label)
    print("PASS:",label)


def reject(fn, msg):
    try:
        fn()
    except RuntimeError as e:
        check(msg in str(e),msg+" rejected")
    else:
        raise RuntimeError("Unexpected success: "+msg)


run_id="a"*32
exec_id="b"*32
dq_id="d"*32
target="RULE_00"
prefix=f"silver_correction_revision_v4/source=fixture/execution_id={exec_id}/dq_recheck/dq_run_id={dq_id}"
contract={"output_prefix":prefix,"tables":{"person":1},"publication_sha256":"c"*64}
summary={"total_records":1,"total_issues":2,"issue_groups":1,"affected_people":1,
         "clean_people":0,"dq_score_pct":80.0}
data_before=[dict(rule_id=f"RULE_{i:02d}",issue_count=2 if i==0 else 0,
                  category="TEMPORAL",severity="ERROR") for i in range(33)]
data_after=[dict(row,issue_count=0) for row in data_before]
old_body=rc.compare_rows(data_before,data_after,"execution",target)
restore_body=rc.compare_rows(data_before,data_before,"rollback",target)
check(len(old_body["rules"])==33 and old_body["rules"][0]["reduction"]==2,"33-rule receipt")
reject(lambda:rc.compare_rows(data_before,data_after[:-1],"execution",target),"Invalid rule coverage")
reject(lambda:rc.compare_rows(data_before,data_after[:-1]+[data_after[0]],"execution",target),"Invalid rule coverage")
changed=copy.deepcopy(data_after); changed[1]["issue_count"]=1
reject(lambda:rc.compare_rows(data_before,changed,"execution",target),"New rule violations detected")
reject(lambda:rc.compare_rows(data_before,data_before,"execution",target),"Target rule not resolved")
changed=copy.deepcopy(data_before); changed[1]["severity"]="WARNING"
reject(lambda:rc.compare_rows(data_before,changed,"rollback",target),"Restored rule results differ from parent")

class S3:
    def __init__(self):
        self.objects={}
    def add(self, path, data):
        artifact={"path":path,"version":0,"rows":33,"format":"delta"}
        key=rc.log_key(artifact)
        h='"'+hashlib.md5(data).hexdigest()+'"'
        self.objects[key]=(data,h)
        artifact["delta_log_receipt"]={"key":key,"etag":h,"size_bytes":len(data),"version_id":None}
        return artifact
    def get_object(self,Bucket,Key):
        data,h=self.objects[Key]
        return {"Body":io.BytesIO(data),"ETag":h,"ContentLength":len(data)}
    def head_object(self,Bucket,Key):
        data,h=self.objects[Key]
        return {"ETag":h,"ContentLength":len(data)}
    def close(self):
        pass

s3=S3()
before_artifact=s3.add("s3a://silver/before/rule_summary",b"parent log")
after_artifact=s3.add("s3a://silver/"+prefix+"/rule_summary",b"current log")
before={"artifacts":{"rule_summary":before_artifact},"summary":summary}
manifest_base={"artifacts":{"rule_summary":after_artifact},"summary":dict(summary,total_issues=0),"validation_checks":37}
plan={"rule_id":target}

def grouped(mode):
    return {"mode":mode,"before":rc.identity(before_artifact,rc.host_log_sha(s3,before_artifact)),
            "after":rc.identity(after_artifact,rc.host_log_sha(s3,after_artifact)),
            "body":old_body if mode=="execution" else restore_body}

receipt=rc.bind_receipt(s3,grouped("execution"),before_artifact,after_artifact,"execution",target)
check(receipt==dict(old_body,before_artifact=before_artifact,after_artifact=after_artifact),"original execution receipt contract")
restored=rc.bind_receipt(s3,grouped("rollback"),before_artifact,after_artifact,"rollback",target)
check(restored==dict(restore_body,expected_artifact=before_artifact,actual_artifact=after_artifact),"original rollback receipt contract")
bad=grouped("execution"); bad["after"]["log_sha256"]="0"*64
reject(lambda:rc.bind_receipt(s3,bad,before_artifact,after_artifact,"execution",target),
       "Comparison Delta artifact changed during recheck")
bad=grouped("execution"); bad["after"]["version"]=1
reject(lambda:rc.bind_receipt(s3,bad,before_artifact,after_artifact,"execution",target),
       "Comparison Delta artifact changed during recheck")
bad=grouped("execution"); bad["body"]=dict(old_body,regressed_rules=1)
reject(lambda:rc.bind_receipt(s3,bad,before_artifact,after_artifact,"execution",target),"Invalid rule comparison")

class Result:
    rowcount=1
    def __init__(self,row=None):
        self.row=row
    def mappings(self):
        return self
    def one(self):
        return self.row

class Conn:
    def __init__(self):
        self.stored=None
    def execute(self,stmt,params=None):
        sql=str(stmt)
        if "SELECT plan_key" in sql:
            return Result({"plan_key":"plan","plan_sha256":digest(plan)})
        if "INSERT INTO" in sql:
            if self.stored is None: self.stored=dict(params)
            return Result()
        if "SELECT dq_run_id" in sql:
            return Result(self.stored)
        if "UPDATE " in sql:
            return Result()
        raise RuntimeError("Unexpected DB operation "+sql)
    def exec_driver_sql(self,sql):
        pass

class Engine:
    def __init__(self):
        self.conn=Conn()
    @contextmanager
    def begin(self):
        yield self.conn
    def dispose(self):
        pass

class Process:
    def __init__(self,cmd,env,**kwargs):
        self.cmd=cmd; self.env=env
        self.plan=json.loads(Path(env["MEDHARMONIQ_PLAN_FILE"]).read_text())
        self.stdout=[]
        if "run_correction_recheck_group_v4.py" in cmd:
            mode=self.plan["comparison"]["mode"]
            self.stdout=[rc.MARKER+" "+json.dumps(grouped(mode))+"\n"]
    def __enter__(self):
        return self
    def __exit__(self,*a):
        return False
    def wait(self):
        return 0

def exercise_recheck(register=True, no_receipt=False):
    eng=Engine(); calls=[]; published=[]; registrations=[]
    def launch(cmd,**kwargs):
        p=Process(cmd,**kwargs); calls.append(p)
        if no_receipt: p.stdout=[]
        return p
    argv=["run_dq_recheck_v4","--execution-id",exec_id]+(["--register"] if register else [])
    with patch.object(sys,"argv",argv), patch.object(recheck,"get_engine",lambda:eng), \
         patch.object(recheck,"get_s3_client",lambda:s3), patch.object(recheck,"lock",lambda c:None), \
         patch.object(recheck,"build_revision_contract",lambda *a,**k:(contract,before)), \
         patch.object(recheck,"read_json",lambda *a:plan), \
         patch.object(recheck,"build_manifest",lambda *a:copy.deepcopy(manifest_base)), \
         patch.object(recheck,"write_once",lambda s,k,v:published.append((k,v))), \
         patch.object(recheck,"register_recheck",lambda *a:registrations.append(a)), \
         patch.object(recheck.subprocess,"Popen",launch):
        if no_receipt:
            reject(recheck.main,"Missing successful grouped comparison")
        else:
            recheck.main()
    check(len(calls)==1 and calls[0].env["MEDHARMONIQ_ENABLE_IF"]=="1","one Spark launch with IF")
    check(len(published)==1,"DQ publication retained")
    if register:
        check(calls[0].plan["contract"]==contract and
              calls[0].cmd[-1]=="run_correction_recheck_group_v4.py","grouped execution plan")
        check(len(registrations)==(0 if no_receipt else 1),"registration gated by receipt")
        if registrations:
            check(registrations[0][-1]==receipt,"registered exact comparison")
    else:
        check(calls[0].plan==contract and not registrations and "run_spark_group.py" in calls[0].cmd,
              "standalone recovery recheck unchanged")
exercise_recheck()
exercise_recheck(no_receipt=True)
exercise_recheck(register=False)

# Recheck ledger registration logic still independently verifies publication,
# artifacts, target and idempotent registration. Fake DB only.
published=[]
eng=Engine()
after={**manifest_base,"input_mode":"CORRECTION_REVISION","execution_id":exec_id,
       "revision_manifest_sha256":contract["publication_sha256"],"previous_dq_manifest_sha256":digest(before)}
with patch.object(ledger,"lock",lambda c:None), \
     patch.object(ledger,"build_revision_contract",lambda *a,**k:(contract,before)), \
     patch.object(ledger,"build_manifest",lambda *a:copy.deepcopy(manifest_base)), \
     patch.object(ledger,"read_json",lambda s,k,*a:plan if k=="plan" else after), \
     patch.object(ledger,"write_once",lambda s,k,v:published.append((k,v))):
    ledger.register_recheck(eng,s3,exec_id,dq_id,digest(after),receipt)
    ledger.register_recheck(eng,s3,exec_id,dq_id,digest(after),receipt)
    check(published[0]==published[1] and published[0][1]["comparison"]==receipt,
          "recheck ledger report and replay")
    invalid=dict(receipt,after_artifact=before_artifact)
    reject(lambda:ledger.register_recheck(eng,s3,exec_id,dq_id,digest(after),invalid),"Comparison artifact mismatch")

# The rollback host retains its original publication/state-transition guard.
eng=Engine(); calls=[]; published=[]
rollback_payload={"rule_id":target}
def launch(cmd,**kwargs):
    p=Process(cmd,**kwargs); calls.append(p); return p
with patch.object(sys,"argv",["run_rollback_recheck_v4","--rollback-id",run_id]), \
     patch.object(rollback,"get_engine",lambda:eng), patch.object(rollback,"get_s3_client",lambda:s3), \
     patch.object(rollback,"lock",lambda c:None), \
     patch.object(rollback,"resolve_rollback",lambda *a,**k:(contract,before,rollback_payload)), \
     patch.object(rollback,"build_manifest",lambda *a:copy.deepcopy(manifest_base)), \
     patch.object(rollback,"write_once",lambda s,k,v:published.append((k,v))), \
     patch.object(rollback.subprocess,"Popen",launch):
    rollback.main()
check(len(calls)==1 and calls[0].env["MEDHARMONIQ_ENABLE_IF"]=="1","one rollback Spark launch with IF")
check(len(published)==2 and published[1][1]["comparison"]==restored,"rollback manifest and comparison contract")

# No second ledger/Spark invocation from normal execution orchestrator.
calls=[]; eng=Engine()
def module(name,*args,**kwargs):
    calls.append((name,args))
    return (["OUTPUT: s3a://silver/"+prefix+"/manifest.json","SHA256: "+digest(after)]
            if name=="run_dq_recheck_v4" else [])
with patch.object(sys,"argv",["run_execution_pipeline_v4","--correction-run-id",run_id]), \
     patch.object(execution,"get_engine",lambda:eng), patch.object(execution,"get_s3_client",lambda:s3), \
     patch.object(execution,"execution_state",side_effect=[None,{"execution_id":exec_id,"status":"APPLIED","run_status":"APPLIED_RECHECK_REQUIRED"}]), \
     patch.object(execution,"publish_approved_plan",lambda *a:{"execution_id":exec_id}), \
     patch.object(execution,"read_registered_plan",lambda *a:{"operation":"update"}), \
     patch.object(execution,"run_module",module), \
     patch.object(execution,"verified_recheck",lambda *a:{"dq_run_id":dq_id,"manifest_sha256":digest(after)}):
    execution.main()
check([n for n,a in calls]==["run_registered_update_v4","run_dq_recheck_v4"] and "--register" in calls[1][1],
      "execution orchestration uses grouped registration")
print("PASS: B4.2 HOST ORCHESTRATION REGRESSION")
