// Explicit, verified Beds24 booking. Pending request IDs survive a page reload.
window.ToolTruthBeds24Booking = function(host, {call, sessionId, storage = sessionStorage}) {
  const esc = x => String(x ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const key = 'tooltruth_site_beds24_booking_v1';
  let approved = null, busy = false, operation = null, active = true;
  try { operation = JSON.parse(storage.getItem(key) || 'null'); } catch (_) {}
  if (operation && (typeof operation.request_id !== 'string' || !operation.request_id.startsWith('site-booking-'))) operation = null;
  const pending = () => operation && !['created','blocked','rejected','conflict'].includes(operation.state);
  function save() { storage.setItem(key, JSON.stringify(operation)); }
  function render() {
    host.hidden = !active || (!approved && !operation);
    const record = operation?.record;
    host.innerHTML = `<h3>Book with Beds24</h3>
      ${approved ? `<p>Verified stay: <strong>${esc(approved.quantity)} room(s), ${esc(approved.arrival)} to ${esc(approved.departure)}</strong>.</p>
      <p>Creating a booking consumes live Beds24 availability. No payment is collected and no guest or host notification is sent.</p>
      <div class="travel-grid">
        <label>Guest first name<input data-booking-field="first_name" maxlength="100" autocomplete="given-name" required></label>
        <label>Guest last name<input data-booking-field="last_name" maxlength="100" autocomplete="family-name" required></label>
        <label>Guest email<input data-booking-field="email" type="email" maxlength="100" autocomplete="email" required></label>
      </div>` : ''}
      ${operation ? `<p role="status"><strong>${operation.state === 'created' ? 'Booking confirmed' : 'Request: '+esc(operation.state)}</strong></p>
      <p>${esc(operation.reason || 'The outcome is not yet confirmed. Check status before another booking.')}</p>
      <p>Request ID: <code>${esc(operation.request_id)}</code></p>
      ${record?.id ? `<p>Beds24 booking ID: <code>${esc(record.id)}</code></p>` : ''}
      ${record?.status ? `<p>Booking status: ${esc(record.status)}</p>` : ''}` : ''}
      ${pending() ? '<p>Do not submit another booking while this request is unresolved.</p><button type="button" class="btn btn-ghost" data-booking-status>Check booking status</button>' :
      approved ? `<button type="button" class="btn btn-primary" data-booking-create>${operation?.state === 'created' ? 'Create another Beds24 booking' : 'Book room in Beds24'}</button>` : ''}`;
    host.querySelector('[data-booking-create]')?.addEventListener('click', create);
    host.querySelector('[data-booking-status]')?.addEventListener('click', checkStatus);
    host.querySelectorAll('button').forEach(b => { b.disabled = busy; });
  }
  function invalidate() { approved = null; render(); }
  function setActive(value) { active = Boolean(value); render(); }
  function approve(payload, result) {
    if (result.provider !== 'beds24' || result.action !== 'check_booking' || result.decision !== 'allow' ||
        !result.checks?.length || result.checks.some(c => !c.passed) ||
        !result.checks.some(c => c.name === 'sufficient_rooms') ||
        !Number.isInteger(payload.quantity) || payload.quantity < 1) { invalidate(); return; }
    approved = {...payload};
    render();
  }
  function accept(out) {
    if (!out || typeof out.state !== 'string') throw Error('Booking outcome was not confirmed. Check status.');
    if (out.created === true && out.record?.id) {
      operation.state = 'created'; operation.record = out.record;
      operation.reason = out.reason; approved = null;
    } else {
      operation.state = out.state === 'created' ? 'unknown' : out.state;
      operation.reason = out.reason || 'No verified Beds24 booking ID was returned.';
      if (['blocked','rejected','conflict'].includes(operation.state)) approved = null;
    }
    save();
  }
  async function create() {
    if (!active || busy || !approved || pending()) return;
    const guest = {};
    for (const name of ['first_name','last_name','email']) {
      const input = host.querySelector(`[data-booking-field="${name}"]`);
      if (!input?.reportValidity()) return;
      guest[name] = input.value.trim();
    }
    busy = true;
    const requestId = 'site-booking-'+(globalThis.crypto?.randomUUID?.() || Date.now().toString(36)+'-'+Math.random().toString(36).slice(2));
    operation = {request_id: requestId, state: 'processing', session_id: sessionId};
    const payload = {...approved, ...guest, request_id: requestId};
    try { save(); } catch (_) {
      operation = {request_id: requestId, state: 'rejected', reason: 'Could not save the request ID in this tab. No booking was submitted.'};
      approved = null; busy = false; render(); return;
    }
    render();
    try { accept(await call({domain:'travel', provider:'beds24', action:'create_booking', payload,
                             agent_id:'site-booking', session_id:sessionId})); }
    catch (err) {
      operation.state = 'unknown'; operation.reason = err.message + ' Check status; do not create another booking.';
      try { save(); } catch (_) {}
    } finally { busy = false; render(); }
  }
  async function checkStatus() {
    if (busy || !operation) return;
    busy = true; render();
    try { accept(await call({domain:'travel', provider:'beds24', action:'get_write_status',
      payload:{request_id:operation.request_id}, agent_id:'site-booking', session_id:operation.session_id || sessionId})); }
    catch (err) { operation.reason = err.message + ' The request remains unresolved.'; }
    finally { busy = false; render(); }
  }
  render();
  return {approve, invalidate, setActive};
};
