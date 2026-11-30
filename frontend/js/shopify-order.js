// Explicit, verified Shopify checkout. Pending request IDs survive a page reload.
window.ToolTruthShopifyOrder = function(host, {call, sessionId, storage = sessionStorage}) {
  const esc = x => String(x ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const key = 'tooltruth_site_shopify_order_v1';
  let approved = null, busy = false, operation = null, active = true;
  try { operation = JSON.parse(storage.getItem(key) || 'null'); } catch (_) {}
  if (operation && (typeof operation.request_id !== 'string' || !operation.request_id.startsWith('site-order-'))) operation = null;
  const pending = () => operation && !['created','blocked','rejected','conflict'].includes(operation.state);
  function save() { storage.setItem(key, JSON.stringify(operation)); }
  function render() {
    host.hidden = !active || (!approved && !operation);
    const record = operation?.record;
    host.innerHTML = `<h3>Order from Shopify</h3>
      ${approved ? `<p>Verified request: <strong>${esc(approved.quantity)} × ${esc(approved.sku)}</strong>.</p>
      <p>Creating an order commits inventory in Shopify. Payment stays pending; products are not fulfilled. Stock and constraints are checked again before creation.</p>` : ''}
      ${operation ? `<p role="status"><strong>${operation.state === 'created' ? 'Order created' : 'Request: '+esc(operation.state)}</strong>${record?.name ? ' · '+esc(record.name) : ''}</p>
      <p>${esc(operation.reason || 'The outcome is not yet confirmed. Check status before another order.')}</p>
      <p>Request ID: <code>${esc(operation.request_id)}</code></p>
      ${record?.id ? `<p>Order ID: <code>${esc(record.id)}</code></p>` : ''}
      ${record?.displayFinancialStatus ? `<p>Shopify payment status: ${esc(record.displayFinancialStatus)}</p>` : ''}` : ''}
      ${pending() ? '<p>Do not submit another order while this request is unresolved.</p><button type="button" class="btn btn-ghost" data-order-status>Check order status</button>' :
      approved ? `<button type="button" class="btn btn-primary" data-order-create>${operation?.state==='created' ? 'Create another Shopify order' : 'Create Shopify order'}</button>` : ''}`;
    host.querySelector('[data-order-create]')?.addEventListener('click', create);
    host.querySelector('[data-order-status]')?.addEventListener('click', checkStatus);
    host.querySelectorAll('button').forEach(b => { b.disabled = busy; });
  }
  function invalidate() { approved = null; render(); }
  function setActive(value) { active = Boolean(value); render(); }
  function approve(payload, result) {
    if (result.provider !== 'shopify' || result.decision !== 'allow' || !result.checks?.length ||
        result.checks.some(c => !c.passed) || !result.checks.some(c => c.name === 'sufficient_stock') ||
        !Number.isInteger(payload.quantity) || payload.quantity < 1) { invalidate(); return; }
    approved = {sku: payload.sku, quantity: payload.quantity};
    for (const name of ['budget_limit','max_unit_price','currency']) {
      if (payload[name] !== undefined) approved[name] = payload[name];
    }
    render();
  }
  function accept(out) {
    if (!out || typeof out.state !== 'string') throw Error('Order outcome was not confirmed. Check status.');
    if (out.created === true && out.record?.id) {
      operation.state = 'created'; operation.record = out.record;
      operation.reason = out.reason; approved = null;
    } else {
      operation.state = out.state === 'created' ? 'unknown' : out.state;
      operation.reason = out.reason || 'No verified order ID was returned.';
      if (['blocked','rejected','conflict'].includes(operation.state)) approved = null;
    }
    save();
  }
  async function create() {
    if (!active || busy || !approved || pending()) return;
    busy = true;
    const requestId = 'site-order-'+(globalThis.crypto?.randomUUID?.() || Date.now().toString(36)+'-'+Math.random().toString(36).slice(2));
    operation = {request_id: requestId, state: 'processing', session_id: sessionId};
    const payload = {...approved, request_id: requestId};
    // Persist BEFORE the network call. If persistence fails, do not submit.
    try { save(); } catch (_) {
      operation = {request_id: requestId, state: 'rejected', reason: 'Could not save the request ID in this tab. No order was submitted.'};
      approved = null; busy = false; render(); return;
    }
    render();
    try { accept(await call({domain:'ecommerce', provider:'shopify', action:'create_order', payload,
                             agent_id:'site-checkout', session_id:sessionId})); }
    catch (err) {
      operation.state = 'unknown'; operation.reason = err.message + ' Check status; do not create another order.';
      try { save(); } catch (_) {}
    } finally { busy = false; render(); }
  }
  async function checkStatus() {
    if (busy || !operation) return;
    busy = true; render();
    try { accept(await call({domain:'ecommerce', provider:'shopify', action:'get_write_status',
      payload:{request_id:operation.request_id}, agent_id:'site-checkout', session_id:operation.session_id || sessionId})); }
    catch (err) { operation.reason = err.message + ' The request remains unresolved.'; }
    finally { busy = false; render(); }
  }
  render();
  return {approve, invalidate, setActive};
};
