const API_BASE = window.location.origin;
let ws = null;
let editingPersonId = null;  // track which person is being edited

// Initialize
document.addEventListener('DOMContentLoaded', () => {
    connectWebSocket();
    loadCalendars();
    loadPersons();
    loadActiveMonitors();

    // Form submission
    document.getElementById('personForm').addEventListener('submit', handleFormSubmit);

    // Bulletproof Fail-safe: Force single selection for reservation category
    const calendarContainer = document.getElementById('reservationSelectionContainer');
    if (calendarContainer) {
        // Double protection: listen to change AND click
        const enforceSingle = (e) => {
            if (e.target.name === 'calendars' && e.target.checked) {
                const radios = document.getElementsByName('calendars');
                radios.forEach(radio => {
                    if (radio !== e.target) radio.checked = false;
                });
            }
        };
        calendarContainer.addEventListener('change', enforceSingle);
        calendarContainer.addEventListener('click', enforceSingle);
    }
});

// ─── Load calendars from backend ───────────────────────────
async function loadCalendars() {
    const container = document.getElementById('reservationSelectionContainer');
    try {
        const response = await fetch(`${API_BASE}/calendars`);
        if (!response.ok) throw new Error('Failed to fetch calendars');

        const calendars = await response.json();

        if (Object.keys(calendars).length === 0) {
            container.innerHTML = '<p style="color: #666;">No calendars available</p>';
            return;
        }

        // Using type="radio" ensures single selection by the browser.
        // We also use name="calendars" to group them.
        container.innerHTML = Object.entries(calendars).map(([id, name]) => `
            <label class="radio-label">
                <input type="radio" name="calendars" value="${id}" required>
                <span>${name}</span>
            </label>
        `).join('');
    } catch (error) {
        console.error('Error loading calendars:', error);
        container.innerHTML = '<p style="color: #ff4d4d;">Error loading calendars</p>';
    }
}

// ─── WebSocket Connection ──────────────────────────────────
function connectWebSocket() {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    ws = new WebSocket(`${protocol}//${window.location.host}/ws`);

    ws.onopen = () => {
        console.log('WebSocket Connected');
        updateConnectionStatus(true);
        showToast('Connected to server', 'success');
    };

    ws.onmessage = (event) => {
        const data = JSON.parse(event.data);
        handleWebSocketMessage(data);
    };

    ws.onclose = () => {
        console.log('WebSocket Disconnected');
        updateConnectionStatus(false);
        setTimeout(connectWebSocket, 3000);
    };

    ws.onerror = (error) => {
        console.error('WebSocket Error:', error);
    };
}

function updateConnectionStatus(connected) {
    const statusEl = document.getElementById('connectionStatus');
    const dot = statusEl.querySelector('.status-dot');
    const text = statusEl.querySelector('span:last-child');

    if (connected) {
        dot.classList.add('connected');
        text.textContent = 'Connected';
    } else {
        dot.classList.remove('connected');
        text.textContent = 'Disconnected';
    }
}

function handleWebSocketMessage(data) {
    console.log('WS Message:', data);

    switch (data.type) {
        case 'log':
        case 'checking':
        case 'found':
        case 'booked':
        case 'error':
        case 'no_slots':
        case 'captcha_attempt':
        case 'captcha_rejected':
            addLogEntry(data);
            break;

        case 'appointment_booked':
            showToast(`🎉 Appointment booked for Person #${data.person_id}!`, 'success');
            loadPersons();
            loadActiveMonitors();
            break;

        case 'monitoring_started':
            showToast(`Monitoring started for Person #${data.person_id}`, 'info');
            loadActiveMonitors();
            loadPersons();
            break;

        case 'monitoring_stopped':
            showToast(`Monitoring stopped for Person #${data.person_id}`, 'info');
            loadActiveMonitors();
            loadPersons();
            break;
    }
}

