import { arrivalSummary, indexedCrewPlan, loadSummary, renderCrewPlan, reviewAlternatives, slotCrewPlan } from './crew-plan.js';
import { formatTime, jsonRequest, label, localTime, make, RequestError } from './manager-client.js';

const byId = (id) => document.getElementById(id);
const transitions = { confirmed: 'arrival', arrived: 'assign', preparing: 'start', in_progress: 'complete' };
const eventNames = { arrival: 'Record arrival', assign: 'Assign crew', start: 'Start unloading', complete: 'Record completion' };
const eventTitles = { arrival: 'Gate arrival', assign: 'Crew assigned', start: 'Unloading started', complete: 'Closeout completed' };
const waitReasons = {
  roster_required: 'Save the roster before requesting dispatch guidance.',
  hold_required: 'Resolve the protected legacy crews before dispatching.',
  shift_not_open: 'The shift has not opened.',
  shift_closed: 'The shift is closed.',
  no_arrived_booking: 'No arrived inbound vehicles are waiting for a call.',
  no_compatible_bay: 'The shift has no bay compatible with this vehicle.',
  bay_unavailable: 'The compatible bay is currently blocked.',
  bay_busy: 'The compatible bays are occupied by active work or its release buffer.',
  crew_break: 'Worker breaks or other rostered absences prevent a crew from covering the job.',
  insufficient_crew: 'Too few eligible workers are free to start the job.',
  protected_appointment_pending: 'The vehicle is waiting for its protected appointment to begin.',
  protected_appointment_conflict: 'A protected appointment holds the bay or workers needed for this job.',
  service_interval_unavailable: 'The job and its release buffer cannot fit into the remaining shift and commitments.',
};
const adviceReasons = {
  protected_appointment: 'Uses the worker count and bay held for the protected appointment.',
  fastest_single_booking: 'With one job left, this is the fastest feasible crew through the release buffer.',
  smallest_crew_within_window: 'Uses the smallest feasible crew that can meet the arrival window.',
  earliest_estimated_release: 'Uses the feasible crew and bay with the earliest estimated release.',
};

function button(text, click, kind = '') {
  const element = make('button', kind, text);
  element.type = 'button';
  element.addEventListener('click', click);
  return element;
}

function textLine(text, className = 'muted') {
  return make('p', className, text);
}

function displayClock(seconds) {
  const minutes = seconds / 60;
  return `${String(Math.floor(minutes / 60)).padStart(2, '0')}:${String(minutes % 60).padStart(2, '0')}`;
}

function field(name, title, options = {}) {
  const wrap = make('div', `field${options.wide ? ' full-field' : ''}`);
  const id = `manager-field-${name}`;
  const caption = make('label', '', title);
  caption.htmlFor = id;
  const control = make(options.choices ? 'select' : options.multiline ? 'textarea' : 'input');
  control.name = name;
  control.id = id;
  if (options.choices) {
    for (const [value, description] of options.choices) {
      const item = make('option', '', description);
      item.value = value;
      control.append(item);
    }
  } else if (!options.multiline) control.type = options.type || 'text';
  if (control.type === 'checkbox') {
    control.checked = Boolean(options.value);
    wrap.classList.add('check-field');
  } else if (options.value !== undefined || !options.choices) control.value = options.value ?? '';
  for (const attribute of ['min', 'max', 'maxLength', 'step', 'placeholder']) {
    if (options[attribute] !== undefined) control[attribute] = options[attribute];
  }
  control.required = options.required ?? false;
  wrap.append(caption, control);
  if (options.help) {
    const help = make('small', 'field-help', options.help);
    help.id = `${id}-help`;
    control.setAttribute('aria-describedby', help.id);
    wrap.append(help);
  }
  return wrap;
}

const ids = (value) => String(value).split(',').map((item) => item.trim()).filter(Boolean);

function availability(value) {
  const result = {};
  for (const line of String(value).split('\n').map((item) => item.trim()).filter(Boolean)) {
    const match = /^([A-Za-z0-9._-]+)\s+(\d{2}:\d{2})\s*-\s*(\d{2}:\d{2})$/.exec(line);
    if (!match) throw new RequestError('Use one break per line, for example W01 12:00-12:30.', 422, '', [{ loc: ['unavailable'] }]);
    const [, worker, start, end] = match;
    (result[worker] ??= []).push({ start, end });
  }
  return result;
}

function unloadingBays(value) {
  const positions = [];
  for (const line of String(value).split('\n').map((item) => item.trim()).filter(Boolean)) {
    const [id, vehicles] = line.split(/\s+(.+)/);
    const types = ids(vehicles || '');
    if (!/^[A-Za-z0-9._-]+$/.test(id) || !types.length ||
      types.some((type) => !['container', 'lorry'].includes(type))) {
      throw new RequestError('Enter one bay per line, for example D1 container, lorry.', 422, '', [{ loc: ['docks'] }]);
    }
    positions.push({ id, vehicle_types: types });
  }
  return positions;
}

function adviceKey(advice) {
  return [advice?.recommendation_id, advice?.reason_code, advice?.next_decision_at,
    advice?.blocked_booking_id, advice?.queue_size, advice?.skipped_count].join('|');
}

function qualifications(value) {
  const result = {};
  for (const line of String(value).split('\n').map((text) => text.trim()).filter(Boolean)) {
    const [worker, types] = line.split(/\s+(.+)/);
    const entries = ids(types || '');
    if (!worker || !entries.length || entries.some((type) => !['lorry', 'container'].includes(type))) {
      throw new RequestError('Enter a worker ID followed by container, lorry, or both.', 422, '', [{ loc: ['qualifications'] }]);
    }
    result[worker] = entries;
  }
  return result;
}

export class ManagerWorkspace {
  constructor(onCommit) {
    this.onCommit = onCommit;
    this.snapshot = null;
    this.advice = null;
    this.day = '';
    this.tab = 'requests';
    this.arrivalsOnly = false;
    this.gateAttempts = new Map();
    this.filter = 'review';
    this.reader = null;
    this.action = null;
    this.committedRevisions = new Map();
    this.dialog = byId('manager-dialog');
    this.form = byId('manager-form');
    byId('staff-commit').addEventListener('click', () => this.staffing('COMMIT'));
    byId('staff-revise').addEventListener('click', () => this.staffing('REVISE'));
    byId('staff-forecast').addEventListener('click', () => this.staffing('IMPORT'));
    byId('staff-pool').addEventListener('click', () => this.staffing('POOL'));
    byId('staff-actual').addEventListener('click', () => this.staffing('ACTUAL'));
    for (const id of ['gate-all', 'gate-arrived']) {
      byId(id).addEventListener('click', () => {
        this.arrivalsOnly = id === 'gate-arrived';
        this.paintInbound();
      });
    }
    byId('edit-roster').addEventListener('click', () => this.roster());
    byId('add-request').addEventListener('click', () => this.intake());
    byId('refresh-manager').addEventListener('click', () => this.load(this.day, { announce: true }));
    for (const tab of ['requests', 'bookings', 'opening']) {
      byId(`show-${tab}`).addEventListener('click', () => {
        this.tab = tab;
        this.paintContent();
      });
    }
    for (const id of ['close-dialog', 'cancel-dialog']) {
      byId(id).addEventListener('click', () => this.dialog.close());
    }
    this.dialog.addEventListener('cancel', (event) => {
      if (this.action?.pending) event.preventDefault();
    });
    this.dialog.addEventListener('close', () => {
      this.action?.targetReader?.abort();
      this.action?.origin?.focus();
      this.action = null;
    });
    this.form.addEventListener('submit', (event) => { event.preventDefault(); this.submit(); });
  }

