import { useEffect, useRef, useState } from 'react';
import { cn } from '@/lib/utils';

type Frame = { f: number };

const scenes = {
  new: { Draw: Pencil, frames: 72, still: 17 },
  working: { Draw: Office, frames: 120, still: 8 },
  team: { Draw: Team, frames: 120, still: 8 },
  idle: { Draw: Cabana, frames: 84, still: 12 },
  links: { Draw: Chain, frames: 86, still: 32 },
  completed: { Draw: Cabinet, frames: 72, still: 21 },
  handoff: { Draw: Exchange, frames: 75, still: 0 },
};

// WebKit drops shifts under one screen pixel, so the grain needs a larger scale there to look the same.
const ROUGHNESS = navigator.vendor.startsWith('Apple') ? 3 : 1.25;

export function Grain({ id, seed }: { id: string; seed: number }) {
  return (
    <filter id={id} x="-5%" y="-10%" width="110%" height="120%" colorInterpolationFilters="sRGB">
      <feTurbulence baseFrequency=".46" numOctaves="3" seed={seed} result="grain" />
      <feDisplacementMap in="SourceGraphic" in2="grain" scale={ROUGHNESS} xChannelSelector="R" yChannelSelector="G" result="rough" />
      <feComposite in="rough" in2="SourceGraphic" operator="arithmetic" k2=".6" k3=".4" />
    </filter>
  );
}

export function useFrame(frames: number, still: number, visible = true) {
  const [frame, setFrame] = useState(still);

  useEffect(() => {
    const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
    let timer: number | undefined;
    function sync() {
      window.clearInterval(timer);
      if (motion.matches) setFrame(still);
      else if (visible && !document.hidden) timer = window.setInterval(() => setFrame((n) => (n + 1) % frames), 100);
    }
    setFrame(0);
    sync();
    motion.addEventListener('change', sync);
    document.addEventListener('visibilitychange', sync);
    return () => {
      window.clearInterval(timer);
      motion.removeEventListener('change', sync);
      document.removeEventListener('visibilitychange', sync);
    };
  }, [frames, still, visible]);

  return frame;
}

export function Sketch({ scene }: { scene: keyof typeof scenes }) {
  const { frames, still } = scenes[scene];
  return <Picture scene={scene} f={useFrame(frames, still)} />;
}

const HANDOFF = scenes.handoff.frames;
const FOLD = 5; // the frames after it, while it folds away

/** Plays once: a robot leaves you a drink and walks off with your laptop. */
export function Handoff({ onEnd }: { onEnd: () => void }) {
  const f = useFrame(HANDOFF + FOLD, 0);
  const over = f === HANDOFF + FOLD - 1;
  useEffect(() => {
    if (over) onEnd();
  }, [over, onEnd]);
  useEffect(() => onEnd, [onEnd]); // leaving the page ends it too
  return (
    <div
      className={cn(
        'grid transition-[grid-template-rows,opacity] duration-300 motion-reduce:hidden',
        f < HANDOFF ? 'grid-rows-[1fr]' : 'grid-rows-[0fr] opacity-0',
      )}
    >
      <div className="overflow-hidden">
        <Picture scene="handoff" f={Math.min(f, HANDOFF - 1)} />
      </div>
    </div>
  );
}

function Picture({ scene, f }: Frame & { scene: keyof typeof scenes }) {
  const { Draw } = scenes[scene];
  const handoff = scene === 'handoff';
  const office = scene === 'working' || scene === 'team';
  const beach = office || scene === 'idle';
  // Redraw the pencil grain every other frame.
  const seed = [8, 13, 4, 13][Math.floor(f / 2) % 4];
  return (
    <svg
      aria-hidden="true"
      data-sketch={scene}
      viewBox={handoff ? '0 -40 430 190' : beach ? '0 -60 430 206' : '0 0 430 138'}
      className={cn('sketch mx-auto mb-4 max-w-full fill-none stroke-current', handoff ? 'w-120' : office ? 'w-115' : 'w-82')}
      strokeWidth={beach || handoff ? 1.13 : 1.08}
      strokeLinejoin="round"
      strokeLinecap="round"
    >
      <defs>
        <Grain id="sketch-pencil" seed={seed} />
        <pattern id="sketch-graphite" width="8" height="8" patternUnits="userSpaceOnUse">
          <rect width="8" height="8" fill="var(--lens)" stroke="none" />
          <path stroke="var(--hatch)" strokeWidth="1" d="M-1 7L6-1M1 9L9 0M5 9L9 5M-1 3L2-1" />
          <path stroke="var(--background)" strokeWidth=".52" opacity=".78" d="M-.5 6L5 1M2 7.5L7 2M6 8L9 6" />
        </pattern>
        <g id="sketch-shell">
          <path fill="var(--background)" d="M-30 37Q-12 33 8 31L29 38 28.8 81Q9 87-12 91L-29.6 77Z" />
          <path d="M-30 37L-13 45Q7 42 29 38" />
          <path opacity=".72" d="M-13 45L-12 91" />
          <path fill="url(#sketch-graphite)" strokeWidth=".72" d="M-12 55Q6 54 28 47.8Q31 47 31 50L31.4 62Q31 64 28 65Q6 71-9 72Q-14 72-14.5 68L-15 58Q-15 55-12 55Z" />
        </g>
        <g id="sketch-boot">
          <path fill="var(--background)" d="M-5-12L5-12.4 5-8Q11-7 11.5-4L12-.2Q4 .4-5.5 0Z" />
        </g>
        <g id="sketch-hand">
          <path fill="var(--background)" d="M-5-1Q-4-6 1-6Q6-6 6-2Q6 2 3 1Q5 5 1 6Q-5 7-5-1Z" />
        </g>
        <clipPath id="sketch-drawerOpening"><path d="M-68 0H0V68L-68 64Z" /></clipPath>
      </defs>
      <g filter="url(#sketch-pencil)">
        <Draw f={f} />
      </g>
    </svg>
  );
}

