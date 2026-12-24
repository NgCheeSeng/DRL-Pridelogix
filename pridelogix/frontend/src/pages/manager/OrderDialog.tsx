import { XCircle } from "lucide-react";
import { useState } from "react";
import { api, makeIdempotencyKey } from "../../lib/api";
import type { RescheduleAlternative, ShiftOrder } from "../../lib/schemas";
import { useManagerAction, type Notify } from "./useManagerAction";

export type Dialog = { order: ShiftOrder; revision: number } & (
  | { type: "complete" }
  | { type: "cancel" }
  | { type: "reschedule"; alternatives: RescheduleAlternative[] }
);

type Props = { dialog: Dialog; selectedDay: string; notify: Notify; close: () => void };

// Keep the revision seen when the manager opened the dialog, even over a live refresh.
export function OrderDialog({ dialog, selectedDay, notify, close }: Props) {
  const { order, revision } = dialog;
  const { mutate: run, isPending } = useManagerAction(notify);
  const [reason, setReason] = useState("");
  const [agreed, setAgreed] = useState(false);
  const [selectedAlt, setSelectedAlt] = useState<RescheduleAlternative | undefined>(
    dialog.type === "reschedule" ? dialog.alternatives[0] : undefined
  );
  const [completeQtyMode, setCompleteQtyMode] = useState<"confirm" | "actual" | "unknown">(
    order.estimated_quantity === null ? "unknown" : "confirm"
  );
  const [completeActualQty, setCompleteActualQty] = useState(String(order.estimated_quantity ?? ""));

  const save = () => run(async () => {
    let text: string;
    const key = makeIdempotencyKey(dialog.type);
    switch (dialog.type) {
      case "complete": {
        const stage = order.next_complete_stage;
        if (!stage) throw new Error("Refresh this order before recording completion.");
        const count = stage === "unloading_finish" && completeQtyMode === "actual";
        await api.completeStage(order.booking_id, {
          expected_stage: stage,
          expected_revision: revision,
          actual_quantity: count ? Number(completeActualQty) : undefined,
          actual_unit: count ? (order.cargo_type === "palletised" ? "pallets" : "cartons") : undefined,
          quantity_confirmed: stage === "unloading_finish" && completeQtyMode === "confirm",
        }, key);
        text = stage === "unloading_finish"
          ? `Unloading finished for ${order.reference} (30-min bay release buffer started).`
          : `Stock marked visible for ${order.reference}. Order closed.`;
        break;
      }
      case "reschedule": {
        if (!selectedAlt) throw new Error("Select a new date.");
        await api.commitReschedule(order.booking_id, {
          new_day: selectedAlt.day,
          arrival_preference: selectedAlt.arrival_preference,
          customer_agreed: agreed,
          reason: reason.trim(),
          expected_source_revision: revision,
          expected_target_revision: selectedAlt.revision,
        }, key);
        text = `Moved ${order.reference} to ${selectedAlt.day} (${selectedAlt.arrival_preference}).`;
        break;
      }
      case "cancel": {
        const result = await api.cancelRequest(order.request_id, revision, reason.trim(), key);
        const promoted = result.promoted_waitlist?.length ?? 0;
        text = promoted
          ? `Cancelled ${order.reference} and automatically promoted ${promoted} waitlisted order(s).`
          : `Cancelled ${order.reference}.`;
        break;
      }
    }
    close();
    return { change: dialog.type, text };
  });

  if (dialog.type === "complete") return (
    <div className="dialog-backdrop" role="dialog" aria-modal="true" aria-labelledby="cmp-dlg-title">
      <div className="dialog-box">
        <h2 id="cmp-dlg-title" style={{ marginTop: 0 }}>
          {order.next_complete_stage === "stock_visible"
            ? `Completed · Stock visible (${order.reference})`
            : `Completed · Unloading (${order.reference})`}
        </h2>

        {order.next_complete_stage === "unloading_finish" ? (
          <>
            <p className="field-hint">
              Recording unloading finish starts the 30-minute bay release buffer
              {order.vehicle_type === "lorry"
                ? " and closes this lorry order."
                : " while keeping this container active for checking and put-away."}
            </p>

            <div style={{ display: "grid", gap: 8, marginTop: 12 }}>
              {order.estimated_quantity !== null && (
                <label className="check-row">
                  <input
                    type="radio"
                    name="qty-mode"
                    checked={completeQtyMode === "confirm"}
                    onChange={() => setCompleteQtyMode("confirm")}
                  />
                  <span>
                    Confirm customer estimate ({order.estimated_quantity}{" "}
                    {order.estimated_unit})
                  </span>
                </label>
              )}
              <label className="check-row">
                <input
                  type="radio"
                  name="qty-mode"
                  checked={completeQtyMode === "actual"}
                  onChange={() => setCompleteQtyMode("actual")}
                />
                <span>
                  Enter actual count ({order.cargo_type === "palletised" ? "pallets" : "cartons"})
                </span>
              </label>
              {completeQtyMode === "actual" && (
                <input
                  type="number"
                  min={0}
                  aria-label="Actual unloaded quantity"
                  value={completeActualQty}
                  onChange={(e) => setCompleteActualQty(e.target.value)}
                  placeholder="Actual count"
                  style={{ padding: "8px 10px" }}
                />
              )}
              <label className="check-row">
                <input
                  type="radio"
                  name="qty-mode"
                  checked={completeQtyMode === "unknown"}
                  onChange={() => setCompleteQtyMode("unknown")}
                />
                <span>Complete with count unknown</span>
              </label>
            </div>
          </>
        ) : (
          <p className="field-hint">
            Confirm that all stock for container <strong>{order.reference}</strong> is
            now visible in inventory. This closes the order without restarting the bay buffer.
          </p>
        )}

        <div className="dialog-actions">
          <button type="button" className="btn" onClick={() => close()}>
            Close
          </button>
          <button
            type="button"
            className="btn primary"
            disabled={
              isPending ||
              (order.next_complete_stage === "unloading_finish" &&
                completeQtyMode === "actual" &&
                completeActualQty.trim() === "")
            }
            onClick={save}
          >
            Save milestone
          </button>
        </div>
      </div>
    </div>
  );

  if (dialog.type === "reschedule") return (
    <div className="dialog-backdrop" role="dialog" aria-modal="true" aria-labelledby="rsc-dlg-title">
      <div className="dialog-box">
        <h2 id="rsc-dlg-title" style={{ marginTop: 0 }}>
          Reschedule {order.reference}
        </h2>
        <p className="field-hint">
          Original date: <strong>{selectedDay}</strong>. Selecting an alternative does not
          reserve it until you confirm customer agreement below.
        </p>

        {dialog.alternatives.length === 0 ? (
          <div className="banner warn">No feasible open dates found in the next 14 days.</div>
        ) : (
          <div style={{ display: "grid", gap: 8, margin: "12px 0" }}>
            {dialog.alternatives.map((alt) => {
              const sel =
                selectedAlt?.day === alt.day &&
                selectedAlt?.arrival_preference === alt.arrival_preference;
              return (
                <button
                  key={`${alt.day}-${alt.arrival_preference}`}
                  type="button"
                  className="choice-btn"
                  aria-pressed={sel}
                  onClick={() => setSelectedAlt(alt)}
                >
                  <strong className="tabular">
                    {alt.day} · {alt.arrival_preference}
                  </strong>
                  <span>
                    {alt.places_left} place(s) left · rev {alt.revision}
                  </span>
                </button>
              );
            })}
          </div>
        )}

        <div className="field" style={{ marginBottom: 10 }}>
          <label htmlFor="rsc-reason">Reason *</label>
          <input
            id="rsc-reason"
            type="text"
            value={reason}
            onChange={(e) =>
              setReason(e.target.value)
            }
            placeholder="e.g. Agreed Saturday morning slot with client"
          />
        </div>

        <label className="check-row" htmlFor="rsc-agreed">
          <input
            id="rsc-agreed"
            type="checkbox"
            checked={agreed}
            onChange={(e) =>
              setAgreed(e.target.checked)
            }
          />
          <span>Customer has explicitly agreed to this rescheduled date and arrival window *</span>
        </label>

        <div className="dialog-actions">
          <button type="button" className="btn" onClick={() => close()}>
            Cancel
          </button>
          <button
            type="button"
            className="btn primary"
            disabled={
              isPending || !selectedAlt ||
              !agreed ||
              !reason.trim()
            }
            onClick={save}
          >
            Confirm reschedule
          </button>
        </div>
      </div>
    </div>
  );

  return (
    <div className="dialog-backdrop" role="dialog" aria-modal="true" aria-labelledby="cnc-dlg-title">
      <div className="dialog-box">
        <h2 id="cnc-dlg-title" style={{ marginTop: 0 }}>
          <XCircle size={18} style={{ marginRight: 6, verticalAlign: -3, color: "var(--err-ink)" }} aria-hidden="true" />
          Cancel {order.reference}?
        </h2>
        <p className="field-hint">
          This explicitly cancels the pending inbound order and automatically checks any
          eligible waitlisted request for {selectedDay}.
        </p>
        <div className="field" style={{ marginTop: 12 }}>
          <label htmlFor="cnc-reason">Cancellation reason *</label>
          <input
            id="cnc-reason"
            type="text"
            value={reason}
            onChange={(e) =>
              setReason(e.target.value)
            }
            placeholder="Required manager reason"
          />
        </div>
        <div className="dialog-actions">
          <button type="button" className="btn" onClick={() => close()}>
            Keep booking
          </button>
          <button
            type="button"
            className="btn danger"
            disabled={isPending || !reason.trim()}
            onClick={save}
          >
            Confirm cancellation
          </button>
        </div>
      </div>
    </div>
  );
}