  openBooking(bookingId) {
    if (!this.snapshot) return;
    this.tab = 'bookings';
    this.paintContent();
    [...byId('manager-content').querySelectorAll('[data-booking-id]')]
      .find((element) => element.dataset.bookingId === bookingId)?.focus();
  }

  activate(day, visible, quiet = false) {
    byId('workspace').hidden = byId('manager-actions').hidden = !visible;
    if (!visible) {
      this.reader?.abort();
      return;
    }
    if (day !== this.day) {
      this.reader?.abort();
      this.arrivalsOnly = false;
      byId('staff-absent').value = byId('staff-offered').value = '0';
      this.day = day;
      this.snapshot = null;
      this.advice = null;
      this.notice('');
      this.paint();
    }
    if (!quiet || !this.dialog.open) return this.load(day, { forcePaint: !quiet });
  }

  async load(day, { announce = false, forcePaint = false } = {}) {
    if (!day) return false;
    this.reader?.abort();
    const reader = new AbortController();
    this.reader = reader;
    const previous = this.snapshot;
    const previousAdvice = this.advice;
    const attempt = (path) => jsonRequest(path, { signal: reader.signal });
    const content = byId('manager-content');
    content.setAttribute('aria-busy', 'true');
    const [snapshot, advice] = await Promise.allSettled([
      attempt(`/api/v1/days/${day}`), attempt(`/api/v1/dispatch/recommendation?date=${day}`),
    ]);
    if (reader.signal.aborted || day !== this.day) return false;
    content.setAttribute('aria-busy', 'false');
    if (snapshot.status !== 'fulfilled') {
      this.notice(previous ? `Shift data may be out of date. ${snapshot.reason.message}` : snapshot.reason.message, true);
      return false;
    }
    this.snapshot = snapshot.value;
    this.advice = advice.status === 'fulfilled' && advice.value.revision === this.snapshot.revision ? advice.value : null;
    const focused = document.activeElement;
    if (!forcePaint && !this.dialog.open &&
      (content.contains(focused) || byId('dispatch-content').contains(focused) || byId('inbound-list').contains(focused)) &&
      previous?.as_of.slice(0, 10) === this.snapshot.as_of.slice(0, 10) &&
      previous?.revision === this.snapshot.revision && adviceKey(previousAdvice) === adviceKey(this.advice) &&
      JSON.stringify(previous?.resources) === JSON.stringify(this.snapshot.resources) && !announce) return true;
    this.paint();
    if (announce) this.notice('Shift refreshed.');
    else if (this.stale) this.notice('');
    return true;
  }

  notice(message, stale = false) {
    this.stale = stale;
    const node = byId('manager-notice');
    node.hidden = !message;
    node.classList.toggle('warning', stale);
    node.textContent = message;
  }

  paint() {
    const day = this.snapshot;
    byId('workspace-day').textContent = day ? `${day.day} · Revision ${day.revision}` : this.day;
    const awaitingRefresh = day && day.revision < (this.committedRevisions.get(this.day) ?? 0);
    byId('edit-roster').disabled = byId('add-request').disabled = !day || awaitingRefresh;
    this.paintRoster();
    this.paintInbound();
    if (day && !awaitingRefresh) this.staffing();
    else {
      byId('staffing-summary').textContent = 'Waiting for the selected shift.';
      byId('staffing-history').replaceChildren();
    }
    for (const id of ['staff-commit', 'staff-revise', 'staff-pool', 'staff-actual', 'staff-forecast']) {
      byId(id).disabled = true;
    }
    byId('staff-source').textContent = 'Checking advice…';
    byId('staff-source').removeAttribute('data-live');
    byId('pool-summary').textContent = '';
    this.paintAdvice();
    this.paintContent();
  }

  paintInbound() {
    const day = this.snapshot;
    const live = day && day.day === day.as_of.slice(0, 10);
    const inbound = (day?.bookings || []).filter(b => b.direction === 'inbound');
    const arrived = inbound.filter(b => b.events.arrival);
    const active = inbound.filter(b => !b.lorry_score?.assumed && ['preparing', 'in_progress'].includes(b.status));
    const busy = !day || day.revision < (this.committedRevisions.get(day.day) ?? 0) || this.gatePending;
    byId('gate-expected').textContent = day ? inbound.length - arrived.length : '–';
    byId('gate-count').textContent = day ? arrived.length : '–';
    byId('gate-active').textContent = day ? active.length : '–';
    byId('gate-arrived').textContent = live ? 'Arrived today' : 'Arrived';
    byId('gate-all').setAttribute('aria-pressed', String(!this.arrivalsOnly));
    byId('gate-arrived').setAttribute('aria-pressed', String(this.arrivalsOnly));
    const list = byId('inbound-list');
    list.replaceChildren();
    const jobs = this.arrivalsOnly ? arrived : inbound;
    if (!jobs.length) {
      const empty = this.arrivalsOnly ? 'No inbound drivers checked in.' : 'No confirmed inbound orders for this date.';
      list.append(make('li', 'manager-empty', day ? empty : 'Loading inbound orders…'));
    }
    const order = b => b.events.arrival?.occurred_at || b.reported_eta || b.exact_eta || b.eta || '';
    for (const job of jobs.sort((a, b) => Number(!!b.events.arrival) - Number(!!a.events.arrival)
        || order(a).localeCompare(order(b)))) {
      const row = byId('inbound-row').content.firstElementChild.cloneNode(true);
      const gate = job.events.arrival;
      const ref = job.customer || job.booking_id;
      row.toggleAttribute('data-arrived', !!gate);
      row.querySelector('[data-ref]').textContent = ref;
      row.querySelector('[data-load]').textContent = loadSummary(job);
      row.querySelector('[data-time]').textContent = gate ? formatTime(gate.occurred_at) :
        'ETA ' + (job.reported_eta || job.exact_eta || job.eta || '—');
      const assumed = job.lorry_score?.assumed;
      row.querySelector('[data-status]').textContent = assumed ? 'Done · simulated' : gate ? label(job.status) : 'Expected';
      const due = job.service_due_at;
      row.querySelector('[data-due]').textContent = assumed ? 'Day closed · actual events kept separately' :
        due ? (job.vehicle_type === 'lorry' ? 'Unload today' :
          'Stock due ' + due.slice(0, 10) + ' · ' + formatTime(due)) : '';
      const action = row.querySelector('[data-progress]');
      const step = assumed ? null : transitions[job.status];
      action.textContent = gate ? eventNames[step] || 'View record' : 'Mark arrived';
      action.setAttribute('aria-label', action.textContent + ' · ' + ref);
      if (!gate) action.className = 'primary';
      action.disabled = busy || (!gate && (!live || day.admission.closed)) ||
        (step === 'assign' && (active.length > 0 || day.actual_workers === 0));
      action.addEventListener('click', () => {
        if (!gate) return this.checkIn(job);
        if (step) return this.progress(job);
        this.openBooking(job.booking_id);
      });
      list.append(row);
    }
  }

