import { useLayoutEffect, useRef } from 'react';

/** The sunset behind the top of the page, drawn in pixels. The seed is fixed, so it always looks the same. */
export function Coast() {
  const ref = useRef<HTMLCanvasElement>(null);
  useLayoutEffect(() => {
    const canvas = ref.current!;
    const observer = new ResizeObserver(() => paint(canvas));
    observer.observe(canvas);
    return () => observer.disconnect();
  }, []);
  return <canvas className="coast" ref={ref} aria-hidden="true" />;
}

function paint(canvas: HTMLCanvasElement) {
  const width = canvas.clientWidth;
  const mini = width <= 680;
  const w = (canvas.width = mini ? 260 : Math.max(480, Math.round(width / 2.35)));
  const h = (canvas.height = mini ? 218 : 318);
  const c = canvas.getContext('2d')!;
  const H = mini ? 133 : 201;
  const xSun = mini ? w - 34 : w - Math.min(80, Math.round(w * (width <= 980 ? 0.052 : 0.083)));
  let seed = 1401;
  const rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  function rect(x: number, y: number, a: number, b: number, color: string | CanvasGradient) {
    c.fillStyle = color;
    c.fillRect(Math.floor(x), Math.floor(y), Math.ceil(a), Math.ceil(b));
  }
  function line(x: number, y: number, X: number, Y: number, col: string, size = 1) {
    const n = Math.ceil(Math.max(Math.abs(X - x), Math.abs(Y - y))) || 1;
    for (let i = 0; i <= n; i++) rect(x + ((X - x) * i) / n, y + ((Y - y) * i) / n, size, size, col);
  }
  function disk(x: number, y: number, r: number, col: string) {
    for (let i = -r; i <= r; i++) {
      const a = Math.round(Math.sqrt(r * r - i * i));
      rect(x - a, y + i, 2 * a + 1, 1, col);
    }
  }
  function grad(y: number, height: number, colors: [number, string][]) {
    let g = c.createLinearGradient(0, y, 0, y + height);
    colors.forEach(([t, color]) => g.addColorStop(t, color));
    rect(0, y, w, height, g);
  }
  grad(0, H, [
    [0, '#14191f'],
    [0.34, '#18222d'],
    [0.58, '#2e3646'],
    [0.72, '#674752'],
    [0.85, '#ca6856'],
    [0.95, '#ffa66b'],
    [1, '#ffd696'],
  ]);
  const sunY = H - (mini ? 14 : 18);
  const glow = c.createRadialGradient(xSun, sunY, 1, xSun, sunY, mini ? 49 : 110);
  glow.addColorStop(0, '#ffbf6f');
  glow.addColorStop(0.32, '#ff8f5355');
  glow.addColorStop(1, '#ff966000');
  rect(0, 0, w, H, glow);
  for (let i = 0; i < w * 0.26; i++) {
    let x = rand() * w,
      y = rand() * H * 0.65;
    if (x > w * 0.27 && x < w * 0.73) continue;
    rect(x, y, 1, 1, rand() > 0.83 ? '#ffd695bb' : '#b0d2e74a');
  }
  for (let i = 0; i < 60; i++) {
    const x = rand() * w,
      y = H * (0.58 + rand() * 0.4),
      a = rand() * w * 0.16 + 5;
    if (x < w * 0.7 && x + a > w * 0.3 && y < H * 0.79) continue;
    const co = y < H * 0.78 ? '#302d4150' : '#a84c464f';
    for (let dx = 0; dx < a; dx++) {
      const height = Math.abs(Math.sin((dx / a) * Math.PI)) * (2 + Math.sin(dx * 0.17) + rand() * 0.9);
      rect(x + dx, y - height, 1, height + 1, co);
    }
    rect(x - 5, y + 2, a * 0.85, 1, '#fd956f42');
  }
  disk(xSun, sunY, mini ? 9 : width <= 980 ? 11 : 15, '#fff1b1');
  for (let k = 0; k < 7; k++) rect(xSun + rand() * 72 - 36, sunY + 4 + rand() * 14, rand() * 32 + 6, 1, '#ffb972b0');
  for (let layer = 0; layer < 3; layer++) {
    let y = 0;
    for (let x = 0; x < w; x++) {
      y = y * 0.925 + (rand() - 0.5) * 1.9;
      const a = 1 + Math.sin(x / 36 + layer * 9) * 0.5 + Math.cos(x / 12 + layer * 3) * 0.18;
      const dist = Math.min(x, w - x);
      let rise = Math.max(
        0,
        (12 - layer * 3) * a + y + Math.max(0, 22 - dist * 0.36) * 0.8 - Math.max(0, 32 - Math.abs(x - xSun)) * 0.55,
      );
      if (mini) rise *= 0.52;
      if (rise > 0) rect(x, H - Math.floor(rise), 1, rise, ['#bc6557', '#844751', '#412f3d'][layer]);
    }
  }
  grad(H, h - H, [
    [0, '#e88057'],
    [0.07, '#ab5451'],
    [0.25, '#583747'],
    [0.54, '#26303c'],
    [1, '#191919'],
  ]);
  for (let i = 0; i < 5200; i++) {
    const x = rand() * w,
      d = rand() * (h - H),
      a = rand() * (3 + d * 0.16);
    rect(x, H + d, a, 1, rand() < 0.46 ? '#fc9b6433' : '#1a213750');
  }
  for (let i = 0; i < 290; i++) {
    const d = rand() ** 2 * 78,
      x = xSun + (rand() - 0.5) * (23 + d * 0.7) - 4;
    rect(x, H + d, rand() * 9 + 1, 1, d < 7 ? '#fff1a3' : d < 27 ? '#ffbd6add' : '#ea824670');
  }
  const ink = '#151c24';
  function palm(x: number, y: number, height: number, lean: number, s = 1) {
    const X = x + lean,
      Y = y - height;
    for (let j = 0; j <= height; j++) {
      const t = j / height,
        a = lean * (t * 1.6 - 0.6 * t * t);
      const size = (6 - 3.2 * t) * s;
      rect(x + a - size / 2, y - j, size, 1, ink);
      if (j % 4 == 0) rect(x + a + size / 2 - 1, y - j, 1, 1, '#533035');
    }
    for (let [dx, dy, arch] of [
      [-49, 3, 8],
      [-48, -18, 6],
      [-28, -26, 4],
      [13, -29, 5],
      [40, -23, 6],
      [51, -8, 6],
      [50, 9, 8],
      [31, 24, 8],
      [-31, 18, 9],
      [-12, 29, 5],
      [12, 21, 5],
    ]) {
      dx *= s;
      dy *= s;
      for (let n = 0; n < 52; n++) {
        let t = n / 52;
        let u = X + dx * t,
          v = Y + dy * t - 4 * t * (1 - t) * arch * s;
        rect(u, v, 2, 2, ink);
        if (rand() > 0.24) {
          const length = s * (0.5 + rand() * 0.6) * (Math.sin(t * Math.PI) * 10 + 1);
          line(u, v, u + Math.sign(dx) * length * 0.45, v + length, ink);
        }
      }
    }
  }
  function shore(flip: boolean) {
    for (let dx = 0; dx < w * 0.4; dx++) {
      const y = H + (mini ? 12 : 30) + dx * 0.41 + 4 * Math.sin(dx / 10) + 2 * Math.cos(dx / 7) + rand() * 3;
      const x = flip ? w - 1 - dx : dx;
      rect(x, y, 1, h - y, ink);
      if (rand() > 0.4) line(x, y + 1, x + rand() * 11 - 5, y - rand() * 11, ink);
    }
  }
  shore(false);
  shore(true);
  palm(-7, H + 49, mini ? 102 : 147, mini ? 17 : 37, mini ? 0.49 : 1.08);
  if (!mini) {
    palm(1, H + 46, 87, 56, 0.62);
    if (width > 980) palm(w + 11, H + 55, 112, -22, 0.67);
  }
  for (const [x, y] of [
    [0.8, 0.64],
    [0.82, 0.61],
    [0.835, 0.65],
    [0.185, 0.74],
    [0.203, 0.72],
  ]) {
    const X = w * x,
      Y = H * y;
    line(X - 3, Y, X, Y + 1, ink);
    line(X, Y + 1, X + 3, Y - 1, ink);
  }
}
