// Run with: node frontend/tests/travel.cjs
const fs=require('node:fs');const path=require('node:path');
const travelSource=fs.readFileSync(path.join(__dirname,'../js/beds24.js'),'utf8');
// BEGIN TESTS
var results=[];function assert(value,label){if(!value)throw Error(label);results.push(label);}
var window=globalThis;
var fields={};
for(var [key,value] of Object.entries({agent_a_quantity:'7',agent_b_quantity:'7',room_id:'762761',arrival:'2026-12-01',departure:'2026-12-03',adults:'2',quantity:'3',budget_limit:'30000.00',currency:'inr',nightly_price:'5000.00',available_rooms:'10'})) fields[key]={value,label:{hidden:false},reportValidity:()=>true,closest(){return this.label;}};
var scope={textContent:''};var mode={textContent:''},list={innerHTML:'',textContent:''};
var demoRun={addEventListener:(e,fn)=>demoRun.click=fn},demoRelease={addEventListener:(e,fn)=>demoRelease.click=fn},demoOutput={};
var calls=[],claimed=false;var ToolTruthAPI={gatewayCall:async req=>{calls.push(req);if(req.action==='get_inventory')return {decision:'allow',result:{inventory:source}};if(req.action==='release_claim'){claimed=false;return {decision:'allow'};}var decision=claimed?'block':'allow';claimed=true;return {decision,reason:decision==='allow'?'Pending claim created':'Race condition: only 3 remain',result:{}};}};
var host={innerHTML:'',querySelector:s=>s==='[data-race-run]'?demoRun:s==='[data-race-release]'?demoRelease:s==='[data-race-output]'?demoOutput:s==='.booking-scope'?scope:s==='.travel-mode'?mode:s==='.travel-offers'?list:fields[s.match(/"(.*?)"/)[1]],addEventListener:(e,fn)=>host.change=fn};
var source={property_name:'Demo Hotel',room_name:'Standard Room',room_id:762761,currency:'INR',arrival:'2026-12-01',departure:'2026-12-03',nights:2,available_rooms:10,room_capacity:10,total_per_room:'10000.00',version:'a'.repeat(64),calendar:[{date:'2026-12-01',nightly_price:'5000.00',available_rooms:10},{date:'2026-12-02',nightly_price:'5000.00',available_rooms:10}]};
eval(travelSource);
var widget=ToolTruthBeds24(host);
widget.setConfig({configured:true,room_id:762761});
assert(mode.textContent.includes('LIVE API'),'Beds24 is labelled as a live API');
assert(host.innerHTML.includes('Check-in') && host.innerHTML.includes('Rooms requested') && !host.innerHTML.includes('IATA') && !host.innerHTML.includes('Offer ID'),'Room controls contain no retired flight fields');
widget.setConfig({requires_login:true});assert(mode.textContent.includes('sign in'),'Missing admin login is identified correctly');
widget.setConfig({configured:true,room_id:762761});
assert(!fields.quantity.label.hidden && scope.textContent.includes('Booking check'),'Room-count checks are the default mode');
widget.setAction('get_inventory');
assert(fields.quantity.label.hidden && fields.budget_limit.label.hidden && scope.textContent.includes('not evaluated'),'Inventory-only mode hides ignored booking inputs');
widget.setAction('check_booking');
fields.quantity.value='11';var over=widget.payload('check_booking');
assert(over.quantity===11,'An eleven-room request is sent to the booking verifier');
fields.quantity.value='3';
var read=widget.payload('get_inventory');
assert(read.room_id===762761&&read.adults===2&&read.departure==='2026-12-03','Read uses selected room, stay dates and adults per room');
var check=widget.payload('check_booking');
assert(check.quantity===3&&check.budget_limit==='30000.00'&&check.currency==='INR','Plan sends room count and exact total-budget currency');
widget.render({inventory:source,total_amount:'30000.00'});
assert(list.innerHTML.includes('10 rooms available')&&list.innerHTML.includes('30000.00'),'Current room stock, quote and plan total are displayed');
widget.render({inventory:{...source,property_name:'<img>'},you_saw:{...source,available_rooms:8}});
assert(list.innerHTML.includes('&lt;img&gt;')&&!list.innerHTML.includes('<img>')&&list.innerHTML.includes('previously saw'),'Provider text is escaped and earlier observations are shown');
async function run(){
 assert(!host.innerHTML.includes('data-save')&&!host.innerHTML.includes('Save to Beds24'),'Inventory editing controls are absent');
 await demoRun.click();
 assert(demoOutput.innerHTML.includes('ALLOW')&&demoOutput.innerHTML.includes('BLOCK'),'Two competing sessions show one allow and one block');
 var checks=calls.filter(c=>c.action==='check_booking');assert(checks.length===2&&checks[0].session_id!==checks[1].session_id&&checks.every(c=>c.payload.quantity===7),'Race uses distinct agent sessions and competing quantities');
 await demoRelease.click();assert(calls.filter(c=>c.action==='release_claim').length===2&&demoRelease.disabled,'Demo releases its two pending claims');
 widget.render({inventory:null});assert(list.textContent.includes('No verified'),'Missing evidence displays an unavailable state');
 fields.departure.value='2026-11-01';var rejected=false;try{widget.payload('get_inventory');}catch(e){rejected=true;}
 assert(rejected,'Check-out must follow check-in');
}
var failure=null,finished=false;run().then(()=>finished=true,e=>{failure=e.stack;finished=true;});
// END TESTS
setImmediate(()=>{if(failure||!finished){console.error(failure||'Did not finish');process.exitCode=1;}else console.log(results.join('\n'));});
