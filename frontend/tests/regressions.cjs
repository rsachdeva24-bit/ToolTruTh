// Run with: node frontend/tests/regressions.cjs
const fs = require('node:fs');
const path = require('node:path');
const root = path.resolve(__dirname, '..');
const sources = Object.fromEntries([
  'js/archive.js', 'js/api.js', 'js/admin.js', 'benchmark/benchmark.js'
].map(file => [file, fs.readFileSync(path.join(root, file), 'utf8')]));

var results = [];
function assert(value, label) {if (!value) throw Error(label); results.push(label);}
function element(value='') {return {value, style:{},dataset:{},classList:{toggle(){}},innerHTML:'',textContent:'',disabled:false,children:[],
 addEventListener(){},setAttribute(){},replaceChildren(...children){this.children=children;this.innerHTML='';},
 insertAdjacentHTML(){},querySelector(){return submit;}, reset(){}};}
var store={}; var sessionStorage={getItem:k=>store[k],setItem:(k,v)=>store[k]=v,removeItem:k=>delete store[k]};
var window=globalThis; var location={}; var callbacks=[];var submit=element();var nodes={};
var document={getElementById:id=>nodes[id]||null,querySelector:()=>null,createElement:()=>element(),
 addEventListener:(type,fn)=>{if(type==='DOMContentLoaded')callbacks.push(fn);}};
var TOOLTRUTH_CONFIG={STATIC_VERSIONS:[{title:'Sample'}],DEMO_MODE:false,MAX_FILE_SIZE_MB:25,API_BASE_URL:'http://test'};
var ToolTruthAPI;
async function run(){
 nodes={'archive-list':element()};callbacks=[];
 ToolTruthAPI={versions:async()=>[]};
 eval(sources['js/archive.js']);await callbacks[0]();
 assert(nodes['archive-list'].innerHTML.includes('No published versions yet.'),'Empty remote archive hides sample entries');
 
 nodes={run:element(),domain:element('ecommerce'),mode:element('tooltruth'),metrics:element(),rows:element()};
 nodes.rows.innerHTML='old results';
 ToolTruthAPI={runBenchmark:async()=>{throw Error('Sign in again');}};
 eval(sources['benchmark/benchmark.js']);await nodes.run.onclick();
 assert(nodes.metrics.children[0].textContent==='Sign in again','Benchmark displays server error');
 assert(nodes.rows.innerHTML==='' && !nodes.run.disabled,'Benchmark clears stale results and unlocks button');
 ToolTruthAPI.runBenchmark=async()=>({results:[{task_id:'<img>',expected:'allow',outcome:'allow',correct:true}],task_success_rate:1});
 await nodes.run.onclick();
 assert(nodes.rows.innerHTML.includes('&lt;img&gt;'),'Benchmark escapes result fields');
 
 var xhr;
 var FormData=function(){this.append=()=>{};};
 window.FormData=FormData;
 window.XMLHttpRequest=function(){xhr=this;this.upload={};this.open=()=>{};this.setRequestHeader=()=>{};this.send=()=>{};};
 eval(sources['js/api.js']);ToolTruthAPI=window.ToolTruthAPI;
 store[ToolTruthAPI.tokenKey]='old-token';
 var upload=ToolTruthAPI.upload({}).catch(e=>e.message);
 xhr.status=401;xhr.responseText='{"detail":"Not authenticated"}';xhr.onload();
 assert((await upload).includes('expired') && !store[ToolTruthAPI.tokenKey],'Upload expires invalid admin token');
 upload=ToolTruthAPI.upload({}).catch(e=>e.message);
 xhr.status=200;xhr.responseText='bad-json';xhr.onload();
 assert((await upload).includes('invalid response'),'Malformed upload response rejects rather than hanging');
 upload=ToolTruthAPI.upload({}).catch(e=>e.message);
 xhr.status=413;xhr.responseText='{"detail":"File too large"}';xhr.onload();
 assert(await upload==='File too large','Upload errors display readable API detail');
 
 callbacks=[];nodes={};
 for (var id of ['file-input','folder-input','drop-zone','file-name','upload-status','publish-form','date','title','slug','version','authors','summary','toast'])nodes[id]=element(id+' value');
 store[ToolTruthAPI.tokenKey]='valid';
 var uploads=0,publishes=0,release;
 ToolTruthAPI={tokenKey:'tooltruth_admin_token',versions:async()=>[],upload:()=>{uploads++;return new Promise(r=>release=r);},publish:async data=>{publishes++;assert(data.title==='title value','Publish reads explicit title field');if(publishes===1)throw Error('Retry publish');return {id:1};}};
 window.ToolTruthAPI=ToolTruthAPI;
 window.setTimeout=()=>{};
 eval(sources['js/admin.js']); callbacks[0]();
 nodes['file-input'].files=[{name:'report.pdf',size:100}];nodes['file-input'].onchange();
 var first=nodes['publish-form'].onsubmit({preventDefault(){}});
 await nodes['publish-form'].onsubmit({preventDefault(){}});
 assert(uploads===1 && submit.disabled,'Repeated submit does not start duplicate uploads');
 release({id:7});await first;
 await nodes['publish-form'].onsubmit({preventDefault(){}});
 assert(uploads===1 && publishes===2 && !submit.disabled,'Publish retry reuses uploaded file and restores submit');
}
var failure=null;var finished=false;run().then(()=>finished=true,e=>{failure=e.stack;finished=true;});

setImmediate(() => {
  if (failure || !finished) {
    console.error(failure || "Tests did not finish");
    process.exitCode = 1;
  } else {
    console.log(results.join("\n"));
  }
});
