/**
 * auth.js — offline demo sign-in for the dashboard prototype (no server available).
 *
 * The build only contains VITE_SV_DEMO_AUTH, a salted PBKDF2-SHA256 hash written by `python -m app.make_env`
 * (format pbkdf2-sha256:<iterations>:<salt hex>:<hash hex>). The plain password is never in source code or
 * in the bundle. Real authentication — bcrypt, JWT, lockout and audit — happens on the API in Live mode.
 * tests/test_signin.py checks this file agrees with the Python hash.
 */

const hexToBytes = (hex) => new Uint8Array(hex.match(/../g).map((b) => parseInt(b, 16)));
const toHex = (buf) => Array.from(new Uint8Array(buf), (b) => b.toString(16).padStart(2, '0')).join('');

/** Compare in constant time (same length → every character inspected). */
function safeEqual(a, b) {
  if (a.length !== b.length) return false;
  let d = 0;
  for (let i = 0; i < a.length; i += 1) d |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return d === 0;
}

export async function verifyDemoPassword(spec, password) {
  if (!spec || !password) return false;
  const [alg, iterations, saltHex, hashHex] = spec.split(':');
  if (alg !== 'pbkdf2-sha256' || !hashHex) return false;
  const subtle = globalThis.crypto?.subtle;
  if (!subtle) throw new Error('This browser context has no Web Crypto (open the page over https or localhost)');
  const key = await subtle.importKey('raw', new TextEncoder().encode(password), 'PBKDF2', false, ['deriveBits']);
  const bits = await subtle.deriveBits({ name: 'PBKDF2', hash: 'SHA-256', salt: hexToBytes(saltHex), iterations: Number(iterations) }, key, 256);
  return safeEqual(toHex(bits), hashHex);
}

/** Brute-force guard mirroring the API: 5 failures per username lock it for 5 minutes. */
export function createLoginGuard(limit = 5, windowMs = 5 * 60_000) {
  const fails = new Map();
  const recent = (u, now) => (fails.get(u) || []).filter((t) => now - t < windowMs);
  return {
    locked: (u, now = Date.now()) => recent(u, now).length >= limit,
    fail: (u, now = Date.now()) => fails.set(u, [...recent(u, now), now]),
    reset: (u) => fails.delete(u),
  };
}