function pose(x: number, y: number, angle = 0) {
  return `translate(${x} ${y}) rotate(${angle})`;
}

function Robot({ x, y, lean, f }: Frame & { x: number; y: number; lean: number }) {
  return (
    <g transform={`translate(${x} ${y}) rotate(${lean} 0 80)`}>
      <use href="#sketch-shell" />
      <g transform={`rotate(${-lean * 1.6 + Math.sin(f * .45) * 2} 0 35)`}>
        <path fill="var(--background)" d="M-1.5 35L2.5 16l2.7.4L1.4 35Z" />
        <path fill="url(#sketch-graphite)" d="M1 17l1-5q2-1 6 1l-1 5Z" />
      </g>
      <path fill="var(--background)" stroke="none" transform={`translate(${-1.5 - lean * .45} ${.4 + lean * .12})`}
        d="M15 65l8-12 4-1-8 12Z M22 63l5-8 2-.5-4.8 7.6Z" />
    </g>
  );
}

function Arm({ d }: { d: string }) {
  return (
    <>
      <path strokeWidth="5.5" d={d} />
      <path strokeWidth="3.6" stroke="var(--background)" d={d} />
    </>
  );
}

// Ease between poses. Repeating a value holds the pose.
function keys(f: number, points: [number, number][]) {
  for (let i = 1; i < points.length; i++) {
    const [end, b] = points[i];
    if (f > end) continue;
    const [start, a] = points[i - 1];
    const t = Math.max(0, (f - start) / (end - start));
    return a + (b - a) * t * t * (3 - 2 * t);
  }
  return points[points.length - 1][1];
}

const solid = { fill: 'var(--background)' };
const shade = { fill: 'url(#sketch-graphite)', strokeWidth: .85 };
const fine = { strokeWidth: .8, opacity: .8 };

// Seen from the front, typing at a desk on the sand. Two robots make room for an easel.
function Office({ f }: Frame) {
  return <BeachOffice f={f} />;
}

function Team({ f }: Frame) {
  return <BeachOffice f={f} team />;
}

function BeachOffice({ f, team }: Frame & { team?: boolean }) {
  const phase = f * Math.PI / 60;
  const wind = Math.sin(phase * 2) * .7 + Math.sin(phase * 5) * .3;
  const framing = team ? 'translate(14 14) scale(.86)' : undefined;
  return (
    <>
      <path {...fine} transform={framing} d="M28 82l79-1m-66 5h35m-18 5h18m195-10 105 1m-79 4 47 1m-27 4 16-1M42 132l36 1m5-6 43 1m-21 7 37-1m4-5 41 1m6 5 38-1m8-6 32 1m-12 5 63-1m-4-5 29-1" />
      {team && (
        <g transform="translate(104 7) scale(.67)" strokeWidth="1.4">
          <Artist f={f} />
        </g>
      )}
      <g transform={framing}>
        <path {...fine} transform={team ? 'translate(-261 0)' : undefined} d="M300 81a22 22 0 0 1 44 0M322 51v-6m-19 11-5-6m-5 18-7-2m54-10 5-7m5 18 8-2M326 100q17 0 21-3m-37 9h12" />
        <path {...fine} d="M62 122l-4-9 9 8-3-15 7 15 5-7" />
        <path transform={pose(6 * Math.sin(phase), 3 * Math.cos(phase) + (team ? -27 : 0))} d="M300 8q8-3 14 5 2-7 11-8m13 15q7-1 9 4 4-6 9-5" />
        <path {...solid} d="M87 127Q113 42 147-47l4 1Q118 43 91 127Z" />
        <g transform={pose(149, -45, -3.2 + wind * .95)}>
          <path {...solid} d="M-3 2v-6q2-4 6 0v6Z" />
          {/* The seams meet at the top. Each scallop follows the ribs beside it. */}
          {Array.from({ length: 8 }, (_, i) => {
            const x = (i - 4) * 28;
            const y = 29 + Math.abs(x) * .047;
            const end = 29 + Math.abs(x + 28) * .047;
            const flutter = wind * 3 * Math.sin(phase * 7 - i);
            const cloth = i % 2 ? solid : shade;
            return (
              <g key={i}>
                <path {...cloth} d={`M0 0Q${x*.81} 4 ${x} ${y}L${x+28} ${end}Q${(x+28)*.81} 4 0 0Z`} />
                <path {...cloth} d={`M${x} ${y}L${x+28} ${end}v4Q${x+15+flutter} ${end+16+flutter} ${x} ${y+4}Z`} />
              </g>
            );
          })}
        </g>
        <g transform="translate(215 0)">
          <Typist f={f} />
        </g>
      </g>
    </>
  );
}

