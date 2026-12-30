"""B4.1 storage and PostgreSQL temp-table regression."""
import importlib.util
import json
import os
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch
from lakehouse import correction_storage_v4 as store
from lakehouse import run_correction_agent_v4 as agent
from lakehouse import review_control_v4 as review
from lakehouse.proposal_safety_v4 import enforce_proposal_safety
from agent.correction.engine import build_proposal
from hf_omop_demo.schema_spec import SCHEMA_SPEC
from hf_omop_demo.db import get_engine

def check(ok, label):
    if not ok:
        raise RuntimeError(label)
    print("PASS:", label)

def baseline(name):
    path = Path(os.environ["B41_BASELINE"]) / (name + ".py")
    spec = importlib.util.spec_from_file_location("old_" + name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

class Body:
    def __init__(self, payload):
        self.payload = payload
    def iter_lines(self):
        yield from self.payload.splitlines()
    def close(self):
        pass

class S3:
    def __init__(self, data):
        self.data, self.lists = data, 0
    def get_paginator(self, name):
        return self
    def paginate(self, Bucket, Prefix):
        self.lists += 1
        items = [{"Key":k,"Size":len(v)} for k,v in sorted(self.data.items()) if k.startswith(Prefix)]
        for i in range(0,len(items),2):
            yield {"Contents":items[i:i+2]}
    def get_object(self, Bucket, Key):
        return {"Body":Body(self.data[Key])}

oldstore, oldagent = baseline("correction_storage_v4"), baseline("run_correction_agent_v4")
contract = dict(batch_id="b"*32,dq_run_id="d"*32,silver_publication_sha256="a"*64,
                silver_artifacts={"condition_occurrence":{"version":1}})
manifest = {"output_prefix":"fixture","contract":contract}
common = dict(batch_id=contract["batch_id"],dq_run_id=contract["dq_run_id"],
              publication_sha256=contract["silver_publication_sha256"],
              engine="SPARK_SQL",scope="RECORD",rule_id="CONDITION_DATE_ORDER",
              table_name="CONDITION_OCCURRENCE",severity="ERROR",
              category="TEMPORAL",issue_type="DATE_ORDER")
objects, groups = {}, []
for i in range(1,5):
    gid = "%032x" % i
    group = dict(common,group_id=gid,issue_count=2)
    groups.append(group)
    for n in (2,1):
        rid=i*10+n
        finding=dict(common,issue_id=str(rid),record_id=str(rid),evidence_json="{}")
        snapshot=dict.fromkeys(SCHEMA_SPEC["condition_occurrence"]["columns"])
        snapshot.update(condition_occurrence_id=rid,person_id=1,
                        condition_start_date="2026-01-03",condition_end_date="2026-01-01")
        texts={k:None if v is None else str(v) for k,v in snapshot.items()}
        row=dict(table_name="condition_occurrence",delta_version=1,record_id=rid,
                 snapshot_json=json.dumps(snapshot),text_values_json=json.dumps(texts))
        for kind,datum in (("findings",finding),("snapshots",row)):
            objects[f"fixture/{kind}/group_id={gid}/part-{n}.json"]=(json.dumps(datum)+"\n").encode()

def evaluate(optimized):
    s=S3(objects)
    fidx=store.index_group_objects(s,"fixture/findings/") if optimized else None
    sidx=store.index_group_objects(s,"fixture/snapshots/") if optimized else None
    result=[]
    for group in groups:
        if optimized:
            findings,ids=agent.load_group_findings(s,manifest,group,object_index=fidx)
            reader=store.CorrectionStorageV4(s,manifest,group["group_id"],"condition_occurrence",ids,object_index=sidx)
        else:
            with patch.object(oldagent,"read_json_rows",oldstore.read_json_rows):
                findings,ids=oldagent.load_group_findings(s,manifest,group)
            reader=oldstore.CorrectionStorageV4(s,manifest,group["group_id"],"condition_occurrence",ids)
        proposal=enforce_proposal_safety(build_proposal(reader,dict(group,findings=findings),llm=None),reader,findings)
        check(len(proposal.ops)==4,"positive date-order proposal")
        result.append((findings,reader.rows,reader.text_rows,asdict(proposal),proposal.fingerprint()))
    return result,s.lists

a,na=evaluate(False)
b,nb=evaluate(True)
check(a==b,"exact proposals, order, snapshots and fingerprints")
check((na,nb)==(8,2),"MinIO LIST calls 8 -> 2")
s=S3(objects)
check(store.index_group_objects(s,"fixture/findings/",limit=1) is None,"bounded index fallback")
prefix="fixture/findings/group_id="+groups[0]["group_id"]+"/"
idx=store.index_group_objects(s,"fixture/findings/")
for limit in ({"max_rows":1},{"max_bytes":1}):
    try:
        store.read_json_rows(s,prefix,objects=store.group_objects(idx,prefix),**limit)
    except RuntimeError as e:
        check("limit exceeded" in str(e),"group limit preserved")
    else:
        raise RuntimeError("group limit bypassed")

# Production credentials only connect to the existing DB; all writes are
# PostgreSQL temp tables dropped automatically at transaction end.
engine=get_engine()
try:
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TEMP TABLE b41_run (LIKE "+review.RUN+" INCLUDING ALL) ON COMMIT DROP")
        conn.exec_driver_sql("CREATE TEMP TABLE b41_proposal (LIKE "+review.PROPOSAL+" INCLUDING ALL) ON COMMIT DROP")
        run="a"*32
        snapshot=dict(correction_run_id=run,source="b41_fixture",batch_id="b"*32,
                      dq_run_id="d"*32,manifest_key="fixture",manifest_sha256="a"*64,
                      proposals_sha256="b"*64,dq_manifest_sha256="c"*64,
                      silver_publication_sha256="d"*64,proposals={})
        for i in range(501):
            pid=f"p{i}"
            snapshot["proposals"][pid]=dict(proposal_id=pid,group_id="%032x"%i,
                rule_id="CONDITION_DATE_ORDER",origin="agent",risk="high",ops_count=2,
                proposal_sha256="e"*64,operations_sha256="f"*64)
        batches=[]
        class Wrapper:
            def execute(self, stmt, params):
                if isinstance(params,list):
                    batches.append(len(params))
                return conn.execute(stmt,params)
        with patch.object(review,"RUN","pg_temp.b41_run"), patch.object(review,"PROPOSAL","pg_temp.b41_proposal"):
            check(review.register_run(Wrapper(),snapshot) is True,"registered fixture")
            check(batches==[500,1],"bounded PostgreSQL executemany")
            check(review.register_run(Wrapper(),snapshot) is False,"registration replay")
            check(batches==[500,1],"replay writes zero proposals")
            changed=dict(snapshot,proposals=dict(snapshot["proposals"]))
            changed["proposals"].pop("p0")
            try:
                review.register_run(Wrapper(),changed)
            except ValueError as exc:
                check("Registered proposal set changed" in str(exc),"changed set rejected")
            else:
                raise RuntimeError("changed proposal set accepted")
    print("PASS: B4.1 HOST AND POSTGRESQL REGRESSION")
finally:
    engine.dispose()