  async checkIn(job) {
    const day = this.snapshot;
    if (this.gatePending || !day?.bookings.includes(job) || job.status !== 'confirmed') return;
    const id = job.booking_id;
    const attempt = this.gateAttempts.get(id) || { revision: day.revision, key: crypto.randomUUID() };
    this.gateAttempts.set(id, attempt);
    this.gatePending = true;
    this.paintInbound();
    try {
      const result = await jsonRequest('/api/v1/bookings/' + encodeURIComponent(id) + '/arrival-now', {
        method: 'POST', headers: { 'Content-Type': 'application/json', 'Idempotency-Key': attempt.key },
        body: JSON.stringify({ expected_revision: attempt.revision }),
      });
      this.gateAttempts.delete(id);
      this.committedRevisions.set(day.day, result.revision);
      if (day.day !== this.day) return;
      await this.onCommit();
      if (!this.stale && day.day === this.day) {
        this.notice((job.customer || id) + ' arrived at ' + formatTime(result.event.occurred_at) + ' MYT.');
      }
    } catch (error) {
      if (error.status && error.status < 500) this.gateAttempts.delete(id);
      if (day.day !== this.day) return;
      if (error.status === 409) await this.load(day.day, { forcePaint: true });
      if (day.day === this.day) this.notice(error.message, true);
    } finally {
      this.gatePending = false;
      this.paintInbound();
    }
  }

  paintRoster() {
    const target = byId('roster-content');
    const day = this.snapshot;
    if (!day) return target.replaceChildren(textLine('Loading roster…'));
    if (day.roster.status !== 'configured') {
      return target.replaceChildren(textLine('No roster for this date. Save a roster to confirm requests and dispatch crews.'),
        button('Set up roster', () => this.roster()));
    }
    const { roster, resources } = day;
    const numbers = make('div', 'roster-metrics');
    for (const [value, description] of [[roster.headcount, 'Rostered'],
      [resources.assigned_worker_ids.length, 'Committed'], [resources.available_worker_ids.length, 'Available now']]) {
      const item = make('div');
      item.append(make('strong', '', value), make('small', '', description));
      numbers.append(item);
    }
    const docks = make('ul', 'resource-list');
    for (const dock of roster.docks) {
      const state = resources.occupied_dock_ids.includes(dock.id) ? 'Occupied' :
        resources.available_dock_ids.includes(dock.id) ? 'Available' : 'Unavailable now';
      const workers = resources.crew_by_bay?.[dock.id];
      docks.append(make('li', '', `Bay ${dock.id} · ${dock.vehicle_types.map(label).join(' / ')} · ${state}${workers ? ` · ${workers} workers` : ''}`));
    }
    target.replaceChildren(numbers, textLine(`${roster.shift.start}–${roster.shift.end} · ${roster.buffer_minutes} min release buffer`));
    const uniformBreaks = (roster.unavailable[roster.worker_ids[0]] || []).filter(([start, end]) =>
      roster.worker_ids.every((worker) => roster.unavailable[worker]?.some(([a, b]) => a === start && b === end)));
    for (const [start, end] of uniformBreaks) {
      target.append(textLine('All-crew break ' + displayClock(start) + '–' + displayClock(end)));
    }
    target.append(docks);
    const admission = day.admission;
    if (admission) {
      const demo = admission.snapshot_remaining;
      target.append(textLine(admission.closed ? 'Closed on the simulation working calendar.' :
        admission.containers_booked + ' of ' + admission.container_cap + ' daily container bookings confirmed.'));
      if (demo != null) target.append(textLine('December 2026 demo snapshot · ' + demo + ' container slots reported remaining.'));
    }
    if (day.unresolved_legacy_locks.length) target.append(textLine('Map the legacy crews before approving new work.', 'inline-warning'));
  }

  paintAdvice() {
    const target = byId('dispatch-content');
    const day = this.snapshot;
    if (!day) return target.replaceChildren(textLine('Loading dispatch guidance…'));
    const advice = this.advice;
    const study = day.offline_study;
    const evaluated = study?.status === 'evaluated'
      ? (study.qualifying_algorithms.length ? ' · Offline evaluation available' : ' · No policy met the offline gate') : '';
    const policy = day.dispatch_policy === 'deterministic-v1' ? 'Deterministic dispatch' : label(day.dispatch_policy);
    const queue = day.dispatch_queue || [];
    const mode = make('small', 'mode', policy + evaluated + ` · ${queue.length} waiting`);
    if (!advice) return target.replaceChildren(mode, textLine('Recommendation unavailable. An arrived booking can still be assigned manually.'),
      button('Retry recommendation', () => this.load(this.day, { announce: true })));
    if (advice.action === 'wait') {
      const message = waitReasons[advice.reason_code] || label(advice.reason_code);
      const job = day.bookings.find((booking) => booking.booking_id === advice.blocked_booking_id);
      return target.replaceChildren(mode, make('strong', 'advice-lead', 'Wait'),
        textLine(job ? `${job.customer || job.booking_id} · ${message}` : message),
        ...(advice.next_decision_at ? [textLine(`Next known decision time ${formatTime(advice.next_decision_at)}`)] : []));
    }
    const booking = day.bookings.find((job) => job.booking_id === advice.booking_id);
    if (!booking) return target.replaceChildren(mode, textLine('Refresh the shift to review this recommendation.'));
    const estimate = advice.estimated_duration;
    const priority = advice.skipped_count
      ? 'Highest-priority vehicle that can start now. Earlier choices are blocked.'
      : 'First in line by urgency, recorded gate arrival and booking deadline.';
    target.replaceChildren(mode, make('strong', 'advice-lead', booking.customer || booking.booking_id),
      textLine(`Bay ${advice.dock_id} · ${label(booking.vehicle_type)} · ${advice.crew_size} workers`),
      textLine(priority),
      textLine(adviceReasons[advice.reason_code] || label(advice.reason_code)),
      textLine(`Setup ${estimate.setup_minutes} min · Unloading ${estimate.unloading_minutes} min · Closeout ${estimate.closeout_minutes} min`),
      textLine(`Estimated release ${formatTime(advice.releases_at)} · Gate wait ${Math.floor(advice.priority.gate_wait_minutes)} min`),
      button('Review assignment', () => this.progress(booking, advice), 'primary'));
  }

  paintContent() {
    for (const tab of ['requests', 'bookings', 'opening']) {
      byId(`show-${tab}`).setAttribute('aria-pressed', String(tab === this.tab));
    }
    const target = byId('manager-content');
    if (!this.snapshot) return target.replaceChildren(textLine('Loading shift work…'));
    if (this.tab === 'requests') return this.paintRequests(target);
    if (this.tab === 'bookings') return this.paintBookings(target);
    return this.paintOpening(target);
  }