function Typist({ f }: Frame) {
  const phase = f * Math.PI / 60;
  const reach = keys(f, [[0,0],[47,0],[57,1],[88,1],[98,0]]);
  const sip = keys(f, [[0,0],[58,0],[68,1],[77,1],[87,0]]);
  const typing = keys(f, [[0,1],[17,1],[19,0],[24,0],[25,1],[43,1],[46,0],[98,0],[101,1],[120,1]]);
  const beat = [0, 1, 0, -1][f % 4] * typing;
  const bob = 1.6 * Math.cos(phase * 10) * typing;
  const shift = -4 * reach - 14 * sip;
  const tilt = 1.8 * beat - 3 * reach - 7 * sip;
  const x = -66 + 14 * sip;
  const y = 86 - 6 * sip - 5 * Math.sin(sip * Math.PI);
  const handX = -18 * (1 - reach) + (x + 9) * reach;
  const handY = (74 + 6 * beat) * (1 - reach) + (y - 11) * reach - 10 * Math.sin(reach * Math.PI);
  return (
    <>
      {[-1, 1].map((side) => (
        <g key={side} transform={`scale(${side} 1)`}>
          <path {...solid} d="M28 71L36 125H31L23 73ZM0 80H35V88H0" />
          <path {...solid} d="M6 80l5 29 1 8h5l-1-9-2-28Z" />
          <path {...solid} d="M7 108h12v7q4 1 4 8H6Z" />
          <path {...fine} d="M7 119q8-2 15 0M9 112h8" />
          <path {...solid} d="M69 90l6 40h7l-6-40ZM53 98l19 18 1-6-13-12Z" />
        </g>
      ))}
      <path {...solid} d="M-90 92l8-15H82l8 15v6H-90ZM-90 92Q-8 93 90 92" />
      <path {...fine} d="M-82 95h21m99 0h13m11 0h21M-78 86h25m107 1h20M-85 131l23 1m26-6h19m22 1h29m26 5 23-1" />
      <Arm d={`M${shift-24} ${57+bob}L${-45-5*reach} ${65+6*beat+7*reach} ${handX} ${handY}`} />
      <Arm d={`M${shift+24} ${57+bob}L${46-7*sip} ${65-6*beat} 18 ${74-6*beat}`} />
      <g transform={pose(shift, bob + 3 * sip, tilt)}>
        <path {...solid} d="M-30 21L-24 16Q0 15 24 16L30 21V69H-30ZM-30 21Q0 20 30 21" />
        <path {...shade} d="M-24 30Q0 29 24 30Q28 30 28 34V43Q28 47 24 47H-24Q-28 47-28 43V34Q-28 30-24 30Z" />
        <path {...solid} stroke="none" transform={pose(2 * Math.sin(phase * 3) - 4 * reach, 0)} d="M9 45l9-13h4l-9 13ZM17 45l8-11v4l-5 7Z" />
        <g transform={`rotate(${-tilt * .65 + 2 * Math.sin(phase * 8)} 0 18)`}>
          <path {...solid} d="M-1.6 18L-2 4H2L1.6 18Z" />
          <path {...shade} d="M-3 5v-5q3-2 6 0v5Z" />
        </g>
      </g>
      <g transform={`${pose(x, y, 11 * sip)} scale(.79)`}>
        <IcedDrink />
      </g>
      <use href="#sketch-hand" transform={pose(handX, handY, 160)} />
      {f >= 68 && f <= 77 && <path transform={pose(x, y + f % 4)} d="M-2-17l1-1m3-3 1-1m-5-3 .5-1" />}
      {/* The back of the lid hides the hands and keys. */}
      <path {...solid} d="M-36 87l-2-33q0-3 3-3H35q3 0 3 3l-2 33ZM-39 87H39l-2 3H-37Z" />
      <path {...shade} d="M-9 65h18v12H-9ZM0 65v-4M-7 69H7v4H-7Z" />
      <path {...fine} d="M-35 54h70m-67 22 4 6m-3-10 3 4M26 58l4 7m0-6 2 3" />
      {[-1, 1].map((side) => (
        (side < 0 ? [9, 10, 33, 34, 105, 106] : [15, 16, 39, 40, 115, 116]).includes(f) &&
          <path key={side} transform={`scale(${side} 1)`} d="M40 49l5-7m0 12 8-4m-18-4 1-6" />
      ))}
    </>
  );
}

const IcedDrink = () => (
  <>
    <path {...solid} d="M-13-30Q0-33 13-30L8-1Q0 2-8-1Z" />
    <path {...shade} d="M-11-23Q0-20 11-23L8-5Q0-2-8-5Z" />
    <path {...solid} d="M-13-30Q0-27 13-30M4-18l5-22 10-5m-13 27 5-21 9-4" />
    <path {...solid} d="M-7-25l6-1 1 6-6 1Zm8 3 6 2-2 6-6-2Z" />
    <circle {...solid} cx="-11" cy="-30" r="7" />
    <path {...fine} d="M-17-30h12m-6-6v12m-4-11 8 10m0-10-8 10" />
    <path {...solid} d="M-1-27l-8-20M-25-35q3-11 15-13Q1-51 9-44q-5-2-8 3-6-1-9 3-6-1-9 2-6-2-8 1Z" />
    <path {...fine} d="M-17-36l7-12 2 10m-2-10 11 7m-11-7-1-3" />
  </>
);

