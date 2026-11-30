const fs=require('node:fs');
const source=fs.readFileSync(require('node:path').join(__dirname,'../js/beds24-booking.js'),'utf8');
var window=globalThis,results=[],failure=null,finished=false;
function assert(ok,label){if(!ok)throw Error(label);results.push(label);}
eval(source);
function hostMock(){
 var create={addEventListener:(e,fn)=>create.click=fn},status={addEventListener:(e,fn)=>status.click=fn};
 var values={first_name:'Raghav',last_name:'Sachdeva',email:'xyz@gmail.com'};
 var fields=Object.fromEntries(Object.entries(values).map(([k,v])=>[k,{value:v,reportValidity:()=>true}]));
 return {innerHTML:'',hidden:false,create,status,fields,querySelector(s){
   var match=s.match(/data-booking-field="([^"]+)/);if(match)return fields[match[1]];
   return this.innerHTML.includes(s.slice(1,-1))?(s.includes('create')?create:status):null;
 },querySelectorAll(){return [create,status];}};
}
function storageMock(){var map={};return {getItem:k=>map[k]||null,setItem:(k,v)=>map[k]=v};}
var valid={provider:'beds24',action:'check_booking',decision:'allow',checks:[{name:'sufficient_rooms',passed:true},{name:'race_condition',passed:true}]};
var plan={room_id:762761,arrival:'2026-12-01',departure:'2026-12-02',adults:2,quantity:1,budget_limit:'5000',currency:'INR'};
async function run(){
 var blockedHost=hostMock(),blockedCalls=[];
 var guarded=ToolTruthBeds24Booking(blockedHost,{storage:storageMock(),sessionId:'blocked',call:async b=>blockedCalls.push(b)});
 guarded.approve(plan,valid);var oldClick=blockedHost.create.click;
 guarded.approve(plan,{...valid,decision:'block'});await oldClick();
 assert(blockedCalls.length===0&&!blockedHost.innerHTML.includes('data-booking-create'),'An ALLOW followed by BLOCK revokes even a previously captured creation handler');
 guarded.approve(plan,valid);oldClick=blockedHost.create.click;
 guarded.approve(plan,{...valid,decision:'request_more_evidence'});await oldClick();
 assert(blockedCalls.length===0,'More-evidence results cannot reuse a previous approval');
 guarded.approve(plan,valid);oldClick=blockedHost.create.click;guarded.setActive(false);await oldClick();
 assert(blockedCalls.length===0,'Inactive provider cannot submit through a hidden creation handler');

 var storage=storageMock(),host=hostMock(),calls=[],resolve;
 var panel=ToolTruthBeds24Booking(host,{storage,sessionId:'tab-A',call:body=>{calls.push(body);return new Promise(r=>resolve=r);}});
 assert(host.hidden,'No booking button appears before verification');
 panel.approve(plan,{...valid,decision:'block'});assert(host.hidden,'Blocked checks cannot enable booking');
 panel.approve(plan,{...valid,action:'get_inventory'});assert(host.hidden,'Inventory reads cannot enable booking');
 panel.approve(plan,valid);assert(host.innerHTML.includes('data-booking-create'),'Passing room check enables explicit booking');
 panel.setActive(false);assert(host.hidden,'Beds24 booking panel hides for another provider');
 panel.setActive(true);assert(!host.hidden,'Beds24 booking panel returns when Beds24 is selected again');
 panel.invalidate();await host.create.click();assert(calls.length===0,'Editing the plan removes booking authorization');
 panel.approve(plan,valid);
 var pending=host.create.click();await host.create.click();
 assert(calls.length===1&&calls[0].action==='create_booking','Double-click submits exactly one booking');
 assert(calls[0].payload.first_name==='Raghav'&&calls[0].payload.quantity===1&&calls[0].payload.budget_limit==='5000','Booking preserves guest details and verified constraints');
 assert(JSON.parse(storage.getItem('tooltruth_site_beds24_booking_v1')).request_id===calls[0].payload.request_id,'Request ID persists before submission');
 resolve({state:'created',created:true,record:{id:96688504,status:'confirmed'},reason:'Created; payment not collected'});await pending;
 assert(host.innerHTML.includes('96688504')&&host.innerHTML.includes('confirmed')&&!host.innerHTML.includes('data-booking-create'),'Success shows the actual Beds24 booking ID and removes booking button');
 var lostStorage=storageMock(),lostHost=hostMock(),lostCalls=[];
 var lost=ToolTruthBeds24Booking(lostHost,{storage:lostStorage,sessionId:'original',call:async body=>{lostCalls.push(body);throw Error('Lost response');}});
 lost.approve(plan,valid);await lostHost.create.click();
 assert(lostHost.innerHTML.includes('data-booking-status')&&!lostHost.innerHTML.includes('data-booking-create'),'Uncertain outcome offers status lookup without duplicate booking');
 var original=lostCalls[0].payload.request_id,statusCalls=[];
 var reload=hostMock();ToolTruthBeds24Booking(reload,{storage:lostStorage,sessionId:'new',call:async body=>{statusCalls.push(body);return {state:'created',created:true,record:{id:123,status:'confirmed'},reason:'Found'};}});
 await reload.status.click();
 assert(statusCalls[0].action==='get_write_status'&&statusCalls[0].payload.request_id===original,'Status lookup reuses the original booking request ID');
 var noStoreHost=hostMock(),noStoreCalls=[];
 var noStore=ToolTruthBeds24Booking(noStoreHost,{storage:{getItem:()=>null,setItem:()=>{throw Error('Full');}},sessionId:'none',call:async body=>noStoreCalls.push(body)});
 noStore.approve(plan,valid);await noStoreHost.create.click();
 assert(noStoreCalls.length===0&&noStoreHost.innerHTML.includes('No booking was submitted'),'Storage failure prevents booking submission');
}
run().then(()=>finished=true,e=>{failure=e.stack;finished=true;});
setImmediate(()=>{if(failure||!finished){console.error(failure||'Did not finish');process.exitCode=1;}else console.log(results.join('\n'));});
