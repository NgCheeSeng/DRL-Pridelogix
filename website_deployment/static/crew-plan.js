import { formatTime, jsonRequest, label, make } from './manager-client.js';

const reasons = {
  roster_required: 'No roster was available at the cutoff.',
  unmapped_protected_crew: 'The protected crew still needs matching worker IDs.',
  no_crew_and_dock_window: 'No compatible dock and eligible crew can cover the full job and buffer.',
  staffing_change: 'Roster or worker availability changed.',
  crew_sizing_policy_update: 'The crew-sizing rule was updated.',
  gate_arrival: 'Actual gate arrival changed the planning inputs.',
  reported_eta_change: 'A reported ETA changed.',
  protection_change: 'The manager changed the protected reservation.',
  booking_confirmation: 'A booking was confirmed after opening.',
  crew_approved: 'The manager approved the actual assignment.',
  unloading_started: 'The physical unloading start was recorded.',
  closeout_recorded: 'Closeout and the release buffer were recorded.',
  observations_after_cutoff: 'The plan includes observations recorded after the cutoff.',
};

const formats = { '20ft': '20 ft container', '40ft': '40 ft container',
  '40ft_high_cube': '40 ft High Cube', truck_lorry: 'Lorry' };
const preferences = { not_sure: 'Not sure', morning: 'Morning', afternoon: 'Afternoon' };

export function loadSummary(job) {
  return [formats[job.vehicle_format] || label(job.vehicle_type), job.load?.cargo && label(job.load.cargo),
    job.urgent && 'Urgent'].filter(Boolean).join(' · ');
}

export function arrivalSummary(job) {
  const preference = preferences[job.arrival_preference];
  const exact = 'exact_eta' in job ? job.exact_eta : job.eta;
  return [preference && 'Preference ' + preference,
    exact && 'ETA ' + exact + (job.arrival_until ? '–' + job.arrival_until : ''),
    job.reported_eta && 'Reported ETA ' + job.reported_eta].filter(Boolean).join(' · ') || 'No exact ETA supplied';
}

function describe(row) {
  if (!row) return 'Outside the recorded opening ledger';
  if (!row.placement) return `Unplaced · ${reasons[row.reason_code] || 'Review the shift inputs.'}`;
  const place = row.placement;
  const state = { protected: 'Protected', assigned: 'Approved assignment' }[row.status];
  const crew = place.crew_size + ' workers';
  return [state, formatTime(place.starts_at), `Bay ${place.dock_id}`, crew,
    `Release ${formatTime(place.releases_at)}`].filter(Boolean).join(' · ');
}

export function indexedCrewPlan(plan) {
  return {
    preview: Boolean(plan?.preview),
    original: new Map((plan?.opening?.rows || []).map((row) => [row.booking_id, row])),
    latest: new Map((plan?.latest.rows || []).map((row) => [row.booking_id, row])),
    changes: new Map((plan?.revisions || []).flatMap((revision) =>
      revision.changes.map((change) => [change.booking_id, { ...change, trigger: revision.trigger }]))),
  };
}

export function slotCrewPlan(index, bookingId) {
  const latest = index.latest.get(bookingId);
  const original = index.original.get(bookingId);
  if (!latest && !original) return null;
  const section = make('dl', 'slot-crew-plan');
  if (!index.preview) section.append(make('dt', '', 'Opening crew'), make('dd', '', describe(original)));
  section.append(make('dt', '', index.preview ? 'Pre-shift proposal' : 'Latest proposal'), make('dd', '', describe(latest)));
  const change = index.changes.get(bookingId);
  if (change) {
    const source = change.trigger?.source || 'recorded shift inputs';
    const action = latest?.status === 'unplaced' ? 'Manager review needed' :
      latest?.status === 'proposed' ? 'Manager approves any actual assignment' : 'Commitment recorded';
    section.append(make('dt', '', 'Reason for change'),
      make('dd', '', [reasons[change.reason_code] || 'Shift inputs changed.', 'Source ' + label(source),
        change.trigger?.observed_at && formatTime(change.trigger.observed_at), change.trigger?.note, action].filter(Boolean).join(' · ')));
  }
  return section;
}

