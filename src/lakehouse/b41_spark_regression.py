"""B4.1 differential regression with synthetic data; no storage writes."""
import importlib.util
import io
import json
import time
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from pyspark.sql import SparkSession, DataFrameReader, DataFrameWriter
from pyspark.sql import functions as F
import prepare_correction_v4 as prep
import manual_candidates_v4 as manual
import bronze_evidence_v4 as bronze
import source_verification_v4 as lineage

def check(ok, name):
    if not ok:
        raise RuntimeError(name)
    print("PASS:", name)

def baseline(module):
    path = Path(__file__).parent / ".b41_baseline" / (module + ".py")
    spec = importlib.util.spec_from_file_location("old_" + module, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result

def eq(a, b, label):
    check(a == b, label)

def run(mod, plan, frames, proposals=None):
    writes, reads = {}, []
    def read_delta(spark, artifact):
        reads.append(artifact["path"])
        return frames[artifact["path"]]
    def write(writer, path, *args, **kwargs):
        name = path.rsplit("/", 1)[-1]
        if name in writes:
            raise RuntimeError("duplicate test output " + name)
        df = writer._df
        writes[name] = (df.schema.json(), Counter(df.toJSON().collect()))
    def read_json(reader, path, *args, **kwargs):
        if path != "fixture-proposals" or proposals is None:
            raise RuntimeError("unexpected fixture read")
        return proposals
    started = time.monotonic()
    with patch.object(mod, "open", lambda *a, **k: io.StringIO(json.dumps(plan)), create=True), \
         patch.object(mod, "open_delta", read_delta), \
         patch.object(mod, "create_spark_session", lambda *a, **k: spark), \
         patch.object(mod, "finish_spark_session", lambda *a: None), \
         patch.object(DataFrameReader, "json", read_json), \
         patch.object(DataFrameWriter, "json", write), \
         patch.object(DataFrameWriter, "save", write):
        mod.main()
    print(f"RESULT: {mod.__name__} seconds={time.monotonic()-started:.3f}")
    return writes, reads

spark = SparkSession.builder.appName("B4.1 synthetic equivalence").getOrCreate()
spark.sparkContext.setLogLevel("WARN")
spark.conf.set("spark.sql.shuffle.partitions", "8")
spark.conf.set("spark.sql.session.timeZone", "UTC")
spark.conf.set("spark.sql.adaptive.enabled", "true")
try:
    oldp, oldm, oldb, oldl = [baseline(n) for n in (
        "prepare_correction_v4", "manual_candidates_v4",
        "bronze_evidence_v4", "source_verification_v4")]
    unit, missing, outside, iqr = (
        "MEASUREMENT_UNIT_UNMAPPED", "MEASUREMENT_RESULT_MISSING",
        "MEASUREMENT_OUTSIDE_RECORDED_RANGE", "IQR")
    schema = ("issue_id string, group_id string, table_name string, "
              "record_id string, person_id long, engine string, scope string, "
              "rule_id string, issue_type string, severity string, evidence_json string")
    def issue(i, rid, rule, engine="SPARK_SQL", evidence="{}"):
        return (str(i), ("%032x" % (i % 3 + 1)), "MEASUREMENT", str(rid), 11,
                engine, "RECORD", rule, "UNIVARIATE_OUTLIER" if engine=="IQR" else "RULE",
                "REVIEW", evidence)
    data = [issue(1,1,unit), issue(2,2,unit), issue(3,3,unit),
            issue(4,3,"IQR_TEST","IQR"), issue(5,4,missing),
            issue(6,5,missing), issue(7,6,outside),
            issue(8,7,"IQR_TEST","IQR"), issue(9,8,outside),
            issue(10,9,outside), issue(11,10,outside),
            issue(12,1,"MEASUREMENT_DUPLICATE_CANDIDATE",
                  evidence='{"duplicate_record_ids":[1,2]}')]
    issues = spark.createDataFrame(data, schema).repartition(3)
    measurements = spark.createDataFrame(
        [(i, 11, None if i == 5 else float(i)) for i in range(1,11)],
        "measurement_id long, person_id long, value_as_number double")
    people = spark.createDataFrame([(11,)], "person_id long")
    ml = spark.createDataFrame(
        [(i, "unknown" if i==9 else "d1", " " if i==8 else str(i), "lab")
         for i in range(1,11) if i!=7],
        "measurement_id long, _dataset_id string, _record_key string, _slot string")
    pl = spark.createDataFrame([(11,"d2","p11")],
        "person_id long, dataset_id string, source_record_id string")
    groups = issues.groupBy("group_id").count()
    frames = {"issues":issues,"groups":groups,"measurement":measurements,
              "person":people,"_measurement_lineage":ml,"_person_lineage":pl}
    def art(path, rows=0):
        return {"path":path,"version":0,"rows":rows}
    contract = {"tables":{"measurement":10,"person":1},
                "silver_artifacts":{k:art(k) for k in frames if k not in ("issues","groups")},
                "dq_artifacts":{"issues_detail":art("issues",len(data)),"issue_groups":art("groups",3)},
                "dq_manifest_sha256":"a"*64}
    prep_plan = {"correction":contract,"output_uri":"fixture-prep",
                 "correction_run_id":"a"*32}
    old, old_reads = run(oldp, prep_plan, frames)
    new, new_reads = run(prep, prep_plan, frames)
    eq(old,new,"preparation artifacts exact schema and multiset")
    check("person" in old_reads and "person" not in new_reads, "skip unused Silver table")
    check(set(new)=={"groups","findings","snapshots","receipt"}, "preparation artifacts")
    bad = dict(frames, measurement=measurements.filter("measurement_id != 3"))
    try:
        run(prep,prep_plan,bad)
        raise AssertionError("missing snapshot accepted")
    except RuntimeError as exc:
        check("Snapshot coverage or uniqueness mismatch" in str(exc),"missing snapshot rejected")

    proposals = spark.createDataFrame([
        ("p1",[("delete","measurement",1,"2")]),
        ("p2",[]), ("p3",None)],
        "group_id string, ops array<struct<kind:string,table:string,record_id:long,new:string>>")
    raw = {
        "d1":spark.createDataFrame([("3",None,"v3"),("5","p","v5"),
                                   ("6","p","v6"),("6","p","v6b")],
                        "source_record_id string, person_source_value string, value string"),
        "d2":spark.createDataFrame([("p11","p","v11")],
                        "source_record_id string, person_source_value string, value string"),
    }
    mapping = {"datasets":[{"dataset_id":"d1","tables":["measurement"],"columns":{"source_record_id":"id"}},
                           {"dataset_id":"d2","tables":["person"],"columns":{"source_record_id":"id"}}]}
    manual_plan = dict(issues_artifact=art("issues"),measurement_artifact=art("measurement"),
        total_issues=len(data),proposals_path="fixture-proposals",total_proposals=3,total_operations=1,
        priority={unit:0,missing:1,outside:2,iqr:3},correction=contract,mapping_plan=mapping,
        output_prefix="fixture-manual",selection_id="b"*32,proposal_manifest_sha256="c"*64)
    def run_manual(mod, lmod, bmod, plan, fixture_frames=frames):
        lineage_reads, bronze_reads = [], []
        def lread(s, a):
            lineage_reads.append(a["path"])
            return fixture_frames[a["path"]]
        def bread(s, d):
            bronze_reads.append(d["dataset_id"])
            return raw[d["dataset_id"]]
        with patch.object(lmod,"open_delta",lread), patch.object(bmod,"read_mapped_dataset",bread), \
             patch.object(mod,"resolve_lineage",lmod.resolve_lineage), \
             patch.object(mod,"lookup_bronze",bmod.lookup_bronze):
            outputs,_ = run(mod,plan,fixture_frames,proposals)
        return outputs,lineage_reads,bronze_reads
    old, ol, ob = run_manual(oldm,oldl,oldb,manual_plan)
    new, nl, nb = run_manual(manual,lineage,bronze,manual_plan)
    eq(old,new,"manual artifacts exact schema, rows, evidence SHA and receipt")
    eq(ob,["d1","d2"],"baseline Bronze reads")
    eq(nb,["d1"],"optimized Bronze reads")
    check("_person_lineage" in ol and "_person_lineage" not in nl,"skip unused lineage")
    rows = {json.loads(row)["record_id"]:json.loads(row) for row in new["candidates"][1]}
    eq(set(rows),{3,5,6,7,8,9,10},"reservations, missing-value and priority selection")
    eq(rows[3]["kind"],unit,"priority")
    eq([rows[i]["bronze_status"] for i in [3,5,6,7,8,9,10]],
       ["BRONZE_MATCHED","BRONZE_MATCHED","BRONZE_AMBIGUOUS","LINEAGE_NOT_FOUND",
        "SOURCE_ID_MISSING","BRONZE_NOT_FOUND","BRONZE_NOT_FOUND"],"all evidence statuses")
    for label, plan, fixture, error in [
        ("operation count",dict(manual_plan,total_operations=2),frames,"Operation count mismatch"),
        ("snapshot multiplicity",manual_plan,dict(frames,measurement=measurements.unionByName(
           measurements.filter("measurement_id = 3"))),"Duplicate Silver snapshots"),
    ]:
        try:
            run_manual(manual,lineage,bronze,plan,fixture)
            raise AssertionError("invalid input accepted")
        except RuntimeError as exc:
            check(error in str(exc),label+" rejected")
    print("PASS: B4.1 SPARK REGRESSION")
finally:
    spark.stop()
