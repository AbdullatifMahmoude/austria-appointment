const API_BASE = window.location.origin;
let reservationsCache = [];
let activeMonitors = [];

document.addEventListener('DOMContentLoaded', () => {
    connectWebSocket();
    loadReservations();
    loadAllPersons();

    document.querySelectorAll('.nav-link').forEach(btn => {
        btn.addEventListener('click', () => switchTab(btn.dataset.tab));
    });

    document.getElementById('personForm').addEventListener('submit', handleFormSubmit);
});

function switchTab(tabId) {
    document.querySelectorAll('.nav-link').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.tab-content').forEach(c => c.classList.remove('active'));

    const activeNav = document.querySelector(`.nav-link[data-tab="${tabId}"]`);
    if (activeNav) activeNav.classList.add('active');
    
    const activeContent = document.getElementById(`tab-${tabId}`);
    if (activeContent) activeContent.classList.add('active');

    if (tabId === 'monitoring') loadReservations();
    if (tabId === 'clients') loadAllPersons();
    if (tabId === 'add-person') loadReservationDropdown();
}

// ─── WebSocket Connectivity ───────────────────────────────
function connectWebSocket() {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const wsUrl = `${protocol}//${window.location.host}/ws`;
    const ws = new WebSocket(wsUrl);

    ws.onopen = () => {
        const stat = document.getElementById('connectionStatus');
        stat.classList.add('connected');
        stat.querySelector('span').textContent = 'Protocol Synced';
    };

    ws.onmessage = (event) => {
        const data = JSON.parse(event.data);
        handleWSUpdate(data);
    };

    ws.onclose = () => {
        const stat = document.getElementById('connectionStatus');
        stat.classList.remove('connected');
        stat.querySelector('span').textContent = 'Protocol Link Lost';
        setTimeout(connectWebSocket, 5000);
    };
}

function handleWSUpdate(data) {
    const logTypes = ['log', 'checking', 'found', 'booked', 'appointment_booked', 'error', 'no_slots', 'captcha_attempt', 'captcha_rejected'];
    if (logTypes.includes(data.type)) {
        addLogEntry(data);
    }

    // Refresh reservation and queue lists on major state changes
    if (['appointment_booked', 'monitoring_started', 'monitoring_stopped', 'status_changed', 'checking'].includes(data.type)) {
        // Debounce refresh slightly to avoid blast on startup
        if (!window._refreshTimeout) {
            window._refreshTimeout = setTimeout(() => {
                loadReservations();
                window._refreshTimeout = null;
            }, 1000);
        }
    }

    if (data.type === 'appointment_booked') {
        showToast(`CRITICAL SUCCESS: Appointment Secured for ${data.data?.person_name}`, 'success');
    }
}

// ─── Operation Logic ─────────────────────────────────────
async function loadReservations() {
    try {
        const [resRes, monRes] = await Promise.all([
            fetch(`${API_BASE}/reservations/`),
            fetch(`${API_BASE}/monitors/active`)
        ]);

        reservationsCache = await resRes.json();
        const monData = await monRes.json();
        activeMonitors = monData.active_monitors || [];

        renderReservations();
        loadReservationDropdown();
    } catch (e) {
        console.error('Data Sync Error', e);
    }
}