// ─── Enhanced Log Messages ─────────────────────────────────
function getLogMessage(data) {
    switch (data.type) {
        case 'checking':
            return `Checking reservation ${data.data?.calendar_id || ''}...`;
        case 'found':
            return `✅ Appointment slot found in reservation ${data.data?.calendar_id || ''}!`;
        case 'booked':
            return `🎉 Appointment booked successfully!`;
        case 'no_slots':
            return `No appointments available`;
        case 'captcha_attempt':
            return `Captcha attempt ${data.data?.attempt || '?'}/${data.data?.max || '50'}`;
        case 'captcha_rejected':
            return `Captcha rejected (attempt ${data.data?.attempt || '?'})`;
        case 'error':
            return `Error: ${data.data?.message || 'Unknown error'}`;
        case 'log':
            return data.data?.message || 'Log entry';
        default:
            return data.data?.message || JSON.stringify(data.data);
    }
}

function getLogIcon(type) {
    switch (type) {
        case 'checking':    return '🔍';
        case 'found':       return '✅';
        case 'booked':      return '🎉';
        case 'no_slots':    return '⏳';
        case 'captcha_attempt':  return '🔐';
        case 'captcha_rejected': return '❌';
        case 'error':       return '⚠️';
        case 'log':         return '📋';
        default:            return '📌';
    }
}

function addLogEntry(data) {
    const container = document.getElementById('logsContainer');
    if (!container) return;

    const row = document.createElement('tr');
    row.className = `log-entry-row log-type-${data.type}`;

    const time = new Date().toLocaleTimeString('en-US', { hour12: false });
    const icon = getLogIcon(data.type);
    const message = getLogMessage(data);

    row.innerHTML = `
        <td class="log-time">${time}</td>
        <td class="log-icon">${icon}</td>
        <td class="log-person-cell">Person #${data.person_id}</td>
        <td class="log-message">${message}</td>
    `;

    container.insertBefore(row, container.firstChild);

    // Keep only last 100 logs in global container
    while (container.children.length > 100) {
        container.removeChild(container.lastChild);
    }

    // Also add to per-person table
    addLogToPersonTable(data.person_id, {
        timestamp: new Date().toISOString(),
        status: data.type,
        message: message
    });
}

function addLogToPersonTable(personId, logData) {
    const containers = document.querySelectorAll(`.person-logs-tbody-${personId}`);
    if (containers.length === 0) return;

    const icon = getLogIcon(logData.status);
    const time = logData.timestamp ? new Date(logData.timestamp).toLocaleTimeString('en-US', { hour12: false }) : '';

    containers.forEach(container => {
        const row = document.createElement('tr');
        row.className = `log-type-${logData.status}`;
        row.innerHTML = `
            <td class="log-time">${time}</td>
            <td class="log-icon">${icon}</td>
            <td class="log-message">${logData.message}</td>
        `;
        container.insertBefore(row, container.firstChild);

        // Keep only last 20 logs in card
        while (container.children.length > 20) {
            container.removeChild(container.lastChild);
        }
    });
}

async function fetchAndRenderPersonLogs(personId) {
    try {
        const response = await fetch(`${API_BASE}/persons/${personId}/logs?limit=10`);
        if (!response.ok) return;
        const logs = await response.json();
        
        // Render logs in reverse order (oldest first then prepended) or just clear and render
        const containers = document.querySelectorAll(`.person-logs-tbody-${personId}`);
        containers.forEach(container => {
            container.innerHTML = '';
            // Backend returns newest first, so we loop and append? 
            // Actually addLogToPersonTable prepends, so we should reverse logs to prepend them in order or just loop and append.
            logs.forEach(log => {
                const icon = getLogIcon(log.status);
                const time = new Date(log.timestamp).toLocaleTimeString('en-US', { hour12: false });
                const row = document.createElement('tr');
                row.className = `log-type-${log.status}`;
                row.innerHTML = `
                    <td class="log-time">${time}</td>
                    <td class="log-icon">${icon}</td>
                    <td class="log-message">${log.message}</td>
                `;
                container.appendChild(row);
            });
        });
    } catch (error) {
        console.error(`Error fetching logs for person ${personId}:`, error);
    }
}