function Exchange({ f }: Frame) {
  const leaving = f >= 49;
  const dir = leaving ? 1 : -1;
  const step = leaving ? f - 49 : Math.min(12, Math.max(0, f - 3));
  const beat = Math.floor(step / 3);
  const phase = step % 3;
  // A planted foot stays where it is until the other one takes the weight.
  const feet = [0, 1].map((i) =>
    (leaving ? 248 : 328) + dir * (leaving ? 22 : 20) * (2 * Math.floor((beat + 1 - i) / 2) + (beat % 2 === i ? [0, .51, 1.49][phase] : 0)));
  const x = (feet[0] + feet[1]) / 2;
  const bend = keys(f, [[0,0],[15,0],[22,1],[26,1],[31,0],[36,.45],[40,0],[43,.65],[46,0]]);
  const bob = [0, -2, 1][phase];
  const dip = bob + 6 * bend;

  const setDown = keys(f, [[0,0],[30,0],[37,1]]);
  const glassX = (x - 61) * (1 - setDown) + 190 * setDown;
  const glassY = (34 + bob * .45) * (1 - setDown) + 78 * setDown;
  const release = keys(f, [[0,0],[38,0],[46,1]]);
  const wristX = (glassX + 10) * (1 - release) + (x + dir * 22) * release;
  const wristY = (glassY - 11) * (1 - release) + (84 + dip) * release;

  const close = keys(f, [[0,0],[20,0],[25,1]]);
  const take = keys(f, [[0,0],[26,0],[33,1]]);
  const carry = keys(f, [[0,-5],[46,-5],[51,24]]);
  const laptopX = 190 + (x + carry - 190) * take;
  const laptopY = 79 + (9 + dip) * take - 14 * Math.sin(take * Math.PI);
  const reach = keys(f, [[0,0],[13,0],[20,1]]);
  const gripX = (x + 12 + 10 * Math.sin(step * .8)) * (1 - reach) + (laptopX + 22) * reach;
  const gripY = (93 + dip) * (1 - reach) + (laptopY - 6 - 34 * (1 - close)) * reach;
  return (
    // The view settles on the chair and the drink.
    <g transform={pose(keys(f, [[0,0],[51,0],[72,87]]), 0)}>
      <path {...fine} d="M12 130l58 1m-30 3 41-1m18-5 43 1m12 1 61-1m-34 5h14m34-4 34-1m12 4h20M15 51h42m-22 5 27-1m10-5 72 1m-58 6 23-1m-17 5 9-1m124-9 83-1m-45 5 58-1m-32 6 13-1" />
      <path d="M75 50a19 19 0 0 1 38 0M94 23v-6m-14 9-4-6m-5 14-7-4m46-5 4-6m4 16 6-4M123 6q7-1 10 5 3-7 11-7m-35-7q4 0 6 4 2-4 7-5" />
      <g transform="translate(67 31) scale(.74)">
        <path {...solid} d="M-48 111v18h6v-18M73 111v18h6v-18m16-7v16h6v-16M-57 111l8-31 4 4-7 27ZM-57 110H89l23-11v5l-23 12H-57ZM89 110v6" />
        <path {...solid} d="M-76 52l25-12 49 53 111 1q5 0 4 6l-24 11-115-1-51-52Z" />
        <path d="M-76 52l51 52 112 1 23-11M-25 104v6M87 105q4 2 2 6M-25 104l23-11" />
        <path {...solid} d="M-76 52l28-14q7-2 14 7l10 12-30 14-13-13q-3-5-9-6Z" />
        <path {...shade} d="M-69 54l27-13 5 4-28 14ZM-60 64l28-14 4 4-28 14Z" />
        <path {...fine} d="M-54 71l-5 6m10-8-4 6m10-9-4 6m10-9-4 6m10-9-4 6m10-9-4 6M-55 98l5 1m-6 5h5M4 99h40m-22-3h19" />
      </g>
      <g transform="translate(190 81)">
        <path {...solid} d="M-33 0l-5 45h5l6-45M29 0l5 45h5L35 0M-32 32l63-2 1 4-65 2Z" />
        <path {...solid} d="M-41 0l11-10h67l9 9-4 6h-83ZM-41 0l83-1 4-1M42-1v6" />
        <path {...fine} d="M-35 3h19m47 0 7-1m-68 36 3-3m59 2 2 3" />
      </g>
      {feet.map((foot, i) => {
        const raise = beat % 2 === i ? [0, 10, 7][phase] : 0;
        const offset = (i ? 1 : -1) * dir * 10;
        const heel = foot + offset;
        const y = 128 - i * 2 - raise;
        return (
          <g key={i}>
            <Arm d={`M${x+offset} ${84+dip}L${(x+foot)/2+offset+dir*(raise+dip)} ${104-raise*.55} ${heel} ${y-7}`} />
            <use href="#sketch-boot" transform={`translate(${heel} ${y}) scale(${dir} 1) rotate(${raise * 1.5})`} />
          </g>
        );
      })}
      <Arm d={`M${x+dir*21} ${70+dip}L${x+dir*34} ${68+dip} ${wristX} ${wristY}`} />
      <g transform={`translate(${x} ${dip + 3}) scale(${dir} 1)`}>
        <Robot x={0} y={0} lean={4 + 9 * bend + Math.sin(step * .4) * 2} f={f} />
      </g>
      <g transform={pose(glassX, glassY)}>
        <IcedDrink />
      </g>
      <use href="#sketch-hand" transform={pose(wristX, wristY, 170)} />
      {((f >= 38 && f <= 42) || (f >= 67 && f <= 71)) && (
        <path d="M165 44q6 0 7-9 1 9 7 9-6 1-7 9-1-8-7-9ZM209 14v9m-4-5h8m1 11 6-4" />
      )}
      <g transform={pose(laptopX, laptopY)}>
        <path {...solid} d="M-33-3l9-10h53l5 10-2 3h-63ZM-33-3h67M-5-3l1 2h8l1-2" />
        {close < .98 ? (
          <>
            <path {...fine} d="M-23-10h46m-49 3h50m-41-4-4 5m10-5-2 5m11-5-1 5m10-5v5m9-5 1 5" />
            <g transform={`translate(0 -4) matrix(1 0 ${-.08 * close} ${1 - .986 * close} 0 0)`}>
              <path {...solid} d="M-33 0l-3-35q-.4-3 3-3h55q2 0 3 3l7 35ZM-33 0l2 2h65l-2-2M-33-36h55l8 34h-61Z" />
              <path {...shade} d="M-9-26l19 1 1 14-19 1ZM0-26l-1-4M-7-21H9v5H-7Z" />
              <path {...fine} d="M16-32l3 7m1-5 2 6m-49 17h9" />
            </g>
          </>
        ) : (
          <>
            <path {...solid} d="M-33-4l9-10h53l5 10Z" />
            <path {...fine} d="M-4-10h10l1 3H-5ZM-22-10l-4 4m9-5-4 5" />
          </>
        )}
      </g>
      <Arm d={`M${x-dir*16} ${73+dip}L${(x+gripX)/2-dir*8} ${92+dip-17*(1-close)*reach} ${gripX} ${gripY}`} />
      <use href="#sketch-hand" transform={pose(gripX, gripY, 55)} />
      {(f === 25 || f === 26) && <path d="M148 66l-8-7m12 3-2-9m-5 19-11-2" />}
      {leaving && phase === 2 && (
        <path {...fine} transform={pose(x, 0)} d="M-35 123l-11-3m14-1-6-6m-1 14-14-1" />
      )}
    </g>
  );
}

