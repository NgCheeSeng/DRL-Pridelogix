import type {
  ArrivalPreference,
  AttendanceResponse,
  BackupsListResponse,
  BookingConfirmationResponse,
  BookingPayload,
  CargoType,
  ClientAlias,
  ClientDetailResponse,
  ClientMergeResponse,
  ClientProfilePatch,
  ClientsListResponse,
  CustomerMatchResponse,
  ModelMutationResponse,
  ModelsRegistryResponse,
  MonthAvailabilityResponse,
  OutlookResponse,
  RescheduleAlternative,
  ResolveGroupPayload,
  ResolveGroupResponse,
  RestoreBackupResponse,
  RuntimeChangesResponse,
  ShiftWorkResponse,
  SystemStatusResponse,
  VehicleFormat,
  VehicleType,
  WeekRosterPayload,
  WeekRosterUpdateResponse,
  WeekShiftResponse,
  WeeklyRosterDay,
  WeeklyRosterResponse,
} from "./schemas";

export class ApiError extends Error {
  status: number;
  reasonCode: string;
  alternatives: RescheduleAlternative[];
  detail: Record<string, unknown>;
  isNetworkOutage: boolean;

  constructor(
    status: number,
    message: string,
    opts?: {
      reasonCode?: string;
      alternatives?: RescheduleAlternative[];
      detail?: Record<string, unknown>;
      isNetworkOutage?: boolean;
    }
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.reasonCode = opts?.reasonCode ?? "api_error";
    this.alternatives = opts?.alternatives ?? [];
    this.detail = opts?.detail ?? {};
    this.isNetworkOutage = opts?.isNetworkOutage ?? false;
  }
}

export function makeIdempotencyKey(prefix: string): string {
  const rand =
    typeof crypto !== "undefined" && "randomUUID" in crypto
      ? crypto.randomUUID().replace(/-/g, "").slice(0, 14)
      : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  return `${prefix}-${rand}`;
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  let resp: Response;
  try {
    resp = await fetch(url, {
      ...init,
      headers: {
        ...(init?.body && !(init.body instanceof ArrayBuffer || init.body instanceof Uint8Array)
          ? { "Content-Type": "application/json" }
          : {}),
        ...(init?.headers ?? {}),
      },
    });
  } catch {
    throw new ApiError(
      0,
      "Cannot reach the local PrideLogix backend on this PC. Check that the local server is running (no internet connection is required).",
      { reasonCode: "local_backend_unreachable", isNetworkOutage: true }
    );
  }

  let data: unknown = null;
  const ct = resp.headers.get("content-type") ?? "";
  if (ct.includes("application/json")) {
    data = await resp.json();
  } else {
    const txt = await resp.text();
    data = txt ? { detail: { message: txt } } : null;
  }

  if (!resp.ok) {
    const rawDetail = (data as { detail?: unknown })?.detail;
    const detailObj =
      rawDetail && typeof rawDetail === "object"
        ? (rawDetail as Record<string, unknown>)
        : { message: typeof rawDetail === "string" ? rawDetail : `Request failed (${resp.status})` };
    throw new ApiError(resp.status, String(detailObj.message ?? `Request failed (${resp.status})`), {
      reasonCode: String(detailObj.reason_code ?? "api_error"),
      alternatives: Array.isArray(detailObj.alternatives)
        ? (detailObj.alternatives as RescheduleAlternative[])
        : [],
      detail: detailObj,
    });
  }
  return data as T;
}

