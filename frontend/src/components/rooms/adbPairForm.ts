/** Add Room pairing form (Android 11+ Wireless debugging): IP address, pairing port, pairing code and
 * connect port, as the TV shows them. The server runs `adb pair ip:pairPort code`, then `adb connect ip:connectPort`.
 * The TV shows addresses as "ip:port", so any field accepts a pasted "ip:port". */

export type PairFields = { ip: string; pairPort: string; code: string; connectPort: string };
export type PairForm = { host: string; pairPort: number; code: string; connectPort: number };
export type PairFieldErrors = Partial<Record<keyof PairFields, true>>;

const IPV4 = /^(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(\.(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}$/;

export const isIpv4 = (s: string) => IPV4.test(s);

/** "192.168.1.20:37099" → { host, port }; a bare host or bare port is returned on its own side. */
export function splitHostPort(raw: string): { host: string; port: string } {
  const s = raw.replace(/\s+/g, '');
  const m = /^(.*):(\d*)$/.exec(s);
  if (m) return { host: m[1] ?? '', port: m[2] ?? '' };
  return /^\d+$/.test(s) ? { host: '', port: s } : { host: s, port: '' };
}

export function parsePort(raw: string): number | null {
  const { port } = splitHostPort(raw);
  if (!/^\d{1,5}$/.test(port)) return null;
  const n = Number(port);
  return n >= 1 && n <= 65535 ? n : null;
}

/** Six digits; the TV may show them grouped ("482 913"). */
export function parseCode(raw: string): string | null {
  const s = raw.replace(/[\s-]/g, '');
  return /^\d{6}$/.test(s) ? s : null;
}

export function parseHost(raw: string): string | null {
  const { host } = splitHostPort(raw);
  return isIpv4(host) ? host : null;
}

/** The form's fields, or which ones are wrong. A port typed after the IP ("ip:port") fills an empty pairing port. */
export function parsePairForm(f: PairFields): { ok: true; value: PairForm } | { ok: false; errors: PairFieldErrors } {
  const host = parseHost(f.ip);
  const ipPort = splitHostPort(f.ip).port;
  const pairPort = parsePort(f.pairPort.trim() ? f.pairPort : ipPort);
  const code = parseCode(f.code);
  const connectPort = parsePort(f.connectPort);
  const errors: PairFieldErrors = {};
  if (!host) errors.ip = true;
  if (pairPort == null) errors.pairPort = true;
  if (!code) errors.code = true;
  if (connectPort == null) errors.connectPort = true;
  if (host && pairPort != null && code && connectPort != null) return { ok: true, value: { host, pairPort, code, connectPort } };
  return { ok: false, errors };
}

/** A pasted "ip:port" in a port field also fills an empty IP field. */
export function withPastedHost(f: PairFields, key: keyof PairFields, raw: string): PairFields {
  const next = { ...f, [key]: raw };
  if ((key === 'pairPort' || key === 'connectPort') && !f.ip.trim()) {
    const { host } = splitHostPort(raw);
    if (isIpv4(host)) next.ip = host;
  }
  return next;
}
