"""Execute production membership SQL against SQLite; stub only PostgreSQL infrastructure."""
import sqlite3
import sys
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch

from hf_omop_demo import verification as v


class Adapter:
    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            ATTACH ':memory:' AS analytics;
            ATTACH ':memory:' AS cdm;
            CREATE TABLE cdm.person(person_id integer primary key);
            CREATE TABLE analytics.issue_detail(
                run_id,issue_id,person_id,rule_id,engine,category,severity,scope,issue_type,
                table_name,record_id,event_timestamp,evidence_json);
            CREATE TABLE analytics.cdm_correction(applied_at, rolled_back_at);
        """)
        self.db.executemany("INSERT INTO cdm.person VALUES (?)", [(i,) for i in range(1,335)])
        self.db.commit()
        self.active = 'r'

    def begin(self):
        return nullcontext(self)

    def execute(self, query, args=None):
        self.rows = list(self.db.execute(str(query), args or {}))
        return self

    def exec_driver_sql(self, sql, *args):
        if 'to_regclass' in sql:
            if 'omop_release' in sql:
                return self.execute('SELECT NULL')
            name = 'stat_review_event' if 'stat_review' in sql else 'cdm_correction'
            return self.execute("SELECT EXISTS(SELECT 1 FROM analytics.sqlite_master WHERE name=?)",(name,))
        if 'FROM analytics.dq_run' in sql:
            self.rows = [dict(run_id=self.active,status='COMPLETED',finished_at=10,
                              summary_json='{"demo_revision":"rev"}')]
            return self
        if 'pg_advisory' in sql or 'LOCK TABLE' in sql:
            return self
        return self.execute(sql)

    def scalar_one(self):
        return self.rows[0][0]

    def mappings(self):
        return self

    def first(self):
        return self.rows[0]

    def __iter__(self):
        return iter(self.rows)


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.c = Adapter()
        self.db = self.c.db
        ctx = patch.dict(sys.modules, {'sqlalchemy':SimpleNamespace(text=lambda s:s)})
        ctx.start()
        self.addCleanup(ctx.stop)
        import importlib
        gold = importlib.import_module("hf_omop_demo.gold")
        self.gold = gold
        p = patch.object(gold,'demo_revision',return_value='rev')
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.db.close)
        self.add('a',1)

    def add(self,i,person,sev='REVIEW'):
        self.db.execute("""INSERT INTO analytics.issue_detail VALUES
            ('r',?,?,'IQR_bnp','IQR','STATISTICAL',?,'RECORD','UNIVARIATE_OUTLIER',
              'MEASUREMENT','22',NULL,'{"value":32}')""",(i,person,sev))

    def row(self):
        return v.list_findings(self.c,'r','a')[0]

    def save(self,row=None,undo=False):
        v.record_decision(self.c,row or self.row(),'reviewer','Source checked',revoke=undo)

    def gate(self):
        return self.gold.assess(self.c,90)

    def test_before_verify_revoke(self):
        self.assertEqual(self.gate()['eligible'],333)
        self.save()
        self.assertTrue(self.row()['verified'])
        self.assertEqual(self.gate()['eligible'],334)
        self.save(undo=True)
        self.assertEqual(self.gate()['eligible'],333)
        self.assertEqual(self.gate()['review_revision'],2)

    def test_two_findings(self):
        self.add('b',1)
        self.save()
        self.assertEqual(self.gate()['eligible'],333)

    def test_accepted_risk_alone(self):
        self.db.executescript("CREATE TABLE analytics.cdm_proposal(status); INSERT INTO analytics.cdm_proposal VALUES('accepted_risk');")
        self.assertEqual(self.gate()['eligible'],333)

    def test_unknown_and_severe(self):
        for sev in ['WARNING','ERROR','CRITICAL']:
            self.add(sev,2,sev)
        self.add('info',3,'INFO')
        self.db.execute("UPDATE analytics.issue_detail SET engine='SQL' WHERE issue_id='a'")
        self.assertFalse(v.list_findings(self.c,'r'))
        self.assertEqual(self.gate()['eligible'],332)

    def test_full_run_block(self):
        self.add('global',None,'ERROR')
        self.assertIsNone(self.gate())
        with self.assertRaises(ValueError):
            self.save()

    def test_stale_ui(self):
        old=self.row()
        self.save(old)
        with self.assertRaises(ValueError):
            self.save(old)
        self.save(undo=True)
        with self.assertRaises(ValueError):
            self.save(old)

    def test_changed_evidence(self):
        self.save()
        self.db.execute("UPDATE analytics.issue_detail SET evidence_json='{}'")
        self.assertEqual(self.gate()['eligible'],333)
        with self.assertRaises(ValueError):
            self.save()

    def test_new_run(self):
        self.save()
        self.c.active='r2'
        self.db.execute("UPDATE analytics.issue_detail SET run_id='r2'")
        self.assertEqual(self.gate()['eligible'],333)

    def test_after_change(self):
        for times in [(11,None),(5,12)]:
            self.db.execute('DELETE FROM analytics.cdm_correction')
            self.db.execute('INSERT INTO analytics.cdm_correction VALUES (?,?)',times)
            with self.assertRaises(ValueError):
                self.save()
            self.assertIsNone(self.gate())

    def test_no_reason(self):
        with self.assertRaises(ValueError):
            v.record_decision(self.c,self.row(),'x','short')

    def test_if(self):
        self.db.execute("""UPDATE analytics.issue_detail SET engine='ISOLATION_FOREST',
            rule_id='IF_PATIENT_YEAR_FEATURES',scope='PATIENT_YEAR',table_name='PATIENT_YEAR_FEATURES',
            record_id=NULL,issue_type='MULTIVARIATE_ANOMALY'""")
        self.save()
        self.assertEqual(self.gate()['eligible'],334)

    def test_threshold(self):
        for i in range(2,93):
            self.add(str(i),i)
        self.assertEqual(self.gate()['eligible'],242)
        self.db.execute('DELETE FROM analytics.issue_detail WHERE person_id>34')
        self.assertFalse(self.gate()['passed'])
        self.save()
        self.assertEqual(self.gate()['eligible'],301)
        self.assertTrue(self.gate()['passed'])
        members = list(self.db.execute(v.eligible_sql(True),{'run_id':'r'}))
        self.assertEqual(len(members),301)
        self.assertIn(1,[row[0] for row in members])


if __name__ == '__main__':
    unittest.main()