  paintRequests(target) {
    const { requests, waitlist } = this.snapshot;
    const filter = field('request_filter', 'Request filter', {
      choices: [['review', 'Needs review'], ['waitlisted', 'Waitlisted'], ['all', 'All requests']], value: this.filter,
    });
    filter.querySelector('select').addEventListener('change', (event) => {
      this.filter = event.target.value;
      this.paintContent();
      byId('manager-field-request_filter')?.focus();
    });
    const toolbar = make('div', 'request-toolbar');
    toolbar.append(filter, textLine(`${waitlist.length} waitlisted`));
    const shown = requests.filter((request) => this.filter === 'all' ||
      (this.filter === 'review' ? ['pending', 'waitlisted'].includes(request.status) : request.status === 'waitlisted'));
    const help = this.snapshot.roster.status === 'configured'
      ? 'Review and confirm a request to place it on the schedule.'
      : 'Set up the roster to confirm a request on this date, or choose an alternate date with a roster.';
    target.replaceChildren(toolbar, textLine(help));
    if (!shown.length) return target.append(textLine('No requests match this filter.', 'manager-empty'));
    const rows = make('div', 'work-list');
    for (const request of shown) {
      const row = make('article', 'work-row');
      const info = make('div');
      info.append(make('h4', '', request.reference || request.request_id),
        textLine(loadSummary(request) + ' · ' + arrivalSummary(request)));
      if (request.oms_verification === 'simulated') info.append(textLine('OMS reference recorded for simulation.'));
      if (request.decision) info.append(textLine(request.decision.reason));
      if (request.notice_preview) {
        const notice = make('details', 'muted');
        notice.append(make('summary', '', 'Simulated outbound notice'),
          textLine(request.notice_preview.summary + ' · ' + request.notice_preview.body));
        info.append(notice);
      }
      const actions = make('div', 'row-actions');
      actions.append(make('span', 'state', label(request.status)));
      if (['pending', 'waitlisted'].includes(request.status)) {
        actions.append(button('Review request', () => this.decision(request)));
        if (request.direction === 'inbound') actions.append(button('Cancel request', () => this.open({
          title: 'Cancel request', submit: 'Record cancellation', tab: 'requests',
          path: `/api/v1/requests/${request.request_id}/cancel`,
          fields: [field('reason', 'Reason', { required: true, maxLength: 300 })],
          body: ({ reason }) => ({ reason }), success: () => 'Request cancelled. History retained.',
        })));
      }
      row.append(info, actions);
      rows.append(row);
    }
    target.append(rows);
  }

  paintBookings(target) {
    const { bookings, crew_plan, crew_plan_preview } = this.snapshot;
    const crewPlan = indexedCrewPlan(crew_plan || crew_plan_preview);
    target.replaceChildren();
    if (!bookings.length) return target.append(textLine('No confirmed bookings on this date.', 'manager-empty'));
    const rows = make('div', 'work-list');
    for (const booking of bookings) {
      const row = make('article', 'work-row');
      row.dataset.bookingId = booking.booking_id;
      row.tabIndex = -1;
      const info = make('div');
      info.append(make('h4', '', booking.customer || booking.booking_id),
        textLine(loadSummary(booking) + ' · ' + arrivalSummary(booking)));
      if (booking.appointment) info.append(textLine('Booked appointment ' + formatTime(booking.appointment.starts_at) +
        ' · Bay ' + booking.appointment.dock_id));
      if (booking.direction === 'inbound') {
        const plan = slotCrewPlan(crewPlan, booking.booking_id);
        if (plan) info.append(plan);
      }
      const position = this.snapshot.dispatch_queue?.indexOf(booking.booking_id) ?? -1;
      if (position >= 0) info.append(textLine(`Awaiting bay call · Queue ${position + 1}`));
      if (booking.reservation) {
        const status = booking.protection_status === 'mapping_required' ? 'Protected appointment · crew mapping required' : 'Protected appointment';
        const start = formatTime(booking.reservation.starts_at) || booking.reservation.start;
        info.append(textLine(`${label(status)} · ${start} · Bay ${booking.reservation.dock_id || booking.reservation.dock}`, 'protection-text'));
      }
      const events = Object.entries(booking.events);
      if (events.length) {
        const list = make('ul', 'event-list');
        for (const [name, event] of events) list.append(make('li', '', `${eventTitles[name]} ${formatTime(event.occurred_at)}`));
        info.append(list);
      }
      const planned = booking.events.assign?.estimate;
      if (planned) info.append(textLine(`Planned setup ${planned.setup_minutes} min · unloading ${planned.unloading_minutes} min · closeout ${planned.closeout_minutes} min`));
      const crew = booking.assignment || booking.reservation || booking.appointment;
      if (crew?.crew_size) {
        const prefix = booking.assignment ? 'Assigned' : 'Planned';
        if (booking.status === 'completed' && this.snapshot.as_of) {
          const held = new Date(crew.releases_at) > new Date(this.snapshot.as_of);
          info.append(textLine((held ? 'Release buffer holds bay and crew until ' : 'Bay and crew released at ') +
            formatTime(crew.releases_at)));
        }
        info.append(textLine(`${prefix} · Bay ${crew.dock_id} · ${crew.crew_size} workers · Release ${formatTime(crew.releases_at)}`));
      }
      const actions = make('div', 'row-actions');
      actions.append(make('span', 'state', label(booking.status)));
      if (transitions[booking.status]) {
        const advice = this.advice?.booking_id === booking.booking_id ? this.advice : null;
        const progress = button(eventNames[transitions[booking.status]], () => this.progress(booking, advice));
        actions.append(progress);
      }
      if (booking.reservation && booking.protection_status !== 'mapping_required') {
        actions.append(button('Release protection', () => this.reservation(booking, 'release')));
        if (booking.status === 'confirmed') actions.append(button('Amend protection', () => this.reservation(booking, 'amend')));
      } else if (booking.appointment && ['confirmed', 'arrived'].includes(booking.status)) {
        actions.append(button('Protect appointment', () => this.reservation(booking, 'protect')));
      }
      if (booking.direction === 'inbound') {
        actions.append(button('Record yard event', () => this.yardEvent(booking)));
        if (booking.status === 'confirmed') actions.append(button('Cancel booking', () => this.open({
          title: 'Cancel this booking', submit: 'Confirm cancellation', tab: 'bookings',
          path: `/api/v1/requests/${booking.booking_id}/cancel`,
          fields: [field('reason', 'Reason', { required: true, maxLength: 300 })],
          body: ({ reason }) => ({ reason }), success: () => 'Booking cancelled. Request history retained.',
        })));
        actions.append(button('Review alternatives', () => reviewAlternatives(booking, this.snapshot)));
        if (booking.status === 'confirmed') actions.append(button('Report ETA', () => this.reportEta(booking)));
      }
      if (booking.events.assign) {
        const source = { manual: 'Manual', deterministic: 'Deterministic dispatch' }[booking.events.assign.policy_source];
        info.append(textLine(source ? 'Assignment source ' + source : 'Assignment source unrecorded'));
      }
      row.append(info, actions);
      rows.append(row);
    }
    target.append(rows);
  }

