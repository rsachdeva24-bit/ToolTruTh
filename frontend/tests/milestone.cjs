const fs=require('node:fs'),path=require('node:path');
var location={pathname:'/milestone/index.html'},window=globalThis,results=[],failure=null,finished=false;
function assert(ok,label){if(!ok)throw Error(label);results.push(label);}
eval(fs.readFileSync(path.join(__dirname,'../js/milestone-data.js'),'utf8'));
var cards={innerHTML:'',insertAdjacentHTML:(where,s)=>summary=s},summary='',chartHost={innerHTML:''},ready;
var document={getElementById:id=>id==='milestones'?cards:id==='gantt'?chartHost:null,
 addEventListener:(e,fn)=>ready=fn,querySelectorAll:()=>[]};
var buttons=[{dataset:{view:'Week'},setAttribute(k,v){this[k]=v;}},{dataset:{view:'Day'},setAttribute(k,v){this[k]=v;}}];
document.querySelectorAll=()=>buttons;
eval(fs.readFileSync(path.join(__dirname,'../js/milestone.js'),'utf8'));
ready();
assert(TOOLTRUTH_MILESTONES.phases.filter(p=>p.status==='complete').length===6,'Six delivered phases are complete after the recorded evaluation');
assert(summary.includes('27 / 29')&&summary.includes('6 / 7'),'Summary counts reflect the actual deliverable checklist');
assert(cards.innerHTML.includes('Read the completed evaluation')&&cards.innerHTML.includes('Final browser and performance validation'),'Completed evaluation is linked while final validation remains open');
assert((chartHost.innerHTML.match(/timeline-bar complete/g)||[]).length===6,'Six completed milestones are visible as completed Gantt bars');
assert(chartHost.innerHTML.includes('60%')&&chartHost.innerHTML.includes('Final work remaining'),'Remaining final work is visible on the timeline');
assert(chartHost.innerHTML.includes('role="table"')&&chartHost.innerHTML.includes('role="rowheader"'),'Gantt exposes labelled accessible rows without an external chart library');
var week=chartHost.innerHTML;
buttons[1].onclick();assert(chartHost.innerHTML!==week&&buttons[1]['aria-pressed']==='true','Day zoom redraws the schedule and updates the selected control');
console.log(results.join('\n'));
