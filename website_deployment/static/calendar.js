import { formatTime, jsonRequest, label as displayLabel, localTime, make } from './manager-client.js';
import { ManagerWorkspace } from './manager.js';

const byId = (id) => document.getElementById(id);
const dateInput = byId('date');
const today = () => localTime().slice(0, 10);
const dayDate = (day) => new Date(`${day}T00:00:00Z`);
const formatDay = (day, options) => new Intl.DateTimeFormat('en-GB', { ...options, timeZone: 'UTC' }).format(dayDate(day));
const time = (minutes) => `${`${Math.floor(minutes / 60)}`.padStart(2, '0')}:${`${minutes % 60}`.padStart(2, '0')}`;
const locationState = new URL(window.location.href);
const requestedDay = locationState.searchParams.get('date');
let view = locationState.searchParams.get('view') === 'weekly' ? 'weekly' : 'daily';
let calendarRead = null;
let lastCalendar = null;
let legacyPolicy = null;
dateInput.value = requestedDay || today();
if (!dateInput.value) dateInput.value = today();

const manager = new ManagerWorkspace(() => refresh());
function setStatus(message) {
  const status = byId('status');
  status.hidden = !message;
  status.textContent = message || '';
}

const staffingLabel = (crews, workers) => {
  const count = `${crews} ${crews === 1 ? 'crew' : 'crews'}`;
  return workers == null ? `${count} · size unknown` : `${count} · ${workers} ${workers === 1 ? 'worker' : 'workers'}`;
};

function dockHeading(dock, events, day, observedAt) {
  const header = make('div', 'grid-head');
  header.append(make('strong', '', `Bay ${dock}`));
  const local = observedAt ? localTime(new Date(observedAt)) : localTime();
  if (local.slice(0, 10) !== day) {
    header.append(make('small', 'dock-occupancy', `${events.length} crew ${events.length === 1 ? 'slot' : 'slots'} scheduled`));
    return header;
  }
  const [hours, minutes] = local.slice(11, 16).split(':').map(Number);
  const now = hours * 60 + minutes;
  const occupied = events.filter((event) => {
    const recorded = event.resource_assignment?.kind === 'service';
    const start = event.resource_assignment ? event.crew_start : event.start;
    const underway = recorded && ['preparing', 'in_progress'].includes(event.operational_status);
    return start <= now && (underway || now < event.buffer_until);
  });
  const crewCount = occupied.reduce((total, row) => total + (row.crew_count ?? 1), 0);
  const staffing = occupied.every((row) => row.worker_count != null)
    ? occupied.reduce((total, row) => total + row.worker_count, 0) : null;
  const planned = occupied.some((row) => row.resource_assignment?.kind !== 'service');
  const prefix = planned ? 'Scheduled now' : 'Occupied now';
  header.append(make('small', 'dock-occupancy',
    crewCount ? `${prefix} · ${staffingLabel(crewCount, staffing)}` : 'No crew scheduled now'));
  return header;
}

function eventCard(event, compact = false) {
  const card = make('article', `event ${event.direction}${event.late ? ' late' : ''}`);
  const label = event.customer || event.booking_id;
  if (!compact) {
    card.tabIndex = 0;
    card.setAttribute('role', 'button');
    card.addEventListener('click', () => manager.openBooking(event.booking_id));
    card.addEventListener('keydown', (input) => {
      if (input.key === 'Enter' || input.key === ' ') {
        input.preventDefault();
        manager.openBooking(event.booking_id);
      }
    });
  }
  const progress = event.operational_status ? ` · ${displayLabel(event.operational_status)}` : '';
  const protectedText = event.locked ? ' · Protected appointment' : '';
  const vehicle = event.vehicle === 'truck' ? 'lorry' : event.vehicle;
  const range = `${time(event.start)}–${time(event.end)}`;
  const detail = `${range} · ${event.direction === 'inbound' ? 'Unload' : 'Load'} ${vehicle}`;
  const prep = event.crew_start < event.start ? ` · Prep ${time(event.crew_start)}` : '';
  const urgency = event.urgent ? ' · Urgent' : '';
  const staff = staffingLabel(event.crew_count ?? 1, event.worker_count ?? event.worker_ids?.length);
  const state = [protectedText, progress, urgency, event.late ? ' · At risk' : ''].join('');
  card.title = `${label} (${event.booking_id}) · ${detail} · Bay ${event.dock} · ${staff}${prep} · Arrival ${event.latest_eta} · Buffer to ${time(event.buffer_until)}${state}`;
  card.append(make('strong', '', compact ? `${time(event.start)} · ${label}` : `${label} · ${range}`),
              make('small', 'staffing-line', staff),
              make('small', '', compact ? 'Bay ' + event.dock : vehicle + prep));
  if (state) card.append(make('small', 'event-state', state.slice(3)));
  if (event.proposal_label) card.append(make('small', 'event-state', event.proposal_label));
  card.setAttribute('aria-label', card.title);
  return card;
}

