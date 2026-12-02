const scheduleButton = byId('show-schedule');
const trainingButton = byId('show-training');
let trainingLoaded = false;

function table(headings, rows) {
  const content = make('table', 'training-table');
  const head = make('thead');
  const headerRow = make('tr');
  for (const heading of headings) headerRow.append(make('th', '', heading));
  head.append(headerRow);
  const body = make('tbody');
  for (const row of rows) {
    const entry = make('tr');
    for (const cell of row) entry.append(make('td', '', cell));
    body.append(entry);
  }
  content.append(head, body);
  const scroll = make('div', 'scroll');
  scroll.append(content);
  return scroll;
}

function section(title, ...children) {
  const wrapper = make('section', 'training-section');
  wrapper.append(make('h2', '', title), ...children);
  return wrapper;
}

function card(title, detail) {
  const item = make('article', 'training-card');
  item.append(make('h3', '', title));
  if (typeof detail === 'string') item.append(make('p', '', detail));
  if (Array.isArray(detail)) {
    const list = make('ul');
    list.append(...detail.map((field) => make('li', '', field)));
    item.append(list);
  }
  return item;
}

function groups(items) {
  const holder = make('div', 'training-group');
  holder.append(...items);
  return holder;
}

function cards(items, key = 'name') {
  return groups(items.map((item) => card(item[key], item.detail)));
}

function demandProfile(data) {
  const number = new Intl.NumberFormat('en-MY');
  const total = (property) => number.format(data.months.reduce((sum, month) => sum + month[property], 0));
  const info = make('p', '', `${data.years} years · ${total('work_days')} operating days · ${total('bookings')} bookings · ${total('urgent')} urgent requests · ${total('peak_days')} peak days`);
  const legend = make('div', 'training-legend');
  legend.append(make('span', '', 'Regular bookings'), make('span', '', 'Urgent bookings'));
  const chart = make('div', 'training-chart');
  chart.style.setProperty('--months', data.months.length);
  const minWidth = `${Math.max(570, 12 * data.months.length)}px`;
  chart.style.minWidth = minWidth;
  const maximum = Math.max(...data.months.map((month) => month.bookings), 1);
  const details = make('p');
  details.setAttribute('aria-live', 'polite');
  const bars = [];
  const select = (month, button) => {
    bars.forEach((bar) => { bar.classList.toggle('selected', bar === button); bar.setAttribute('aria-pressed', String(bar === button)); });
    details.textContent = `${month.month} · ${month.bookings} bookings · ${month.urgent} urgent · ${month.peak_days} peak days · ${month.eta_updates} ETA amendments`;
  };
  for (const month of data.months) {
    const bar = make('button', 'month-bar');
    bar.type = 'button';
    bar.title = `${month.month} · ${month.bookings} bookings`;
    bar.setAttribute('aria-label', bar.title);
    const urgent = make('span');
    urgent.style.height = `${100 * month.urgent / maximum}%`;
    const regular = make('span');
    regular.style.height = `${100 * (month.bookings - month.urgent) / maximum}%`;
    bar.append(urgent, regular);
    bar.addEventListener('click', () => select(month, bar));
    chart.append(bar);
    bars.push(bar);
  }
  const peakIndex = data.months.findIndex((month) => month.bookings === maximum);
  select(data.months[Math.max(0, peakIndex)], bars[Math.max(0, peakIndex)]);
  const axis = make('div', 'training-axis');
  axis.style.minWidth = minWidth;
  axis.style.setProperty('--months', data.months.length);
  let previousYear;
  data.months.forEach((month, index) => {
    const year = month.month.slice(0, 4);
    if (year === previousYear) return;
    const label = make('span', '', year);
    label.style.gridColumn = `${index + 1} / span ${Math.min(3, data.months.length - index)}`;
    axis.append(label);
    previousYear = year;
  });
  const scroll = make('div', 'scroll');
  scroll.append(chart, axis);
  return section('Simulated demand', info, legend, scroll, details);
}

