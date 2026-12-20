"""Aggregate the archived benchmark independently of the Docker cohort."""
from pathlib import Path
import pandas as pd
root = Path(__file__).parent/'data/hybrid'
x = pd.concat(pd.read_csv(path) for path in sorted(root.glob('summary*.csv')))
keys = ['mode','system1_backend']
assert not x.duplicated(keys+['case']).any()
assert x.groupby(keys).size().eq(6).all() and len(x)==42
x['hard']=x.top1_slot_accuracy.where(x['case'].str.contains('unseen|blind'))
cols=['top1_slot_accuracy','macro_f1','unit_accuracy','date_format_accuracy','ece','escalation_rate','latency_ms','output_tokens','hard']
print(x.groupby(keys)[cols].mean().round(6).to_string())
print(x.groupby(keys)[['n_columns','escalated_cols','output_tokens']].sum())
print(x[x.system1_backend.str.contains('ultra')][['mode','case','top1_slot_accuracy','unit_accuracy','escalated_cols']].to_string(index=False))
scale = pd.read_csv(root/'scalability_20261209_022017.csv')
assert scale.n_rows.tolist()==[10000,100000,1000000]
assert scale.status.eq('OK').all()
assert scale.filter(items=['cdm_person','cdm_condition_occurrence','cdm_measurement','cdm_drug_exposure']).sum(axis=1).equals(scale.cdm_total_rows)
print(scale[['n_rows','cdm_total_rows','bronze_copy_s','profile_o1_s','agent_hybrid_s','agent_input_tokens','agent_output_tokens','sql_transform_s','peak_rss_mb']].to_string(index=False))
