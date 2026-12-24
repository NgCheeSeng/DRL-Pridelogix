import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../lib/api";
import { createAppQueryClient } from "../lib/sync";
import { BookingPage } from "../pages/BookingPage";
import { ManagerPage } from "../pages/ManagerPage";

function wrap(ui: React.ReactElement) {
  const qc = createAppQueryClient();
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

const mockChanges = {
  as_of: "2026-12-21T09:00:00+08:00",
  business_day: "2026-12-21",
  timezone: "Asia/Kuala_Lumpur",
  change_version: 3,
  last_change_reason: "init",
  last_refresh: null,
  opening_status: null,
  clock_anomalies: [],
  staffing_gaps: [],
  history_coverage: { first_month: "2025-01", last_month: "2027-01" },
  history_coverage_ended: false,
};

const mockAvail = {
  month: "2026-12",
  as_of: "2026-12-21T09:00:00+08:00",
  business_day: "2026-12-21",
  availability_version: 3,
  vehicle_type: "container" as const,
  vehicle_format: "40ft" as const,
  cargo_type: "loose" as const,
  arrival_preference: "not_sure" as const,
  daily_limit: 3,
  days: [
    { day: "2026-12-21", state: "today" as const, places_left: 0, notice_surcharge_pct: 50, revision: 1 },
    { day: "2026-12-22", state: "available" as const, places_left: 1, notice_surcharge_pct: 50, revision: 1 },
    { day: "2026-12-23", state: "full" as const, places_left: 0, notice_surcharge_pct: 30, revision: 2 },
    { day: "2026-12-25", state: "closed" as const, places_left: 0, notice_surcharge_pct: 10, revision: 0 },
    { day: "2026-12-26", state: "available" as const, places_left: 2, notice_surcharge_pct: 0, revision: 0 },
  ],
  next_available_dates: [{ day: "2026-12-22", places_left: 1, notice_surcharge_pct: 50 }],
};

describe("BookingPage", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("disables outbound loading, clears quantity on cargo switch, and renders calendar states", async () => {
    vi.spyOn(api, "getAvailability").mockResolvedValue(mockAvail);
    const user = userEvent.setup();
    wrap(<BookingPage changes={mockChanges} backendOffline={false} />);

    // Loading from Pridelogix must be disabled
    const loadingBtn = screen.getByRole("button", { name: /Loading from Pridelogix/i });
    expect(loadingBtn).toBeDisabled();

    // Select Loose + 40 ft container -> unlocks calendar
    await user.click(screen.getByRole("button", { name: /^Loose/i }));
    await user.click(screen.getByRole("button", { name: /^40 ft container/i }));

    await waitFor(() => {
      expect(screen.getByRole("button", { name: /2026-12-22, 1 left/i })).toBeEnabled();
    });
    expect(screen.getByRole("button", { name: /2026-12-23, Full/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: /2026-12-25, Closed/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: /2026-12-21, Today/i })).toBeDisabled();

    // Enter cartons estimate, then switch cargo to Palletised -> clears quantity cleanly
    const qtyInput = screen.getByLabelText(/Estimated quantity \(cartons\)/i);
    await user.type(qtyInput, "1200");
    expect(qtyInput).toHaveValue(1200);
    await user.click(screen.getByRole("button", { name: /^Palletised/i }));
    expect(screen.getByLabelText(/Estimated quantity \(pallets\)/i)).toHaveValue(null);
  });

  it("preserves form details on 409 capacity conflict and offers alternatives without auto-booking", async () => {
    vi.spyOn(api, "getAvailability").mockResolvedValue(mockAvail);
    vi.spyOn(api, "submitBooking").mockRejectedValue(
      new ApiError(409, "2026-12-22 is no longer available", {
        reasonCode: "capacity_unavailable",
        alternatives: [
          { day: "2026-12-26", arrival_preference: "morning", places_left: 2, revision: 0, notice_surcharge_pct: 0 },
        ],
      })
    );
    const user = userEvent.setup();
    wrap(<BookingPage changes={mockChanges} backendOffline={false} />);

    await user.click(screen.getByRole("button", { name: /^Loose/i }));
    await user.click(screen.getByRole("button", { name: /^40 ft container/i }));
    await waitFor(() => expect(screen.getByRole("button", { name: /2026-12-22, 1 left/i })).toBeEnabled());

    await user.click(screen.getByRole("button", { name: /2026-12-22, 1 left/i }));
    await user.type(screen.getByLabelText(/^Inbound order reference/i), "OMS-KEEP-99");
    await user.type(screen.getByLabelText(/Client \(cargo owner\)/i), "ABC Trading");
    await user.click(screen.getByLabelText(/OMS declaration/i));
    await user.clear(screen.getByLabelText(/Contact phone/i));
    await user.type(screen.getByLabelText(/Contact phone/i), "+6012-9988776");
    await user.type(screen.getByLabelText(/Confirmation email/i), "ops@abc.my");

    await user.click(screen.getByRole("button", { name: /Confirm inbound booking/i }));

    await waitFor(() => {
      expect(screen.getByText(/2026-12-22 is no longer available/i)).toBeInTheDocument();
    });
    // Form details preserved!
    expect(screen.getByLabelText(/^Inbound order reference/i)).toHaveValue("OMS-KEEP-99");
    expect(screen.getByLabelText(/Client \(cargo owner\)/i)).toHaveValue("ABC Trading");
    // Alternative offered explicitly
    expect(screen.getByRole("button", { name: /Pick 2026-12-26/i })).toBeInTheDocument();
  });
});