// The artist's drawing, a line at a time: the frames it is drawn in, then its path.
const LINES: [number, number, string][] = [
  [0, 20, 'M281 66C295 60 304 71 323 64'],
  [26, 48, 'M314 60C311 47 294 47 291 60'],
  [54, 60, 'M289 52l-5-4'],
  [68, 74, 'M302 45v-7'],
  [82, 91, 'M315 51l5-5'],
];

type Line = { start: number; end: number; d: string; length: number; at: (f: number) => { x: number; y: number; drawn: number } };
let measured: Line[] | undefined;

/** The lines, with where the tip of the pencil is on each of them. */
function drawing() {
  measured ??= LINES.map(([start, end, d]) => {
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    path.setAttribute('d', d);
    const length = path.getTotalLength();
    return {
      start, end, d, length,
      at(f) {
        const drawn = length * keys(f, [[start,0],[end,1]]);
        const { x, y } = path.getPointAtLength(drawn);
        return { x, y, drawn };
      },
    };
  });
  return measured;
}

function pencilTip(f: number, lines: Line[]) {
  for (const [i, line] of lines.entries()) {
    if (f > line.end) continue;
    const to = line.at(f);
    if (f >= line.start) return to;
    // Lift the pencil over to the next line.
    const from = lines[i - 1].at(f);
    const t = keys(f, [[line.start - 3,0],[line.start,1]]);
    return { x: from.x + (to.x - from.x) * t, y: from.y + (to.y - from.y) * t - 4 * Math.sin(t * Math.PI) };
  }
  return {
    x: keys(f, [[91,320],[99,326],[110,326],[120,281]]),
    y: keys(f, [[91,46],[99,57],[110,57],[120,66]]),
  };
}

function Artist({ f: frame }: Frame) {
  const f = (frame + 74) % 120;
  const lines = drawing();
  const turn = keys(f, [[0,0],[103,0],[118,1]]);
  const look = keys(f, [[0,0],[28,1],[49,0],[72,1],[91,.5],[100,-1],[112,-1],[119,0]]);
  // Lift the pencil, study the drawing and let the sheet curl over the binding.
  const pause = keys(f, [[0,0],[91,0],[99,1],[110,1],[120,0]]);
  const { x, y } = pencilTip(f, lines);
  const angle = 15 + 46 * pause + 5 * Math.sin(f * Math.PI / 12);
  const rad = angle * Math.PI / 180;
  const wristX = x + 32 * Math.cos(rad);
  const wristY = y + 32 * Math.sin(rad);
  const edge = 87 - 70 * turn;
  return (
    <>
      <path {...fine} d="M266 131l18-1m-8 5 18-1m13-4 35-1m1 5 38 1m-4-6 19-1" />
      <path {...solid} d="M294 12h6l4 104h-6ZM287 78l-19 50h6l20-50M308 77l18 52h6l-18-52M276 109h47v5h-47Z" />
      <path {...solid} d="M263 26l69-3 3 64-70 2ZM260 89l79-2v5l-79 2Z" />
      <path {...solid} d="M267 27l63-2 2 60-62 2Z" />
      {turn < .91 && (
        <g strokeWidth="1.7">
          {lines.map((line) => f > line.start && (
            <path key={line.start} d={line.d} strokeDasharray={line.length} strokeDashoffset={line.length - line.at(f).drawn} />
          ))}
        </g>
      )}
      {turn > 0 && turn < 1 && (
        <path {...solid} d={`M269 87L268 ${edge}Q299 ${edge-12*Math.sin(turn*Math.PI)} 332 ${edge-2}L332 85Z`} />
      )}
      {[274, 284, 294, 304, 314, 324].map((ring) => <path key={ring} d={`M${ring} 29q-4-10 0-9 2 0 2 5`} />)}
      <g transform="translate(368 18) scale(-.83 .83)">
        {[-1, 1].map((side) => (
          <g key={side}>
            <Arm d={`M${side*11} 82L${side*13} 105 ${side*14} 122`} />
            <use href="#sketch-boot" transform={pose(side * 14, 131)} />
          </g>
        ))}
        <Robot x={0} y={1 + look * 2} lean={7 + 4 * look - 10 * pause} f={f * Math.PI / 9} />
      </g>
      <Arm d="M352 78L343 95 334 88" />
      <Arm d={`M358 80L${(wristX+363)/2} ${86+(wristY-69)*.45} ${wristX} ${wristY}`} />
      <g transform={pose(x, y, angle)}>
        <path {...solid} d="M0 0l9-3h37q3 3 0 6H9ZM9-3v6m30-6v6m3-6v6" />
        <path {...fine} d="M0 0l4-1v2ZM10 0h28" />
        <use href="#sketch-hand" transform={pose(32, 0, 110)} />
      </g>
      <use href="#sketch-hand" transform={pose(334, 88, 20)} />
    </>
  );
}

