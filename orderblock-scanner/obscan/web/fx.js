// Small motion helpers: number tweening, change flashes and FLIP re-ordering.
// Everything degrades to instant updates when the user asks for reduced motion.

export const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

const TWEEN_MS = 350;
const FLIP_MS = 420;

/** Count an element's number from its last value to `value`, formatted by `format`. */
export function tweenNumber(el, value, format) {
  if (value === null || value === undefined) {
    el.textContent = "—";
    el._v = undefined;
    return;
  }
  const from = el._v;
  el._v = value;
  if (calm || from === undefined || from === value) {
    el.textContent = format(value);
    return;
  }
  const start = performance.now();
  cancelAnimationFrame(el._raf);
  const step = (now) => {
    const k = Math.min(1, (now - start) / TWEEN_MS);
    const eased = 1 - (1 - k) ** 3;
    el.textContent = format(from + (value - from) * eased);
    if (k < 1) el._raf = requestAnimationFrame(step);
  };
  el._raf = requestAnimationFrame(step);
}

/** Briefly tint an element green or red when its value moves. */
export function flash(el, direction) {
  if (!direction) return;
  el.classList.remove("flash-up", "flash-down");
  void el.offsetWidth; // restart the animation
  el.classList.add(direction > 0 ? "flash-up" : "flash-down");
}

/** Re-order `container`'s children to match `keys`, sliding each child from where it was. */
export function flipOrder(container, nodes, keys) {
  const kids = container.children;
  if (kids.length === keys.length && keys.every((k, i) => kids[i] === nodes.get(k))) return;  // already in order
  const before = new Map();
  if (!calm) for (const [key, node] of nodes) if (node.isConnected) before.set(key, node.getBoundingClientRect());
  const frag = document.createDocumentFragment();
  for (const key of keys) frag.appendChild(nodes.get(key));
  container.appendChild(frag);
  if (calm) return;
  for (const key of keys) {
    const node = nodes.get(key);
    const old = before.get(key);
    if (!old) continue;
    const now = node.getBoundingClientRect();
    const dx = old.left - now.left;
    const dy = old.top - now.top;
    if (!dx && !dy) continue;
    node.animate([{ transform: `translate(${dx}px, ${dy}px)` }, { transform: "none" }],
      { duration: FLIP_MS, easing: "cubic-bezier(.2,.8,.2,1)" });
  }
}

/** SVG path for a sparkline of values in a w x h box, zero line in the middle of the range. */
export function sparkPath(values, w, h, pad = 2) {
  if (!values || values.length < 2) return "";
  const lo = Math.min(0, ...values);
  const hi = Math.max(0, ...values);
  const span = hi - lo || 1;
  const x = (i) => (i / (values.length - 1)) * w;
  const y = (v) => pad + (1 - (v - lo) / span) * (h - 2 * pad);
  return values.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join("");
}

export function sparkZero(values, h, pad = 2) {
  if (!values || values.length < 2) return h / 2;
  const lo = Math.min(0, ...values);
  const hi = Math.max(0, ...values);
  return pad + (1 - (0 - lo) / (hi - lo || 1)) * (h - 2 * pad);
}