// ─── Date Formatting ───────────────────────────────────────
function formatDateToBackend(dateString) {
    if (!dateString) return "";
    const [year, month, day] = dateString.split('-');
    return `${day}/${month}/${year}`;
}

function formatDateToInput(dateString) {
    // Convert DD/MM/YYYY to YYYY-MM-DD for <input type="date">
    if (!dateString || !dateString.includes('/')) return "";
    const [day, month, year] = dateString.split('/');
    return `${year}-${month}-${day}`;
}

// ─── Form Submit (Create or Update) ────────────────────────
async function handleFormSubmit(e) {
    e.preventDefault();

    const formData = new FormData(e.target);
    const selectedCalendar = formData.get('calendars');
    const calendars = selectedCalendar ? [selectedCalendar] : [];

    if (calendars.length === 0) {
        showToast('⚠️ Please select a reservation category', 'error');
        return;
    }

    const personData = {
        lastname: formData.get('lastname'),
        firstname: formData.get('firstname'),
        date_of_birth: formatDateToBackend(formData.get('date_of_birth')),
        sex: formData.get('sex'),
        email: formData.get('email'),
        telephone: formData.get('telephone'),
        street: formData.get('street'),
        postcode: formData.get('postcode'),
        city: formData.get('city'),
        country: formData.get('country'),
        lastname_at_birth: formData.get('lastname_at_birth'),
        nationality_at_birth: formData.get('nationality_at_birth'),
        country_of_birth: formData.get('country_of_birth'),
        place_of_birth: formData.get('place_of_birth'),
        nationality_for_application: formData.get('nationality_for_application'),
        traveldocument_number: formData.get('traveldocument_number'),
        traveldocument_date_of_issue: formatDateToBackend(formData.get('traveldocument_date_of_issue')),
        traveldocument_valid_until: formatDateToBackend(formData.get('traveldocument_valid_until')),
        traveldocument_issuing_authority: formData.get('traveldocument_issuing_authority'),
        selected_calendars: calendars,
    };

    try {
        let response;

        if (editingPersonId) {
            // UPDATE existing person
            response = await fetch(`${API_BASE}/persons/${editingPersonId}`, {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(personData)
            });
        } else {
            // CREATE new person
            personData.is_active = true;
            response = await fetch(`${API_BASE}/persons/`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(personData)
            });
        }

        if (response.ok) {
            if (editingPersonId) {
                showToast('✅ Person updated successfully', 'success');
                cancelEdit();
            } else {
                showToast('✅ Person added & monitoring started', 'success');
            }
            e.target.reset();
            loadPersons();
            loadActiveMonitors();
        } else {
            const error = await response.json();
            showToast(`❌ Error: ${Array.isArray(error.detail) ? error.detail[0].msg : error.detail}`, 'error');
        }
    } catch (error) {
        showToast(`❌ Connection error: ${error.message}`, 'error');
    }
}