function minuteOf(value) {
  const [hour, minute] = formatTime(value).split(':').map(Number);
  return hour * 60 + minute;
}

function withProposals(day, snapshot) {
  const plan = snapshot?.crew_plan || snapshot?.crew_plan_preview;
  if (snapshot?.day !== day.day || snapshot.revision !== day.revision || !plan) return day;
  const bookings = new Map(snapshot.bookings.map((row) => [row.booking_id, row]));
  const proposed = new Map(plan.latest.rows.map((row) => [row.booking_id, row]));
  const assignments = day.assignments.filter((event) => !proposed.has(event.booking_id) ||
    event.locked || event.resource_assignment?.kind === 'service');
  for (const row of proposed.values()) {
    if (row.status !== 'proposed') continue;
    const booking = bookings.get(row.booking_id);
    const place = row.placement;
    if (!booking) continue;
    assignments.push({ booking_id: row.booking_id, customer: booking.customer, direction: booking.direction,
      vehicle: booking.vehicle, dock: place.dock_id, worker_count: place.crew_size,
      crew_start: minuteOf(place.starts_at), start: minuteOf(place.starts_at), end: minuteOf(place.ends_at),
      buffer_until: minuteOf(place.releases_at), latest_eta: booking.reported_eta || booking.exact_eta || 'preference',
      operational_status: booking.status, urgent: booking.urgent,
      proposal_label: plan.preview ? 'Pre-shift proposal' : 'Latest proposal', estimated_duration: place.estimated_duration });
  }
  assignments.sort((left, right) => left.start - right.start || left.dock.localeCompare(right.dock));
  return { ...day, assignments, observedAt: snapshot.as_of };
}

function eventPhases(event) {
  if (event.direction !== 'inbound' || !event.estimated_duration) return [];
  const timing = event.estimated_duration;
  const unload = event.actual_unloading ? event.start : Math.min(event.end, event.crew_start + timing.setup_minutes);
  const closeout = Math.max(unload, event.end - timing.closeout_minutes);
  const prefix = event.actual_unloading ? 'Actual unloading start' : 'Planned unloading start';
  return [
    ['setup', event.crew_start, unload, event.resource_assignment?.kind === 'service' ? 'Actual assignment' : 'Planned setup'],
    ['unload', unload, closeout, prefix],
    ['closeout', closeout, event.end, event.actual_completion ? 'Actual completion at ' + time(event.end) : 'Planned closeout'],
  ];
}

function daily(day) {
  if (!day.assignments.length) return make('p', 'empty', 'No dock appointments scheduled for this day.');
  const first = Math.min(day.shift_start, ...day.assignments.map((event) => event.crew_start));
  const last = Math.max(day.shift_end, ...day.assignments.map((event) => event.buffer_until));
  const origin = Math.floor(first / 60) * 60;
  const height = Math.ceil((last - origin) / 60) * 52;
  const offset = (minutes) => (minutes - origin) * 52 / 60;
  const docks = day.docks?.length ? day.docks : [...new Set(day.assignments.map((event) => event.dock))];
  const scroll = make('div', 'scroll');
  scroll.tabIndex = 0;
  scroll.setAttribute('aria-label', 'Daily dock lanes');
  const grid = make('div', 'day-grid');
  grid.style.setProperty('--cols', docks.length);
  grid.style.setProperty('--height', `${height}px`);
  grid.append(make('div', 'grid-head', 'MYT'));
  const byDock = new Map(docks.map((dock) => [dock, day.assignments.filter((item) => item.dock === dock)]));
  docks.forEach((dock) => grid.append(dockHeading(dock, byDock.get(dock), day.day, day.observedAt)));
  const hours = make('div', 'hours');
  for (let minute = origin; offset(minute) < height; minute += 60) {
    const label = make('span', '', time(minute));
    label.style.top = `${offset(minute)}px`;
    hours.append(label);
  }
  grid.append(hours);
  for (const dock of docks) {
    const lane = make('div', 'lane');
    for (const event of byDock.get(dock)) {
      const card = eventCard(event);
      const start = event.crew_start;
      card.style.top = offset(start) + 'px';
      card.style.height = ((event.end - start) * 52 / 60) + 'px';
      const phases = eventPhases(event);
      if (phases.length) {
        const track = make('div', 'phase-track');
        for (const [kind, left, right, description] of phases) {
          const segment = make('span', 'phase phase-' + kind);
          segment.style.flexGrow = Math.max(0, right - left);
          segment.title = description + ' · ' + time(left) + '–' + time(right);
          track.append(segment);
        }
        card.classList.add('phased');
        card.setAttribute('aria-label', [card.title, ...Array.from(track.children, (node) => node.title)].join(' · '));
        card.prepend(track);
      }
      const buffer = make('div', 'hold');
      buffer.style.top = `${offset(event.end)}px`;
      buffer.style.height = `${(event.buffer_until - event.end) * 52 / 60}px`;
      buffer.title = `Buffer until ${time(event.buffer_until)}`;
      lane.append(card, buffer);
    }
    grid.append(lane);
  }
  scroll.append(grid);
  return scroll;
}