  paintOpening(target) {
    const { crew_plan, crew_plan_preview, bookings, opening_plan: opening } = this.snapshot;
    const plan = crew_plan || crew_plan_preview;
    if (plan) return renderCrewPlan(target, plan, bookings, (job) => reviewAlternatives(job, this.snapshot));
    target.replaceChildren();
    if (!opening) return target.append(textLine('The opening plan has not been captured for this shift.', 'manager-empty'));
    target.append(textLine(`Cutoff ${formatTime(opening.cutoff_at)} · Captured ${formatTime(opening.captured_at)} · ${label(opening.status)}`));
    if (opening.incomplete_reasons.length) target.append(textLine(opening.incomplete_reasons.map(label).join(' · '), 'inline-warning'));
    if (!opening.rows.length) target.append(textLine('No appointments were available at the opening cutoff.', 'manager-empty'));
    const rows = make('ul', 'opening-list');
    for (const row of opening.rows) {
      const booking = this.snapshot.bookings.find((job) => job.booking_id === row.booking_id);
      const start = formatTime(row.starts_at) || (typeof row.start === 'number' ? displayClock(row.start * 60) : '');
      rows.append(make('li', '', `${start} · ${booking?.customer || row.booking_id} · Bay ${row.dock_id || row.dock}${row.kind === 'protection' || row.locked ? ' · Protected' : ''}`));
    }
    target.append(rows);
  }

  open(options) {
    if (!this.snapshot || this.dialog.open) return;
    if (this.snapshot.revision < (this.committedRevisions.get(this.day) ?? 0)) {
      this.notice('Updating the shift after the last save.');
      this.load(this.day, { forcePaint: true });
      return;
    }
    this.action = { ...options, day: this.day, revision: options.revision ?? this.snapshot.revision, origin: document.activeElement };
    byId('dialog-title').textContent = options.title;
    byId('dialog-context').textContent = options.description || this.day;
    byId('submit-dialog').textContent = options.submit;
    byId('dialog-fields').replaceChildren(...options.fields);
    this.error('');
    this.dialog.showModal();
    this.form.querySelector('#dialog-fields input, #dialog-fields select, #dialog-fields textarea')?.focus();
  }

  roster() {
    const current = this.snapshot.roster;
    const review = current.status === 'configured';
    const breakText = Object.entries(current.unavailable || {}).flatMap(([worker, windows]) =>
      windows.map(([start, end]) => `${worker} ${displayClock(start)}-${displayClock(end)}`)).join('\n');
    const named = review && !current.worker_ids.every((worker, index) =>
      worker === `W${String(index + 1).padStart(2, '0')}`);
    this.open({
      title: review ? 'Edit roster' : 'Set up roster', submit: 'Save roster', method: 'PUT',
      path: `/api/v1/warehouses/${this.day}/roster`, success: () => 'Roster saved.',
      fields: [
        field('headcount', 'Daily capacity', { type: 'number', min: this.snapshot.admission.closed ? 1 : 2, max: 32, required: true, value: current.headcount ?? 6 }),
        field('worker_ids', 'Worker IDs', { value: named ? current.worker_ids.join(', ') : '', help: 'Leave blank to generate W01, W02 and so on.' }),
        field('shift_start', 'Shift start', { type: 'time', value: current.shift?.start ?? '08:00' }),
        field('shift_end', 'Shift end', { type: 'time', value: current.shift?.end ??
          (new Date(this.day + 'T00:00Z').getUTCDay() === 6 ? '16:00' : '18:00') }),
        field('docks', 'Unloading bays', { wide: true, multiline: true, required: true,
          value: current.docks?.map((bay) => bay.id + ' ' + bay.vehicle_types.join(', ')).join('\n') ?? 'D1 container, lorry',
          help: 'List one physical bay per line with the vehicle types it handles.' }),
        field('unavailable', 'Breaks and unavailability', { wide: true, multiline: true, value: breakText,
          help: 'One interval per line, for example W01 12:00-12:30.' }),
        field('qualifications', 'Worker vehicle qualifications', { wide: true, multiline: true,
          value: Object.entries(current.qualifications || {}).map(([worker, types]) => worker + ' ' + types.join(', ')).join('\n'),
          help: 'List restrictions one worker per line, for example W01 lorry. Unlisted workers can unload both types.' }),
      ],
      body: (values) => {
        const workers = ids(values.worker_ids);
        if (Boolean(values.shift_start) !== Boolean(values.shift_end)) {
          throw new RequestError('Enter both shift times or leave both blank.', 422, '', [{ loc: ['shift_start'] }, { loc: ['shift_end'] }]);
        }
        return {
          headcount: Number(values.headcount), ...(workers.length ? { worker_ids: workers } : { generate_worker_ids: true }),
          docks: unloadingBays(values.docks),
          unavailable: availability(values.unavailable),
          qualifications: qualifications(values.qualifications),
          ...(values.shift_start ? { shift: { start: values.shift_start, end: values.shift_end } } : {}),
          ...(review ? { staging_capacity: current.staging_capacity, arrival_grace_minutes: current.arrival_grace_minutes,
            legacy_crews: current.legacy_crews } : {}),
        };
      },
    });
  }

