"""Bake current milestone data into both pages; JS enhances the same content."""
from pathlib import Path
import json
import html
import re
from datetime import date
ROOT=Path(__file__).resolve().parents[2]
front=ROOT/'frontend'
raw=(front/'js/milestone-data.js').read_text()
data=json.loads(raw.split('window.TOOLTRUTH_MILESTONES = ',1)[1].rstrip().removesuffix(';'))
phases=data['phases']
esc=html.escape
completed=sum(p['status']=='complete' for p in phases)
total=sum(len(p['items']) for p in phases)
done=sum(i['complete'] for p in phases for i in p['items'])
start=min(date.fromisoformat(p['start']) for p in phases)
end=max(date.fromisoformat(p['end']) for p in phases)
days=(end-start).days+1
width=max(620,days*10)
summary=f'<section class="glass milestone-summary" id="milestone-summary" aria-label="Current project progress"><div><strong>{completed} / {len(phases)}</strong><span>Phases complete</span></div><div><strong>{done} / {total}</strong><span>Deliverables complete</span></div><div><strong>{esc(data["updated"])}</strong><span>Last reviewed</span></div><p>Final browser/performance validation and presentation rehearsal remain open.</p></section>'
chart=f'<div class="delivery-gantt" style="--timeline-width:{width}px" role="table" aria-label="Project schedule and delivery progress"><div class="timeline-header" role="row"><div class="timeline-label" role="columnheader">Milestone / progress</div><div class="timeline-dates" role="columnheader">'
from datetime import timedelta
for day in range(0,days,7):
 chart+=f'<span class="timeline-tick" style="left:{day/days*100:.5f}%;width:{min(7,days-day)/days*100:.5f}%">{(start+timedelta(days=day)).strftime("%d %b")}</span>'
chart+='</div></div>'
for p in phases:
 progress=round(100*sum(i['complete'] for i in p['items'])/len(p['items']))
 left=(date.fromisoformat(p['start'])-start).days/days*100
 span=((date.fromisoformat(p['end'])-date.fromisoformat(p['start'])).days+1)/days*100
 label='Complete' if p['status']=='complete' else 'Final work remaining'
 chart+=f'<div class="timeline-row" role="row"><div class="timeline-label" role="rowheader"><strong>{p["n"]}. {esc(p["title"])}</strong><small>{progress}% · {label}</small></div><div class="timeline-track" role="cell" aria-label="{esc(p["title"])}: {p["start"]} to {p["end"]}, {progress}% complete"><div class="timeline-bar {p["status"]}" style="left:{left:.5f}%;width:{span:.5f}%"><span class="timeline-fill" style="width:{progress}%"></span><b>{progress}%</b></div></div></div>'
chart+='</div><p class="muted timeline-caption">Original planned dates: 10 August to 13 December 2026. Bars show deliverable progress; scroll horizontally for the complete schedule.</p>'
for name,prefix in [('index.html',''),('milestone/index.html','../')]:
 cards=''
 for p in phases:
  delivered=sum(i['complete'] for i in p['items'])
  label='Complete' if p['status']=='complete' else 'Final work remaining'
  items=''.join(f'<li class="{"delivered" if i["complete"] else "remaining"}"><span aria-hidden="true">{"✓" if i["complete"] else "○"}</span> {esc(i["title"])}<small>{"Complete" if i["complete"] else "Remaining"}</small></li>' for i in p['items'])
  report=f'<p><a href="{prefix}{p["report"]}">Read the completed evaluation</a></p>' if p.get('report') else ''
  cards+=f'<article class="milestone-card glass" data-status="{p["status"]}"><div class="milestone-number">{p["n"]}</div><div class="milestone-content"><div class="milestone-top"><span class="milestone-week">{esc(p["weeks"])} · original plan</span><span class="milestone-status" data-status="{p["status"]}">{label}</span></div><h2>{esc(p["title"])}</h2><p>{esc(p["desc"])}</p>{report}<progress class="milestone-progress" max="{len(p["items"])}" value="{delivered}" aria-label="{esc(p["title"])} deliverables"></progress><ul class="milestone-deliverables">{items}</ul></div></article>'
 path=front/name;s=path.read_text()
 s=re.sub(r'<section class="glass milestone-summary" id="milestone-summary".*?</section>','',s,flags=re.S)
 s=re.sub(r'<section class="milestone-timeline" id="milestones">.*?</section>',lambda m:summary+'<section class="milestone-timeline" id="milestones">'+cards+'</section>',s,flags=re.S)
 s=re.sub(r'(<div id="gantt"[^>]*>).*?(</div>\s*<div class="gantt-legend">)',lambda m:m[1]+chart+m[2],s,flags=re.S)
 path.write_text(s)
print(f'Rendered {completed}/{len(phases)} phases and {done}/{total} deliverables, plus a built-in Gantt on both pages.')
