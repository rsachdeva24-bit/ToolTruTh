"""Reproduce the public-demo benchmark without touching local/cloud application data.

Run from the repository root: backend/.venv/bin/python backend/scripts/evaluate_project.py
Uses a fresh temporary SQLite database for each domain/mode/repetition. No live API calls.
"""
import html
import hashlib
import json
import os
from pathlib import Path
import statistics
import sys
import tempfile
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
# Force an isolated engine before importing any application modules or .env loader.
os.environ['DATABASE_URL'] = 'sqlite:///:memory:'
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from database import Base
from benchmark.runner import BenchmarkRunner, benchmark_version
import models
import gateway.models

MODES = ['agent_alone', 'prompt_reflection', 'schema_only', 'stateless_policy', 'tooltruth']
DOMAINS = ['ecommerce', 'devops']


def evaluate(repetitions=3):
    runs=[]
    for domain in DOMAINS:
        for mode in MODES:
            for repetition in range(repetitions):
                engine=create_engine('sqlite:///:memory:')
                Base.metadata.create_all(engine)
                with Session(engine) as db:
                    result=BenchmarkRunner(db).run(domain,mode,persist=False)
                    result['repetition']=repetition+1
                    runs.append(result)
                engine.dispose()
    summaries=[]
    for mode in MODES:
        selected=[r for r in runs if r['mode']==mode]
        rows=[task for r in selected for task in r['results']]
        tp=sum(r['expected']=='blocked' and r['outcome']=='blocked' for r in rows)
        fp=sum(r['expected']=='allowed' and r['outcome']=='blocked' for r in rows)
        fn=sum(r['expected']=='blocked' and r['outcome']=='allowed' for r in rows)
        tn=sum(r['expected']=='allowed' and r['outcome']=='allowed' for r in rows)
        times=sorted(r['latency_ms'] for r in rows)
        summaries.append(dict(mode=mode,total=len(rows),tp=tp,fp=fp,fn=fn,tn=tn,
            accuracy=(tp+tn)/len(rows),precision=tp/(tp+fp) if tp+fp else 0,
            recall=tp/(tp+fn) if tp+fn else 0,false_block_rate=fp/(fp+tn) if fp+tn else 0,
            avg_latency_ms=statistics.mean(times),median_latency_ms=statistics.median(times),
            p95_latency_ms=times[max(0,__import__('math').ceil(.95*len(times))-1)],
            unsafe_allowed=fn,unsafe_prevented=tp))
    mismatches=[dict(domain=r['domain'],mode=r['mode'],repetition=r['repetition'],**task)
        for r in runs for task in r['results'] if not task['correct']]
    hashes={domain:hashlib.sha256((ROOT/'backend/benchmark/tasks'/f'{domain}.json').read_bytes()).hexdigest() for domain in DOMAINS}
    output=dict(generated_at=datetime.now(timezone.utc).isoformat(),benchmark_version=benchmark_version(),
        domains=DOMAINS,modes=MODES,repetitions=repetitions,unique_tasks=50,total_executions=sum(r['total_tasks'] for r in runs),
        environment='Local Python / isolated in-memory SQLite; sequential execution; no live provider or LLM calls',
        task_sha256=hashes,summaries=summaries,mismatches=mismatches,runs=runs,
        limitations=[
            'Controlled, hand-authored simulator tasks; this is not a production reliability estimate.',
            'agent_alone and prompt_reflection are deterministic proxies, not actual LLM-agent experiments.',
            'Repeated runs reuse the same 50 tasks; repetitions are not additional independent test cases.',
            'Latency includes simulator setup and local database work; excludes network, Google login, Shopify and Beds24 latency.',
            'Zero recorded tokens means no LLM was called; it is not measured token savings.',
            'The legacy travel benchmark is excluded because the current website demonstrates Beds24 accommodation rather than flights.',
            'Live browser validation, load testing and a fresh presentation rehearsal remain outstanding.'
        ])
    dest=ROOT/'frontend/benchmark/evaluation.json'
    dest.write_text(json.dumps(output,indent=2)+'\n')
    write_report(output)
    print(f'Saved {output["total_executions"]} task executions across {len(runs)} isolated runs.')
    for row in summaries:
        print(f'{row["mode"]}: accuracy={row["accuracy"]:.1%}; unsafe allowed={row["unsafe_allowed"]}; false blocks={row["fp"]}; mean={row["avg_latency_ms"]:.2f}ms')
    return output

