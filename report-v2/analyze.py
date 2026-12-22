from pathlib import Path
import pandas as p,numpy as np,json
d=Path(__file__).resolve().parents[1]/'outputs/runs/docker_20261220/runs/report_validation'
def read(f):return p.read_csv(d/(f+'.csv'))
rows=[]
for f in sorted((d/'scale').glob('*.json')):
 x=json.loads(f.read_text())
 if x['seed']==100:continue
 z=x['stages']
 s=np.array(x['samples_s_rss_cpu_read_write_db_bytes'])
 rows.append(dict(n=x['source_rows'],a=x['arm'],seed=x['seed'],time=x['elapsed_s'],rss=x['process_peak_mib'],db=max(s[:,5])/2**20,outrows=sum(x['gold_rows'].values()),**z))
t=p.DataFrame(rows)
print(t.groupby(['a','n']).median().round(3).to_string())
for a in ('B1','B2'):
 w=t[t.a==a].pivot(index='seed',columns='n',values='time')
 print(a,(w/w.shift(axis=1)).median(),w.round(3))
for a in ('coma','rules_100'):
 b=read(a) if a=='coma' else p.read_json(d/'rules_100.jsonl',lines=True)
 print(b.groupby('case')[['top1','macro_f1']].mean().round(4),b.top1.mean())
print(read('queue').groupby('method')[['high_left','repaired','unsafe']].mean())
g=read('diagnosis')
print(g[g.expected.notna()].groupby(['rows','arm'])[['correct','delay','diagnosis_us']].mean())
print(read('iqr').groupby('method').mean())
print(read('masked').groupby('arm').exact.mean(),read('stream').groupby('rows').delta_pct.median())
print(read('dqd').groupby('rule')[['dqd','project','injected']].sum())
print(read('corrections').groupby('arm').mean().to_string())
db=read('scale/postgres')
records=[]
for path in sorted((d/'scale').glob('10[1-5]*.json')):
 x=json.loads(path.read_text())
 sm=np.array(x['samples_s_rss_cpu_read_write_db_bytes'])
 y=db[db.seconds.between(sm[0,0],sm[-1,0])]
 record=dict(n=x['source_rows'],arm=x['arm'],seed=x['seed'],T=x['elapsed_s'],speed=x['source_rows']/x['elapsed_s'],no_gen=x['elapsed_s']-x['ingestion']['source_generation_s'],gen=x['ingestion']['source_generation_s'],gold=x['gold_rows']['person'],before=x.get('initial_dq',{}).get('issues',x.get('initial_issues')),after=x.get('final_dq',{}).get('issues',x.get('final_issues')),samples=len(y),dbmax=y.bytes.max()/2**20,work=(y.bytes-y.inactive_file).max()/2**20,cpu=(y.cpu_usec.max()-y.cpu_usec.min())/1e6/(y.seconds.max()-y.seconds.min()) if len(y)>1 else None)
 records.append(record)
q=p.DataFrame(records)
q.to_csv(Path(__file__).parent/'data/scale.csv',index=False)
print(q.groupby(['arm','n']).median().round(3).to_string())
print(q.groupby(['arm','n']).gold.agg(['min','max']))
print(g.groupby(['rows','arm']).agg({'tp':'sum','fp':'sum','fn':'sum','flag':'count','correct':'sum'}))
print(read('release').groupby(['arm','policy','rate']).reviews.sum().to_string())
print(read('dqd').groupby('rule').default_percent.mean())
print(read('replay').groupby(['arm','status']).size())
print(read('mapping').columns)
print(read('mapping')[['top1_slot_accuracy','macro_f1','unit_accuracy']].mean())
print(read('overhead').groupby(['rows','arm']).elapsed_s.median())
print(read('names').groupby('threshold')[['top1','macro_f1']].mean())
for s in (100000,1000000,10000000):
 a=q[q.n==s].pivot(index='seed',columns='arm',values='T')
 print(s,(a.B2-a.B1).median(),(a.B2/a.B1).median())
print(read('dqd').groupby('rule').default_exceeded.sum())
print(read('release').groupby(['rate','arm','policy']).removed.sum().unstack())
print(read('queue').groupby('method').high_reviewed.agg(['min','max']))
print(read('incidents').groupby('arm').alert.count())
sample=json.loads((d/'scale/102_B2_10000000.json').read_text())
s=np.asarray(sample['samples_s_rss_cpu_read_write_db_bytes'])
a=p.DataFrame(dict(second=s[:,0]-s[0,0],rss=s[:,1]/2**20,db=s[:,5]/2**20))
a.to_csv(Path(__file__).parent/'data/trace.dat',sep=' ',index=False,float_format='%.3f')
print(a.describe())
print(a.iloc[::35])
print(sample['stages'])
print(read('injections').groupby(['arm','rate'])[['tp','fp','fn']].sum())
print(read('priority').groupby('method').high_left.mean())
rel=read('release')
print(rel[rel.policy=='limited'].groupby(['rate','arm'])[['expected','correct','wrong','passed']].sum())
print(read('conversion_cases')[['variant','arm','expected','observed','correct']])
assert len(q)==30 and len(t)==30 and len(g)==840 and len(rel)==2160
assert not q.duplicated(['seed','arm','n']).any()

# E4: totals refer to distinct case groups within one trial.
corrections = read('corrections')
assert not corrections.duplicated(['arm', 'seed']).any()
by_arm = corrections.groupby('arm')
assert by_arm.size().eq(10).all()
assert by_arm.nunique().drop(columns='seed').eq(1).all().all()
repair = by_arm.first().drop(columns='seed')
repair['common_correct'] = repair.source + repair.dedup
repair['all_correct'] = repair.common_correct + repair.bounds + repair.duration
repair['common_pct'] = 100 * repair.common_correct / 100
repair['all_pct'] = 100 * repair.all_correct / 200
repair['incorrect_changes'] = repair.wrong_rare + repair.overwritten + repair.ambiguous_changed
print('E4: per trial, 100 shared cases, 200 correctable cases, 300 protected cases')
print(repair.to_string())

# E8: missing times on wrong diagnoses must never be replaced with zero.
events = g[g.expected.notna()]
assert events.diagnosis_us.notna().eq(events.correct).all()
times = events.pivot(index=['rows', 'seed', 'case', 'expected'], columns='arm', values='diagnosis_us')
assert len(times) == 210 and times.M1.notna().all()
print('E8: paired diagnosis times (microseconds) for cases both arms got right')
for size, group in [*times.groupby(level='rows'), ('all', times)]:
    paired = group.dropna(subset=['M0', 'M1'])
    print(size, len(paired), 'of', len(group), 'M0', paired.M0.mean(),
          'M1', paired.M1.mean(), 'delta', (paired.M1 - paired.M0).mean(),
          'M1 all', group.M1.mean())
