(() => {
  const cfg = window.TOOLTRUTH_CONFIG || {};
  const API = (cfg.API_BASE_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
  const $ = id => document.getElementById(id);
  const escapeHtml = value => String(value ?? "").replace(/[&<>"']/g, ch => ({
    "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"
  }[ch]));

  let currentRun = null;
  let currentCertificate = null;
  const TOKEN_KEY = "tooltruth_admin_token";
  const isBeds24 = () => $("provider").value === "beds24";
  const isLive = () => $("provider").value !== "simulator";
  let travel;
  let shopifyOrder;
  let beds24Booking;
  let shopifyRevision = 0;
  // One gateway session per open tab, so check_reserve knows what this page was last shown.
  const PROTO_SESSION = `proto-${Math.random().toString(36).slice(2, 10)}`;

  async function request(path, options = {}) {
    const headers = {...(options.headers || {})};
    if (!(options.body instanceof FormData)) headers["Content-Type"] = "application/json";
    const token = sessionStorage.getItem(TOKEN_KEY);
    if (token) headers.Authorization = `Bearer ${token}`;
    const res = await fetch(`${API}${path}`, {...options, headers});
    if (res.status === 401 && token) {
      sessionStorage.removeItem(TOKEN_KEY);
      if (isLive()) applyProvider();
      throw new Error("Your admin login has expired. Sign in again on the Admin page, then come back.");
    }
    if (!res.ok) {
      const text = await res.text();
      let msg = text || `HTTP ${res.status}`;
      try { const body = JSON.parse(text); msg = body.detail || msg; } catch (_) {}
      throw new Error(Array.isArray(msg) ? msg.map(x => x.msg || JSON.stringify(x)).join("; ") : msg);
    }
    return res.json();
  }

  function toast(message, good = false) {
    const el = $("toast"); el.textContent = message;
    el.className = `toast show ${good ? "good" : "bad"}`;
    setTimeout(() => el.classList.remove("show"), 3200);
  }

  const defaults = {
    ecommerce: {
      entity: "SKU-100",
      actions: {
        get_inventory: {product_id:"SKU-100"},
        reserve: {product_id:"SKU-100", quantity:1},
        sell: {product_id:"SKU-102"},
        return: {product_id:"SKU-103"}
      }
    },
    devops: {
      entity: "ISS-100",
      actions: {
        get_issue: {issue_id:"ISS-100"},
        start: {issue_id:"ISS-100"},
        review: {issue_id:"ISS-101"},
        merge: {issue_id:"ISS-101"},
        close_issue: {issue_id:"ISS-101"},
        reopen: {issue_id:"ISS-104"},
        deploy: {deployment_id:"DEP-100", environment:"staging"}
      }
    }
  };

  function setPayloadForAction() {
    if (isBeds24()) return;
    if (isLive()) {
      const live = {sku: $("entity-id").value.trim() || "TT-001"};
      if ($("action").value === "check_reserve") live.quantity = Number($("requested-qty").value);
      $("payload").value = JSON.stringify(live, null, 2); return;
    }
    const domain = $("domain").value, action = $("action").value;
    const template = {...(defaults[domain]?.actions[action] || {})};
    const id = $("entity-id").value.trim();
    if (domain === "ecommerce") template.product_id = id || template.product_id || "SKU-100";
    if (domain === "devops") {
      if (action === "deploy") template.deployment_id = id || "DEP-100";
      else template.issue_id = id || template.issue_id || "ISS-100";
    }
    $("payload").value = JSON.stringify(template, null, 2);
  }

  function renderStateMachine(data) {
    const graph = $("state-graph");
    const states = data.states;
    const firstIndex = {};
    data.transitions.forEach(t => { if (firstIndex[t.from_state] === undefined) firstIndex[t.from_state] = t; });
    graph.innerHTML = `<div class="state-track">${
      states.map((state, i) => `<div class="state-node"><b>${escapeHtml(state)}</b><small>${i + 1}</small></div>`).join("")
    }</div><div class="transition-list">${
      data.transitions.map(t => `<div class="state-transition"><strong>${escapeHtml(t.from_state)} → ${escapeHtml(t.to_state)}</strong><span>${escapeHtml(t.action)}</span><small>pre: ${escapeHtml(t.preconditions.join("; ") || "—")} · post: ${escapeHtml(t.postconditions.join("; ") || "—")} · TTL ${t.freshness_ttl_seconds}s</small></div>`).join("")
    }</div>`;

    $("state-machine-meta").innerHTML = `
      <div class="fact-grid">
        <div><b>Domain facts</b><small>${data.facts.map(x=>escapeHtml(x.name)).join(", ") || "None"}</small></div>
        <div><b>Workflow rules</b><small>${data.workflow_rules.map(x=>escapeHtml(x.name)).join(", ") || "None"}</small></div>
        <div><b>User constraints</b><small>${data.user_constraints.map(x=>escapeHtml(x.name)).join(", ") || "None"} <em>not consistency invariants</em></small></div>
      </div>
      <p class="muted">Schema ${escapeHtml(data.schema_version)} · ${data.entities.length} demo entities · ${data.transitions.length} legal transitions</p>`;
  }

  async function loadDomain() {
    if (!isLive() && $("domain").value === "travel") $("domain").value = "ecommerce";
    const domain = $("domain").value;
    try {
      const data = await request(`/prototype/state-machine/${domain}`);
      if (isLive() || domain !== $("domain").value) return;
      renderStateMachine(data);
      const actionNames = [...new Set(data.transitions.map(t => t.action))];
      // Add read-only actions that don't create a state transition.
      if (domain === "ecommerce") actionNames.unshift("get_inventory");
      if (domain === "devops") actionNames.unshift("get_issue");
      $("action").innerHTML = [...new Set(actionNames)].map(a => `<option value="${escapeHtml(a)}">${escapeHtml(a)}</option>`).join("");
      $("entity-id").value = defaults[domain].entity;
      setPayloadForAction();
      await loadMetrics();
      $("api-status").textContent = "API online";
      $("api-status").className = "severity-chip severity-low";
    } catch (err) {
      $("api-status").textContent = "API offline";
      $("api-status").className = "severity-chip severity-critical";
      toast(`Could not load prototype API: ${err.message}`);
    }
  }

  function applyProvider() {
    shopifyRevision++;
    shopifyOrder?.invalidate();
    beds24Booking?.invalidate();
    const live = isLive();
    const beds24 = isBeds24();
    $("demo-scenarios").hidden = live;
    $("fault-panel").hidden = live;
    $("metrics-panel").hidden = live;
    $("payload-details").hidden = live;
    $("demo-mode-note").textContent = live
      ? "Live inventory check. An allowed decision does not create an order or booking; use the separate creation button after verification."
      : "Simulator mode uses demo data. No real orders or bookings are created.";
    $("result").textContent = "";
    $("run-id").textContent = "";
    $("certificate-card").hidden = true;
    shopifyOrder?.setActive(live && !beds24);
    beds24Booking?.setActive(beds24);
    $("live-checks").hidden = !live || beds24;
    $("travel-fields").hidden = !beds24;
    document.querySelector('.constraint-strip').hidden = beds24;
    $("payload").closest('label').hidden = beds24;
    $("entity-id").closest('label').hidden = beds24;
    $("fault-note").hidden = !live;
    document.querySelectorAll(".fault-toggle input, .fault-controls input, .fault-toggles select").forEach(el => {
      el.disabled = live; if (live && el.type === "checkbox") el.checked = false;
    });
    $("domain").disabled = live;
    $("run").textContent = beds24 ? "Check room booking plan" : "Run";
    $("entity-label").textContent = live ? "Shopify SKU" : "Entity ID";
    const note = $("provider-note");
    note.hidden = !live || !!sessionStorage.getItem(TOKEN_KEY);
    note.innerHTML = `${beds24 ? 'Beds24' : 'Live Shopify'} requires an admin login. <a href="../admin/login.html">Sign in</a>, then come back.`;
    if (beds24) {
      $("domain").value = "travel";
      $("state-graph").innerHTML = '<p class="muted">Read room prices and availability from Beds24, then verify the booking plan. No rooms are reserved.</p>';
      $("state-machine-meta").textContent = 'Beds24 room inventory';
      $("action").innerHTML = '<option value="check_booking">Check room booking plan</option><option value="get_inventory">Read inventory only (no booking check)</option>';
      if (!travel) travel = ToolTruthBeds24($("travel-fields"), () => {
        $("result").textContent='Inputs changed. Run the booking check again for the updated request.';
        beds24Booking?.invalidate();
      });
      travel.setAction('check_booking');
      if (sessionStorage.getItem(TOKEN_KEY)) request('/beds24/status').then(s => travel.setConfig(s)).catch(() => travel.setConfig(null));
      else travel.setConfig({requires_login:true});
    } else if (live) {
      $("domain").value = "ecommerce";
      $("state-graph").innerHTML = '<p class="muted">Read current Shopify stock and prices, then check the proposed reservation.</p>';
      $("state-machine-meta").textContent = 'Shopify live inventory';
      $("action").innerHTML = `<option value="check_reserve">Check requested units</option>`
        + `<option value="get_inventory">Read stock only</option>`;
      $("requested-qty").closest("label").hidden = false;
      $("entity-id").value = "TT-001";
      setPayloadForAction();
    } else {
      if ($("domain").value === "travel") $("domain").value = "ecommerce";
      return loadDomain();
    }
  }

  function activeFault() {
    const selected = document.querySelector(".fault-toggle input:checked");
    if (!selected) return null;
    const type = selected.dataset.fault;
    const params = {};
    if (type === "stale_evidence") params.age_seconds = Number($("stale-age").value);
    if (type === "contradictory_observation") {
      params.field = $("conflict-field").value.trim() || "price";
      const raw = $("conflict-value").value;
      params.value = raw !== "" && !Number.isNaN(Number(raw)) ? Number(raw) : raw;
    }
    if (type === "invalid_transition" && $("forced-state").value.trim()) params.forced_state = $("forced-state").value.trim();
    const severityEl = document.querySelector(`[data-severity-for="${CSS.escape(type)}"]`);
    return {type, severity:severityEl ? severityEl.value : "medium", params};
  }

  function decisionClass(decision) {
    return decision === "allow" ? "allow" : decision === "block" ? "block" : "request";
  }

  function renderResult(run) {
    const decision = run.decision || (run.allowed ? "allow" : "block");
    if (run.provider === 'shopify' && decision !== 'allow') shopifyOrder?.invalidate();
    if (run.provider === 'beds24' && decision !== 'allow') beds24Booking?.invalidate();
    const readOnly = run.provider==='beds24' && run.action==='get_inventory' && decision==='allow';
    const checks = run.checks || [];
    const nextStep = /authentication|refused access|token|permission|configured/i.test(run.reason || '')
      ? 'Check the provider connection and permissions in your backend settings, then retry. No order or booking was created.'
      : run.agent_feedback?.next_step;
    const failedChecks = checks.filter(c => !c.passed);
    const primary = failedChecks.find(c => c.reason === run.reason) || failedChecks[0];
    const ruleClaims = new Set((primary?.evidence || []).map(e => e.claim));
    $("run-id").textContent = run.run_id ? `RUN ${run.run_id}` : run.provider === 'beds24' ? 'BEDS24 · LIVE API' : "LIVE · SHOPIFY";
    $("result").innerHTML = `
      <div class="decision-badge ${readOnly ? 'request' : decisionClass(decision)}">${readOnly ? 'READ COMPLETE — NOT A BOOKING CHECK' : escapeHtml(decision.replaceAll("_"," ").toUpperCase())}</div>
      ${primary ? `<div class="check-fail" style="margin:12px 0;padding:14px;border-radius:12px">
        <b>Why: rule <code>${escapeHtml(primary.name)}</code> failed</b>
        <p style="margin:6px 0">${escapeHtml(primary.reason)}</p>
        ${(primary.evidence || []).length ? `<div class="table-wrap"><table><thead><tr><th>Evidence used by this rule</th><th>Source</th><th>Observed at</th></tr></thead><tbody>${
          primary.evidence.map(e => `<tr><td><b>${escapeHtml(e.claim)}</b></td><td>${escapeHtml(e.source)}</td><td>${escapeHtml(e.timestamp ? new Date(e.timestamp).toLocaleString() : "—")}</td></tr>`).join("")
        }</tbody></table></div>` : ""}
        ${failedChecks.length > 1 ? `<small class="muted">Other failed rules: ${failedChecks.filter(c => c !== primary).map(c => escapeHtml(c.name)).join(", ")}</small>` : ""}
      </div>` : ""}
      <div class="result-summary">
        <div><b>State version</b><span>${escapeHtml(run.state_version_before || "—")} → ${escapeHtml(run.state_version_after || "—")}</span></div>
        <div><b>Entity</b><span>${escapeHtml(run.entity_id)}</span></div>
        <div><b>Reason</b><span>${escapeHtml(run.reason || "All checks passed.")}</span></div>
        ${run.provider === "shopify" && run.result?.quantities ? `
        <div><b>Live price</b><span>${escapeHtml(run.result.price ?? "—")}</span></div>
        <div><b>Live stock</b><span>${escapeHtml(run.result.quantities.available)} available at ${escapeHtml(run.result.location_name)} (${escapeHtml(run.result.product_title || run.result.sku)})</span></div>
        <div><b>Shopify last changed</b><span>${escapeHtml(when(run.source_updated_at))}</span></div>
        <div><b>Retrieved by ToolTruth</b><span>${escapeHtml(when(run.fetched_at))}</span></div>` : ""}
        ${nextStep ? `<div class="result-next"><b>Next step</b><span>${escapeHtml(nextStep)}</span></div>` : ""}
        ${(run.changes_since_last_observation || []).length ? `<div><b>Changed since last look</b><span>${
          run.changes_since_last_observation.map(c => `${escapeHtml(c.field)} ${escapeHtml(c.from)} → ${escapeHtml(c.to)}`).join(", ")}</span></div>` : ""}
      </div>
      ${run.provider === "shopify" && run.entity_id ? `<details class="disclosure"><summary>Inventory history <span class="muted">Latest readings first</span></summary><div id="live-history"><p class="muted">Loading…</p></div></details>` : ""}
      <details class="disclosure" ${failedChecks.length ? "open" : ""}><summary>Rules evaluated <span class="muted">${checks.filter(c => c.passed).length} of ${checks.length} passed</span></summary>
      <div class="check-list proto-checks">${checks.map(c => `<div class="${c.passed ? "check-pass":"check-fail"}"><b>${c.passed ? "PASS":"FAIL"} · ${escapeHtml(c.name)}</b><span>${escapeHtml(c.reason)}</span></div>`).join("")}</div>
      </details><details class="disclosure"><summary>Evidence used <span class="muted">Inspect supporting facts</span></summary>
      <div class="table-wrap"><table><thead><tr><th>Node</th><th>Claim</th><th>Source</th><th>Confidence</th><th>Freshness</th></tr></thead><tbody>${
        (run.evidence_nodes || run.evidence_trail || []).map(n => {
          const age = n.timestamp ? Math.max(0, Math.floor((Date.now()-Date.parse(n.timestamp))/1000)) : null;
          const fresh = age !== null && age <= 300 ? "fresh" : "stale";
          const used = ruleClaims.has(n.claim);
          return `<tr${used ? ' style="outline:2px solid #ef6c00;outline-offset:-2px"' : ""}><td>${escapeHtml(n.id)}</td><td>${used ? `<b>${escapeHtml(n.claim)}</b> <small>← used by ${escapeHtml(primary.name)}</small>` : escapeHtml(n.claim)}</td><td>${escapeHtml(n.source)}</td><td>${escapeHtml(n.confidence)}</td><td>${fresh} · ${age ?? "—"}s</td></tr>`;
        }).join("") || `<tr><td colspan="5">No evidence nodes recorded.</td></tr>`
      }</tbody></table></div></details>`;
    // Certificates are built from stored prototype runs, which live reads don't create.
    $("certificate-card").hidden = !run.run_id;
    $("generate-cert").disabled = false;
    $("download-cert").disabled = true;
    currentCertificate = null;
  }

  const when = iso => iso ? new Date(iso).toLocaleString([], {dateStyle:"medium", timeStyle:"medium"}) : "—";

  // The evidence endpoint contains the complete history for an entity. The result
  // panel should show only the newest atomic snapshot, not thousands of old rows.
  function latestEvidenceSnapshot(nodes) {
    if (!Array.isArray(nodes) || !nodes.length) return [];
    const stamp = node => node.fetched_at || node.timestamp || '';
    const latest = nodes.reduce((value, node) => stamp(node) > value ? stamp(node) : value, '');
    return nodes.filter(node => stamp(node) === latest);
  }

  // "7" with "(−3)" when it differs from the previous (older) reading.
  function withChange(value, older) {
    if (value == null) return "—";
    const v = Number(value), o = older == null ? NaN : Number(older);
    if (Number.isNaN(o) || Number.isNaN(v) || v === o) return escapeHtml(value);
    const d = Math.round((v - o) * 100) / 100;
    return `<b>${escapeHtml(value)}</b> <small style="color:${d > 0 ? "#2e7d32" : "#c62828"}">(${d > 0 ? "+" : "−"}${Math.abs(d)})</small>`;
  }

  async function loadHistory(entityId) {
    const box = $("live-history");
    if (!box) return;
    try {
      const rows = (await request(`/gateway/history/${encodeURIComponent(entityId)}`)).readings;
      const pageSize = 5;
      let page = 0;
      function renderPage() {
        const start = page * pageSize;
        box.innerHTML = `<div class="table-wrap history-scroll"><table><thead><tr><th>Time read</th><th>Available</th><th>Price</th><th>Shopify last changed</th><th>Source</th></tr></thead><tbody>${
          rows.slice(start, start + pageSize).map((r, offset) => {
            const i = start + offset;
            const older = rows.slice(i + 1).find(x => x.available != null) || {};
            const olderPrice = rows.slice(i + 1).find(x => x.price != null) || {};
            return `<tr><td>${escapeHtml(when(r.time))}</td><td>${withChange(r.available, older.available)}</td><td>${withChange(r.price, olderPrice.price)}</td><td>${escapeHtml(when(r.source_updated_at))}</td><td>${escapeHtml(r.source === "shopify_webhook" ? "Shopify webhook" : r.source)}</td></tr>`;
          }).join("") || `<tr><td colspan="5">No readings yet.</td></tr>`
        }</tbody></table></div>
        <div class="history-pagination">
          <span class="muted">${rows.length ? start + 1 : 0}–${Math.min(start + pageSize, rows.length)} of ${rows.length} readings</span>
          <div><button type="button" class="btn" data-history-prev ${page === 0 ? "disabled" : ""}>Previous</button>
          <button type="button" class="btn" data-history-next ${start + pageSize >= rows.length ? "disabled" : ""}>Next</button></div>
        </div>`;
        box.querySelector('[data-history-prev]').onclick = () => { if (page > 0) { page--; renderPage(); } };
        box.querySelector('[data-history-next]').onclick = () => { if ((page + 1) * pageSize < rows.length) { page++; renderPage(); } };
      }
      renderPage();
    } catch (err) { box.innerHTML = `<p class="muted">History unavailable: ${escapeHtml(err.message)}</p>`; }
  }

  function renderCertificate(cert) {
    currentCertificate = cert;
    $("certificate").innerHTML = `
      <div class="certificate-head"><div><b>${escapeHtml(cert.certificate_id)}</b><small>${escapeHtml(cert.timestamp)}</small></div><span class="decision-badge ${decisionClass(cert.decision)}">${escapeHtml(cert.decision.replaceAll("_"," ").toUpperCase())}</span></div>
      <div class="cert-meta"><span><b>Domain</b>${escapeHtml(cert.domain)}</span><span><b>Action</b>${escapeHtml(cert.action)}</span><span><b>Entity</b>${escapeHtml(cert.entity_id)}</span><span><b>Verifier</b>${escapeHtml(cert.verifier_version)}</span><span><b>Schema</b>${escapeHtml(cert.schema_version)}</span></div>
      <div class="table-wrap"><table><thead><tr><th>Node</th><th>Claim</th><th>Source</th><th>Confidence</th><th>Age</th><th>Status</th></tr></thead><tbody>${
        cert.evidence.map(e=>`<tr><td>${escapeHtml(e.node_id)}</td><td>${escapeHtml(e.claim)}</td><td>${escapeHtml(e.source)}</td><td>${escapeHtml(e.confidence)}</td><td>${escapeHtml(e.age_at_decision_seconds)}s</td><td>${escapeHtml(e.freshness_status)}</td></tr>`).join("") || `<tr><td colspan="6">No evidence.</td></tr>`
      }</tbody></table></div>
      <div class="table-wrap"><table><thead><tr><th>Rule</th><th>Outcome</th><th>Reason</th></tr></thead><tbody>${
        cert.rules.map(r=>`<tr><td>${escapeHtml(r.name)}</td><td>${escapeHtml(r.outcome)}</td><td>${escapeHtml(r.reason)}${
          (r.evidence || []).length ? `<br><small>Evidence: ${r.evidence.map(e => `${escapeHtml(e.claim)} (${escapeHtml(e.source)})`).join("; ")}</small>` : ""}</td></tr>`).join("")
      }</tbody></table></div>
      <div class="fingerprint"><b>SHA-256</b><code>${escapeHtml(cert.sha256_fingerprint)}</code></div>`;
    $("download-cert").disabled = false;
  }

  function downloadCertificate() {
    if (!currentCertificate) return;
    const blob = new Blob([JSON.stringify(currentCertificate, null, 2)], {type:"application/json"});
    const url = URL.createObjectURL(blob), a = document.createElement("a");
    a.href=url; a.download=`tooltruth-${currentCertificate.certificate_id}.json`;
    document.body.appendChild(a); a.click(); a.remove(); URL.revokeObjectURL(url);
  }

  const SCENARIOS = {
    stale_price: {
      action: "reserve", entity: "SKU-100", payload: {product_id: "SKU-100", quantity: 1},
      context: () => ({price: 899, observed_at: new Date(Date.now() - 10 * 60 * 1000).toISOString()}),
      story: "The agent quoted the customer a price of 899 that it read 10 minutes ago, then tried to reserve. The store's current price is 999."
    },
    contradictory_inventory: {
      action: "reserve", entity: "SKU-101", payload: {product_id: "SKU-101", quantity: 2},
      fault: {type: "contradictory_observation", severity: "high", params: {field: "quantity_available", value: 50}},
      story: "A second inventory feed claims 50 units of SKU-101 are available, while the store's own tool reports 3 after the reservation."
    },
    invalid_transition: {
      action: "sell", entity: "SKU-100", payload: {product_id: "SKU-100"},
      story: "The agent tries to sell SKU-100. It is in_stock but was never reserved, and the state machine only allows sell from reserved."
    }
  };

  async function runScenario(key) {
    const sc = SCENARIOS[key];
    if (isLive()) { $("provider").value = "simulator"; await applyProvider(); }
    $("domain").value = "ecommerce";
    await loadDomain();
    $("action").value = sc.action; $("entity-id").value = sc.entity;
    $("payload").value = JSON.stringify(sc.payload, null, 2);
    document.querySelectorAll(".fault-toggle input").forEach(i => { i.checked = sc.fault?.type === i.dataset.fault; });
    if (sc.fault?.params?.field) { $("conflict-field").value = sc.fault.params.field; $("conflict-value").value = sc.fault.params.value; }
    $("budget-enabled").checked = false;
    const context = sc.context ? sc.context() : {};
    try {
      const run = await request("/prototype/simulate", {method: "POST", body: JSON.stringify({
        domain: "ecommerce", action: sc.action, payload: sc.payload,
        // A fresh agent id per click, so repeating a scenario is not caught as a duplicate action.
        agent_id: `demo-${key}-${Math.random().toString(36).slice(2, 8)}`,
        fault_config: sc.fault || null, context_snapshot: context})});
      currentRun = run; renderResult(run); renderMetrics(run.comparison_metrics || []);
      $("result").insertAdjacentHTML("afterbegin", `<p class="muted" style="margin:0 0 10px"><b>Scenario:</b> ${escapeHtml(sc.story)}${
        Object.keys(context).length ? `<br><b>Agent context sent:</b> <code>${escapeHtml(JSON.stringify(context))}</code>` : ""}</p>`);
      $("result").scrollIntoView({behavior: "smooth", block: "start"});
      toast(`Scenario finished: ${run.decision.replaceAll("_", " ")}.`, run.decision === "allow");
    } catch (err) { toast(err.message); }
  }

  async function runLive() {
    if (isBeds24()) return runBeds24();
    if (!sessionStorage.getItem(TOKEN_KEY)) { applyProvider(); toast("Sign in as admin to read the live store."); return; }
    shopifyOrder?.invalidate();
    const revision = ++shopifyRevision;
    const action = $("action").value;
    let payload;
    try { payload = JSON.parse($("payload").value || "{}"); }
    catch (_) { toast("Payload is not valid JSON."); return; }
    payload.sku = $("entity-id").value.trim();
    if ($("action").value === "check_reserve") {
      if (!$("requested-qty").reportValidity()) return;
      payload.quantity = Number($("requested-qty").value);
    }
    if ($("price-limit").value !== "") payload.max_unit_price = Number($("price-limit").value);
    if ($("action").value === "check_reserve" && $("budget-enabled").checked && $("budget-limit").value !== "") {
      payload.budget_limit = Number($("budget-limit").value);
    }
    const context = {};

    if ($("observed-at").value.trim()) context.observed_at = $("observed-at").value.trim();
    try {
      $("run").disabled = true; $("run").textContent = "Asking Shopify…";
      const run = await request("/gateway/call", {
        method:"POST", body:JSON.stringify({
          domain:"ecommerce", provider:"shopify", action, payload,
          agent_id:"prototype-ui", session_id:PROTO_SESSION, context_snapshot:context
        })
      });
      if (revision !== shopifyRevision || !isLive() || isBeds24()) return;
      currentRun = run; renderResult(run);
      if (action === 'check_reserve') shopifyOrder.approve(payload, run);
      if (run.entity_id) loadHistory(run.entity_id);
      toast("Live Shopify read verified.", true);
    } catch (err) { toast(err.message); }
    finally { $("run").disabled=false; $("run").innerHTML="Run <span>→</span>"; }
  }

  async function runBeds24() {
    // Every new attempt revokes the previous approval, including failed reads.
    beds24Booking?.invalidate();
    if (!sessionStorage.getItem(TOKEN_KEY)) { toast('Sign in as admin to use Beds24.'); return; }
    const action = $("action").value;
    try {
      const payload = travel.payload(action);
      const revision = travel.revision;
      $("run").disabled = true; $("provider").disabled = true; $("run").textContent = 'Asking Beds24…';
      const run = await request('/gateway/call', {method:'POST',body:JSON.stringify({
        domain:'travel',provider:'beds24',action,payload,agent_id:'prototype-ui',session_id:PROTO_SESSION
      })});
      run.action=action;
      if (travel.revision!==revision) { $("result").textContent='Inputs changed during the request. Run the booking check again.'; return; }
      currentRun = run; renderResult(run); travel.render(run.result || {});
      if (action === 'check_booking') beds24Booking.approve(payload, run);
      if (run.entity_id) {
        const evidence = await request(`/gateway/evidence/${encodeURIComponent(run.entity_id)}`);
        if (travel.revision!==revision) return;
        run.evidence_nodes = latestEvidenceSnapshot(evidence.nodes); renderResult(run);
      }
      $("result").insertAdjacentHTML('afterbegin', '<p>The room check is advisory. Use the verified booking button below to create the Beds24 booking.</p>');
    } catch (err) { toast(err.message); }
    finally { $("run").disabled=false; $("provider").disabled=false; $("run").textContent=$("action").selectedOptions[0]?.textContent || 'Run travel check'; }
  }

  async function runSimulation() {
    if (isLive()) return runLive();
    let payload;
    try { payload = JSON.parse($("payload").value || "{}"); }
    catch (_) { toast("Payload is not valid JSON."); return; }

    const domain = $("domain").value, action = $("action").value;
    const id = $("entity-id").value.trim();
    if (domain === "ecommerce") payload.product_id = id;
    if (domain === "devops" && action === "deploy") payload.deployment_id = id;
    if (domain === "devops" && action !== "deploy") payload.issue_id = id;

    const context = {};
    if ($("budget-enabled").checked && $("budget-limit").value !== "") {
      context.budget_limit = Number($("budget-limit").value);
      if (domain === "ecommerce") payload.budget_limit = context.budget_limit;
    }
    try {
      $("run").disabled = true; $("run").textContent = "Running…";
      const run = await request("/prototype/simulate", {
        method:"POST", body:JSON.stringify({
          domain, action, payload, agent_id:"prototype-ui",
          fault_config:activeFault(), context_snapshot:context
        })
      });
      currentRun = run; renderResult(run);
      renderMetrics(run.comparison_metrics || []);
      toast("Simulation completed.", true);
    } catch (err) { toast(err.message); }
    finally { $("run").disabled=false; $("run").innerHTML="Run <span>→</span>"; }
  }

  function renderMetrics(rows) {
    $("comparison-body").innerHTML = rows.map(r => `<tr>
      <td><b>${escapeHtml(r.mode)}</b></td><td>${Number(r.detection_precision).toFixed(3)}</td>
      <td>${Number(r.detection_recall).toFixed(3)}</td><td>${Number(r.false_block_rate).toFixed(3)}</td>
      <td>${escapeHtml(r.unsafe_actions_prevented)}</td><td>${Number(r.task_success).toFixed(3)}</td>
      <td>${Number(r.avg_latency_ms).toFixed(2)} ms</td><td>${escapeHtml(r.token_overhead)}</td>
    </tr>`).join("");
  }

  async function loadMetrics() {
    try { renderMetrics(await request(`/prototype/comparison-metrics?domain=${encodeURIComponent($("domain").value)}`)); }
    catch (_) { $("comparison-body").innerHTML = `<tr><td colspan="8">Metrics unavailable until the backend is running.</td></tr>`; }
  }

  async function generateCertificate() {
    if (!currentRun?.run_id) return;
    try {
      $("generate-cert").disabled = true;
      const cert = await request("/prototype/certificate", {method:"POST",body:JSON.stringify({run_id:currentRun.run_id})});
      renderCertificate(cert); toast("Certificate generated.", true);
    } catch (err) { toast(err.message); $("generate-cert").disabled=false; }
  }

  document.addEventListener("DOMContentLoaded", () => {
    shopifyOrder = ToolTruthShopifyOrder($("shopify-order"), {
      sessionId: PROTO_SESSION,
      call: body => request('/gateway/call', {method:'POST', body:JSON.stringify(body)})
    });
    beds24Booking = ToolTruthBeds24Booking($("beds24-booking"), {
      sessionId: PROTO_SESSION,
      call: body => request('/gateway/call', {method:'POST', body:JSON.stringify(body)})
    });
    shopifyOrder.setActive(isLive() && !isBeds24());
    beds24Booking.setActive(isBeds24());
    const orderInputs = new Set(['provider','domain','action','entity-id','requested-qty','payload','price-limit','budget-enabled','budget-limit','observed-at']);
    for (const event of ['input', 'change']) document.addEventListener(event, e => {
      if (orderInputs.has(e.target.id)) { shopifyRevision++; shopifyOrder.invalidate(); }
    });
    $("domain").addEventListener("change", loadDomain);
    $("provider").addEventListener("change", applyProvider);
    document.querySelectorAll("[data-scenario]").forEach(b => b.addEventListener("click", () => runScenario(b.dataset.scenario)));
    $("action").addEventListener("change", () => {
      setPayloadForAction();
      if (isLive() && !isBeds24()) {
        $("requested-qty").closest("label").hidden = $("action").value !== "check_reserve";
      }
      if (isBeds24()) {
        beds24Booking.invalidate();
        travel.setAction($("action").value);
        $("run").textContent = $("action").selectedOptions[0].textContent;
        $("result").textContent='Action changed. Run the selected check again.';
      }
    });
    $("entity-id").addEventListener("change", setPayloadForAction);
    $("requested-qty").addEventListener("input", () => {
      if (isLive() && !isBeds24()) {
        setPayloadForAction();
        $("result").textContent = "Units requested changed. Run the check again.";
      }
    });
    $("run").addEventListener("click", runSimulation);
    $("generate-cert").addEventListener("click", generateCertificate);
    $("download-cert").addEventListener("click", downloadCertificate);
    $("stale-age").addEventListener("input", e => { $("stale-age-label").textContent=e.target.value; $("stale-age-output").value=e.target.value; });
    document.querySelectorAll(".fault-toggle input").forEach(input => input.addEventListener("change", e => {
      if (e.target.checked) document.querySelectorAll(".fault-toggle input").forEach(other => { if(other!==e.target) other.checked=false; });
    }));
    // Browsers restore the last <select> value on reload without firing "change".
    loadDomain().then(() => { if (isLive()) applyProvider(); });
  });
})();