// ─── Edit Person ───────────────────────────────────────────
async function editPerson(personId) {
    try {
        const response = await fetch(`${API_BASE}/persons/${personId}`);
        const person = await response.json();

        editingPersonId = personId;

        // Fill the form with person data
        const form = document.getElementById('personForm');
        form.querySelector('[name="lastname"]').value = person.lastname || '';
        form.querySelector('[name="firstname"]').value = person.firstname || '';
        form.querySelector('[name="date_of_birth"]').value = formatDateToInput(person.date_of_birth) || '';
        form.querySelector('[name="sex"]').value = person.sex || '1';
        form.querySelector('[name="email"]').value = person.email || '';
        form.querySelector('[name="telephone"]').value = person.telephone || '';
        form.querySelector('[name="street"]').value = person.street || '';
        form.querySelector('[name="postcode"]').value = person.postcode || '';
        form.querySelector('[name="city"]').value = person.city || '';
        form.querySelector('[name="country"]').value = person.country || '65';
        form.querySelector('[name="lastname_at_birth"]').value = person.lastname_at_birth || '';
        form.querySelector('[name="nationality_at_birth"]').value = person.nationality_at_birth || '71';
        form.querySelector('[name="country_of_birth"]').value = person.country_of_birth || '71';
        form.querySelector('[name="place_of_birth"]').value = person.place_of_birth || '';
        form.querySelector('[name="nationality_for_application"]').value = person.nationality_for_application || '71';
        form.querySelector('[name="traveldocument_number"]').value = person.traveldocument_number || '';
        form.querySelector('[name="traveldocument_date_of_issue"]').value = formatDateToInput(person.traveldocument_date_of_issue) || '';
        form.querySelector('[name="traveldocument_valid_until"]').value = formatDateToInput(person.traveldocument_valid_until) || '';
        form.querySelector('[name="traveldocument_issuing_authority"]').value = person.traveldocument_issuing_authority || '71';

        // Check the correct calendar radio
        const inputs = form.querySelectorAll('[name="calendars"]');
        inputs.forEach(input => {
            input.checked = (person.selected_calendars || []).includes(input.value);
        });

        // Update form UI to show edit mode
        document.getElementById('formTitle').textContent = `✏️ Edit Person: ${person.firstname} ${person.lastname}`;
        document.getElementById('submitBtn').textContent = '💾 Update Person';

        // Show cancel button
        document.getElementById('cancelEditBtn').style.display = 'inline-flex';

        // Scroll to form
        form.scrollIntoView({ behavior: 'smooth' });

        showToast(`Editing ${person.firstname} ${person.lastname}`, 'info');
    } catch (error) {
        showToast('Error loading person data', 'error');
    }
}

function cancelEdit() {
    editingPersonId = null;
    document.getElementById('personForm').reset();
    document.getElementById('formTitle').textContent = '➕ Add New Person';
    document.getElementById('submitBtn').textContent = '💾 Save & Start Monitoring';
    document.getElementById('cancelEditBtn').style.display = 'none';
}

// ─── Load & Render ─────────────────────────────────────────
async function loadPersons() {
    try {
        const response = await fetch(`${API_BASE}/persons/`);
        const persons = await response.json();
        renderPersons(persons);
    } catch (error) {
        console.error('Error loading persons:', error);
    }
}

async function loadActiveMonitors() {
    try {
        const [monitorsRes, personsRes] = await Promise.all([
            fetch(`${API_BASE}/monitors/active`),
            fetch(`${API_BASE}/persons/active`)
        ]);

        const monitors = await monitorsRes.json();
        const persons = await personsRes.json();

        renderActiveMonitors(monitors.active_monitors, persons);
    } catch (error) {
        console.error('Error loading monitors:', error);
    }
}

async function toggleMonitoring(personId, currentlyActive) {
    const endpoint = currentlyActive ? 'stop' : 'start';

    try {
        const response = await fetch(`${API_BASE}/monitors/${personId}/${endpoint}`, {
            method: 'POST'
        });

        if (response.ok) {
            showToast(currentlyActive ? 'Monitoring stopped' : 'Monitoring started', 'info');
            loadActiveMonitors();
            loadPersons();
        } else {
            const err = await response.json();
            showToast(`Error: ${err.detail || 'Unknown'}`, 'error');
        }
    } catch (error) {
        showToast('Error changing monitoring status', 'error');
    }
}

async function deletePerson(personId) {
    if (!confirm('Are you sure you want to delete this person?')) return;

    try {
        const response = await fetch(`${API_BASE}/persons/${personId}`, {
            method: 'DELETE'
        });

        if (response.ok) {
            showToast('Person deleted successfully', 'success');
            loadPersons();
            loadActiveMonitors();
        }
    } catch (error) {
        showToast('Error deleting person', 'error');
    }
}

