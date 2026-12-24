/**
 * Shared display formatting. All wall-clock stamps render in Malaysia time
 * (Asia/Kuala_Lumpur) from backend-provided ISO timestamps — never a browser clock.
 * Plain `YYYY-MM-DD` service days are calendar dates and are formatted in UTC so the
 * viewer's own timezone can never shift them by a day.
 */
import type { CargoType, VehicleFormat } from "./schemas";

export const WAREHOUSE_TZ = "Asia/Kuala_Lumpur";

const mytTimeFmt = new Intl.DateTimeFormat("en-GB", {
  timeZone: WAREHOUSE_TZ,
  hour: "2-digit",
  minute: "2-digit",
});
const mytDateTimeFmt = new Intl.DateTimeFormat("en-GB", {
  timeZone: WAREHOUSE_TZ,
  day: "2-digit",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});
const dayShortFmt = new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", day: "numeric", month: "short" });
const dayLongFmt = new Intl.DateTimeFormat("en-GB", {
  timeZone: "UTC",
  weekday: "short",
  day: "numeric",
  month: "short",
  year: "numeric",
});
const monthFmt = new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", month: "short", year: "numeric" });
const monthShortFmt = new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", month: "short" });

/** "14:05" in MYT. */
export function mytTime(stamp: string | null | undefined): string {
  if (!stamp) return "—";
  const d = new Date(stamp);
  return Number.isNaN(d.getTime()) ? stamp : mytTimeFmt.format(d);
}

/** "23 Dec 2026, 14:05" in MYT. */
export function mytDateTime(stamp: string | null | undefined): string {
  if (!stamp) return "—";
  const d = new Date(stamp);
  return Number.isNaN(d.getTime()) ? stamp : mytDateTimeFmt.format(d);
}

function isoDayToDate(isoDay: string): Date {
  const [y, m, d] = isoDay.split("-").map(Number);
  return new Date(Date.UTC(y, (m || 1) - 1, d || 1));
}

export function addDays(isoDay: string, delta: number): string {
  const dt = isoDayToDate(isoDay);
  dt.setUTCDate(dt.getUTCDate() + delta);
  return dt.toISOString().slice(0, 10);
}

/** Monday of the ISO (Mon–Sun) week containing `isoDay`. */
export function mondayOf(isoDay: string): string {
  const dow = (isoDayToDate(isoDay).getUTCDay() + 6) % 7; // Mon=0 … Sun=6
  return addDays(isoDay, -dow);
}

/** "21 Dec" */
export function formatDayShort(isoDay: string): string {
  return dayShortFmt.format(isoDayToDate(isoDay));
}

/** "Mon, 21 Dec 2026" */
export function formatDayLong(isoDay: string): string {
  return dayLongFmt.format(isoDayToDate(isoDay));
}

/** "21 Dec – 26 Dec 2026" for a Mon–Sat operating week. */
export function weekRangeLabel(weekStart: string, spanDays = 5): string {
  const end = addDays(weekStart, spanDays);
  return `${formatDayShort(weekStart)} – ${formatDayShort(end)} ${end.slice(0, 4)}`;
}

/** "2026-12" → "Dec 2026" */
export function formatMonth(month: string): string {
  return monthFmt.format(isoDayToDate(`${month}-01`));
}

/** "2026-12" → "Dec" */
export function formatMonthShort(month: string): string {
  return monthShortFmt.format(isoDayToDate(`${month}-01`));
}

const VEHICLE_LABEL: Record<string, string> = {
  "20ft": "20ft",
  "40ft": "40ft",
  "40ft_high_cube": "40ft HC",
  truck_lorry: "Lorry",
  container: "Container",
  lorry: "Lorry",
};

export function vehicleLabel(fmt: VehicleFormat | string | null | undefined): string {
  if (!fmt) return "—";
  return VEHICLE_LABEL[fmt] ?? humanize(fmt);
}

export function cargoLabel(cargo: CargoType | string | null | undefined): string {
  if (!cargo) return "—";
  return cargo === "palletised" ? "Palletised" : cargo === "loose" ? "Loose" : humanize(cargo);
}

/** "40ft Loose" */
export function vehicleCargoLabel(fmt: string | null | undefined, cargo: string | null | undefined): string {
  return `${vehicleLabel(fmt)} ${cargoLabel(cargo)}`;
}

/** "checking_putaway" → "Checking putaway" */
export function humanize(value: string | null | undefined): string {
  if (!value) return "—";
  const s = value.replace(/_/g, " ").trim();
  return s.charAt(0).toUpperCase() + s.slice(1);
}

/** ISO weekday (1=Mon … 6=Sat) labels used by stated client preferences. */
export const ISO_WEEKDAYS: Array<{ value: number; short: string; long: string }> = [
  { value: 1, short: "Mon", long: "Monday" },
  { value: 2, short: "Tue", long: "Tuesday" },
  { value: 3, short: "Wed", long: "Wednesday" },
  { value: 4, short: "Thu", long: "Thursday" },
  { value: 5, short: "Fri", long: "Friday" },
  { value: 6, short: "Sat", long: "Saturday" },
];

export function isoWeekdayLabel(value: number | null | undefined): string {
  if (value == null) return "Any day";
  return ISO_WEEKDAYS.find((w) => w.value === value)?.short ?? `Day ${value}`;
}

export function fmtHours(n: number | null | undefined, digits = 1): string {
  if (n == null || Number.isNaN(n)) return "—";
  return `${n.toFixed(digits)} h`;
}

export function fmtNum(n: number | null | undefined, digits = 0): string {
  if (n == null || Number.isNaN(n)) return "—";
  return n.toLocaleString("en-GB", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** Backend-provided "now" ISO → "2026-12-23 23:28 MYT" (no browser clock). */
export function formatMytClock(iso?: string): string {
  if (!iso) return "MYT —";
  const m = iso.match(/^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})/);
  if (!m) return iso;
  return `${m[1]} ${m[2]} MYT`;
}