function renderReservations() {
    const grid = document.getElementById('reservationsGrid');
    if (!grid) return;

    if (reservationsCache.length === 0) {
        grid.innerHTML = '<div style="padding: 60px; text-align: center; color: var(--text-dim); grid-column: 1/-1;"><p>No operation categories identified in matrix.</p></div>';
        return;
    }

    grid.innerHTML = reservationsCache.map(r => {
        const isRunning = activeMonitors.includes(r.id);
        const statusText = isRunning ? 'SCAN ACTIVE' : (r.pending_count > 0 ? 'READY' : 'IDLE');
        
        return `
        <div class="res-card">
            <div class="res-card-head">
                <div class="res-info">
                    <h3>${r.name}</h3>
                    <div class="res-id">CID: ${r.calendar_id}</div>
                </div>
                <span class="res-badge ${isRunning ? 'running' : 'stopped'}">
                    ${statusText}
                </span>
            </div>
            
            <div class="res-stats">
                <div>
                    <span class="stat-label">Identified</span>
                    <span class="stat-val">${r.person_count}</span>
                </div>
                <div>
                    <span class="stat-label">In Queue</span>
                    <span class="stat-val">${r.pending_count}</span>
                </div>
            </div>

            <div class="res-queue-section" id="queue-${r.id}" style="max-height: 200px; overflow-y: auto; background: rgba(0,0,0,0.2); padding: 5px;">
                <p style="padding: 10px; font-size: 11px; color: var(--text-muted);">Synchronizing local queue...</p>
            </div>

            <div class="res-actions">
                ${isRunning
                    ? `<button class="btn btn-danger btn-block" onclick="stopReservationBot(${r.id})">TERMINATE LOOP</button>`
                    : `<button class="btn btn-primary btn-block" onclick="startReservationBot(${r.id})" ${r.pending_count === 0 ? 'disabled' : ''}>INITIALIZE LOOP</button>`
                }
                <button class="btn btn-outline" style="width: 50px;" onclick="switchTab('add-person'); document.getElementById('reservationDropdown').value='${r.id}';" title="Assign Target">👤+</button>
            </div>
        </div>
        `;
    }).join('');

    reservationsCache.forEach(r => loadQueue(r.id));
}

async function loadQueue(reservationId) {
    try {
        const response = await fetch(`${API_BASE}/reservations/${reservationId}/queue`);
        const persons = await response.json();
        renderQueue(reservationId, persons);
    } catch (e) {
        console.error(`Queue load error for ${reservationId}`, e);
    }
}

function renderQueue(reservationId, persons) {
    const wrapper = document.getElementById(`queue-${reservationId}`);
    if (!wrapper) return;

    if (persons.length === 0) {
        wrapper.innerHTML = '<p style="padding: 15px; font-size: 12px; color: var(--text-muted); text-align: center;">No targets in this sector.</p>';
        return;
    }

    const isRunning = activeMonitors.includes(reservationId);

    wrapper.innerHTML = `
        <table style="width: 100%; border-collapse: collapse;">
            <tbody>
                ${persons.map((p, idx) => {
                    const isActive = p.status === 'in_progress';
                    return `
                    <tr style="border-bottom: 1px solid var(--glass-border);">
                        <td style="padding: 8px;"><div class="q-pos ${isActive ? 'active' : ''}">${p.queue_position}</div></td>
                        <td style="padding: 8px;">
                            <div style="font-size: 13px; font-weight: 700;">${p.firstname} ${p.lastname}</div>
                            <div style="font-size: 10px; color: var(--text-dim); font-family: monospace;">${p.traveldocument_number}</div>
                        </td>
                        <td style="padding: 8px; text-align: right;">
                            <div class="queue-actions">
                                <button class="queue-btn" onclick="movePersonUp(${reservationId}, ${idx}, ${JSON.stringify(persons.map(pp => pp.id)).replace(/"/g, '&quot;')})" 
                                    ${idx === 0 || p.status !== 'pending' ? 'disabled' : ''}>↑</button>
                                <button class="queue-btn" onclick="resetPersonStatus(${p.id})" title="Reset to Pending" ${p.status === 'pending' ? 'disabled' : ''}>↻</button>
                                <button class="queue-btn" onclick="editPerson(${p.id})" ${isRunning ? 'disabled' : ''}>✏</button>
                            </div>
                        </td>
                    </tr>
                    `;
                }).join('')}
            </tbody>
        </table>
    `;
}