  async staffing(phase) {
    const snapshot = this.snapshot;
    if (!snapshot || this.dialog.open) return;
    const day = snapshot.day;
    const endpoint = `/api/v1/warehouses/${day}/staffing-decisions`;
    const summary = byId('staffing-summary');
    const history = byId('staffing-history');
    const morning = phase === 'REVISE';
    const absent = Number(byId('staff-absent').value);
    const offered = Number(byId('staff-offered').value);
    try {
      if (morning && (!byId('staff-absent').reportValidity() || !byId('staff-offered').reportValidity())) return;
      if (phase === 'IMPORT') {
        const path = '/api/v1/forecasts/' + day.slice(0, 7);
        const { source } = await jsonRequest(path);
        if (this.snapshot !== snapshot) return;
        return this.open({ title: 'Import monthly outlook', path, submit: 'Import local file',
          description: `Read ${source.month}.forecast.json from the configured advice folder. Input digest ${source.source_digest}`,
          fields: [textLine('This records a new issue and keeps previous decisions unchanged.')],
          body: () => ({ source_digest: source.source_digest, service_day: day }),
          success: () => 'Monthly outlook recorded.' });
      }
      const query = new URLSearchParams(morning ? { phase, absent, offered } : { phase: 'COMMIT' });
      const state = await jsonRequest(endpoint + '?' + query, { timeout: 60000 });
      if (this.snapshot !== snapshot || state.revision !== snapshot.revision) return;
      const week = state.next_week;
      const commit = state.history.findLast(v => v.phase === 'COMMIT');
      const opening = state.history.find(v => v.phase === 'REVISE');
      const correction = state.corrections.at(-1);
      const actual = correction?.result.final ?? opening?.final;
      const local = snapshot.as_of.slice(0, 19);
      const today = local.slice(0, 10) === day;
      const before = local < day + 'T08:00:00';
      const blocked = !state.cap || state.closed;
      const source = byId('staff-source');
      const recorded = opening || commit;
      const policy = recorded?.policy ?? state.policy;
      const model = policy === 'PPO+' && (!!recorded || state.status === 'current');
      source.toggleAttribute('data-live', model);
      source.textContent = model ? 'PPO+ · advisory' : policy === 'booking-only' ? 'Booking estimate' : policy;
      byId('staff-commit').disabled = blocked || !before || !!opening;
      byId('staff-revise').disabled = blocked || !today || before || !commit || !!opening;
      byId('staff-absent').disabled = byId('staff-offered').disabled = byId('staff-revise').disabled;
      byId('staff-absent').max = commit?.committed ?? 0;
      if (opening) {
        byId('staff-absent').value = opening.absent;
        byId('staff-offered').value = opening.offered;
      }
      byId('staff-actual').hidden = !opening || !today;
      byId('staff-actual').disabled = !opening || !today;
      byId('staff-pool').disabled = week.pool !== null;
      byId('staff-forecast').disabled = false;
      byId('pool-summary').textContent = 'Week of ' + week.start + ' · ' +
        (week.pool === null ? 'Reserve pool not booked' : week.pool + ' reserves per open day · fixed');
      if (phase === 'POOL') {
        return this.open({ title: 'Book next week’s reserve pool', submit: 'Confirm fixed pool',
          revision: week.revision, path: '/api/v1/warehouses/' + week.start + '/reserve-pool',
          description: 'Week of ' + week.start + '. This sets a fixed daily limit for the whole week. Only reserves called are charged.',
          fields: [field('workers', 'Workers in the pool', { type: 'number', required: true, min: 0, max: 32,
            help: 'One or two called cost 1.25× each. Three or more cost 2× each, including the first two.' })],
          body: v => ({ workers: Number(v.workers) }), success: () => 'Reserve pool fixed for the week of ' + week.start + '.' });
      }
      if (phase === 'ACTUAL' && opening) {
        return this.open({ title: 'Correct today’s attendance', submit: 'Record actuals',
          path: '/api/v1/warehouses/' + day + '/actuals',
          description: 'Keep the original suggestion and approval. Record attendance from now on, including any shortage.',
          fields: [
            field('regular_present', 'Regular workers present', { type: 'number', required: true, min: 0,
              max: opening.committed, value: correction?.input.regular_present ?? opening.attending }),
            field('reserves_present', 'Reserves present', { type: 'number', required: true, min: 0,
              max: Math.min(state.reserve_pool ?? 0, opening.offered), value: correction?.input.reserves_present ?? opening.called }),
            field('reason', 'Reason for correction or shortage', { wide: true, required: true, maxLength: 500 })],
          body: v => ({ regular_present: Number(v.regular_present), reserves_present: Number(v.reserves_present), reason: v.reason }),
          success: r => 'Attendance recorded · ' + r.final + ' present.' });
      }
      const label = morning ? 'Call reserves' : 'Commit regular workers';
      const suggestion = opening ? opening.attending + opening.recommendation : commit?.recommendation ?? state.recommendation;
      const staffing = 'Suggested ' + suggestion + ' · Committed ' + (commit?.committed ?? '—') +
        ' · Approved ' + (opening?.final ?? '—') + ' · Present ' + (actual ?? '—') +
        ' · Cap ' + state.cap + ' · Pool ' + (state.reserve_pool ?? 0);
      summary.textContent = state.closed ? 'Closed on the operating calendar.' : !state.cap ?
        'Set the daily capacity in Edit roster before reviewing headcount.' :
        staffing + '. ' + (actual < 2 ? 'Shortage recorded. ' : '') +
        (opening ? 'Opening decision saved.' : model ? 'Manager approval required.' :
          'PPO+ unavailable. ' + (state.detail || 'Forecast ' + state.forecast.status + '.'));
      history.replaceChildren();
      for (const v of state.forecast.values) {
        const p = v.prediction;
        const likelihood = p.probability < 1/3 ? 'low' : p.probability < 2/3 ? 'medium' : 'high';
        history.append(textLine(`${v.entity_key} · ${v.target} · ${likelihood} ${(p.probability*100).toFixed(0)}% · ${p.containers} containers, ${p.lorries} lorries · ${p.cartons} cartons, ${p.pallets} pallets · ${p.hours} hours` +
          (p.regime ? ` · ${p.regime} · P10 ${p.p10}, P50 ${p.p50}, P90 ${p.p90} h` : '')));
      }
      for (const r of state.history) {
        history.append(textLine(`${r.phase} · suggested ${r.recommendation}, approved ${r.approved} · committed ${r.committed}` +
          (r.final === null ? '' : ` · absent ${r.absent}, attending ${r.attending}, called ${r.called} of ${r.offered} reserves, final ${r.final}`) + ` · ${r.reason || r.policy}`));
      }
      for (const r of state.corrections) {
        history.append(textLine('Attendance ' + formatTime(r.result.effective_at) + ' · ' +
          r.result.final + ' present · ' + r.input.reason));
      }
      if (!phase) return;
      const count = field('approved', label, { type: 'number', min: state.minimum, max: state.limit,
        value: state.recommendation, required: true });
      const reason = field('reason', 'Reason for override or shortage', { maxLength: 500 });
      const preview = textLine('', 'staff-preview');
      preview.setAttribute('role', 'status');
      const update = () => {
        const input = count.querySelector('input');
        const n = input.valueAsNumber;
        const total = (state.attending ?? 0) + n;
        reason.querySelector('input').required = n !== state.recommendation || state.shortage;
        preview.textContent = !input.validity.valid ? 'Choose ' + state.minimum + '–' + state.limit + ' workers.' :
          (morning ? 'Final workforce ' : 'Regular commitment ') + total +
          (morning && n ? ' · All ' + n + ' reserves at ' + (n >= 3 ? '2×' : '1.25×') : '') +
          (total < 2 ? ' · Shortage exception requires a reason.' : '');
      };
      count.addEventListener('input', update);
      update();
      this.open({ title: label, path: endpoint, submit: 'Record approval',
        description: `${state.policy} recommends ${state.recommendation}. ${state.reason} ${morning ? state.attending + ' present. Suggested total ' + (state.attending + state.recommendation) + '.' : ''} The roster stays unchanged.`,
        fields: [count, reason, preview],
        body: (v) => ({ phase, approved: Number(v.approved), reason: v.reason, input_digest: state.input_digest,
          ...(morning ? { absent, offered } : {}) }), success: () => 'Staffing decision recorded.' });
    } catch (error) {
      if (snapshot === this.snapshot) {
        summary.textContent = error.message;
        byId('staff-source').textContent = 'Review unavailable';
      }
    }
  }

  yardEvent(booking) {
    this.open({ title: 'Record physical inbound work', path: `/api/v1/bookings/${booking.booking_id}/yard-events`,
      submit: 'Record event', tab: 'bookings', fields: [
        field('event', 'Event', { choices: ['container_dropoff','unloading_finish','driver_departure',
          'checking_start','putaway_finish','stock_visible','empty_collection','segment'].map(k => [k, label(k)]) }),
        field('occurred_at', 'Event or segment end (MYT)', { type: 'datetime-local', step: 1, required: true, value: localTime() }),
        field('stage', 'For a segment', { choices: ['setup','unloading','checking','putaway'].map(k => [k,label(k)]) }),
        field('started_at', 'Segment start (MYT)', { type: 'datetime-local', step: 1 }),
        field('workers', 'Segment workers', { type: 'number', min: 1 })],
      body: v => ({ event: v.event, occurred_at: v.occurred_at + '+08:00', ...(v.event === 'segment' ?
        { stage: v.stage, workers: Number(v.workers), started_at: v.started_at + '+08:00' } : {}) }),
      success: () => 'Physical event recorded.' });
  }

