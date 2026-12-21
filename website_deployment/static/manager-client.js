export class RequestError extends Error {
  constructor(message, status = 0, code = '', fields = []) {
    super(message);
    this.status = status;
    this.code = code;
    this.fields = fields;
  }
}

export async function jsonRequest(path, options = {}) {
  const { signal, timeout = 10000, ...rest } = options;
  const deadline = AbortSignal.timeout(timeout);
  try {
    const response = await fetch(path, {
      cache: 'no-store', ...rest, signal: signal ? AbortSignal.any([deadline, signal]) : deadline,
    });
    const isJson = response.headers.get('Content-Type')?.includes('application/json');
    const data = isJson ? await response.json() : null;
    if (!response.ok) {
      const detail = data?.detail;
      const message = typeof detail === 'string' ? detail : detail?.message;
      const fallback = response.status === 401 || response.status === 403 ? 'Permission was denied.' : 'The request failed.';
      throw new RequestError(message || fallback, response.status, detail?.reason_code, detail?.fields ?? []);
    }
    if (!isJson) throw new RequestError('The server returned an unreadable response.');
    return data;
  } catch (error) {
    if (deadline.aborted) throw new RequestError('The server took too long to respond.', 0, 'timeout');
    if (signal?.aborted || error instanceof RequestError) throw error;
    if (error instanceof TypeError) throw new RequestError('The server could not be reached.', 0, 'offline');
    throw error;
  }
}

export function make(tag, className = '', content) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (content !== undefined) element.textContent = content;
  return element;
}

export function localTime(value = new Date()) {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Kuala_Lumpur', hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit',
  }).formatToParts(value);
  const fields = Object.fromEntries(parts.map(({ type, value: text }) => [type, text]));
  return `${fields.year}-${fields.month}-${fields.day}T${fields.hour}:${fields.minute}:${fields.second}`;
}

export function formatTime(value) {
  return value ? localTime(new Date(value)).slice(11, 16) : '';
}

export function label(value = '') {
  return value.replaceAll('_', ' ').replace(/^./, (letter) => letter.toUpperCase());
}