function Pencil({ f }: Frame) {
  const swing = Math.sin(2 * Math.PI * f / 24);
  const nod = keys(f, [[0,0],[13,0],[18,1],[30,1],[36,0],[54,0],[60,-.45],[68,0]]);
  const tap = keys(f, [[0,0],[12,0],[16,8],[19,0],[22,5],[24,0]]);
  const tilt = 11 + nod * 5 + 1.5 * swing;
  const rad = tilt * Math.PI / 180;
  const x = 49 + 55 * Math.sin(rad);
  const y = 129 - tap - 55 * Math.cos(rad);
  return (
    <g transform="translate(196 0)">
      <path fill="var(--background)" d="M-6 85l-2 37h5l2-37M16 84l9 40h5l-7-41" />
      <path fill="var(--background)" d="M-20 108l43-5 3 3-45 6Z" />
      <path fill="var(--background)" d="M-21 83l-9 47h5l10-45M12 86l4 45h5l-3-46" />
      <path fill="var(--background)" d="M-29 80C-27 70 26 70 30 80v5c-5 10-56 10-59 0Z" />
      <path d="M-29 80c4 9 55 9 59 0" />
      <Arm d={`M22 68L37 ${82-tap*.6} ${x} ${y}`} />
      {[pose(17, 80, -16 + 15 * swing), pose(-7, 85, -8 - 15 * swing)].map((knee, i) => (
        <g key={i} transform={knee}>
          <path fill="var(--background)" d="M-2-5L-1.8 24H2L2-5Z" />
          <use href="#sketch-boot" y="31" />
        </g>
      ))}
      <Robot x={0} y={-5} lean={1 + nod * 5} f={f} />
      <Arm d="M-19 69L-26 76-20 85" />
      <use href="#sketch-hand" transform={pose(-20, 85, 65)} />
      <g transform={pose(49, 129 - tap, tilt)}>
        <path fill="var(--background)" d="M0 0L-6-17V-108Q0-111 6-108V-17ZM-6-17l4-2 4 2 4-1M-2-19V-94M-6-94H6M-6-99H6" />
        <path fill="url(#sketch-graphite)" d="M-2-6h4L0 0Z" />
        <path strokeWidth=".7" opacity=".7" d="M-5-96H5M3-20V-91M-4-103l3-4m0 4 3-4" />
      </g>
      <use href="#sketch-hand" transform={pose(x, y, tilt)} />
      {[19, 20, 24, 25].includes(f) && <path d="M40 128l-6-2m25-2 6-5m-4 10 8-1" />}
    </g>
  );
}

function Cabana({ f }: Frame) {
  const gust = keys(f, [[0,0],[7,0],[17,1],[24,-.28],[31,.45],[40,0],[55,0],[63,.65],[70,-.16],[78,0]]);
  const nod = keys(f, [[0,0],[12,0],[19,1],[24,1],[35,0],[62,0],[70,-.3],[80,0]]);
  return (
    <g transform="translate(215 0)">
      <path {...fine} d="M-162 132l34-2m-13 5 51-1m203-7 49 1m-48 7 28-2m-252-14h29m171 1h29" />
      <path {...solid} d="M-106-5v123h5V-5M104-5v124h6V-5M-131-4v133h6V-4M126-4v134h6V-4" />
      {[-1, 1].map((side) => {
        const x = side * gust * 14;
        return (
          <g key={side} transform={`scale(${side} 1)`}>
            <path {...solid} d="M75-12Q79 18 118 63L137 63Q144 26 143-12Z" />
            <path {...fine} d="M88-6Q96 27 119 56M105-8Q107 29 122 54M127-6Q132 37 130 54M95 25l7 12M135 29l-1 15" />
            <path {...solid} d={`M118 61Q116 91 ${99+x} 123Q${105+x} 119 ${114+x} 124T${148+x} 123Q141 99 136 62Z`} />
            <path {...fine} d={`M122 66Q122 98 ${113+x} 119M130 67Q133 95 ${135+x} 119M127 76l${x*.3-2} 32`} />
            <path {...shade} d="M117 57l21 2-1 7-20-3ZM136 64q5 4 6 15l-3 3-3-3q3-5-2-13" />
          </g>
        );
      })}
      <path {...solid} d="M-147-13L-106-45Q-5-48 106-45L147-13Z" />
      {/* The striped canvas slopes to the front rail. Each scallop moves on its own. */}
      {Array.from({ length: 11 }, (_, i) => {
        const a = -106 + 212 * i / 11, b = a + 212 / 11;
        const c = -147 + 294 * i / 11, d = c + 294 / 11;
        const y = -45 - 1.5 * (1 - a * a / 11236), z = -45 - 1.5 * (1 - b * b / 11236);
        const lift = gust * 4 * Math.sin(f * .5 - i);
        const cloth = i % 2 ? solid : shade;
        return (
          <g key={i}>
            <path {...cloth} d={`M${a} ${y}L${b} ${z} ${d} -13H${c}Z`} />
            <path {...cloth} d={`M${c}-13H${d}v8q-12 ${15+lift} ${c-d} 0Z`} />
          </g>
        );
      })}
      <g transform="translate(-9 0)">
        <path {...fine} d="M-60 131l22-1m13 2 10-1m71 0 31-1m14-8 15 1" />
        <path {...solid} d="M-48 111v18h6v-18M73 111v18h6v-18m16-7v16h6v-16" />
        <path {...solid} d="M-57 111l8-31 4 4-7 27ZM-57 110H89l23-11v5l-23 12H-57ZM89 110v6" />
        <path {...solid} d="M-76 52l25-12 49 53 111 1q5 0 4 6l-24 11-115-1-51-52Z" />
        <path d="M-76 52l51 52 112 1 23-11M-25 104v6M87 105q4 2 2 6M-25 104l23-11" />
        <path {...fine} d="M-69 59l25-11m-21 15 24-11M-53 91l6 1M-54 98l5 1M-56 105l5 1" />
        <circle cx="-25" cy="113" r="1.4" />
        <path {...solid} d="M3 85L34 89 70 89 70 93 34 93 3 89ZM-10 91L22 96 54 96 54 100 21 100-10 95Z" />
        <use href="#sketch-boot" transform={pose(77, 91, -78)} />
        <use href="#sketch-boot" transform={pose(60, 98, -77)} />
        <Arm d="M15 80L31 91 49 80" />
        <Robot x={-7} y={5} lean={-9 - 4 * nod} f={f} />
        <Arm d="M-14 79L-4 90 15 87" />
        <g transform={pose(33, 79, -12)}>
          <path {...solid} d="M-19-12Q-9-14 0-8Q8-15 19-13L17 12H-16Z" />
          <path {...solid} d="M-20-10L-1-6 20-11 18 12 0 17-17 12ZM-1-6L0 17M2-6L3 16" />
          <path {...fine} d="M-15-5l9 2M-14-2l6 1M11-4l1.4 4 4 1-4 2-1 4-2-4-3-1 3-2Z" />
          <path {...solid} d="M-6 14l-1 8 2-2 2 2v-7" />
          <use href="#sketch-hand" transform={pose(-18, 5)} />
          <use href="#sketch-hand" transform={pose(19, 5, 180)} />
        </g>
      </g>
    </g>
  );
}

