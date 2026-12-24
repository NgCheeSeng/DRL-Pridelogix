import { BookingCalendar } from "../components/BookingCalendar";
import { skipToken, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  Lock,
  ShieldCheck,
  Truck,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { ApiError, api, makeIdempotencyKey } from "../lib/api";
import {
  BookingFormSchema,
  expectedUnitForCargo,
  vehicleTypeForFormat,
  type ArrivalPreference,
  type AvailabilityDay,
  type BookingConfirmationResponse,
  type CargoType,
  type RescheduleAlternative,
  type RuntimeChangesResponse,
  type VehicleFormat,
} from "../lib/schemas";
import { invalidateWorkspaceQueries } from "../lib/sync";

interface BookingPageProps {
  changes?: RuntimeChangesResponse;
  backendOffline: boolean;
}

export function BookingPage({ changes, backendOffline }: BookingPageProps) {
  const qc = useQueryClient();
  const [cargoType, setCargoType] = useState<CargoType | null>(null);
  const [vehicleFormat, setVehicleFormat] = useState<VehicleFormat | null>(null);
  const [arrivalPreference, setArrivalPreference] = useState<ArrivalPreference>("not_sure");
  const [chosenMonth, setViewMonth] = useState<string | null>(null);
  const viewMonth = chosenMonth ?? changes?.business_day.slice(0, 7) ?? "";
  const [selectedDay, setSelectedDay] = useState<string>("");

  // Form details (preserved across conflicts & retries)
  const [reference, setReference] = useState("");
  const [omsDeclared, setOmsDeclared] = useState(false);
  const [clientName, setClientName] = useState("");
  const [phone, setPhone] = useState("+60");
  const [email, setEmail] = useState("");
  const [additionalEmailsRaw, setAdditionalEmailsRaw] = useState("");
  const [haulier, setHaulier] = useState("");
  const [lorryPlate, setLorryPlate] = useState("");
  const [driverName, setDriverName] = useState("");
  const [skuCount, setSkuCount] = useState("");
  const [mixedLoad, setMixedLoad] = useState<"yes" | "no" | "unknown">("unknown");
  const [specialHandling, setSpecialHandling] = useState(false);
  const [estimatedQuantity, setEstimatedQuantity] = useState("");
  const [notes, setNotes] = useState("");

  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [conflictAlts, setConflictAlts] = useState<RescheduleAlternative[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [confirmation, setConfirmation] = useState<BookingConfirmationResponse | null>(null);
  const [announcement, setAnnouncement] = useState("");

  // Preserve one Idempotency-Key per pending submission attempt for safe network retries
  const pendingKeyRef = useRef<{ fingerprint: string; key: string } | null>(null);

  const calendarUnlocked = !!(cargoType && vehicleFormat && viewMonth);
  const vehicleType = vehicleFormat ? vehicleTypeForFormat(vehicleFormat) : "container";
  const availabilityQuery = useQuery({
    queryKey: ["availability", viewMonth, vehicleType, vehicleFormat, cargoType, arrivalPreference],
    queryFn: !confirmation && cargoType && vehicleFormat && viewMonth
      ? () => api.getAvailability({
          month: viewMonth, vehicle_type: vehicleType, vehicle_format: vehicleFormat,
          cargo_type: cargoType, arrival_preference: arrivalPreference,
        })
      : skipToken,
  });
  const selectedDayInfo = availabilityQuery.data?.days.find((day) => day.day === selectedDay);

  // If the selected date became Full/Closed in another tab, clear selection while preserving form fields
  useEffect(() => {
    if (selectedDay && selectedDayInfo && selectedDayInfo.state !== "available") {
      setAnnouncement(
        `${selectedDay} is now ${selectedDayInfo.state}. Your booking details are kept; pick another available date.`
      );
      setSubmitError(
        `${selectedDay} is no longer available (${selectedDayInfo.state}). Your form details are preserved—please choose another open date.`
      );
      setSelectedDay("");
    }
  }, [selectedDay, selectedDayInfo]);

  const handleCargoChange = (next: CargoType) => {
    if (cargoType !== next) {
      setCargoType(next);
      // Clear stale quantity & unit when switching between palletised and loose cargo
      setEstimatedQuantity("");
      setFieldErrors((prev) => {
        const copy = { ...prev };
        delete copy.estimated_quantity;
        return copy;
      });
    }
  };

  const handleSelectDay = (day: AvailabilityDay) => {
    if (day.state !== "available") return;
    setSelectedDay(day.day);
    setSubmitError(null);
    setConflictAlts([]);
    setFieldErrors((prev) => {
      const copy = { ...prev };
      delete copy.requested_day;
      return copy;
    });
    setAnnouncement(
      `Selected ${day.day} (${day.places_left} ${day.places_left === 1 ? "place" : "places"} left, ${day.notice_surcharge_pct}% notice handling rate).`
    );
  };

  const handlePickAlternative = (alt: RescheduleAlternative) => {
    setViewMonth(alt.day.slice(0, 7));
    setSelectedDay(alt.day);
    setArrivalPreference(alt.arrival_preference);
    setSubmitError(null);
    setConflictAlts([]);
    setAnnouncement(`Switched date to ${alt.day} (${alt.arrival_preference}).`);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitError(null);
    setConflictAlts([]);

    if (backendOffline) {
      setSubmitError(
        "The local PrideLogix backend is unreachable. Bookings are never confirmed while offline from the local server."
      );
      return;
    }

    const parsed = BookingFormSchema.safeParse({
      requested_day: selectedDay,
      cargo_type: cargoType,
      vehicle_format: vehicleFormat,
      arrival_preference: arrivalPreference,
      reference,
      oms_declared: omsDeclared,
      client_name: clientName,
      phone,
      email,
      additional_emails_raw: additionalEmailsRaw,
      haulier,
      lorry_plate: lorryPlate,
      driver_name: driverName,
      sku_count: skuCount,
      mixed_load: mixedLoad,
      special_handling: specialHandling,
      estimated_quantity: estimatedQuantity,
      notes,
    });

    if (!parsed.success) {
      const errs: Record<string, string> = {};
      for (const issue of parsed.error.issues) {
        const k = String(issue.path[0] ?? "form");
        if (!errs[k]) errs[k] = issue.message;
      }
      setFieldErrors(errs);
      setAnnouncement("Please fix the highlighted booking fields before submitting.");
      return;
    }
    setFieldErrors({});
    const payload = parsed.data;

    const fp = JSON.stringify(payload);
    if (!pendingKeyRef.current || pendingKeyRef.current.fingerprint !== fp) {
      pendingKeyRef.current = { fingerprint: fp, key: makeIdempotencyKey("bk") };
    }

    setSubmitting(true);
    try {
      const res = await api.submitBooking(payload, pendingKeyRef.current.key);
      pendingKeyRef.current = null;
      setConfirmation(res);
      setAnnouncement(`Inbound booking ${res.reference} confirmed for ${res.accepted_day}.`);
      invalidateWorkspaceQueries(qc, `booking:${res.booking_id}`);
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.isNetworkOutage) {
          // Keep the exact Idempotency-Key so retrying returns the same booking if it committed before the response dropped!
          setSubmitError(
            `${err.message} Retry safely to recover any saved confirmation without creating a duplicate booking.`
          );
        } else if (err.status === 409 && err.reasonCode === "capacity_unavailable") {
          pendingKeyRef.current = null;
          setSubmitError(err.message);
          setConflictAlts(err.alternatives);
          setSelectedDay("");
          void qc.invalidateQueries({ queryKey: ["availability"] });
          setAnnouncement(`Date no longer available. Choose one of the open dates below.`);
        } else {
          pendingKeyRef.current = null;
          setSubmitError(err.message);
        }
      } else {
        setSubmitError("Unexpected error while submitting the booking.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  const resetForAnotherBooking = () => {
    setConfirmation(null);
    setSelectedDay("");
    setReference("");
    setOmsDeclared(false);
    setEstimatedQuantity("");
    setNotes("");
    setSubmitError(null);
    setConflictAlts([]);
    void qc.invalidateQueries({ queryKey: ["availability"] });
  };

  const unitLabel = cargoType ? expectedUnitForCargo(cargoType) : "cartons / pallets";

  return (
    <main className="page-main narrow">
      <div className="page-header">
        <div>
          <h1>Book inbound unloading</h1>
          <p>
            Reserve an inbound unloading slot at PrideLogix. Valid bookings confirm immediately when
            capacity is open — no account required.
          </p>
        </div>
        <span className="badge info">Inbound unloading only</span>
      </div>

      <div role="status" aria-live="polite" className="sr-only">
        {announcement}
      </div>

      {backendOffline && (
        <div className="banner err" role="alert">
          <AlertTriangle size={18} aria-hidden="true" />
          <div>
            <strong>Local backend unreachable.</strong> Availability cannot be checked and bookings
            cannot be confirmed until the local PrideLogix service is running.
          </div>
        </div>
      )}

      {confirmation ? (
        <section className="panel" aria-labelledby="confirm-title">
          <div className="banner ok" style={{ marginBottom: 16 }}>
            <CheckCircle2 size={20} aria-hidden="true" />
            <div>
              <strong id="confirm-title">Inbound booking confirmed</strong> — Reference{" "}
              <span className="tabular">{confirmation.reference}</span>
            </div>
          </div>

          <div className="summary-strip">
            <div className="stat-cell">
              <span className="label">Booking ID</span>
              <span className="val tabular">{confirmation.booking_id}</span>
            </div>
            <div className="stat-cell">
              <span className="label">Accepted date</span>
              <span className="val tabular">{confirmation.accepted_day}</span>
              <span className="sub">Arrival: {confirmation.arrival_preference.replace("_", " ")}</span>
            </div>
            <div className="stat-cell">
              <span className="label">Vehicle &amp; cargo</span>
              <span className="val">{confirmation.vehicle_format.replace("_", " ")}</span>
              <span className="sub">
                {confirmation.cargo_type}
                {confirmation.estimated_quantity !== null
                  ? ` · Est. ${confirmation.estimated_quantity.toLocaleString()} ${confirmation.estimated_unit}`
                  : " · Quantity unknown"}
              </span>
            </div>
            <div className="stat-cell">
              <span className="label">OMS record &amp; notice</span>
              <span className="val">{confirmation.oms_status}</span>
              <span className="sub">Notice handling guidance: {confirmation.notice_surcharge_pct}%</span>
            </div>
          </div>

          <div className="banner info" style={{ marginBottom: 16 }}>
            <ShieldCheck size={18} aria-hidden="true" />
            <div>
              <strong>Simulated local confirmation notice</strong> (to{" "}
              {confirmation.confirmation_preview.recipient}):{" "}
              {confirmation.confirmation_preview.message}
            </div>
          </div>

          <button type="button" className="btn primary" onClick={resetForAnotherBooking}>
            Book another inbound delivery
          </button>
        </section>
      ) : (
        <form onSubmit={handleSubmit} noValidate>
          {/* Step 1: Job, cargo and vehicle */}
          <section className="panel" aria-labelledby="step1-title">
            <div className="step-heading">
              <span className="step-num">1</span>
              <h2 id="step1-title">Job, cargo and vehicle</h2>
            </div>

            <div className="field" style={{ marginBottom: 14 }}>
              <label>Job type</label>
              <div className="choice-grid">
                <button type="button" className="choice-btn" aria-pressed="true">
                  <strong>Unloading at Pridelogix</strong>
                  <span>Inbound container or lorry receiving</span>
                </button>
                <button
                  type="button"
                  className="choice-btn"
                  disabled
                  aria-disabled="true"
                  title="Outbound loading is disabled in this inbound demonstration"
                >
                  <strong>
                    <Lock size={13} style={{ marginRight: 4, verticalAlign: -1 }} aria-hidden="true" />
                    Loading from Pridelogix
                  </strong>
                  <span>Disabled (inbound scope only)</span>
                </button>
              </div>
            </div>

            <div className="field" style={{ marginBottom: 14 }}>
              <label>Cargo type</label>
              <div className="choice-grid" role="group" aria-label="Cargo type">
                <button
                  type="button"
                  className="choice-btn"
                  aria-pressed={cargoType === "palletised"}
                  onClick={() => handleCargoChange("palletised")}
                >
                  <strong>Palletised</strong>
                  <span>Forklift-handled pallets</span>
                </button>
                <button
                  type="button"
                  className="choice-btn"
                  aria-pressed={cargoType === "loose"}
                  onClick={() => handleCargoChange("loose")}
                >
                  <strong>Loose</strong>
                  <span>Hand-unloaded cartons</span>
                </button>
              </div>
            </div>

            <div className="field">
              <label>Vehicle type</label>
              <div className="choice-grid" role="group" aria-label="Vehicle type">
                {(
                  [
                    ["20ft", "20 ft container", "Max 3 containers/day"],
                    ["40ft", "40 ft container", "Max 3 containers/day"],
                    ["40ft_high_cube", "40 ft High Cube", "Max 3 containers/day"],
                    ["truck_lorry", "Truck / lorry", "Max 5 lorries/day"],
                  ] as const
                ).map(([code, title, desc]) => (
                  <button
                    key={code}
                    type="button"
                    className="choice-btn"
                    aria-pressed={vehicleFormat === code}
                    onClick={() => setVehicleFormat(code)}
                  >
                    <strong>
                      <Truck size={14} style={{ marginRight: 5, verticalAlign: -2 }} aria-hidden="true" />
                      {title}
                    </strong>
                    <span>{desc}</span>
                  </button>
                ))}
              </div>
            </div>
          </section>

          <BookingCalendar
            viewMonth={viewMonth}
            onMonth={setViewMonth}
            arrivalPreference={arrivalPreference}
            setArrivalPreference={setArrivalPreference}
            vehicleType={vehicleType}
            selectedDay={selectedDay}
            handleSelectDay={handleSelectDay}
            availabilityQuery={availabilityQuery}
            calendarUnlocked={calendarUnlocked}
            error={fieldErrors.requested_day}
          />

          {/* Step 3: Booking details */}
          <section className="panel" aria-labelledby="step3-title">
            <div className="step-heading">
              <span className="step-num">3</span>
              <h2 id="step3-title">Booking details</h2>
            </div>

            {submitError && (
              <div className="banner err" role="alert">
                <AlertTriangle size={18} aria-hidden="true" />
                <div>
                  <div>{submitError}</div>
                  {conflictAlts.length > 0 && (
                    <div style={{ marginTop: 8, display: "flex", flexWrap: "wrap", gap: 6 }}>
                      {conflictAlts.map((alt) => (
                        <button
                          key={`${alt.day}-${alt.arrival_preference}`}
                          type="button"
                          className="btn sm"
                          onClick={() => handlePickAlternative(alt)}
                        >
                          Pick {alt.day} ({alt.arrival_preference}, {alt.places_left} left)
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            )}

            <div className="form-grid">
              <div className="field">
                <label htmlFor="bk-reference">Inbound order reference *</label>
                <input
                  id="bk-reference"
                  type="text"
                  value={reference}
                  onChange={(e) => setReference(e.target.value)}
                  placeholder="e.g. OMS-2026-0842"
                  aria-invalid={Boolean(fieldErrors.reference)}
                />
                {fieldErrors.reference && <span className="field-err">{fieldErrors.reference}</span>}
              </div>

              <div className="field">
                <label htmlFor="bk-client">Client (cargo owner) *</label>
                <input
                  id="bk-client"
                  type="text"
                  value={clientName}
                  onChange={(e) => setClientName(e.target.value)}
                  placeholder="Company name"
                  autoComplete="organization"
                  aria-invalid={Boolean(fieldErrors.client_name)}
                />
                {fieldErrors.client_name && <span className="field-err">{fieldErrors.client_name}</span>}
              </div>

              <div className="field full">
                <label className="check-row" htmlFor="bk-oms">
                  <input
                    id="bk-oms"
                    type="checkbox"
                    checked={omsDeclared}
                    onChange={(e) => setOmsDeclared(e.target.checked)}
                  />
                  <span>
                    <strong>OMS declaration *:</strong> I confirm this inbound order reference
                    matches our OMS record (saved as <em>Customer declared</em>; no live external
                    OMS lookup runs in offline demo mode).
                  </span>
                </label>
                {fieldErrors.oms_declared && <span className="field-err">{fieldErrors.oms_declared}</span>}
              </div>

              <div className="field">
                <label htmlFor="bk-phone">Contact phone (+60) *</label>
                <input
                  id="bk-phone"
                  type="tel"
                  value={phone}
                  onChange={(e) => setPhone(e.target.value)}
                  placeholder="+6012-3456789"
                  aria-invalid={Boolean(fieldErrors.phone)}
                />
                {fieldErrors.phone && <span className="field-err">{fieldErrors.phone}</span>}
              </div>

              <div className="field">
                <label htmlFor="bk-email">Confirmation email *</label>
                <input
                  id="bk-email"
                  type="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="ops@company.com.my"
                  aria-invalid={Boolean(fieldErrors.email)}
                />
                {fieldErrors.email && <span className="field-err">{fieldErrors.email}</span>}
              </div>

              <div className="field">
                <label htmlFor="bk-qty">
                  Estimated quantity ({unitLabel}) <span className="field-hint">(optional)</span>
                </label>
                <input
                  id="bk-qty"
                  type="number"
                  min={0}
                  step={1}
                  value={estimatedQuantity}
                  onChange={(e) => setEstimatedQuantity(e.target.value)}
                  placeholder={`Leave blank if unknown (${unitLabel})`}
                  disabled={!cargoType}
                  aria-invalid={Boolean(fieldErrors.estimated_quantity)}
                />
                <span className="field-hint">
                  Switching between Loose and Palletised clears this count automatically.
                </span>
                {fieldErrors.estimated_quantity && (
                  <span className="field-err">{fieldErrors.estimated_quantity}</span>
                )}
              </div>

              <div className="field">
                <label htmlFor="bk-arrival">Expected arrival window</label>
                <select
                  id="bk-arrival"
                  value={arrivalPreference}
                  onChange={(e) => setArrivalPreference(e.target.value as ArrivalPreference)}
                >
                  <option value="not_sure">Not sure</option>
                  <option value="morning">Morning (08:00)</option>
                  <option value="afternoon">Afternoon (13:00)</option>
                </select>
              </div>

              <div className="field full">
                <label htmlFor="bk-extra-emails">
                  Additional recipient emails <span className="field-hint">(up to 5, comma-separated)</span>
                </label>
                <input
                  id="bk-extra-emails"
                  type="text"
                  value={additionalEmailsRaw}
                  onChange={(e) => setAdditionalEmailsRaw(e.target.value)}
                  placeholder="team1@company.my, team2@company.my"
                  aria-invalid={Boolean(fieldErrors.additional_emails_raw)}
                />
                {fieldErrors.additional_emails_raw && (
                  <span className="field-err">{fieldErrors.additional_emails_raw}</span>
                )}
              </div>

              <div className="field">
                <label htmlFor="bk-haulier">Haulier / forwarding agent</label>
                <input
                  id="bk-haulier"
                  type="text"
                  value={haulier}
                  onChange={(e) => setHaulier(e.target.value)}
                  placeholder="Optional"
                />
              </div>

              <div className="field">
                <label htmlFor="bk-plate">Lorry plate / container no.</label>
                <input
                  id="bk-plate"
                  type="text"
                  value={lorryPlate}
                  onChange={(e) => setLorryPlate(e.target.value)}
                  placeholder="Optional"
                />
              </div>

              <div className="field">
                <label htmlFor="bk-driver">Driver name</label>
                <input
                  id="bk-driver"
                  type="text"
                  value={driverName}
                  onChange={(e) => setDriverName(e.target.value)}
                  placeholder="Optional"
                />
              </div>

              <div className="field">
                <label htmlFor="bk-sku">SKU count</label>
                <input
                  id="bk-sku"
                  type="number"
                  min={1}
                  value={skuCount}
                  onChange={(e) => setSkuCount(e.target.value)}
                  placeholder="Optional"
                  aria-invalid={Boolean(fieldErrors.sku_count)}
                />
                {fieldErrors.sku_count && <span className="field-err">{fieldErrors.sku_count}</span>}
              </div>

              <div className="field">
                <label htmlFor="bk-mixed">Mixed load</label>
                <select
                  id="bk-mixed"
                  value={mixedLoad}
                  onChange={(e) => setMixedLoad(e.target.value as "yes" | "no" | "unknown")}
                >
                  <option value="unknown">Unknown</option>
                  <option value="no">Single SKU / uniform</option>
                  <option value="yes">Mixed SKUs</option>
                </select>
              </div>

              <div className="field" style={{ justifyContent: "center" }}>
                <label className="check-row" htmlFor="bk-special">
                  <input
                    id="bk-special"
                    type="checkbox"
                    checked={specialHandling}
                    onChange={(e) => setSpecialHandling(e.target.checked)}
                  />
                  <span>Special handling required</span>
                </label>
              </div>

              <div className="field full">
                <label htmlFor="bk-notes">Cargo &amp; dock notes</label>
                <textarea
                  id="bk-notes"
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                  placeholder="Optional instructions for the warehouse team"
                />
              </div>

              <div className="field full">
                <div className="recaptcha-offline" aria-label="Offline verification status">
                  <span>
                    <strong>reCAPTCHA:</strong> Offline local demonstration — external verification
                    is disabled (no third-party network traffic).
                  </span>
                  <span className="badge neutral">Offline mode</span>
                </div>
              </div>
            </div>

            <div style={{ marginTop: 18, display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
              <span className="field-hint">
                Confirmations save directly to the local PrideLogix database.
              </span>
              <button
                type="submit"
                className="btn primary"
                disabled={submitting || backendOffline || !calendarUnlocked}
              >
                {submitting ? "Checking capacity & confirming…" : "Confirm inbound booking"}
              </button>
            </div>
          </section>
        </form>
      )}
    </main>
  );
}