  intake() {
    this.open({
      title: 'New request', submit: 'Create request', path: '/api/v1/requests', tab: 'requests',
      description: this.snapshot.admission?.same_day_review
        ? 'Same-day requests require manager review. OMS checks and messages are simulated.' : 'OMS checks and messages are simulated.',
      success: (result) => `Request pending · ${result.reference || result.request_id}. Review it to check capacity and schedule it.`,
      fields: [
        field('customer_id', 'Customer ID (optional)', { maxLength: 64 }),
        field('reference', 'OMS / order reference', { required: true, maxLength: 160 }),
        field('direction', 'Direction', { choices: [['inbound', 'Inbound'], ['outbound', 'Outbound']], value: 'inbound' }),
        field('vehicle_type', 'Vehicle', { choices: [['lorry', 'Lorry'], ['container', 'Container']], value: 'lorry' }),
        field('vehicle_format', 'Vehicle size', { choices: [['', 'Unspecified'], ['truck_lorry', 'Truck / lorry'],
          ['20ft', '20 ft'], ['40ft', '40 ft'], ['40ft_high_cube', '40 ft High Cube']] }),
        field('arrival_preference', 'Arrival preference', { choices: [['not_sure', 'Not sure'], ['morning', 'Morning'],
          ['afternoon', 'Afternoon']] }),
        field('eta', 'Exact ETA (optional for inbound)', { type: 'time', help: 'Leave blank to use the selected arrival preference.' }),
        field('arrival_until', 'Arrival window end', { type: 'time' }),
        field('cargo', 'Load form', { choices: [['palletised', 'Palletised'], ['loose', 'Loose']], value: 'palletised' }),
        field('pallets', 'Pallet count', { type: 'number', min: 1, max: 1000 }),
        field('cartons', 'Carton count', { type: 'number', min: 1, max: 20000 }),
        field('sku_count', 'SKU count', { type: 'number', min: 1, max: 1000, value: 1 }),
        field('urgent', 'Urgent', { type: 'checkbox' }),
        field('special_handling', 'Special handling', { type: 'checkbox' }),
      ],
      body: (values) => ({
        requested_day: this.day, customer_id: values.customer_id.trim() || null, reference: values.reference.trim(), direction: values.direction, vehicle_type: values.vehicle_type,
        eta: values.eta || null, arrival_until: values.arrival_until || null, urgent: values.urgent === 'on',
        arrival_preference: values.direction === 'inbound' ? values.arrival_preference : null,
        vehicle_format: values.vehicle_format || null,
        load: { size: { '20ft': 'small', '40ft': 'medium', '40ft_high_cube': 'large' }[values.vehicle_format] || null,
          cargo: values.cargo, pallets: Number(values.pallets) || null,
          cartons: Number(values.cartons) || null, sku_count: Number(values.sku_count) || 1, special_handling: values.special_handling === 'on' },
      }),
    });
  }

  decision(request) {
    const alt = field('target_day', 'Alternate service date', { type: 'date',
      help: 'Leave blank to confirm on the original requested date.' });
    const info = textLine('');
    info.setAttribute('role', 'status');
    alt.append(info);
    const action = field('action', 'Decision', {
      choices: [['confirm', 'Confirm and schedule'], ['waitlist', 'Waitlist / review'], ['decline', 'Decline request']], value: 'confirm',
    });
    this.open({
      title: 'Review request', description: request.reference || request.request_id, submit: 'Save decision',
      path: `/api/v1/requests/${request.request_id}/decisions`, tab: 'requests', success: (result) => `Request ${result.status}.`,
      fields: [action, alt, field('reason', 'Decision reason', { wide: true, multiline: true, required: true, maxLength: 500 })],
      refreshTarget: () => this.readAvailability(request.request_id, alt, info),
      body: (values, context) => {
        const base = { action: values.action, reason: values.reason.trim() };
        if (values.action === 'confirm' && values.target_day && values.target_day !== context.day) {
          if (context.target?.day !== values.target_day) {
            throw new RequestError('Check the alternate shift before confirming.', 422, '', [{ loc: ['target_day'] }]);
          }
          base.target_day = values.target_day;
          base.expected_target_revision = context.target.revision;
        }
        return base;
      },
    });
    const check = () => this.readAvailability(request.request_id, alt, info);
    alt.querySelector('input').addEventListener('change', check);
    action.querySelector('select').addEventListener('change', (event) => {
      alt.hidden = event.target.value !== 'confirm';
      if (!alt.hidden) check();
      else this.action?.targetReader?.abort();
    });
    check();
  }

  async readAvailability(requestId, fieldWrap, info) {
    const context = this.action;
    if (!context || fieldWrap.hidden) return;
    const target = fieldWrap.querySelector('input').value || context.day;
    context.targetReader?.abort();
    context.target = null;
    const reader = new AbortController();
    context.targetReader = reader;
    info.classList.remove('inline-warning');
    info.textContent = 'Checking bay and crew availability…';
    try {
      const data = await jsonRequest(`/api/v1/requests/${requestId}/availability?date=${encodeURIComponent(target)}`,
        { signal: reader.signal });
      if (this.action !== context || reader.signal.aborted) return;
      context.target = { day: data.target_day, revision: data.target_revision };
      if (data.available) {
        const slot = data.appointment;
        info.textContent = `${data.roster_headcount} workers rostered · Bay ${slot.dock_id} · ${slot.crew_size} workers · ${formatTime(slot.starts_at)}–${formatTime(slot.ends_at)} · Release ${formatTime(slot.releases_at)}.`;
      } else {
        info.classList.add('inline-warning');
        info.textContent = `${data.message} Choose another service date or waitlist the request.`;
      }
    } catch (error) {
      if (!reader.signal.aborted) info.textContent = error.message;
    }
  }

  reportEta(booking) {
    this.open({
      title: 'Report ETA', description: booking.customer || booking.booking_id, submit: 'Save reported ETA',
      method: 'PUT', path: '/api/v1/bookings/' + encodeURIComponent(booking.booking_id) + '/eta', tab: 'bookings',
      fields: [field('eta', 'Reported ETA (MYT)', { type: 'time', value: booking.reported_eta || booking.exact_eta, required: true }),
        field('reason', 'Reason', { multiline: true, required: true, wide: true, maxLength: 500 })],
      body: (values) => ({ eta: values.eta, reason: values.reason.trim() }),
      success: () => 'Reported ETA saved. The booked appointment stays in place.',
    });
  }

  reservation(booking, operation) {
    const { reservation, appointment } = booking;
    const hold = reservation || appointment;
    const fields = [field('reason', 'Reason', { multiline: true, wide: true, required: true, maxLength: 500 })];
    if (operation === 'amend') {
      fields.unshift(
        field('start', 'Protected start', { type: 'time', required: true, value: formatTime(hold.starts_at) }),
        field('end', 'Protected end', { type: 'time', required: true, value: formatTime(hold.ends_at) }),
        field('dock_id', 'Bay', { required: true, value: hold.dock_id }),
        field('crew_size', 'Number of workers', { type: 'number', required: true, min: 1,
          max: this.snapshot.roster.headcount, value: hold.crew_size }),
      );
    }
    const title = { protect: 'Protect appointment', amend: 'Amend protection', release: 'Release protection' }[operation];
    const explanation = operation === 'release' ? 'The booking stays confirmed. This removes its protected status.' :
      `Hold Bay ${hold.dock_id} and ${hold.crew_size} workers at ${formatTime(hold.starts_at)}.`;
    this.open({
      title, description: `${booking.customer || booking.booking_id} · ${explanation}`, submit: title, fields, tab: 'bookings',
      path: `/api/v1/bookings/${booking.booking_id}/reservation`, success: () => operation === 'release' ? 'Protection released.' : 'Protection saved.',
      body: (values) => ({ action: operation, reason: values.reason.trim(),
        ...(operation === 'amend' ? { start: values.start, end: values.end, dock_id: values.dock_id, crew_size: Number(values.crew_size) } : {}) }),
    });
  }