export function renderCrewPlan(target, plan, bookings, review) {
  const index = indexedCrewPlan(plan);
  const latest = plan.latest;
  const policies = { 'fixed-manpower-v1': 'Fixed staffing proxy', 'fixed-manpower-v2': 'Deterministic crew sizing',
    'optimized-manpower-v3': 'Deterministic crew optimizer' };
  const policy = policies[latest.policy] || latest.policy;
  const bookedById = new Map(bookings.map((row) => [row.booking_id, row]));
  const label = plan.preview ? 'Pre-shift preview' : 'Opening cutoff ' + formatTime(plan.opening.cutoff_at);
  const header = make('p', 'muted', `${label} · ${policy} · Revision ${latest.revision}`);
  target.replaceChildren(header);
  if (!latest.rows.length) {
    target.append(make('p', 'manager-empty', 'No confirmed inbound unloading slots in this plan.'));
  }
  for (const [heading, rows] of [
    ['Planned inbound', latest.rows.filter((row) => row.placement)],
    ['Needs review', latest.rows.filter((row) => !row.placement)],
  ]) {
    if (!rows.length) continue;
    const group = make('section', 'plan-group');
    group.append(make('h4', '', heading));
    for (const row of rows) {
      const item = make('article', 'crew-plan-row');
      const booking = bookedById.get(row.booking_id);
      item.append(make('strong', '', booking?.customer || row.booking_id));
      if (booking) item.append(make('p', 'muted', loadSummary(booking) + ' · ' + arrivalSummary(booking)));
      if (booking?.appointment) item.append(make('p', 'muted', 'Booked appointment ' +
        formatTime(booking.appointment.starts_at) + ' · Bay ' + booking.appointment.dock_id));
      item.append(slotCrewPlan(index, row.booking_id));
      if (booking) {
        const open = make('button', '', 'Review alternatives');
        open.type = 'button';
        open.addEventListener('click', () => review(booking));
        item.append(open);
      }
      group.append(item);
    }
    target.append(group);
  }
}

export async function reviewAlternatives(booking, snapshot) {
  const dialog = document.getElementById('reschedule-dialog');
  const content = document.getElementById('reschedule-content');
  const status = document.getElementById('reschedule-status');
  const origin = document.activeElement;
  const controller = new AbortController();
  dialog.addEventListener('close', () => {
    controller.abort();
    origin?.focus();
  }, { once: true });
  document.getElementById('reschedule-caption').textContent = booking.customer || booking.booking_id;
  const comparison = slotCrewPlan(indexedCrewPlan(snapshot.crew_plan || snapshot.crew_plan_preview), booking.booking_id);
  content.replaceChildren(...(comparison ? [comparison] : []));
  status.textContent = 'Checking feasible alternatives…';
  dialog.showModal();
  dialog.querySelector('button').focus();
  try {
    const data = await jsonRequest('/api/v1/bookings/' + encodeURIComponent(booking.booking_id) + '/reschedule',
      { signal: controller.signal });
    if (controller.signal.aborted) return;
    if (data.revision !== snapshot.revision) {
      status.textContent = 'The shift changed while reviewing this booking. Refresh the shift and reopen the review.';
      return;
    }
    status.textContent = data.message;
    if (!data.options.length) return;
    const list = make('ol', 'alternatives');
    for (const option of data.options) {
      const delta = option.start_delta_minutes;
      const shift = delta == null ? '' : ' · ' + (delta > 0 ? '+' : '') + delta + ' min from latest proposal';
      const impact = option.affected_booking_ids.length
        ? ' · Affects ' + option.affected_booking_ids.join(', ') : ' · No other booking moves';
      list.append(make('li', '', formatTime(option.starts_at) + ' · Bay ' + option.dock_id + ' · ' +
        option.crew_size + ' workers' + shift + impact));
    }
    content.append(list);
  } catch (error) {
    if (!controller.signal.aborted) status.textContent = error.message;
  }
}
