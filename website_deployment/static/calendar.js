const byId = (id) => document.getElementById(id);
const dateInput = byId('date');
const today = () => new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kuala_Lumpur' }).format(new Date());
const dayDate = (day) => new Date(`${day}T00:00:00Z`);
const formatDay = (day, options) => new Intl.DateTimeFormat('en-GB', { ...options, timeZone: 'UTC' }).format(dayDate(day));
const time = (minutes) => `${`${Math.floor(minutes / 60)}`.padStart(2, '0')}:${`${minutes % 60}`.padStart(2, '0')}`;
const policyLabel = (name) => name === 'astar' ? 'A* baseline' : name;
let view = 'daily';
let generation = 0;
let changing = false;
dateInput.value = today();

function make(tag, className, content) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (content !== undefined) element.textContent = content;
  return element;
}

async function request(path, options) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Request failed.');
  return data;
}

function setStatus(message) {
  const status = byId('status');
  status.hidden = !message;
  status.textContent = message || '';
}

function eventCard(event, compact = false) {
  const card = make('article', `event ${event.direction}${event.late ? ' late' : ''}`);
  const label = event.customer || event.booking_id;
  const range = `${time(event.start)}–${time(event.end)}`;
  const detail = `${range} · ${event.direction === 'inbound' ? 'Unload' : 'Load'} ${event.vehicle}`;
  const prep = event.crew_start < event.start ? ` · Prep ${time(event.crew_start)}` : '';
  const urgency = event.urgent ? ' · Urgent' : '';
  card.title = `${label} (${event.booking_id}) · ${detail} · ${event.dock} / ${event.crew}${prep} · Arrival ${event.latest_eta} · Buffer to ${time(event.buffer_until)}${urgency}${event.late ? ' · Arrival window at risk' : ''}${event.locked ? ' · Locked' : ''}`;
  card.append(make('strong', '', compact ? `${time(event.start)} · ${label}` : `${label} · ${range}`),
              make('small', '', compact ? `${event.dock} / ${event.crew}${urgency}${event.late ? ' · At risk' : ''}` : `${event.vehicle} · ${event.crew}${prep}${urgency}${event.late ? ' · At risk' : ''}`));
  if (!compact) card.append(make('small', '', `${event.booking_id}${event.locked ? ' · Locked' : ''}`));
  return card;
}

function daily(day) {
  if (!day.assignments.length) return make('p', 'empty', 'No dock appointments scheduled for this day.');
  const first = Math.min(day.shift_start, ...day.assignments.map((event) => event.start));
  const last = Math.max(day.shift_end, ...day.assignments.map((event) => event.buffer_until));
  const origin = Math.floor(first / 60) * 60;
  const height = Math.ceil((last - origin) / 60) * 52;
  const offset = (minutes) => (minutes - origin) * 52 / 60;
  const docks = day.docks?.length ? day.docks : [...new Set(day.assignments.map((event) => event.dock))];
  const scroll = make('div', 'scroll');
  const grid = make('div', 'day-grid');
  grid.style.setProperty('--cols', docks.length);
  grid.style.setProperty('--height', `${height}px`);
  grid.append(make('div', 'grid-head', 'MYT'));
  docks.forEach((dock) => grid.append(make('div', 'grid-head', `Dock ${dock}`)));
  const hours = make('div', 'hours');
  for (let minute = origin; offset(minute) < height; minute += 60) {
    const label = make('span', '', time(minute));
    label.style.top = `${offset(minute)}px`;
    hours.append(label);
  }
  grid.append(hours);
  for (const dock of docks) {
    const lane = make('div', 'lane');
    for (const event of day.assignments.filter((item) => item.dock === dock)) {
      const card = eventCard(event);
      card.style.top = `${offset(event.start)}px`;
      card.style.height = `${(event.end - event.start) * 52 / 60}px`;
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
  byId('summary').textContent = `${count} scheduled · ${deferred.length} deferred${buffer}`;
  byId('calendar').replaceChildren(view === 'daily' ? daily(days[0]) : weekly(days));
  byId('deferred').hidden = !deferred.length;
  byId('review-list').replaceChildren(...deferred.map((item) => make('li', '', `${item.day} · ${item.booking_id} · ${item.reason}`)));
  const fallbacks = days.reduce((sum, day) => sum + (day.fallbacks || 0), 0);
  return fallbacks ? `${fallbacks} model selections used the safe fallback.` : '';
}

async function refresh() {
  if (!dateInput.value || changing) return;
  const current = ++generation;
  byId('calendar').setAttribute('aria-busy', 'true');
  try {
    const [data, policy] = await Promise.all([
      request(`/api/calendar?date=${encodeURIComponent(dateInput.value)}&view=${view}`),
      request('/api/policy'),
    ]);
    if (current !== generation) return;
    const select = byId('policy');
    select.replaceChildren(...[...new Set([...policy.available, policy.active])].map((name) => {
      const option = make('option', '', policyLabel(name));
      option.value = name;
      return option;
    }));
    select.value = policy.active;
    setStatus(render(data) || policy.warning);
  } catch (error) {
    if (current === generation) setStatus(error.message);
  } finally {
    if (current === generation) byId('calendar').setAttribute('aria-busy', 'false');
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
dateInput.addEventListener('change', refresh);
byId('policy').addEventListener('change', async (event) => {
  const select = event.target;
  changing = true;
  generation += 1;
  select.disabled = true;
  let failure = '';
  try {
    await request('/api/policy', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: select.value }) });
  } catch (error) {
    failure = error.message;
  } finally {
    changing = false;
    select.disabled = false;
    await refresh();
    if (failure) setStatus(failure);
  }
});

refresh();
setInterval(refresh, 15000);