  progress(booking, advice = null) {
    const event = transitions[booking.status];
    const roster = this.snapshot.roster;
    const site = this.snapshot.as_of;
    const local = Math.abs(Date.now() - Date.parse(site)) < 60000 ? localTime() : site.slice(0, 19);
    const defaults = local.slice(0, 10) === this.day ? local : `${this.day}T${roster.shift?.start || booking.eta}:00`;
    const fields = [field('occurred_at', 'Observed date and time (MYT)', {
      type: 'datetime-local', value: defaults, step: 1, required: true, wide: true,
    })];
    if (event === 'assign') {
      const planned = this.snapshot.crew_plan?.latest.rows.find((row) => row.booking_id === booking.booking_id)?.placement;
      const proposed = advice || planned;
      const available = this.snapshot.actual_workers ?? roster.headcount;
      fields.push(
        field('dock_id', 'Bay', { required: true, choices: [['', 'Select a compatible bay'],
          ...(roster.docks || []).filter((dock) => dock.vehicle_types.includes(booking.vehicle_type))
            .map((dock) => [dock.id, dock.id])], value: proposed?.dock_id }),
        field('crew_size', 'Number of workers', { type: 'number', required: true, min: 1, max: available,
          value: proposed ? Math.min(proposed.crew_size, available) : '', help: 'Available now ' + Math.min(available, this.snapshot.resources.available_worker_ids.length) +
            '. The system selects eligible workers when you approve.' }),
        field('override_reason', 'Reason for changing recommendation', { wide: true, maxLength: 500,
          help: 'Required when changing a recommended crew or bay.' }),
      );
    }
    this.open({
      title: eventNames[event], description: booking.customer || booking.booking_id, submit: eventNames[event],
      path: `/api/v1/bookings/${booking.booking_id}/events`, fields, tab: 'bookings', booking: booking.booking_id, advice,
      success: () => `${eventTitles[event]}.`,
      body: (values, context) => ({
        event, occurred_at: `${values.occurred_at}+08:00`,
        ...(event === 'assign' ? { dock_id: values.dock_id, crew_size: Number(values.crew_size),
          ...(context.advice ? { recommendation_id: context.advice.recommendation_id } : {}),
          ...(values.override_reason.trim() ? { override_reason: values.override_reason.trim() } : {}) } : {}),
      }),
    });
  }

  error(message, fields = []) {
    const summary = byId('dialog-error');
    summary.hidden = !message;
    summary.textContent = message;
    for (const control of this.form.querySelectorAll('[aria-invalid]')) {
      control.removeAttribute('aria-invalid');
      const ids = (control.getAttribute('aria-describedby') || '').split(' ').filter((key) => key && key !== 'dialog-error');
      if (ids.length) control.setAttribute('aria-describedby', ids.join(' '));
      else control.removeAttribute('aria-describedby');
    }
    for (const problem of fields) {
      const control = [...(problem.loc || [])].reverse().map((name) => this.form.elements.namedItem(name)).find(Boolean);
      if (control && control instanceof HTMLElement) {
        control.setAttribute('aria-invalid', 'true');
        control.setAttribute('aria-describedby', `${control.getAttribute('aria-describedby') || ''} dialog-error`.trim());
      }
    }
    if (message) summary.focus();
  }

  disableDialog(disabled) {
    for (const id of ['close-dialog', 'cancel-dialog', 'submit-dialog']) byId(id).disabled = disabled;
    for (const control of byId('dialog-fields').querySelectorAll('input, select, textarea')) control.disabled = disabled;
  }

  async submit() {
    const context = this.action;
    if (!context || context.pending) return;
    const values = Object.fromEntries(new FormData(this.form));
    let payload;
    try {
      payload = JSON.stringify({ ...context.body(values, context), expected_revision: context.revision });
    } catch (error) {
      this.error(error.message, error.fields);
      return;
    }
    // Only a changed payload replaces the key. A lost response can be retried safely.
    if (context.uncertain && context.attempt.payload !== payload) {
      this.error('The previous submission is unresolved. Restore its values and submit again to check the result.');
      return;
    }
    if (context.attempt?.payload !== payload) context.attempt = { payload, key: crypto.randomUUID() };
    context.pending = true;
    this.disableDialog(true);
    this.error('');
    try {
      const result = await jsonRequest(context.path, { method: context.method || 'POST', body: payload,
        headers: { 'Content-Type': 'application/json', 'Idempotency-Key': context.attempt.key } });
      for (const [day, revision] of Object.entries(result.affected_revisions ?? { [result.day]: result.revision })) {
        this.committedRevisions.set(day, revision);
      }
      if (context.tab) this.tab = context.tab;
      byId('edit-roster').disabled = byId('add-request').disabled = true;
      this.dialog.close();
      await this.onCommit();
      const staleMessage = this.stale ? byId('manager-notice').textContent : '';
      this.notice([context.success(result), staleMessage].filter(Boolean).join(' '), this.stale);
    } catch (error) {
      context.uncertain = error.code === 'offline' || error.code === 'timeout' || error.status === 503;
      if (error.status === 409 && ['stale_revision', 'stale_recommendation'].includes(error.code)) {
        if (context.path.endsWith('/reserve-pool') || context.path.endsWith('/staffing-decisions')) {
          this.dialog.close();
          await this.load(this.day, { forcePaint: true });
          this.notice('Staffing inputs changed. Review the updated recommendation before approving.', true);
          return;
        }
        const previousRevision = context.revision;
        const refreshed = await this.load(context.day, { forcePaint: true });
        if (refreshed) {
          context.revision = this.snapshot.revision;
          const latest = this.advice?.booking_id === context.booking ? this.advice : null;
          if (context.advice) context.advice = latest;
          context.attempt = null;
          await context.refreshTarget?.();
          const details = error.code === 'stale_recommendation'
            ? (latest ? `Current guidance is ${latest.crew_size} workers at Bay ${latest.dock_id}.` : 'There is no current recommendation for this booking.')
            : `The shift was refreshed from revision ${previousRevision} to ${context.revision}.`;
          this.error(`${error.message}. ${details} Review the retained fields before submitting again.`);
        } else this.error(`${error.message}. The refresh failed. Retry after the connection recovers.`);
      } else {
        const retry = context.uncertain;
        const fieldDetails = error.fields?.map((item) => item.msg).filter(Boolean).join(' ');
        const message = [error.message, fieldDetails, retry ? 'Submit the same values to retry safely.' : ''].filter(Boolean).join(' ');
        this.error(message, error.fields);
      }
    } finally {
      context.pending = false;
      this.disableDialog(false);
    }
  }
}
