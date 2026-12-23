"""PostgreSQL integration test. Operates only on two freshly created databases."""
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
from sqlalchemy import text
from hf_omop_demo.db import get_engine, execute_sql_file, SOURCE_ROOT
from hf_omop_demo import registry_batches as batches, gold
from hf_omop_demo.verification import list_findings, record_decision


@contextmanager
def disposable(name):
    admin = get_engine("postgres")
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.exec_driver_sql(f'CREATE DATABASE "{name}"')
            try:
                db = get_engine(name)
                try:
                    yield db
                finally:
                    db.dispose()
            finally:
                c.exec_driver_sql(f'DROP DATABASE "{name}"')
    finally:
        admin.dispose()


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions to run this test")
    batch = str(uuid4())
    with disposable("hf_review_test_"+uuid4().hex) as dest, disposable(batches._database(batch)) as source:
        batches.initialize(dest)
        with dest.begin() as c:
            c.execute(text("""INSERT INTO registry.batch
             (batch_id,hospital,filename,file_bytes,state,run_id)
             VALUES (:id,'A','test.csv',:data,'review','run')"""),dict(id=batch,data=b'test'))
        execute_sql_file(source, SOURCE_ROOT/'sql'/'00_schema.sql')
        with source.begin() as c:
            gold.set_demo_revision(c)
            c.exec_driver_sql("""INSERT INTO analytics.dq_run(run_id,status,finished_at,summary_json)
                SELECT 'run','COMPLETED',now(),json_build_object('demo_revision',revision)::text
                FROM analytics.bronze_demo_load""")
            c.exec_driver_sql("""INSERT INTO cdm.person
             (person_id,gender_concept_id,year_of_birth,race_concept_id,ethnicity_concept_id)
             SELECT id,0,1970,0,0 FROM generate_series(1,10) AS s(id)""")
            c.exec_driver_sql("""INSERT INTO cdm.condition_occurrence
             (condition_occurrence_id,person_id,condition_concept_id,condition_start_date,condition_type_concept_id)
             SELECT person_id,person_id,0,current_date,0 FROM cdm.person""")
            c.exec_driver_sql("""INSERT INTO analytics.issue_detail
              (run_id,issue_id,person_id,engine,rule_id,category,issue_type,severity,scope,table_name,record_id,evidence_json)
              SELECT 'run',id::text,id,'IQR','IQR_bnp','STATISTICAL','UNIVARIATE_OUTLIER',
              'REVIEW','RECORD','MEASUREMENT',id::text,'{"canonical_value":27}'
              FROM generate_series(1,2) AS s(id)""")
            assert not gold.assess(c,90)['passed']
            first = list_findings(c,'run')[0]

        def vote(user):
            try:
                record_decision(source,first,user,'Checked source fixture')
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(vote,['one','two'])) == [False,True]
        with source.connect() as c:
            row=list_findings(c,'run')[0]
            assert row['verified'] and gold.assess(c,90)['eligible']==9
        record_decision(source,row,'one','Revoke fixture',revoke=True)
        with source.connect() as c:
            assert not gold.assess(c,90)['passed']
            row=list_findings(c,'run')[0]
        record_decision(source,row,'two','Recheck fixture')
        try:
            batches.release(dest,batch,90,reviewer="qa",confirmed=True,expected_count=9,expected_run="run",expected_revision=1)
        except ValueError:
            pass
        else:
            raise AssertionError('Stale revision released')
        snapshot=dict(expected_run='run',expected_count=9,expected_revision=3)
        for threshold, reviewer, confirmed in [(0,"qa",True),(101,"qa",True),(True,"qa",True),(91,"qa",True),(90," ",True),(90,"qa",False)]:
            try:
                batches.release(dest,batch,threshold,reviewer=reviewer,confirmed=confirmed,**snapshot)
            except ValueError:
                continue
            raise AssertionError("Invalid publication allowed")
        assert batches.release(dest,batch,90,reviewer="qa",confirmed=True,**snapshot)==9
        assert batches.list_releases(dest)[0]["released_by"]=="qa"
        assert batches.release(dest,batch,90)==9
        with dest.connect() as c:
            ids=c.exec_driver_sql("SELECT source_row_id FROM registry_gold.omop_person").scalars().all()
            assert sorted(ids)==[1,*range(3,11)]
            assert c.exec_driver_sql("""SELECT count(*) FROM registry_gold.omop_condition_occurrence e
                JOIN registry_gold.omop_person p USING (person_id) WHERE p.source_row_id=e.source_row_id""").scalar_one()==9
    print('PASS: concurrent decisions, revoke, stale release, Gold membership, links and replay')


if __name__=="__main__":
    main()
