"""Durable checkpoints under abrupt worker exit and honest memory accounting."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from benchmark.pipeline.checkpoints import checkpointed_call, read_progress, memory_summary, completed_dq_metrics


class CheckpointTests(unittest.TestCase):
    def test_abrupt_exit_keeps_completed_sql_and_identifies_interrupted_feature_phase(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)/'progress.json'
            checkpointed_call(path, 'sql_rules', lambda: 33)
            environment = dict(os.environ)
            environment['PYTHONPATH'] = str(Path(__file__).resolve().parents[1]/'src')
            command = "import os,sys; from benchmark.pipeline.checkpoints import checkpointed_call; checkpointed_call(sys.argv[1],'feature_preparation',lambda:os._exit(137))"
            child = subprocess.run([sys.executable,'-c',command,str(path)], env=environment)
            self.assertEqual(child.returncode,137)
            progress = read_progress(path)
            self.assertEqual(progress['sql_rules']['status'],'COMPLETED')
            self.assertEqual(progress['feature_preparation']['status'],'RUNNING')
            recovered = completed_dq_metrics(progress)
            self.assertIn('sql_rules_s',recovered)
            self.assertNotIn('anomaly_with_preparation_s',recovered)

    def test_crash_does_not_present_old_275mib_as_full_peak(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)/'samples.jsonl'
            samples = [dict(n=1000000,memory_bytes=5*1024**3,stats={'Name':'hf-pipeline-worker-test'}),
                       dict(n=10000000,memory_bytes=9*1024**3,stats={'Name':'hf-pipeline-worker-other'})]
            path.write_text('\n'.join(json.dumps(s) for s in samples))
            stages = [{'stage':'bronze_profile','worker_rss_peak_sampled_mb':275}]
            metrics = memory_summary(stages,'CRASHED',path,1000000)
            self.assertIsNone(metrics['worker_processing_peak_rss_mib'])
            self.assertEqual(metrics['worker_recorded_stages_peak_rss_mib'],275)
            self.assertEqual(metrics['worker_container_peak_sampled_mib'],5120)
            self.assertFalse(metrics['worker_rss_measurement_complete'])


if __name__ == '__main__':
    unittest.main()