function weekly(days) {
  const scroll = make('div', 'scroll');
  scroll.tabIndex = 0;
  scroll.setAttribute('aria-label', 'Weekly appointments');
  const grid = make('div', 'week-grid');
  for (const day of days) {
    const column = make('section', 'weekday');
    const button = make('button', '', formatDay(day.day, { weekday: 'short', day: 'numeric', month: 'short' }));
    button.addEventListener('click', () => { dateInput.value = day.day; selectView('daily'); });
    column.append(button, ...day.assignments.map((event) => eventCard(event, true)));
    grid.append(column);
  }
  scroll.append(grid);
  return scroll;
}

function render(data) {
  const days = data.days;
  const count = days.reduce((sum, day) => sum + day.assignments.length, 0);
  const deferred = days.flatMap((day) => day.deferred.map((event) => ({ ...event, day: day.day })));
  byId('period').textContent = view === 'daily'
    ? formatDay(data.date, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })
    : `${formatDay(days[0].day, { day: 'numeric', month: 'short' })} – ${formatDay(days[6].day, { day: 'numeric', month: 'short', year: 'numeric' })}`;
  const buffer = view === 'daily' ? ` · ${days[0].buffer_minutes} min buffer` : '';
  const source = legacyPolicy && (view === 'weekly' || !(manager.snapshot?.crew_plan || manager.snapshot?.crew_plan_preview)) ? ' · ' + legacyPolicy : '';
  byId('summary').textContent = count + ' scheduled · ' + deferred.length + ' deferred' + buffer + source;
  const calendar = byId('calendar');
  if (view === 'daily') {
    const timeline = make('details', 'appointment-timeline');
    timeline.open = !!calendar.querySelector('details[open]') && lastCalendar?.date === data.date;
    timeline.append(make('summary', '', 'Appointment timeline · reference only'), daily(days[0]));
    calendar.replaceChildren(timeline);
  } else calendar.replaceChildren(weekly(days));
  byId('deferred').hidden = !deferred.length;
  byId('review-list').replaceChildren(...deferred.map((item) => make('li', '', `${item.day} · ${item.booking_id} · ${item.reason}`)));
}

async function refresh({ quiet = false } = {}) {
  const date = dateInput.value;
  if (!date) return;
  const mode = view;
  calendarRead?.abort();
  const reader = new AbortController();
  calendarRead = reader;
  const url = new URL(window.location.href);
  url.searchParams.set('date', date);
  url.searchParams.set('view', mode);
  history.replaceState(null, '', url);
  document.querySelector('main').classList.toggle('daily-workspace', mode === 'daily');
  const shiftRefresh = manager.activate(date, mode === 'daily', quiet);
  const target = byId('calendar');
  target.setAttribute('aria-busy', 'true');
  if (!lastCalendar) target.replaceChildren(make('p', 'empty', 'Loading calendar…'));
  try {
    const data = await jsonRequest(`/api/calendar?date=${encodeURIComponent(date)}&view=${mode}`, { signal: reader.signal });
    if (reader.signal.aborted) return;
    await shiftRefresh;
    if (reader.signal.aborted) return;
    if (mode === 'daily') data.days = [withProposals(data.days[0], manager.snapshot)];
    if (!quiet || !target.contains(document.activeElement) || lastCalendar?.date !== date) render(data);
    lastCalendar = data;
    setStatus('');
  } catch (error) {
    if (reader.signal.aborted) return;
    setStatus(lastCalendar ? `Showing the last loaded calendar. ${error.message}` : error.message);
  } finally {
    if (!reader.signal.aborted) target.setAttribute('aria-busy', 'false');
    await shiftRefresh;
  }
}

function selectView(selected) {
  view = selected;
  for (const mode of ['daily', 'weekly']) byId(mode).setAttribute('aria-pressed', String(mode === view));
  refresh();
}

function movePeriod(direction) {
  const date = dayDate(dateInput.value || today());
  date.setUTCDate(date.getUTCDate() + direction * (view === 'daily' ? 1 : 7));
  dateInput.value = date.toISOString().slice(0, 10);
  refresh();
}

for (const mode of ['daily', 'weekly']) byId(mode).addEventListener('click', () => selectView(mode));
byId('prev').addEventListener('click', () => movePeriod(-1));
byId('next').addEventListener('click', () => movePeriod(1));
byId('today').addEventListener('click', () => { dateInput.value = today(); refresh(); });
dateInput.addEventListener('change', () => refresh());

jsonRequest('/api/policy').then((policy) => {
  if (policy.active === 'astar') legacyPolicy = 'A* baseline';
}).catch(() => {});
selectView(view);
setInterval(() => refresh({ quiet: true }), 15000);