// ─── Intelligence Feed ────────────────────────────────────
function addLogEntry(data) {
    const container = document.getElementById('logsContainer');
    if (!container) return;

    const row = document.createElement('div');
    row.className = 'log-row';
    const time = new Date().toLocaleTimeString('en-US', { hour12: false });
    
    const res = reservationsCache.find(r => r.id === data.reservation_id);
    const resName = res ? (res.name.length > 20 ? res.name.substring(0, 17) + '...' : res.name) : 'SYSTEM';
    const pName = data.data?.person_name || 'Protocol';
    
    let msg = data.data?.message || 'Action in progress...';
    if (data.type === 'checking') msg = 'Scanning for available appointments...';
    if (data.type === 'no_slots') msg = 'Scan complete: No slots available at this moment.';
    if (data.type === 'found') msg = '✅ APPOINTMENT SPOT DETECTED - Initiating booking flow!';
    if (data.type === 'error') msg = `🚨 ERROR: ${msg}`;
    if (data.type === 'captcha_attempt') msg = `🤖 Solving CAPTCHA (Attempt ${data.data?.attempt} of ${data.data?.max})...`;
    if (data.type === 'captcha_rejected') msg = `❌ CAPTCHA rejected (Attempt ${data.data?.attempt}), requesting new image...`;
    if (data.type === 'appointment_booked' || data.type === 'booked') msg = `🎉 SUCCESS! Appointment confirmed. Code: ${data.data?.confirmation_code || 'N/A'}`;

    row.innerHTML = `
        <div class="log-time">${time}</div>
        <div style="font-size: 10px; opacity: 0.6;">⚡</div>
        <div class="log-res">${resName}</div>
        <div class="log-person">${pName}</div>
        <div class="log-msg">${msg}</div>
    `;

    container.insertBefore(row, container.firstChild);
    if (container.children.length > 200) container.removeChild(container.lastChild);
}

// ─── Database Operations ──────────────────────────────────
async function loadAllPersons() {
    try {
        const res = await fetch(`${API_BASE}/persons/`);
        const persons = await res.json();
        const container = document.getElementById('allPersonsTable');
        if (!container) return;
        
        if (persons.length === 0) {
            container.innerHTML = '<p style="text-align:center; padding:60px; color:var(--text-dim);">Central registry is empty.</p>';
            return;
        }

        container.innerHTML = `
            <div class="table-container">
                <table>
                    <thead>
                        <tr>
                            <th>IDENTIFIER</th>
                            <th>REGISTRY NODE</th>
                            <th>PROTOCOL STATUS</th>
                            <th>ADMIN</th>
                        </tr>
                    </thead>
                    <tbody>
                        ${persons.map(p => `
                        <tr>
                            <td>
                                <div style="font-weight:800; color:#fff;">${p.firstname} ${p.lastname}</div>
                                <div style="font-size:11px; color:var(--text-muted); font-family: 'JetBrains Mono';">${p.traveldocument_number} — ${p.email}</div>
                            </td>
                            <td>${reservationsCache.find(r => r.id === p.reservation_id)?.name || 'UNASSIGNED'}</td>
                            <td><span class="q-status status-${p.status}">${p.status.toUpperCase()}</span></td>
                            <td>
                                <div class="queue-actions">
                                    <button class="queue-btn" onclick="resetPersonStatus(${p.id})" title="Reset to Pending" ${p.status === 'pending' ? 'disabled' : ''}>↻</button>
                                    <button class="queue-btn" onclick="editPerson(${p.id})">✏</button>
                                    <button class="queue-btn btn-danger" onclick="removePerson(${p.id})" style="background: rgba(244,63,94,0.1); color: var(--accent); border-color: rgba(244,63,94,0.2);">✕</button>
                                </div>
                            </td>
                        </tr>
                        `).join('')}
                    </tbody>
                </table>
            </div>
        `;
    } catch (e) { console.error('Registry sync error', e); }
}

async function startReservationBot(id) {
    try {
        const res = await fetch(`${API_BASE}/reservations/${id}/start`, { method: 'POST' });
        if (res.ok) {
            showToast('Protocol Link Established', 'success');
            loadReservations();
        } else {
            const err = await res.json();
            showToast(`ACCESS DENIED: ${err.detail}`, 'error');
        }
    } catch (e) { showToast('Link Error', 'error'); }
}

async function stopReservationBot(id) {
    try {
        await fetch(`${API_BASE}/reservations/${id}/stop`, { method: 'POST' });
        showToast('Protocol Link Severed', 'info');
        loadReservations();
    } catch (e) { showToast('Link Error', 'error'); }
}

async function resetPersonStatus(id) {
    try {
        const res = await fetch(`${API_BASE}/persons/${id}/reset-status`, { method: 'POST' });
        if (res.ok) {
            showToast('Target Re-Synchronized', 'success');
            loadReservations();
            loadAllPersons();
        }
    } catch (e) { showToast('Sync Error', 'error'); }
}

async function removePerson(id) {
    if (!confirm('ERASE target from registry?')) return;
    try {
        await fetch(`${API_BASE}/persons/${id}`, { method: 'DELETE' });
        showToast('Record Purged', 'info');
        loadReservations();
        loadAllPersons();
    } catch (e) { showToast('Erasure Failure', 'error'); }
}