export const api = {
  getChanges: () => requestJson<RuntimeChangesResponse>("/api/v1/changes"),

  refreshClock: () => requestJson<Record<string, unknown>>("/api/v1/clock/refresh", { method: "POST" }),

  getAvailability: (params: {
    month: string;
    vehicle_type: VehicleType;
    vehicle_format: VehicleFormat;
    cargo_type: CargoType;
    arrival_preference: ArrivalPreference;
  }) => {
    const qs = new URLSearchParams(params).toString();
    return requestJson<MonthAvailabilityResponse>(`/api/v1/availability?${qs}`);
  },

  submitBooking: (payload: BookingPayload, idempotencyKey: string) =>
    requestJson<BookingConfirmationResponse>("/api/v1/bookings", {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify(payload),
    }),

  getShift: (day: string) => requestJson<ShiftWorkResponse>(`/api/v1/shifts/${day}`),

  getShiftWeek: (start?: string) =>
    requestJson<WeekShiftResponse>(
      start ? `/api/v1/shifts/week?${new URLSearchParams({ start }).toString()}` : "/api/v1/shifts/week"
    ),

  recordArrival: (bookingId: string, expectedRevision: number, idempotencyKey: string) =>
    requestJson<Record<string, unknown>>(`/api/v1/bookings/${bookingId}/arrival-now`, {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify({ expected_revision: expectedRevision }),
    }),

  completeStage: (
    bookingId: string,
    payload: {
      expected_stage: "unloading_finish" | "stock_visible";
      expected_revision: number;
      actual_quantity?: number | null;
      actual_unit?: "cartons" | "pallets" | null;
      quantity_confirmed?: boolean;
    },
    idempotencyKey: string
  ) =>
    requestJson<Record<string, unknown>>(`/api/v1/bookings/${bookingId}/complete`, {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify(payload),
    }),

  getRescheduleOptions: (bookingId: string) =>
    requestJson<{
      booking_id: string;
      request_id: string;
      original_day: string;
      original_eta: string | null;
      source_revision: number;
      alternatives: RescheduleAlternative[];
    }>(`/api/v1/bookings/${bookingId}/reschedule-options`),

  commitReschedule: (
    bookingId: string,
    payload: {
      new_day: string;
      arrival_preference: "morning" | "afternoon";
      customer_agreed: boolean;
      reason: string;
      expected_source_revision: number;
      expected_target_revision: number;
    },
    idempotencyKey: string
  ) =>
    requestJson<Record<string, unknown>>(`/api/v1/bookings/${bookingId}/reschedule`, {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify(payload),
    }),

  cancelRequest: (requestId: string, expectedRevision: number, reason: string, idempotencyKey: string) =>
    requestJson<{ promoted_waitlist: { request_id: string; booking_id: string }[] }>(`/api/v1/requests/${requestId}/cancel`, {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify({ expected_revision: expectedRevision, reason }),
    }),

  getWeeklyRoster: () => requestJson<WeeklyRosterResponse>("/api/v1/roster/weekly"),

  putWeekRoster: (weekStart: string, payload: WeekRosterPayload) =>
    requestJson<WeekRosterUpdateResponse>(`/api/v1/roster/week/${weekStart}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),

  putWeeklyRoster: (days: Array<Omit<WeeklyRosterDay, "label">>) =>
    requestJson<Record<string, unknown>>("/api/v1/roster/weekly", {
      method: "PUT",
      body: JSON.stringify({ days }),
    }),

  putRosterOverride: (day: string, headcount: number, reason: string, expectedRevision: number) =>
    requestJson<{ at_risk_bookings: { booking_id: string }[] }>(`/api/v1/warehouses/${day}/roster-override`, {
      method: "PUT",
      body: JSON.stringify({ headcount, reason, expected_revision: expectedRevision }),
    }),

  deleteRosterOverride: (day: string) =>
    requestJson<{ headcount: number }>(`/api/v1/warehouses/${day}/roster-override`, {
      method: "DELETE",
    }),

  recordAttendance: (
    day: string,
    payload: { workers_present: number; reserves_offered: number; reason?: string }
  ) =>
    requestJson<AttendanceResponse>(`/api/v1/warehouses/${day}/attendance`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  applyStaffingOverride: (
    day: string,
    payload: { approved_workers: number; reason: string; expected_revision: number }
  ) =>
    requestJson<Record<string, unknown>>(`/api/v1/warehouses/${day}/staffing-override`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getOutlook: () => requestJson<OutlookResponse>("/api/v1/outlook"),

  getCustomerMatches: () => requestJson<CustomerMatchResponse>("/api/v1/customer-matches"),

  resolveCustomerMatchGroup: (payload: ResolveGroupPayload) =>
    requestJson<ResolveGroupResponse>("/api/v1/customer-matches/resolve-group", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getClients: () => requestJson<ClientsListResponse>("/api/v1/clients"),

  getClient: (customerId: string) =>
    requestJson<ClientDetailResponse>(`/api/v1/clients/${encodeURIComponent(customerId)}`),

  updateClient: (customerId: string, payload: ClientProfilePatch) =>
    requestJson<ClientDetailResponse & { change_version: number }>(
      `/api/v1/clients/${encodeURIComponent(customerId)}`,
      { method: "PATCH", body: JSON.stringify(payload) }
    ),

  addClientAlias: (customerId: string, rawName: string) =>
    requestJson<{ alias: ClientAlias; change_version: number }>(
      `/api/v1/clients/${encodeURIComponent(customerId)}/aliases`,
      { method: "POST", body: JSON.stringify({ raw_name: rawName }) }
    ),

  deleteClientAlias: (customerId: string, aliasId: number) =>
    requestJson<{ deleted_alias_id: number; customer_id: string; change_version: number }>(
      `/api/v1/clients/${encodeURIComponent(customerId)}/aliases/${aliasId}`,
      { method: "DELETE" }
    ),

  mergeClients: (payload: { target_customer_id: string; source_customer_ids: string[]; reason: string }) =>
    requestJson<ClientMergeResponse>("/api/v1/clients/merge", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  decideCustomerMatch: (
    reviewId: string,
    payload: {
      action: "link_existing" | "create_new" | "mark_unresolved" | "correct_link";
      customer_id?: string | null;
      new_display_name?: string | null;
      approve_alias: boolean;
      reason: string;
    }
  ) =>
    requestJson<Record<string, unknown>>(`/api/v1/customer-matches/${reviewId}`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getSystemStatus: () => requestJson<SystemStatusResponse>("/api/v1/system/status"),

  createBackup: () =>
    requestJson<{ filename?: string; backup_path: string; sha256: string; size_bytes: number; created_at: string }>(
      "/api/v1/system/backup",
      { method: "POST" }
    ),

  getBackups: () => requestJson<BackupsListResponse>("/api/v1/system/backups"),

  restoreLocalBackup: (filename: string) =>
    requestJson<RestoreBackupResponse>("/api/v1/system/backups/restore", {
      method: "POST",
      body: JSON.stringify({ filename }),
    }),

  uploadRestoreBackup: async (file: File) => {
    const buf = await file.arrayBuffer();
    return requestJson<RestoreBackupResponse>("/api/v1/system/backups/restore-upload", {
      method: "POST",
      headers: { "X-Filename": file.name },
      body: new Uint8Array(buf),
    });
  },

  uploadHistoryFile: async (file: File) => {
    const buf = await file.arrayBuffer();
    return requestJson<{
      status: string;
      forecasts_published?: Array<{ target_month: string; history_months: number }>;
      result?: { summary?: { counts?: Record<string, number> } };
      archived_path?: string;
    }>("/api/v1/system/import-history-upload", {
      method: "POST",
      headers: { "X-Filename": file.name },
      body: new Uint8Array(buf),
    });
  },

  refreshForecast: () =>
    requestJson<{ published: Array<{ target_month: string }>; change_version: number }>(
      "/api/v1/system/refresh-forecast",
      { method: "POST" }
    ),

  getModels: () => requestJson<ModelsRegistryResponse>("/api/v1/system/models"),

  uploadModelFile: async (file: File) => {
    const buf = await file.arrayBuffer();
    return requestJson<ModelMutationResponse>("/api/v1/system/models/upload", {
      method: "POST",
      headers: { "X-Filename": file.name },
      body: new Uint8Array(buf),
    });
  },

  activateModel: (bundleId: string, selector?: string | null) =>
    requestJson<ModelMutationResponse>("/api/v1/system/models/activate", {
      method: "POST",
      body: JSON.stringify({ bundle_id: bundleId, selector: selector ?? null }),
    }),

  deleteModelBundle: (bundleId: string) =>
    requestJson<{ deleted_bundle_id: string; fell_back_to_builtin: boolean; change_version: number }>(
      `/api/v1/system/models/${encodeURIComponent(bundleId)}`,
      { method: "DELETE" }
    ),

  shutdownApp: () => requestJson<{ status: string }>("/api/v1/system/shutdown", { method: "POST" }),
};
