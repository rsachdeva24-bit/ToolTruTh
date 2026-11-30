const fs=require('node:fs');
const orderSource=fs.readFileSync(require('node:path').join(__dirname,'../js/shopify-order.js'),'utf8');
// BEGIN TESTS
var window=globalThis,results=[],failure=null,finished=false;
function assert(ok,label){if(!ok)throw Error(label);results.push(label);}
eval(orderSource);
function hostMock(){
 var create={addEventListener:(e,fn)=>create.click=fn},status={addEventListener:(e,fn)=>status.click=fn};
 var h={innerHTML:'',hidden:false,create,status,querySelector(s){return this.innerHTML.includes(s.slice(1,-1))?(s.includes('create')?create:status):null;},querySelectorAll(){return [create,status];}};
 return h;
}
function storageMock(){var map={};return {getItem:k=>map[k]||null,setItem:(k,v)=>map[k]=v};}
var valid={provider:'shopify',decision:'allow',checks:[{name:'sufficient_stock',passed:true},{name:'freshness',passed:true}]};
var plan={sku:'TT-001',quantity:2,budget_limit:'3000',max_unit_price:'1500'};
async function run(){
 var blockedHost=hostMock(),blockedCalls=[];
 var guarded=ToolTruthShopifyOrder(blockedHost,{storage:storageMock(),sessionId:'blocked',call:async b=>blockedCalls.push(b)});
 guarded.approve(plan,valid);var oldClick=blockedHost.create.click;
 guarded.approve(plan,{...valid,decision:'block'});await oldClick();
 assert(blockedCalls.length===0&&!blockedHost.innerHTML.includes('data-order-create'),'An ALLOW followed by BLOCK revokes even a previously captured creation handler');
 guarded.approve(plan,valid);oldClick=blockedHost.create.click;
 guarded.approve(plan,{...valid,decision:'request_more_evidence'});await oldClick();
 assert(blockedCalls.length===0,'More-evidence results cannot reuse a previous approval');
 guarded.approve(plan,valid);oldClick=blockedHost.create.click;guarded.setActive(false);await oldClick();
 assert(blockedCalls.length===0,'Inactive provider cannot submit through a hidden creation handler');

 var storage=storageMock(),host=hostMock(),calls=[],resolve;
 var panel=ToolTruthShopifyOrder(host,{storage,sessionId:'tab-A',call:body=>{calls.push(body);return new Promise(r=>resolve=r);}});
 assert(host.hidden,'No checkout appears before verification');
 panel.approve(plan,{...valid,decision:'block'});assert(host.hidden,'Blocked checks cannot enable ordering');
 panel.approve(plan,{...valid,checks:[{name:'staleness',passed:true}]});assert(host.hidden,'Inventory reads cannot enable ordering');
 panel.approve(plan,valid);assert(host.innerHTML.includes('data-order-create'),'Passing quantity check enables explicit checkout');
 panel.setActive(false);assert(host.hidden,'Shopify receipt panel hides for another provider');
 panel.setActive(true);assert(!host.hidden,'Shopify receipt panel returns when Shopify is selected again');
 panel.invalidate();await host.create.click();assert(calls.length===0,'Editing the plan removes creation authorization');
 panel.approve(plan,valid);
 var pending=host.create.click();await host.create.click();
 assert(calls.length===1&&calls[0].action==='create_order','Double-click submits exactly one order');
 assert(calls[0].payload.quantity===2&&calls[0].payload.budget_limit==='3000'&&calls[0].payload.max_unit_price==='1500','Order preserves the verified quantity and constraints');
 assert(JSON.parse(storage.getItem('tooltruth_site_shopify_order_v1')).request_id===calls[0].payload.request_id,'Request ID persists before submission');
 resolve({state:'created',created:true,record:{id:'gid://shopify/Order/1',name:'#1001',displayFinancialStatus:'PENDING'},reason:'Created'});await pending;
 assert(host.innerHTML.includes('#1001')&&host.innerHTML.includes('gid://shopify/Order/1')&&!host.innerHTML.includes('data-order-create'),'Success shows the actual order ID and removes checkout');
 var reload=hostMock();ToolTruthShopifyOrder(reload,{storage,sessionId:'new-tab',call:()=>{throw Error('Must not submit');}});
 assert(reload.innerHTML.includes('#1001')&&!reload.innerHTML.includes('data-order-create'),'Reload preserves the receipt without resubmitting');
 var lostStorage=storageMock(),lostHost=hostMock(),lostCalls=[];
 var lost=ToolTruthShopifyOrder(lostHost,{storage:lostStorage,sessionId:'original-session',call:async body=>{lostCalls.push(body);throw Error('Lost response');}});
 lost.approve(plan,valid);await lostHost.create.click();
 assert(lostHost.innerHTML.includes('data-order-status')&&!lostHost.innerHTML.includes('data-order-create'),'Transport failure offers status lookup, never another creation');
 var original=lostCalls[0].payload.request_id,checkHost=hostMock(),statusCalls=[];
 ToolTruthShopifyOrder(checkHost,{storage:lostStorage,sessionId:'reloaded-session',call:async body=>{statusCalls.push(body);return {state:'created',created:true,record:{id:'gid://shopify/Order/2',name:'<unsafe>'},reason:'Reconciled'};}});
 await checkHost.status.click();
 assert(statusCalls.length===1&&statusCalls[0].action==='get_write_status'&&statusCalls[0].payload.request_id===original,'After reload status lookup reuses the original request ID');
 assert(checkHost.innerHTML.includes('&lt;unsafe&gt;')&&!checkHost.innerHTML.includes('<unsafe>'),'Provider record labels are escaped');
 var failHost=hostMock(),failCalls=[];
 var failed=ToolTruthShopifyOrder(failHost,{storage:storageMock(),sessionId:'fail-tab',call:async body=>{failCalls.push(body);return {state:'blocked',created:false,reason:'Stock changed'};}});
 failed.approve(plan,valid);await failHost.create.click();
 assert(failHost.innerHTML.includes('Stock changed')&&!failHost.innerHTML.includes('data-order-create'),'Backend recheck failure removes checkout and shows its reason');
 var noStoreHost=hostMock(),noStoreCalls=[];
 var noStore=ToolTruthShopifyOrder(noStoreHost,{storage:{getItem:()=>null,setItem:()=>{throw Error('Full');}},sessionId:'no-storage',call:async body=>noStoreCalls.push(body)});
 noStore.approve(plan,valid);await noStoreHost.create.click();
 assert(noStoreCalls.length===0&&noStoreHost.innerHTML.includes('No order was submitted'),'Storage failure prevents any order submission');
}
run().then(()=>finished=true,e=>{failure=e.stack;finished=true;});
// END TESTS
setImmediate(()=>{if(failure||!finished){console.error(failure||'Did not finish');process.exitCode=1;}else console.log(results.join('\n'));});
