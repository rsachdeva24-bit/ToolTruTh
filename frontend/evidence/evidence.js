// Evidence Explorer. Works with the public simulator and (after admin login) a live Shopify store.
const $ = id => document.getElementById(id);
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const isShopify = () => $("provider").value === "shopify";
const isBeds24 = () => $("provider").value === "beds24";
const EVIDENCE_SESSION = `evidence-${Math.random().toString(36).slice(2, 12)}`;
let travel;
const actions = {
  simulator: {ecommerce:['get_inventory','reserve'],devops:['get_issue','deploy']},
  shopify: ['get_inventory'], beds24: ['check_booking','get_inventory']
};
const loggedIn = () => !!sessionStorage.getItem(ToolTruthAPI.tokenKey);

function applyProviderUI() {
  const shop = isShopify();
  const beds24 = isBeds24();
  $("travel-fields").hidden = !beds24;
  $("check-beds24").hidden = !beds24;
  $("shopify-fields").style.display = shop ? "flex" : "none";
  $("check-shopify").style.display = shop ? "inline-block" : "none";
  $("domain").disabled = shop || beds24;
  if (shop || beds24) $("domain").value = shop ? 'ecommerce' : 'travel';
  if (!shop && !beds24 && $("domain").value === "travel") $("domain").value = "ecommerce";
  const names = actions[$("provider").value];
  $("action").innerHTML = (Array.isArray(names) ? names : names[$("domain").value]).map(a => `<option value="${a}">${a.replaceAll('_',' ')}</option>`).join('');
  const note = $("provider-note");
  if ((shop || beds24) && !loggedIn()) {
    note.style.display = "inline-block";
    note.innerHTML = `${beds24 ? 'Beds24' : 'Live Shopify'} needs an admin login. <a href="../admin/login.html">Sign in</a>, then come back.`;
  } else { note.style.display = "none"; }
  $("entity").value = shop ? "shopify:" + ($("sku").value || "TT-001") + ":" : beds24 ? '' : {ecommerce:'SKU-100',devops:'ISS-100'}[$("domain").value];
  if (beds24) {
    $("entity").placeholder = 'Filled in after reading room inventory';
    if (!travel) travel = ToolTruthBeds24($("travel-fields"), () => {
      $("verdict").textContent='Inputs changed. Run the booking check again.';
      $("callout").textContent='';
    });
    travel.setAction('check_booking');
    if (loggedIn()) ToolTruthAPI.beds24Status().then(s => travel.setConfig(s)).catch(() => travel.setConfig(null));
    else travel.setConfig({requires_login:true});
  }
  if (shop) $("entity").placeholder = "shopify:SKU:LOCATION_ID (filled in after a call)";
}

function card(n) {
  const extra = n.provider && n.provider !== "simulator"
    ? `<br>Provider: ${esc(n.provider)} · Location: ${esc(n.location_id)}<br>Source updated: ${esc(n.source_updated_at || "n/a")}<br>Retrieved by ToolTruth: ${esc(n.fetched_at || "n/a")}`
    : "";
  return `<article class="feature-card glass"><span class="tag">${esc(n.node_type)}</span><h3>${esc(n.claim)}</h3><p>Source: ${esc(n.source)}<br>Confidence: ${esc(n.confidence)}<br>${esc(n.timestamp)}${extra}</p></article>`;
}

async function loadEvidence() {
  const id = $("entity").value, box = $("result");
  if (!id) { box.textContent = 'Read room inventory to view its evidence.'; return; }
  try {
    const d = await ToolTruthAPI.evidence(id);
    box.innerHTML = d.nodes.length ? d.nodes.map(card).join("")
      : `<article class="feature-card glass"><h3>No evidence yet</h3><p>Run a gateway call for this entity.</p></article>`;
  } catch (e) {
    box.innerHTML = `<article class="feature-card glass"><h3>Could not load evidence</h3><p>${esc(e.message)}</p></article>`;
  }
}

