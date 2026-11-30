// Shared Beds24 room inventory controls. API credentials never enter the browser.
window.ToolTruthBeds24 = function(host, onPlanChange = () => {}) {
  const esc = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const expiryLabel = value => {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? 'unknown time' : date.toLocaleString([], {
      month:'short', day:'numeric', hour:'2-digit', minute:'2-digit', timeZoneName:'short'
    });
  };
  const day = new Date();day.setUTCDate(day.getUTCDate()+7);
  const after = new Date(day);after.setUTCDate(after.getUTCDate()+1);
  host.innerHTML = `<p class="travel-mode" role="status">Beds24 · checking configuration…</p>
    <p class="muted">Live room inventory from your Beds24 property. Checks do not create bookings.</p>
    <p class="booking-scope" role="status"></p>
    <div class="travel-grid">
      <label>Room ID<input data-field="room_id" type="number" min="1" step="1" required></label>
      <label>Check-in<input data-field="arrival" type="date" value="${day.toISOString().slice(0,10)}" required></label>
      <label>Check-out<input data-field="departure" type="date" value="${after.toISOString().slice(0,10)}" required></label>
      <label>Adults per room<input data-field="adults" type="number" min="1" max="10" step="1" value="2" required></label>
      <label>Rooms requested<input data-field="quantity" type="number" min="1" max="100" step="1" value="1" required></label>
      <label>Total budget (optional)<input data-field="budget_limit" type="number" min="0" step="0.01" placeholder="All rooms, entire stay"></label>
      <label>Budget currency<input data-field="currency" value="INR" maxlength="3" pattern="[A-Za-z]{3}" required></label>
    </div>
    <div class="travel-offers" aria-live="polite"></div>
    <details class="race-demo">
      <summary>Show a two-agent race condition</summary>
      <p>Both agents read the live room data, then submit competing checks together. This demo uses the room, dates and guests above, without a budget constraint.</p>
      <div class="travel-grid">
        <label>Agent A — rooms requested<input data-field="agent_a_quantity" type="number" min="1" max="100" step="1" value="7" required></label>
        <label>Agent B — rooms requested<input data-field="agent_b_quantity" type="number" min="1" max="100" step="1" value="7" required></label>
      </div>
      <button type="button" class="btn btn-ghost" data-race-run>Run two-agent race check</button>
      <button type="button" class="btn btn-ghost" data-race-release disabled>Release demo claims</button>
      <p>Pending claims count against other ToolTruth checks for 120 seconds. They do not reserve rooms or change Beds24 inventory. Release them when finished.</p>
      <div data-race-output aria-live="polite"></div>
    </details>
    `;
  const field=name=>host.querySelector(`[data-field="${name}"]`);
  const list=host.querySelector('.travel-offers');
  let revision=0;
  function setAction(action) {
    const read=action==='get_inventory';
    for(const name of ['quantity','budget_limit','currency']) field(name).closest('label').hidden=read;
    host.querySelector('.booking-scope').textContent=read
      ? 'Inventory read only. Requested rooms and budget are not evaluated.'
      : 'Booking check: verifies requested room count and your total budget against current Beds24 data.';
    revision++;
  }
  host.addEventListener('input',()=>{revision++;onPlanChange();});
  function setConfig(s) {
    host.querySelector('.travel-mode').textContent=s?.requires_login ? 'Beds24 · sign in as admin to verify the connection' : s?.configured ? 'Beds24 · LIVE API · room prices and availability' : 'Beds24 · connection not verified — check backend configuration or sign in';
    if(s?.room_id)field('room_id').value=s.room_id;
  }
  function payload(action) {
    for(const name of ['room_id','arrival','departure','adults',...(action==='check_booking'?['quantity','budget_limit','currency']:[])]) {
      if(!field(name).reportValidity())throw Error('Check the highlighted room field.');
    }
    const p={room_id:Number(field('room_id').value),arrival:field('arrival').value,departure:field('departure').value,adults:Number(field('adults').value)};
    if(p.departure<=p.arrival)throw Error('Check-out must be after check-in.');
    if(action==='check_booking') {
      p.quantity=Number(field('quantity').value);
      if(field('budget_limit').value!==''){p.budget_limit=field('budget_limit').value;p.currency=field('currency').value.toUpperCase();}
    }
    return p;
  }
  function render(result) {
    const current=result.inventory;
    if(!current){list.textContent='No verified room data returned. Review the gateway message.';return;}
    const seen=result.you_saw;
    list.innerHTML=`<h3>${esc(current.property_name)} · ${esc(current.room_name)}</h3>
      <p><strong>${esc(current.available_rooms)} rooms available</strong> throughout the requested stay.<br>
      Beds24 quote: <strong>${current.total_per_room!==null?esc(current.total_per_room)+' '+esc(current.currency)+' per room for '+esc(current.nights)+' night(s)':'No bookable offer for these dates and guests'}</strong></p>
      ${result.total_amount!==null && result.total_amount!==undefined?`<p>Total for requested rooms: <strong>${esc(result.total_amount)} ${esc(current.currency)}</strong></p>`:''}
      ${result.race_info?`<p>After other agents’ pending claims: <strong>${esc(result.race_info.remaining_after_other_claims)} rooms remain</strong> for this plan.</p>`:''}
      ${result.pending_claim?`<p>Your ToolTruth pending claim: ${esc(result.pending_claim.quantity)} rooms, expires ${esc(expiryLabel(result.pending_claim.expires_at))}. No Beds24 reservation was made.</p>`:''}
      ${seen?`<p>Agent previously saw ${esc(seen.total_per_room??'no quote')} ${esc(seen.currency)} per room/stay and ${esc(seen.available_rooms)} rooms.</p>`:''}
      <div class="table-wrap"><table><thead><tr><th>Night</th><th>Nightly rate</th><th>Available rooms</th></tr></thead><tbody>${current.calendar.map(d=>`<tr><td>${esc(d.date)}</td><td>${esc(d.nightly_price??'Not set')} ${esc(current.currency)}</td><td>${esc(d.available_rooms)}</td></tr>`).join('')}</tbody></table></div>`;
  }
  const demoKey='race-'+(globalThis.crypto?.randomUUID?.() || Date.now().toString(36)+Math.random().toString(36).slice(2));
  const sessions=[demoKey+'-a',demoKey+'-b'];
  const demoRun=host.querySelector('[data-race-run]'),demoRelease=host.querySelector('[data-race-release]'),demoOutput=host.querySelector('[data-race-output]');
  let demoPlan=null,demoBusy=false;
  const demoCall=(action,payload,index)=>ToolTruthAPI.gatewayCall({domain:'travel',provider:'beds24',action,payload,
    agent_id:index===0?'race-demo-agent-a':'race-demo-agent-b',session_id:sessions[index]});
  async function releaseDemo() {
    if(!demoPlan)return;
    const responses=await Promise.all(sessions.map((_,i)=>demoCall('release_claim',{room_id:demoPlan.room_id},i)));
    if(responses.some(r=>r.decision!=='allow'))throw Error('Some demo claims could not be released. Try again or wait for expiry.');
    demoPlan=null;
  }
  demoRun.addEventListener('click',async()=>{
    if(demoBusy)return;
    try {
      if(!field('agent_a_quantity').reportValidity()||!field('agent_b_quantity').reportValidity())return;
      const plan=payload('get_inventory');
      const quantities=[Number(field('agent_a_quantity').value),Number(field('agent_b_quantity').value)];
      demoBusy=true;demoRun.disabled=demoRelease.disabled=true;
      demoOutput.textContent='Reading live room data for Agent A and Agent B…';
      await releaseDemo();demoPlan=plan;
      const reads=await Promise.all(sessions.map((_,i)=>demoCall('get_inventory',plan,i)));
      if(reads.some(r=>r.decision!=='allow'||!r.result?.inventory))throw Error('Both agents need a verified inventory read. '+reads.map(r=>r.reason).join(' '));
      demoOutput.textContent='Both agents have read inventory. Submitting competing booking checks…';
      const responses=await Promise.all(sessions.map((_,i)=>demoCall('check_booking',{...plan,quantity:quantities[i]},i)));
      demoOutput.innerHTML=`<h3>Two-agent results</h3><p>Stay: ${esc(plan.arrival)} to ${esc(plan.departure)}. Each row is an independent agent session.</p><div class="table-wrap"><table><thead><tr><th>Agent</th><th>Rooms seen</th><th>Requested</th><th>Decision</th><th>Reason</th></tr></thead><tbody>${responses.map((r,i)=>`<tr><td>${i===0?'A':'B'}</td><td>${esc(reads[i].result.inventory.available_rooms)}</td><td>${esc(quantities[i])}</td><td><strong>${esc(r.decision.replaceAll('_',' ').toUpperCase())}</strong></td><td>${esc(r.reason)}${r.result?.pending_claim?`<br>Claim expires ${esc(expiryLabel(r.result.pending_claim.expires_at))}`:''}</td></tr>`).join('')}</tbody></table></div><p>The first request to acquire the claim lock wins; either agent may be first. Beds24 availability has not been changed.</p>`;
    }catch(error){demoOutput.textContent=error.message+' Release demo claims when finished.';}
    finally{demoBusy=false;demoRun.disabled=false;demoRelease.disabled=!demoPlan;}
  });
  demoRelease.addEventListener('click',async()=>{
    if(demoBusy)return;
    demoBusy=true;demoRun.disabled=demoRelease.disabled=true;
    try{await releaseDemo();demoOutput.textContent='Demo claims released. Other room checks can use the available capacity again.';}
    catch(error){demoOutput.textContent=error.message;}
    finally{demoBusy=false;demoRun.disabled=false;demoRelease.disabled=!demoPlan;}
  });
  setAction('check_booking');
  return {payload,render,setConfig,setAction,get revision(){return revision;},get roomId(){return field('room_id').value.trim();}};
};