function renderTraining(data) {
  byId('training-summary').textContent = data.recommendation;
  const d = data.demand;
  const w = data.warehouse;
  const pct = (n) => `${(n * 100).toFixed(0)}%`;
  const r = data.reward;
  const environment = [
    ['Warehouse', `${w.shift.join('–')} MYT, ${w.docks.length} docks, ${w.crews.length} crews, ${w.slot_minutes}-minute slots, ${w.buffer_minutes}-minute buffer`],
    ['Booking releases', `${w.release_times.join(', ')} on operating days. Baseline mean per wave ${d.requests_per_wave.join(' / ')}.`],
    ['Demand trend', `${pct(d.annual_growth)} annual growth and ${d.seasonal_multiplier}× demand in November and December`],
    ['Demand peaks', `${pct(d.peak_start)} chance to start, ${pct(d.peak_persistence)} chance to persist, ${d.peak_multiplier}× demand while active`],
    ['Urgent jobs', `${pct(d.urgent_rate)} normally, ${pct(d.peak_urgent_rate)} in a peak, with 15–30-minute arrival windows`],
    ['ETA amendments', `${pct(d.eta_update_rate)} chance in a wave when a previously reported ETA can change`],
    ['Crew shortages', `${pct(d.crew_outage_rate)} of operating days, announced at opening`],
    ['Backlog', `Carry unfinished bookings for up to ${d.max_carry_days} operating days before marking them missed`],
  ];
  const benchmark = data.benchmark.length ? [section('Held-out benchmark', make('p', '',
    `Averages across ${data.benchmark[0].seeds} matched streams of ${data.benchmark[0].years} years each.`),
    table(['Policy', 'Total cost', 'Missed bookings', 'Urgent jobs served', 'ms / decision'],
      data.benchmark.map((item) => [policyLabel(item.policy).toUpperCase(), Math.round(item.cost_mean).toLocaleString(),
        Number(item.missed_mean).toFixed(1), Number(item.urgent_scheduled_mean).toFixed(1),
        Number(item.policy_ms_per_decision_mean).toFixed(3)])))] : [];
  const algorithmCards = Object.entries(data.learning.algorithms).map(([name, params]) =>
    card(name.toUpperCase(), Object.entries(params).map(([key, value]) => `${key.replaceAll('_', ' ')} · ${value}`)));
  const runs = data.training_runs.length ? [section('Completed training runs', table(['Checkpoint', 'Decisions', 'Full simulated streams'],
    data.training_runs.map((run) => [run.checkpoint, Number(run.decisions).toLocaleString(), run.completed_streams])))] : [];
  byId('training-content').replaceChildren(
    section('Training plan', cards(data.pillars, 'title')),
    demandProfile(data.profile),
    section('Environment parameters', table(['Parameter', 'Default simulation'], environment)),
    section('Reinforcement learning state', cards(data.state)),
    section(`Observations · ${data.observations.size} values shared by PPO and DQN`, groups([
      card('Global features', data.observations.global), card('Features per action candidate', data.observations.candidate),
    ])),
    section(`Actions · Discrete(${data.actions.size})`, cards(data.actions.items), make('p', '',
      `Reward is negative cost divided by ${r.scale}. Waiting costs one point per minute. Late minutes weigh ${r.lateness_weight} for regular bookings and ${r.urgent_lateness_weight} for urgent bookings. Deferral or expiry costs ${r.defer} or ${r.urgent_defer}. Overnight carry costs ${r.carry} and an invalid action adds ${r.invalid}.`)),
    section('Policy learning parameters', make('p', '',
      `${data.learning.default_decisions.toLocaleString()} decisions per run · seeds ${data.learning.training_seeds.join(', ')} · ${data.learning.optimizer} on ${data.learning.device} · learning rate ${data.learning.learning_rate} · discount ${data.learning.gamma} · network ${data.learning.network.join(' × ')}`),
      groups(algorithmCards)),
    ...runs,
    ...benchmark,
  );
}

async function showView(training) {
  byId('schedule-view').hidden = training;
  byId('training-view').hidden = !training;
  scheduleButton.setAttribute('aria-pressed', String(!training));
  trainingButton.setAttribute('aria-pressed', String(training));
  if (!training || trainingLoaded) return;
  const status = byId('training-status');
  try {
    status.hidden = true;
    renderTraining(await request('/api/training'));
    trainingLoaded = true;
  } catch (error) {
    status.textContent = error.message;
    status.hidden = false;
  }
}

scheduleButton.addEventListener('click', () => { location.hash = 'schedule'; });
trainingButton.addEventListener('click', () => { location.hash = 'training'; });
window.addEventListener('hashchange', () => showView(location.hash === '#training'));
showView(location.hash === '#training');