function Cabinet({ f }: Frame) {
  const open = keys(f, [[0,0],[4,0],[13,1.04],[16,1],[39,1],[49,0],[50,.035],[53,0]]);
  const x = -36 * open;
  const y = 17 * open;
  const drop = keys(f, [[0,0],[17,0],[24,.45],[28,1],[30,.87],[34,1]]);
  const angle = keys(f, [[0,-9],[19,-9],[24,4],[28,0],[30,-2],[34,0]]);
  return (
    <g transform="translate(214 0)">
      <path fill="var(--background)" d="M-29 44L4 29 65 34 65 100 32 117-29 111Z M-29 44L32 50 65 34M32 50V117" />
      <path d="M-26 79L29 84V113L-26 108Z M-27 47L29 52V80L-27 75Z" />
      <path strokeWidth=".7" opacity=".7" d="M-5 93l13 1v4l-13-1Z M-5 94l13 1M38 106l9-10m-5 11 6-7" />
      <path fill="var(--background)" d={`M-27 47L${x-27} ${y+47}L${x+29} ${y+52}L29 52Z`} />
      <path fill="var(--background)" d={`M29 52L${x+29} ${y+52}v28L29 80Z`} />
      {f > 13 && f <= 33 && (
        <g clipPath="url(#sketch-drawerOpening)" opacity={Math.min(1, (f - 13) / 3)}>
          <g transform={pose(x - 20, 13 + 56 * drop, angle)}>
            <path fill="var(--background)" d="M0 1V-4L17-3 21 2 47 4V34L0 30Z" />
            <path fill="var(--background)" d="M3 5L44 7V23L3 20Z M5 1L39 3V16L5 14Z" />
            <path fill="var(--background)" d="M-1 5L48 9 47 34 0 30Z" />
            <path d="M18 17l4 5 9-9" />
          </g>
        </g>
      )}
      <g transform={pose(x, y)}>
        <path fill="var(--background)" d="M-27 47L29 52V80L-27 75Z" />
        <path d="M-5 59l13 1v4l-13-1ZM-5 60l13 1" />
      </g>
      {f >= 49 && f <= 51 && <path d="M-35 51l-8-4m7 11-11 1m12 7-7 5" />}
    </g>
  );
}

function Chain({ f }: Frame) {
  const close = keys(f, [[0,0],[4,0],[15,1],[66,1],[78,0]]);
  const rebound = keys(f, [[0,0],[13,0],[15,1],[18,-.5],[21,.22],[24,0],[65,0],[68,.45],[72,0]]);
  const turn = keys(f, [[0,0],[5,0],[16,1.08],[22,.97],[26,1],[68,1],[80,0]]);
  const distance = 62 - 35 * close - 3 * rebound;
  const contour = 'M-18-16Q0-16.5 18-16C39-16 40 16 18 16L-18 16C-40 16-39-16-18-16Z';
  return (
    <g transform={pose(215, 69, -6 - 28 * turn)}>
      <defs>
        <g id="chain-link">
          <path d={contour} strokeWidth="9.6" />
          <path d={contour} strokeWidth="7.6" stroke="var(--background)" />
          <path strokeWidth=".7" opacity=".7" d="M-30-5q3-8 12-8h12M-18 13h9M20-13q7 1 10 7M24 13l-3 5m-1-4-3 5m-1-5-2 4" />
        </g>
        <clipPath id="chain-crossing"><rect x="-60" y="-45" width="100" height="45" /></clipPath>
      </defs>
      <g id="chain-first" transform={`${pose(-distance, 0, -36 * (1 - close))} scale(1 ${.77 + .23 * close})`}>
        <use href="#chain-link" />
      </g>
      <use href="#chain-link" transform={`${pose(distance, 0, 180 + 45 * (1 - close))} scale(1 ${1 - .22 * close})`} />
      {/* The upper strand passes in front, the lower one behind. */}
      <g clipPath="url(#chain-crossing)"><use href="#chain-first" /></g>
      {f >= 15 && f <= 17 && <path d="M-7-27l-3-7m10 6v-11m7 12 4-8M-6 27l-4 7m10-6v10m7-11 4 7" />}
    </g>
  );
}

const sidebarDrawings = { active: Ledge, waiting: Belt, backlog: Notepad };