// ─── Rendering ─────────────────────────────────────────────
function renderPersons(persons) {
    const container = document.getElementById('personsList');

    if (persons.length === 0) {
        container.innerHTML = '<p style="text-align: center; color: #999;">No persons registered yet</p>';
        return;
    }

    container.innerHTML = persons.map(person => {
        const isMonitoring = person.is_active;
        return `
        <div class="person-card ${isMonitoring ? 'card-active' : ''}" data-person-id="${person.id}">
            <div class="card-header">
                <span class="card-title">${person.firstname} ${person.lastname}</span>
                <span class="card-status ${isMonitoring ? 'status-monitoring' : 'status-stopped'}">
                    ${isMonitoring ? '🟢 Monitoring' : '🔴 Stopped'}
                </span>
            </div>
            <div class="card-body">
                <div>📧 ${person.email}</div>
                <div>🛂 ${person.traveldocument_number}</div>
                <div>📅 Reservations: ${person.selected_calendars?.join(', ') || 'None'}</div>
                
                <div class="person-logs-section">
                    <h4>Activity Log</h4>
                    <div class="person-logs-table-wrapper">
                        <table class="person-logs-table">
                            <tbody class="person-logs-tbody-${person.id}">
                                <!-- Person logs -->
                            </tbody>
                        </table>
                    </div>
                </div>
            </div>
            <div class="card-actions">
                <button class="btn ${isMonitoring ? 'btn-danger' : 'btn-success'}" 
                        onclick="toggleMonitoring(${person.id}, ${isMonitoring})">
                    ${isMonitoring ? '⏹ Stop' : '▶️ Start'}
                </button>
                <button class="btn btn-primary" 
                        onclick="editPerson(${person.id})"
                        ${isMonitoring ? 'disabled title="Stop monitoring first to edit"' : ''}>
                    ✏️ Edit
                </button>
                <button class="btn btn-danger" onclick="deletePerson(${person.id})">
                    🗑 Delete
                </button>
            </div>
        </div>
    `;
    }).join('');

    // Fetch logs for each person
    persons.forEach(person => fetchAndRenderPersonLogs(person.id));
}

function renderActiveMonitors(activeIds, activePersons) {
    const container = document.getElementById('activeMonitors');

    if (activeIds.length === 0) {
        container.innerHTML = '<p style="text-align: center; color: #999;">No active monitors</p>';
        return;
    }

    container.innerHTML = activePersons.map(person => `
        <div class="monitor-card active" data-person-id="${person.id}">
            <div class="card-header">
                <span class="card-title">${person.firstname} ${person.lastname}</span>
                <span class="card-status status-monitoring">Monitoring...</span>
            </div>
            <div class="card-body">
                <div>🔍 Searching: ${person.selected_calendars?.join(', ')}</div>
                <div>⏱ Last update: ${new Date().toLocaleTimeString('en-US', { hour12: false })}</div>
                
                <div class="person-logs-section">
                    <h4>Recent Activity</h4>
                    <div class="person-logs-table-wrapper">
                        <table class="person-logs-table">
                            <tbody class="person-logs-tbody-${person.id}">
                                <!-- Real-time person logs -->
                            </tbody>
                        </table>
                    </div>
                </div>
            </div>
            <div class="card-actions">
                <button class="btn btn-danger" onclick="toggleMonitoring(${person.id}, true)">
                    ⏹ Stop Monitoring
                </button>
            </div>
        </div>
    `).join('');

    // Fetch logs for active persons too
    activePersons.forEach(person => fetchAndRenderPersonLogs(person.id));
}

// ─── Toast Notifications ───────────────────────────────────
function showToast(message, type = 'info') {
    const toast = document.getElementById('toast');
    toast.textContent = message;
    toast.className = `toast ${type} show`;

    setTimeout(() => {
        toast.classList.remove('show');
    }, 3000);
}