describe("ManagerPage", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("shows strictly the four permitted order actions by lifecycle stage", async () => {
    vi.spyOn(api, "getShift").mockResolvedValue({
      day: "2026-12-21",
      as_of: "2026-12-21T09:00:00+08:00",
      business_day: "2026-12-21",
      revision: 2,
      change_version: 3,
      roster: { headcount: 7, source: "weekly_default", shift_minutes: 600 },
      attendance: { regular_present: 6, regular_absent: 0, reserves_offered: 2 },
      opening_status: null,
      at_risk_count: 0,
      staffing_decisions: [],
      orders: [
        {
          booking_id: "BK-EXP",
          request_id: "REQ-EXP",
          reference: "OMS-EXP-1",
          client_name: "Alpha Co",
          customer_id: "C001",
          vehicle_type: "container",
          vehicle_format: "40ft",
          cargo_type: "loose",
          arrival_preference: "morning",
          eta: "08:00",
          urgent: false,
          estimated_quantity: 1200,
          estimated_unit: "cartons",
          actual_quantity: null,
          actual_unit: null,
          stage: "expected",
          arrived_at: null,
          unloading_finished_at: null,
          stock_visible_at: null,
          roster_estimate: [],
          permitted_actions: ["arrived", "reschedule", "cancelled"],
          next_complete_stage: null,
          at_risk: null,
        },
        {
          booking_id: "BK-CHK",
          request_id: "REQ-CHK",
          reference: "OMS-CHK-2",
          client_name: "Beta Co",
          customer_id: "C002",
          vehicle_type: "container",
          vehicle_format: "20ft",
          cargo_type: "loose",
          arrival_preference: "morning",
          eta: "08:00",
          urgent: false,
          estimated_quantity: 600,
          estimated_unit: "cartons",
          actual_quantity: 620,
          actual_unit: "cartons",
          stage: "checking_putaway",
          arrived_at: "2026-12-21T00:05:00+00:00",
          unloading_finished_at: "2026-12-21T04:00:00+00:00",
          stock_visible_at: null,
          roster_estimate: [],
          permitted_actions: ["completed"],
          next_complete_stage: "stock_visible",
          at_risk: null,
        },
      ],
    });
    vi.spyOn(api, "getSystemStatus").mockResolvedValue({
      app_name: "PrideLogix",
      instance_id: null,
      packaged: false,
      writes_enabled: true,
      can_shutdown: false,
      db_path: "D:/tmp/ops.db",
      template_available: true,
      runtime: mockChanges,
      policy: { status: "verified", active: "PPO+", label: "PPO+ transferred", checkpoint_sha256: "c1cbe43a6a17" },
      solver: { name: "ortools-cp-sat", status: "ready" },
      forecast: { status: "available", target_month: "2026-12" },
      imports: [],
    });

    wrap(<ManagerPage changes={mockChanges} backendOffline={false} onNavigate={() => {}} />);

    await waitFor(() => {
      expect(screen.getByText("OMS-EXP-1")).toBeInTheDocument();
      expect(screen.getByText("OMS-CHK-2")).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: /^Arrived$/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Reschedule$/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Cancelled$/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Completed · Stock visible/i })).toBeInTheDocument();
    // Unsupported shortcuts must NOT exist
    expect(screen.queryByRole("button", { name: /Assign crew|Protect|Yard event/i })).not.toBeInTheDocument();
  });
});
