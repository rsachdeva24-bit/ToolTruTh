(() => {
  const data = window.TOOLTRUTH_MILESTONES;
  if (!data) return;
  const phases = data.phases;
  const progress = p => Math.round(100 * p.items.filter(i => i.complete).length / p.items.length);
  const statusLabel = value => value === 'complete' ? 'Complete' : 'Final work remaining';
  function renderCards() {
    const host = document.getElementById('milestones');
    if (!host) return;
    const complete = phases.filter(p => p.status === 'complete').length;
    const total = phases.reduce((n,p) => n + p.items.length,0);
    const delivered = phases.reduce((n,p) => n + p.items.filter(i => i.complete).length,0);
    document.getElementById('milestone-summary')?.remove();
    host.insertAdjacentHTML('beforebegin', `<section class="glass milestone-summary" id="milestone-summary" aria-label="Current project progress">
      <div><strong>${complete} / ${phases.length}</strong><span>Phases complete</span></div>
      <div><strong>${delivered} / ${total}</strong><span>Deliverables complete</span></div>
      <div><strong>${data.updated}</strong><span>Last reviewed</span></div>
      <p>Progress is based on the listed deliverables, not elapsed time. Final browser/performance validation and presentation rehearsal are still open.</p>
    </section>`);
    host.innerHTML = phases.map(p => `<article class="milestone-card glass" data-status="${p.status}">
      <div class="milestone-number">${p.n}</div><div class="milestone-content">
        <div class="milestone-top"><span class="milestone-week">${p.weeks} · original plan</span><span class="milestone-status" data-status="${p.status}">${statusLabel(p.status)}</span></div>
        <h2>${p.title}</h2><p>${p.desc}</p>${p.report ? `<p><a href="${location.pathname.includes('/milestone/') ? '../' : ''}${p.report}">Read the completed evaluation</a></p>` : ''}
        <progress class="milestone-progress" max="${p.items.length}" value="${p.items.filter(i=>i.complete).length}" aria-label="${p.title} deliverables"></progress>
        <ul class="milestone-deliverables">${p.items.map(i=>`<li class="${i.complete?'delivered':'remaining'}"><span aria-hidden="true">${i.complete?'✓':'○'}</span> ${i.title}<small>${i.complete?'Complete':'Remaining'}</small></li>`).join('')}</ul>
      </div></article>`).join('');
  }
  function renderGantt(view = 'Week') {
    const host = document.getElementById('gantt');
    if (!host) return;
    const dayMs = 86400000;
    const parse = value => Date.parse(value + 'T00:00:00Z');
    const start = Math.min(...phases.map(p => parse(p.start)));
    const end = Math.max(...phases.map(p => parse(p.end))) + dayMs;
    const totalDays = Math.round((end - start) / dayMs);
    const step = view === 'Day' ? 1 : view === 'Month' ? 28 : 7;
    const width = Math.max(620, totalDays * (view === 'Day' ? 26 : view === 'Month' ? 5 : 10));
    const label = stamp => new Date(stamp).toLocaleDateString('en-GB', {
      day:'numeric', month:'short', timeZone:'UTC'
    });
    const ticks = [];
    for (let day = 0; day < totalDays; day += step) {
      ticks.push(`<span class="timeline-tick" style="left:${day/totalDays*100}%;width:${Math.min(step,totalDays-day)/totalDays*100}%">${label(start+day*dayMs)}</span>`);
    }
    host.innerHTML = `<div class="delivery-gantt" style="--timeline-width:${width}px" role="table" aria-label="Project schedule and delivery progress">
      <div class="timeline-header" role="row"><div class="timeline-label" role="columnheader">Milestone / progress</div><div class="timeline-dates" role="columnheader">${ticks.join('')}</div></div>
      ${phases.map(p => {
        const left = (parse(p.start)-start)/(end-start)*100;
        const span = (parse(p.end)+dayMs-parse(p.start))/(end-start)*100;
        const percent = progress(p);
        return `<div class="timeline-row" role="row"><div class="timeline-label" role="rowheader"><strong>${p.n}. ${p.title}</strong><small>${percent}% · ${statusLabel(p.status)}</small></div>
          <div class="timeline-track" role="cell" aria-label="${p.title}: ${label(parse(p.start))} to ${label(parse(p.end))}, ${percent}% of deliverables complete">
            <div class="timeline-bar ${p.status}" style="left:${left}%;width:${span}%" title="${p.title}: ${p.start} to ${p.end}. ${percent}% complete."><span class="timeline-fill" style="width:${percent}%"></span><b>${percent}%</b></div>
          </div></div>`;
      }).join('')}
    </div><p class="muted timeline-caption">Original planned dates: ${label(start)} to ${label(end-dayMs)} 2026. Bars show delivery progress; scroll horizontally to inspect the schedule.</p>`;
    const buttons = document.querySelectorAll('[data-view]');
    buttons.forEach(button => {
      button.setAttribute('aria-pressed', String(button.dataset.view === view));
      button.onclick = () => renderGantt(button.dataset.view);
    });
  }
  document.addEventListener('DOMContentLoaded',()=>{renderCards();renderGantt();});
})();