async function movePersonUp(reservationId, index, personIds) {
    if (index <= 0) return;
    const ids = [...personIds];
    [ids[index - 1], ids[index]] = [ids[index], ids[index - 1]];
    try {
        const res = await fetch(`${API_BASE}/reservations/${reservationId}/reorder`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ person_ids: ids })
        });
        if (res.ok) loadQueue(reservationId);
    } catch (e) { console.error('Priority shift error', e); }
}

async function handleFormSubmit(e) {
    e.preventDefault();
    const fd = new FormData(e.target);
    const data = {};
    fd.forEach((v, k) => {
        // Correctly identify all date fields (Birth, Issue, Expiration/Until)
        if (k.includes('date') || k.includes('until')) {
            data[k] = formatDateToBackend(v);
        }
        else if (k === 'reservation_id') {
            data[k] = parseInt(v);
        }
        else {
            // Keep as string (including 'sex' which requires regex "1" or "2")
            data[k] = v;
        }
    });

    try {
        const url = editingPersonId ? `${API_BASE}/persons/${editingPersonId}` : `${API_BASE}/persons/`;
        const method = editingPersonId ? 'PUT' : 'POST';
        const res = await fetch(url, {
            method: method,
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(data)
        });
        if (res.ok) {
            showToast(editingPersonId ? 'Database Synchronized' : 'Target Identified', 'success');
            if (editingPersonId) cancelEdit();
            else e.target.reset();
            switchTab('monitoring');
        } else {
            const err = await res.json();
            showToast(`Sync Error: ${err.detail?.[0]?.msg || err.detail}`, 'error');
        }
    } catch (e) { showToast('Network Error', 'error'); }
}

let editingPersonId = null;
async function editPerson(id) {
    try {
        const res = await fetch(`${API_BASE}/persons/${id}`);
        const p = await res.json();
        editingPersonId = id;
        switchTab('add-person');
        
        const form = document.getElementById('personForm');
        Object.keys(p).forEach(k => {
            const field = form.querySelector(`[name="${k}"]`);
            if (field) {
                field.value = (k.includes('date') || k.includes('until')) ? formatDateToInput(p[k]) : p[k];
            }
        });
        
        document.getElementById('formTitle').textContent = `✏️ Adjust Target: ${p.firstname}`;
        document.getElementById('submitBtn').textContent = '🛡️ Sychronize Changes';
        document.getElementById('cancelEditBtn').style.display = 'block';
        window.scrollTo({ top: 0, behavior: 'smooth' });
    } catch (e) { showToast('Recovery Error', 'error'); }
}

function cancelEdit() {
    editingPersonId = null;
    document.getElementById('personForm').reset();
    document.getElementById('formTitle').textContent = '👤 Register New Target';
    document.getElementById('submitBtn').textContent = '🛡️ Synchronize Target to Matrix';
    document.getElementById('cancelEditBtn').style.display = 'none';
}

// ─── Utilities ─────────────────────────────────────────────
function showToast(m, t = 'info') {
    const c = document.getElementById('toastContainer');
    const toast = document.createElement('div');
    toast.className = `toast ${t}`;
    const icon = t === 'success' ? '🛡️' : (t === 'error' ? '🚫' : '📡');
    toast.innerHTML = `<span style="font-size:20px;">${icon}</span> <span>${m}</span>`;
    c.appendChild(toast);
    setTimeout(() => {
        toast.style.transform = 'translateX(120%)';
        setTimeout(() => toast.remove(), 400);
    }, 4000);
}

function formatDateToBackend(d) {
    if (!d) return "";
    const [y, m, day] = d.split('-');
    return `${day}/${m}/${y}`;
}

function formatDateToInput(d) {
    if (!d || !d.includes('/')) return "";
    const [day, m, y] = d.split('/');
    return `${y}-${m}-${day}`;
}

async function loadReservationDropdown() {
    const d = document.getElementById('reservationDropdown');
    if (!d) return;
    const current = d.value;
    d.innerHTML = '<option value="">-- No Category Locked --</option>' + 
        reservationsCache.map(r => `<option value="${r.id}">${r.name}</option>`).join('');
    if (current) d.value = current;
}