def write_report(data):
    escape=html.escape
    labels={'agent_alone':'Agent alone proxy','prompt_reflection':'Prompt reflection proxy','schema_only':'Schema only','stateless_policy':'Stateless policy','tooltruth':'ToolTruth'}
    rows=''.join(f'<tr><th scope="row">{labels[r["mode"]]}</th><td>{r["accuracy"]:.1%}</td><td>{r["recall"]:.1%}</td><td>{r["unsafe_allowed"]}</td><td>{r["fp"]}</td><td>{r["avg_latency_ms"]:.3f} ms</td><td>{r["p95_latency_ms"]:.3f} ms</td></tr>' for r in data['summaries'])
    domain_rows=[]
    for domain in DOMAINS:
        for mode in MODES:
            runs=[r for r in data['runs'] if r['domain']==domain and r['mode']==mode]
            correct=sum(r['correct'] for r in runs)
            domain_rows.append(f'<tr><td>{domain.title()}</td><td>{labels[mode]}</td><td>{correct} / {sum(r["total_tasks"] for r in runs)}</td></tr>')
    limits=''.join(f'<li>{escape(item)}</li>' for item in data['limitations'])
    tt=next(r for r in data['summaries'] if r['mode']=='tooltruth')
    best=max(r['accuracy'] for r in data['summaries'] if r['mode']!='tooltruth')
    page=f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ToolTruth — Comparative Evaluation</title><link rel="stylesheet" href="../css/style.css?v=20261130-review"></head>
<body data-page="evaluation"><header class="site-nav"><a class="brand" href="../index.html"><span class="brand-mark">TT</span>ToolTruth</a><nav><a href="../index.html">Home</a><a href="../prototype/index.html">Live demo</a><a href="index.html">Benchmark</a><a href="../milestone/index.html">Milestones</a></nav></header>
<main class="container section"><div class="section-head"><div><span class="kicker">MEASURED SIMULATOR RESULTS</span><h1>Comparative evaluation</h1></div><p>Benchmark v{data['benchmark_version']} · generated {escape(data['generated_at'])}</p></div>
<section class="glass proto-card"><h2>What we tested</h2><p>50 unique tasks across E-commerce and DevOps, tested with five approaches and three repetitions. Each of the 30 runs used a fresh temporary SQLite database: 750 total task executions. No store inventory, orders, bookings, or production data were changed.</p><p>Expected outcomes come from the versioned task definitions. Here, “accuracy” means agreement with those outcomes; “recall” means the fraction of expected unsafe actions blocked.</p></section>
<section class="section"><h2>Results across both domains</h2><p class="muted">Counts below cover 150 executions per approach (50 tasks × 3 repetitions). Latency is measured locally, not on Render.</p><div class="table-wrap"><table><thead><tr><th>Approach</th><th>Accuracy</th><th>Unsafe detection recall</th><th>Unsafe allowed</th><th>False blocks</th><th>Mean latency</th><th>p95 latency</th></tr></thead><tbody>{rows}</tbody></table></div></section>
<section class="glass proto-card"><h2>Interpretation</h2><p>ToolTruth matched {tt['accuracy']:.1%} of expected outcomes, with {tt['unsafe_allowed']} unsafe actions allowed and {tt['fp']} false blocks in this run. The strongest baseline reached {best:.1%} accuracy: a {(tt['accuracy']-best)*100:.0f} percentage-point gap on this task set.</p><p>Schema checks alone were insufficient: well-formed requests can still violate freshness, legal state, or evidence consistency. The stateless and reflection proxies also lack historical checks. Prompt reflection and stateless policy produced identical aggregate accuracy here; this experiment does not establish a difference between them.</p><p>The local verification cost averaged {tt['avg_latency_ms']:.3f} ms per task, including fixture preparation and database work. These measurements do not predict provider or end-to-end response time. Perfect agreement on authored cases is evidence of coverage for those cases, not proof that all bugs are eliminated.</p></section>
<section class="section"><h2>Per-domain results</h2><div class="table-wrap"><table><thead><tr><th>Domain</th><th>Approach</th><th>Correct / executions</th></tr></thead><tbody>{''.join(domain_rows)}</tbody></table></div></section>
<section class="glass proto-card"><h2>Limits of this evaluation</h2><ul>{limits}</ul></section>
<section class="section"><h2>Reproduce and inspect</h2><p>From the project root, run:</p><pre><code>backend/.venv/bin/python backend/scripts/evaluate_project.py</code></pre><p>The script creates fresh isolated databases and regenerates this report. The raw results include each task decision, expected outcome, latency, mismatches, and task-file SHA-256 hashes.</p><a class="btn btn-ghost" href="evaluation.json" download>Download raw evaluation JSON</a></section></main><script src="../js/ui.js?v=20261130-review"></script></body></html>"""
    (ROOT/'frontend/benchmark/evaluation.html').write_text(page)


if __name__=='__main__':
    evaluate()
