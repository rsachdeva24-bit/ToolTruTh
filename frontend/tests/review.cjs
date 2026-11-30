// Regression checks for the evaluation demo's compact results and history controls.
const fs=require('node:fs'),path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'../prototype/prototype.js'),'utf8');
var results=[],failure=null,finished=false;
function assert(ok,label){if(!ok)throw Error(label);results.push(label);}
var nodes={};
var $=id=>nodes[id];
var escapeHtml=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
var when=value=>value||'—';
var currentCertificate,shopifyOrder=null,beds24Booking=null;
function decisionClass(d){return d==='allow'?'allow':d==='block'?'block':'request';}
eval(source.slice(source.indexOf('  function withChange('),source.indexOf('  function renderCertificate(')));
eval(source.slice(source.indexOf('  function renderResult('),source.indexOf('  const when =')));
var rows=[],request=async()=>({readings:rows});
function box(){var prev={},next={};return {innerHTML:'',prev,next,querySelector:s=>s.includes('prev')?prev:next};}
async function run(){
 nodes['live-history']=box();var h=nodes['live-history'];
 rows=Array.from({length:12},(_,i)=>({time:'reading-'+i,available:12-i,price:999,source:'shopify'}));
 await loadHistory('TT-001');
 assert(h.innerHTML.includes('1–5 of 12 readings')&&!h.innerHTML.includes('reading-5</td>'),'History initially renders only the first five readings');
 h.next.onclick();assert(h.innerHTML.includes('6–10 of 12 readings'),'Next advances history without losing earlier readings');
 h.next.onclick();assert(h.innerHTML.includes('11–12 of 12 readings')&&h.innerHTML.includes('data-history-next disabled'),'Last page shows the remainder and disables Next');
 h.next.onclick();assert(h.innerHTML.includes('11–12 of 12 readings'),'Next cannot advance beyond the final page');
 h.prev.onclick();assert(h.innerHTML.includes('6–10 of 12 readings'),'Previous returns to the correct page');
 rows=[];await loadHistory('empty');assert(h.innerHTML.includes('No readings yet.')&&h.innerHTML.includes('0–0 of 0 readings'),'Empty history is clear and bounded');
 for(var id of ['run-id','result','certificate-card','generate-cert','download-cert'])nodes[id]={innerHTML:'',hidden:false,disabled:false};
 renderResult({provider:'beds24',decision:'request_more_evidence',reason:'Beds24 authentication failed. Check the refresh token.',checks:[],agent_feedback:{next_step:'Wait for competing claims to expire'}});
 assert(nodes.result.innerHTML.includes('Check the provider connection')&&!nodes.result.innerHTML.includes('Wait for competing claims'),'Authentication failures show relevant connection guidance');
 renderResult({provider:'shopify',decision:'allow',entity_id:'TT-001',checks:[{name:'stock',passed:true}],evidence_nodes:[]});
 assert(nodes.result.innerHTML.includes('<details class="disclosure"><summary>Inventory history'),'History is collapsed until requested');
 assert(nodes.result.innerHTML.includes('<details class="disclosure" ><summary>Rules evaluated'),'Successful rule lists stay collapsed');
 renderResult({provider:'shopify',decision:'block',entity_id:'TT-001',checks:[{name:'stock',passed:false,reason:'Too many units',evidence:[]}],evidence_nodes:[]});
 assert(nodes.result.innerHTML.includes('<details class="disclosure" open><summary>Rules evaluated'),'Failed rules expand to explain the block');
}
run().then(()=>finished=true,e=>{failure=e.stack;finished=true;});
setImmediate(()=>{if(failure||!finished){console.error(failure||'Did not finish');process.exitCode=1;}else console.log(results.join('\n'));});
