"""B4.2 synthetic distributed regression with real isolated Delta writes."""
import importlib.util
import io
import json
import tempfile
import time
import uuid
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

import delete_preflight_v4 as dp
import delete_executor_v4 as de
import update_preflight_v4 as up
import update_executor_v4 as ue
import b42_rule_comparison_v4 as rc
from run_correction_recheck_group_v4 import stage_plan
from run_spark_group import dq_v4_jobs
from validation_contract_v4 import digest, canonical_bytes
from spark_session import create_spark_session, finish_spark_session


def check(ok, label):
    if not ok:
        raise RuntimeError(label)
    print("PASS:", label)


def reject(fn, message):
    try:
        fn()
    except RuntimeError as exc:
        check(message in str(exc), message + " rejected")
    else:
        raise RuntimeError("Accepted invalid fixture: " + message)


def baseline(name):
    file = Path(__file__).parent / ".b42_baseline" / (name + ".py")
    spec = importlib.util.spec_from_file_location("old_" + name, file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


spark = create_spark_session("MedHarmoniQ-B42-Regression", profile="dq")
spark.sparkContext.setLogLevel("WARN")
spark.conf.set("spark.sql.session.timeZone", "UTC")
token = uuid.uuid4().hex
base_prefix = "b42_regression/" + token
revision_prefix = "silver_correction_revision_v4/b42_regression=" + token
base_root = "s3a://silver/" + base_prefix
revision_root = "s3a://silver/" + revision_prefix
hconf = spark.sparkContext._jsc.hadoopConfiguration()
jvm = spark._jvm


def path_of(uri):
    path = jvm.org.apache.hadoop.fs.Path(uri)
    return path, path.getFileSystem(hconf)


def raw_write(uri, payload):
    path, fs = path_of(uri)
    stream = fs.create(path, False)
    try:
        stream.write(bytearray(payload))
    finally:
        stream.close()


def delta(df, relative):
    path = base_root + "/" + relative
    df.write.format("delta").mode("errorifexists").save(path)
    return {"path": path, "version": 0}


def exact(a, b, label):
    check(a.dtypes == b.dtypes and
          Counter(a.toJSON().collect()) == Counter(b.toJSON().collect()), label)


def run_executor(mod, plan, version, verify=False):
    plan = dict(plan, revision_prefix=revision_prefix + "/" + version
                + "/execution_id=" + plan["execution_id"])
    key = plan["revision_prefix"] + "/execution_plan.json"
    if not verify:
        raw_write("s3a://silver/" + key, canonical_bytes(plan))
    envelope = {"mode": "VERIFY_ONLY" if verify else "REGISTERED_EXECUTION",
                "plan_key": key, "plan_sha256": digest(plan),
                "execution_id": plan["execution_id"]}
    started = time.monotonic()
    with patch.object(mod, "open", lambda *a, **k: io.StringIO(json.dumps(envelope)), create=True), \
         patch.object(mod, "create_spark_session", lambda *a, **k: spark), \
         patch.object(mod, "finish_spark_session", lambda *a: None):
        mod.main()
    print(f"RESULT: {mod.__name__} {version} verify={verify} seconds={time.monotonic()-started:.3f}")
    root = "s3a://silver/" + plan["revision_prefix"]
    receipt = spark.read.json(root + "/receipt").take(2)
    check(len(receipt)==1, "single execution receipt")
    return root, receipt[0].asDict(recursive=True)


def compare_receipts(a,b):
    # Fixture namespaces intentionally differ, hence plan digests differ.
    check({k:v for k,v in a.items() if k!="plan_sha256"} ==
          {k:v for k,v in b.items() if k!="plan_sha256"}, "exact receipt equivalence")
    check(a["base_mutations"] == b["base_mutations"] == 0, "original Silver unmodified")


def read_at(root, suffix):
    return dp.open_delta(spark, {"path": root+"/"+suffix, "version":0})


fixture_owned=False
try:
    for root in (base_root, revision_root):
        path, fs = path_of(root)
        check(not fs.exists(path), "fresh isolated fixture namespace")
    fixture_owned=True
    print("RESULT: FIXTURE_BASE=" + base_root)
    print("RESULT: FIXTURE_REVISION=" + revision_root)
    old_dp, old_de, old_up, old_ue = [baseline(n) for n in
        ("delete_preflight_v4","delete_executor_v4","update_preflight_v4","update_executor_v4")]
    old_de.build_lineage_v4 = old_dp.build_lineage_v4
    old_ue.validate_update = old_up.validate_update
    old_ue.assert_equal = old_de.assert_equal

    # Exact multiset: duplicates and nulls cannot disappear in the equality check.
    sample = spark.createDataFrame([(1,None),(1,None),(2,"x")], "id int, val string")
    check(de.assert_equal(sample, sample.repartition(2), "bad multiset")==3,
          "exact persisted row count including duplicates and nulls")
    check(de.assert_equal(sample.limit(0),sample.limit(0),"empty mismatch")==0, "empty multiset")
    reject(lambda:de.assert_equal(sample,sample.distinct(),"multiplicity mismatch"),"multiplicity mismatch")
    reject(lambda:de.assert_equal(sample,sample.withColumnRenamed("id","other"),"schema mismatch"),"schema mismatch")

    # Copy-on-write DELETE, actual Delta receipts, retained keeper and lineage.
    measurement = spark.createDataFrame([(1,7,1.25,"mg"),(2,7,1.25,"mg"),(3,8,None,None)],
        "measurement_id int, person_id int, value_as_number double, unit_source_value string")
    ml = spark.createDataFrame([(1,"a","1","lab"),(2,"a","2","lab"),(3,"b","3","lab")],
        "measurement_id int, _dataset_id string, _record_key string, _slot string")
    m_art=delta(measurement,"measurement")
    ml_art=delta(ml,"measurement_lineage")
    snapshots={r["measurement_id"]:r.asDict() for r in measurement.collect()}
    dops=[dict(kind="delete",table="measurement",record_id=2,new="1",column=None,old=None,
              expected_row=snapshots[2],keeper_row=snapshots[1])]
    dp_plan=dict(status="PLANNED",operation="delete",execution_mode="NEW_SNAPSHOT_REVISION",
        base_mutations_allowed=False,execution_id=uuid.uuid4().hex,correction_run_id=uuid.uuid4().hex,
        rule_id="MEASUREMENT_DUPLICATE_CANDIDATE",table="measurement",
        ops=dops,operation_count=1,operations_sha256=digest(dops),base_snapshot=m_art,
        contract={"tables":{"measurement":3},"silver_artifacts":{
            "measurement":m_art,"_measurement_lineage":ml_art}})
    old_root, old_receipt=run_executor(old_de,dp_plan,"delete-old")
    new_root, new_receipt=run_executor(de,dp_plan,"delete-new")
    compare_receipts(old_receipt,new_receipt)
    for rel in ("tables/measurement","lineage/_measurement_lineage","delete_lineage"):
        exact(read_at(old_root,rel),read_at(new_root,rel),"DELETE exact "+rel)
    check(new_receipt["result_rows"]==2 and new_receipt["redirect_rows"]==1 and
          new_receipt["active_lineage_rows"]==2,"DELETE receipt counts")
    reject(lambda:de.check_delete_membership(spark,measurement,"measurement_id",{2},{1}),
           "Deleted targets still present")
    missing=measurement.filter("measurement_id != 1 AND measurement_id != 2")
    reject(lambda:de.check_delete_membership(spark,missing,"measurement_id",{2},{1}),
           "Keeper preservation failure")
    reject(lambda:dp.build_lineage_v4(spark,dp_plan,[(2,1)],
                                     source=ml.unionByName(ml.filter("measurement_id=2"))),
           "Lineage cardinality mismatch")
    reject(lambda:dp.build_lineage_v4(spark,dp_plan,[(2,1)],
                                     source=ml.filter("measurement_id != 1")),
           "Missing source lineage")
    from pyspark.sql import functions as F
    wrong_slot=ml.withColumn("_slot",F.when(F.col("measurement_id")==1,"different").otherwise(F.col("_slot")))
    reject(lambda:dp.build_lineage_v4(spark,dp_plan,[(2,1)],source=wrong_slot),"Semantic slot mismatch")

    # Deterministic date UPDATE, full exact audit, existing revision replay.
    start=date(2026,1,1); end=date(2026,1,3)
    condition=spark.createDataFrame([(1,7,end,start,None,None),(2,8,start,end,None,None)],
       "condition_occurrence_id int, person_id int, condition_start_date date, condition_end_date date, "
       "condition_start_datetime timestamp, condition_end_datetime timestamp")
    cl=spark.createDataFrame([(1,"a","1","condition"),(2,"a","2","condition")],
       "condition_occurrence_id int, _dataset_id string, _record_key string, _slot string")
    rule="CONDITION_DATE_ORDER"
    findings=spark.createDataFrame([(rule,"CONDITION_OCCURRENCE","1")],
       "rule_id string,table_name string,record_id string")
    c_art=delta(condition,"condition"); cl_art=delta(cl,"condition_lineage"); f_art=delta(findings,"findings")
    ops=[dict(kind="update",table="condition_occurrence",record_id=1,column="condition_start_date",old=str(end),new=str(start)),
         dict(kind="update",table="condition_occurrence",record_id=1,column="condition_end_date",old=str(start),new=str(end))]
    c_contract=dict(dq_run_id=uuid.uuid4().hex,silver_publication_sha256="a"*64,dq_manifest_sha256="b"*64,
        tables={"condition_occurrence":2}, silver_artifacts={"condition_occurrence":c_art,"_condition_occurrence_lineage":cl_art},
        dq_artifacts={"rule_issues":f_art})
    plan=dict(status="PLANNED",operation="update",execution_mode="NEW_SNAPSHOT_REVISION",base_mutations_allowed=False,
       execution_id=uuid.uuid4().hex,correction_run_id=uuid.uuid4().hex,origin="agent",rule_id=rule,table="condition_occurrence",
       ops=ops,operation_count=2,operations_sha256=digest(ops),base_snapshot=c_art,contract=c_contract,
       identity={"dq_run_id":c_contract["dq_run_id"]},silver_publication_sha256="a"*64,dq_manifest_sha256="b"*64)
    a,ra=run_executor(old_ue,plan,"update-old")
    b,rb=run_executor(ue,plan,"update-new")
    compare_receipts(ra,rb)
    for rel in ("tables/condition_occurrence","update_audit"):
        exact(read_at(a,rel),read_at(b,rel),"UPDATE exact "+rel)
    replay_root,replay=run_executor(ue,plan,"update-new",verify=True)
    check(replay_root==b and replay==rb,"UPDATE verified replay receipt")
    check(all(dp.latest_version(spark,x["path"])==0 for x in (m_art,ml_art,c_art,cl_art)),
          "all base Delta versions preserved")
    validation=dict(rule_id=rule,source_count=2,rule_issues=f_art,lineage=cl_art)
    proposal=dict(rule_id=rule,ops=ops)
    stale=condition.withColumn("condition_start_date",F.when(F.col("condition_occurrence_id")==1,F.lit(start)).otherwise(F.col("condition_start_date")))
    reject(lambda:up.validate_update(spark,validation,proposal,stale),"Stale original values")
    stamp=condition.withColumn("condition_start_datetime",F.when(F.col("condition_occurrence_id")==1,F.lit(datetime(2026,1,3))).otherwise(F.col("condition_start_datetime")))
    reject(lambda:up.validate_update(spark,validation,proposal,stamp),"Datetime alignment requires manual review")
    with patch.object(up,"open_delta",lambda s,a: findings.unionByName(
            spark.createDataFrame([(rule,"CONDITION_OCCURRENCE",None)],findings.schema)) if a==f_art else cl):
        reject(lambda:up.validate_update(spark,validation,proposal,condition),
               "Proposal no longer matches current DQ findings")
    with patch.object(up,"open_delta",lambda s,a: findings if a==f_art else cl.unionByName(cl.filter("condition_occurrence_id=1"))):
        reject(lambda:up.validate_update(spark,validation,proposal,condition),"UPDATE source lineage mismatch")
    drug=spark.createDataFrame([(1,end,start,1)],"drug_exposure_id int, drug_exposure_start_date date, drug_exposure_end_date date, days_supply int")
    drug_ops=[dict(op,table="drug_exposure",column=op["column"].replace("condition","drug_exposure")) for op in ops]
    reject(lambda:up.validate_update(spark,dict(validation,rule_id="DRUG_DATE_ORDER",source_count=1),
               dict(rule_id="DRUG_DATE_ORDER",ops=drug_ops),drug),
           "Correction would introduce DRUG_DURATION_MISMATCH")

    # Actual Delta rule_summary receipts, exact 33-rule comparison and rollback.
    rows=[(f"RULE_{i:02d}","TEMPORAL","ERROR",2 if i==0 else 0) for i in range(33)]
    schema="rule_id string, category string, severity string, issue_count long"
    before=delta(spark.createDataFrame(rows,schema),"rules_before")
    after=delta(spark.createDataFrame([(r,c,s,0) for r,c,s,n in rows],schema),"rules_after")
    restore=delta(spark.createDataFrame(rows,schema),"rules_restore")
    check(rc.compute(spark,before,after,"execution","RULE_00")["rules"][0]["reduction"]==2,
          "verified 33-rule correction comparison")
    check(rc.compute(spark,before,restore,"rollback","RULE_00")["target_findings"]==2,
          "verified 33-rule rollback comparison")
    check(len(rc.spark_log_sha(spark,before))==64 and rc.spark_log_sha(spark,before)==rc.spark_log_sha(spark,before),
          "live S3A Delta log SHA")
    reject(lambda:rc.compute(spark,before,after,"rollback","RULE_00"),"Restored rule results differ from parent")
    from types import SimpleNamespace
    with tempfile.TemporaryDirectory() as tmp:
        bundle={"contract":{"output_prefix":base_prefix},"comparison":{"mode":"execution","before":before,"target_rule":"RULE_00"}}
        stages=stage_plan(bundle,tmp)
        check(stages[:-1]==dq_v4_jobs(SimpleNamespace(plan=str(Path(tmp)/"dq.json"),disabled_rules=""))
              and stages[-1][0]=="b42_rule_comparison_v4.py" and len(stages)==9,
              "unchanged B3 stages plus one grouped comparison")
        check(json.loads((Path(tmp)/"dq.json").read_text())==bundle["contract"],"unchanged B3 input contract")
    print("PASS: B4.2 DISTRIBUTED SPARK REGRESSION")
finally:
    # Exact randomly allocated prefixes only; never touch live source/batch paths.
    try:
        for root in ((base_root, revision_root) if fixture_owned else ()):
            path, fs=path_of(root)
            if fs.exists(path):
                check(fs.delete(path,True), "fixture cleanup "+root)
    finally:
        finish_spark_session(spark)