function showVerdict(r) {
  const readOnly=r.provider==='beds24' && r.action==='get_inventory' && r.decision==='allow';
  const colour = readOnly ? '#ef6c00' : r.decision === "allow" ? "#2e7d32" : r.decision === "block" ? "#c62828" : "#ef6c00";
  const label = readOnly ? 'READ COMPLETE — NOT A BOOKING CHECK' : { allow: "ALLOW", block: "BLOCK", request_more_evidence: "REQUEST MORE EVIDENCE" }[r.decision] || esc(r.decision);
  let html = `<strong style="color:${colour}">${label}</strong> — ${esc(r.reason)}`;
  if (r.provider === "shopify" && r.fetched_at) {
    html += `<br>Source updated: ${esc(r.source_updated_at || "n/a")} · Retrieved at: ${esc(r.fetched_at)}`;
    if (r.result && r.result.quantities) html += ` · Available: ${esc(r.result.quantities.available)} at ${esc(r.result.location_name)}`;
    if ((r.changes_since_last_observation || []).length) {
      html += "<br>Changed since last look: " + r.changes_since_last_observation.map(c => `${esc(c.field)} ${esc(c.from)} → ${esc(c.to)}`).join(", ");
    }
  }
  $("verdict").innerHTML = html;
}

async function gatewayCall() {
  const action = $("action").value;
  const revision = isBeds24() ? travel.revision : null;
  let body;
  if (isBeds24()) {
    if (!loggedIn()) { $("callout").textContent = 'Please sign in as admin first.'; return; }
    try { body = {domain:'travel',provider:'beds24',action,payload:travel.payload(action),agent_id:'website-demo',session_id:EVIDENCE_SESSION}; }
    catch (err) { $("callout").textContent=err.message; return; }
  } else if (isShopify()) {
    if (!loggedIn()) { applyProviderUI(); $("callout").textContent = "Please sign in as admin first."; return; }
    const payload = { sku: $("sku").value.trim() };
    if ($("location").value.trim()) payload.location_id = $("location").value.trim();
    body = { domain: "ecommerce", provider: "shopify", action, payload, agent_id: "website-demo" };
  } else {
    const domain = $("domain").value; let payload = {};
    if (domain === "ecommerce" && action === "get_inventory") payload = { product_id: "SKU-100" };
    if (domain === "ecommerce" && action === "reserve") payload = { product_id: "SKU-100", quantity: 1 };
    if (domain === "devops" && action === "deploy") payload = { environment: "prod" };
    if (domain === "devops" && action === "get_issue") payload = {issue_id:'ISS-100'};
    body = { domain, provider: "simulator", action, payload, agent_id: "website-demo" };
  }
  try {
    $("call").disabled = true; $("provider").disabled = true;
    const r = await ToolTruthAPI.gatewayCall(body);
    r.action=action;
    if (isBeds24() && travel.revision!==revision) { $("verdict").textContent='Inputs changed during the request. Run the booking check again.'; return; }
    $("callout").textContent = JSON.stringify(r, null, 2);
    showVerdict(r);
    if (r.entity_id) $("entity").value = r.entity_id;
    if (r.provider === 'beds24') travel.render(r.result || {});
  } catch (e) { $("verdict").textContent = ""; $("callout").textContent = e.message; }
  finally { $("call").disabled=false; $("provider").disabled=false; }
  loadEvidence();
}

async function checkShopify() {
  try { $("callout").textContent = JSON.stringify(await ToolTruthAPI.shopifyStatus(), null, 2); }
  catch (e) { $("callout").textContent = e.message; }
}

$("provider").onchange = () => { applyProviderUI(); loadEvidence(); };
$("domain").onchange = () => {applyProviderUI();loadEvidence();};
$("action").onchange = () => {
  if (isBeds24()) {travel.setAction($("action").value);$("verdict").textContent='Action changed. Run the selected check again.';$("callout").textContent='';}
};
$("check-beds24").onclick = async () => {
  try { const status = await ToolTruthAPI.beds24Status(); travel.setConfig(status); $("callout").textContent=JSON.stringify(status,null,2); }
  catch (err) { $("callout").textContent=err.message; }
};
$("sku").oninput = () => { if (isShopify()) $("entity").value = "shopify:" + $("sku").value + ":"; };
$("load").onclick = loadEvidence; $("call").onclick = gatewayCall; $("check-shopify").onclick = checkShopify;
applyProviderUI();
const requestedEntity = new URLSearchParams(location.search).get('entity');
if (requestedEntity) $("entity").value = requestedEntity;
loadEvidence();