export function SidebarSketch({ tab }: { tab: keyof typeof sidebarDrawings }) {
  const ref = useRef<SVGSVGElement>(null);
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    const observer = new IntersectionObserver(([entry]) => setVisible(entry.isIntersecting));
    observer.observe(ref.current!);
    return () => observer.disconnect();
  }, []);
  const frame = useFrame(120, 8, visible);
  const f = tab === 'backlog' && frame > 28 && frame < 103 ? 28 : frame;
  const Draw = sidebarDrawings[tab];
  return (
    <svg ref={ref} data-sidebar-sketch={tab} aria-hidden="true" viewBox="0 0 72 64"
      className="sketch mx-auto mb-2.5 h-12 fill-none stroke-current rail:hidden"
      strokeWidth="1.25" strokeLinecap="round" strokeLinejoin="round">
      <defs><Grain id="sidebar-pencil" seed={[8,13,4,13][Math.floor(f / 2) % 4]} /></defs>
      <g filter="url(#sidebar-pencil)"><Draw f={f} /></g>
    </svg>
  );
}

function Ledge({ f }: Frame) {
  // Turn the box around its middle. x runs along its face, z towards the viewer.
  const turn = keys(f, [[0,.4],[26,.4],[33,-.5],[56,-.5],[64,.6],[90,.6],[98,.4]]);
  const sin = Math.sin(turn), cos = Math.cos(turn);
  const at = (x: number, y: number, z: number) =>
    `${(36 + x * cos + z * sin).toFixed(2)} ${(y + .28 * (z * cos - x * sin)).toFixed(2)}`;
  const face = (...points: [number, number, number][]) => `M${points.map((p) => at(...p)).join('L')}Z`;
  const side = turn > 0 ? -12 : 12;
  const swing = Math.sin(f * Math.PI / 12);
  return (
    <g fill="var(--sidebar)">
      <path d="M9 40H63L66 44H6ZM6 44H66V48H6Z" />
      {[pose(30, 47, 13 * swing), pose(40, 47, -13 * swing)].map((knee, i) => (
        <path key={i} transform={knee} d="M-1.5-3V9H1.5V-3M-3 8H2.5V11Q7 11.5 7 15H-3Z" />
      ))}
      <g transform={pose(36, 18, -turn * 14 + 2 * swing)}>
        <path d="M0 0V-9" />
        <rect x="-2.2" y="-13" width="4.4" height="4.4" rx="1" fill="var(--hatch)" />
      </g>
      <path d={face([side,18,-8], [side,18,8], [side,40,8], [side,40,-8])} />
      <path d={face([-12,18,8], [12,18,8], [12,40,8], [-12,40,8])} />
      <path d={face([-12,18,-8], [12,18,-8], [12,18,8], [-12,18,8])} />
      <path fill="var(--hatch)" d={face([-11,23,9.5], [11,23,9.5], [11,31,9.5], [-11,31,9.5])} />
      <path stroke="var(--sidebar)" d={`M${at(5,29,9.5)}L${at(8,25,9.5)}`} />
      <circle cx="19" cy="40" r="2.8" />
      <circle cx="53" cy="40" r="2.8" />
    </g>
  );
}

function Belt({ f }: Frame) {
  // Everything moves left, from Backlog towards Active, 1 a frame. Boxes repeat every 60, so the loop has no seam.
  const x = (120 - f) % 120;
  return (
    <>
      <linearGradient id="belt-fade">
        <stop offset="0" stopColor="#fff" stopOpacity="0" />
        <stop offset=".18" stopColor="#fff" />
        <stop offset=".82" stopColor="#fff" />
        <stop offset="1" stopColor="#fff" stopOpacity="0" />
      </linearGradient>
      <mask id="belt-ends" maskUnits="userSpaceOnUse" x="0" y="0" width="72" height="64">
        <rect width="72" height="64" fill="url(#belt-fade)" stroke="none" />
      </mask>
      <g mask="url(#belt-ends)" fill="var(--sidebar)">
        <path d="M-4 22H76V53H-4ZM-4 53H76V56H-4Z" />
        {[-29,1,31,61].map((start) => (
          <path key={start} strokeWidth=".7" opacity=".7" transform={pose(x % 30 + start, 0)} d="M0 53L8 22" />
        ))}
        {[0,1,2,3].map((i) => (
          <g key={i} transform={pose((x + i * 30) % 60 + Math.floor(i / 2) * 60 - 20, 46)}>
            <path d={i % 2 ? 'M0 0V-7l3-8h11v7L11 0ZM0-7H11V0M11-7l3-8' : 'M0 0V-11l4-10h15v11L15 0ZM0-11H15V0M15-11l4-10'} />
            {/* Speed lines keep the still frame from looking stopped. */}
            <path className="hidden motion-reduce:block" d={i % 2 ? 'M16-2h5M17-6h7' : 'M20-2h5M21-6h7'} />
          </g>
        ))}
      </g>
    </>
  );
}

function Notepad({ f }: Frame) {
  const t = keys(f, [[0,0],[4,0],[11,.5],[18,1],[112,1],[118,0]]);
  const curl = Math.sin(t * Math.PI);
  const edge = 34 - 46 * t;
  const right = edge - 8 * curl;
  return (
    <g transform={pose(36, 19, -7)}>
      <path d="M-18 0H18V38H-18ZM-18 35H15V0" />
      <path fill="var(--sidebar)" d="M-18 0H17V35H-18Z" />
      {t < 1 && <path fill="var(--sidebar)" d={`M-18 0H17Q${22+curl*3} ${right*.54} ${17+4*curl} ${right}Q0 ${edge+5*curl} -18 ${edge+6*curl}Z`} />}
      {t < .5 && <path transform={`scale(1 ${1-1.7*t})`} strokeWidth=".7" opacity=".7" d="M-11 10H9M-11 16H6M-11 22H2" />}
      {[-12,-4,4,12].map(x => <path key={x} d={`M${x} 4q-3-10 1-9q3 0 2 7`} />)}
    </g>
  );
}
