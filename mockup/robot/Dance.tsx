import React, { useEffect, useEffectEvent, useState } from "react"

export const dances = [
  "the-robot", "disco", "the-carlton", "moonwalk", "the-floss",
  "running-man", "headbang", "raise-the-roof", "shuffle", "c-walk",
  "toe-stand", "anti-gravity-lean", "spin", "side-glide",
] as const
export type DanceName = typeof dances[number]

// Elbow and fist offsets from the shoulder, positive x points outwards.
const arms = {
  scratch: [1, 1, 1, 3],
  slide: [1, 1, 0, 3],
  lowered: [3, 1, 6, 1],
  halfway: [3, 1, 6, 0],
  bent: [3, 1, 5, -1],
  lifted: [3, 1, 5, -2],
  drop: [0, 1, 0, 2],
  out: [1, 0, 3, 0],
  up: [2, 0, 2, -2],
  down: [1, 0, 1, 2],
  point: [2, -1, 3, -3],
  low: [1, 1, 3, 2],
  across: [-1, 1, -3, 2],
  tuck: [0, 1, -2, 1],
  pump: [1, 1, 2, -1],
  reach: [1, -2, 2, -6],
  swing: [1, 1, 2, 2],
} as const
type Arm = keyof typeof arms
type Pose = {
  curl?: Arm
  arms?: [Arm, Arm]
  travel?: number
  hip?: number
  lean?: number
  dip?: number
  jump?: number
  tiptoe?: boolean
  tilt?: number
  facing?: "left" | "back" | "right"
  // Foot offsets from the resting stance, positive y lifts the foot.
  feet?: [number, number, number, number]
  toes?: [-1 | 1, -1 | 1]
  behind?: boolean
}

type Move = DanceName | "dj" | "bicep-curls"
const moves: Record<Move, { ms: number, visor: number, frames: Pose[] }> = {
  dj: { ms: 180, visor: 5, frames: [
    { arms: ["scratch", "scratch"] },
    { arms: ["scratch", "slide"], dip: 1 },
    { arms: ["scratch", "slide"] },
    { arms: ["scratch", "scratch"], dip: 1 },
  ] },
  "bicep-curls": { ms: 155, visor: 3, frames: [
    { curl: "lifted" }, { curl: "lifted" }, { curl: "bent" }, { curl: "halfway" },
    { curl: "lowered" }, { curl: "lowered" }, { curl: "halfway" }, { curl: "bent" },
  ] },
  "the-robot": { ms: 150, visor: 3, frames: [
    { arms: ["up", "down"], lean: -1 },
    { arms: ["up", "down"], lean: -1 },
    { arms: ["out", "down"], hip: -1, feet: [-1, 0, 0, 0] },
    { arms: ["out", "out"], dip: 1 },
  ] },
  disco: { ms: 125, visor: 4, frames: [
    { arms: ["point", "tuck"], hip: 1, lean: -1 },
    { arms: ["point", "tuck"], hip: 1, lean: -1, feet: [1, 1, 0, 0] },
    { arms: ["out", "tuck"], dip: 1 },
    { arms: ["across", "low"], hip: -1, dip: 1 },
  ] },
  "the-carlton": { ms: 135, visor: 5, frames: [
    { arms: ["low", "across"], travel: -1, lean: 1, feet: [0, 0, -2, 1] },
    { arms: ["out", "tuck"], travel: -1, lean: 1, feet: [0, 0, -2, 0] },
    { arms: ["swing", "across"], travel: -1, dip: 1, feet: [0, 0, 1, 1] },
    { arms: ["drop", "drop"], dip: 1, feet: [-1, 0, 1, 0] },
  ] },
  moonwalk: { ms: 115, visor: 3, frames: [
    { travel: 3, lean: 1, feet: [1, 1, 0, 0] },
    { travel: 2, lean: 1, feet: [2, 1, -1, 0] },
    { travel: 1, lean: 1, feet: [3, 0, -2, 0] },
    { lean: 1, feet: [2, 0, -1, 1] },
    { travel: -1, lean: 1, feet: [1, 0, 0, 1] },
    { travel: -2, lean: 1, feet: [0, 0, 1, 1] },
    { travel: -3, dip: 1 },
  ] },
  "the-floss": { ms: 105, visor: 2, frames: [
    { arms: ["low", "across"], hip: 1, lean: -1 },
    { arms: ["drop", "drop"], dip: 1 },
    { arms: ["across", "low"], hip: -1, lean: 1, behind: true },
    { arms: ["drop", "drop"], dip: 1 },
    { arms: ["low", "across"], hip: 1, lean: -1 },
    { arms: ["drop", "drop"] },
  ] },
  "running-man": { ms: 105, visor: 3, frames: [
    { arms: ["swing", "pump"], lean: 1, feet: [-1, 2, 0, 0] },
    { arms: ["low", "up"], jump: 1, feet: [-1, 1, 1, 0] },
    { arms: ["drop", "pump"], dip: 1, feet: [-1, 0, 1, 0] },
    { arms: ["pump", "drop"], feet: [0, 0, 0, 1] },
  ] },
  headbang: { ms: 110, visor: 5, frames: [
    { lean: -1 },
    { dip: 1 },
    { dip: 2, lean: 1 },
    { dip: 1, lean: 1 },
  ] },
  "raise-the-roof": { ms: 125, visor: 5, frames: [
    { arms: ["up", "up"], dip: 1 },
    { arms: ["reach", "reach"], jump: 1, feet: [-1, 0, 1, 0] },
    { arms: ["reach", "reach"], hip: -1, feet: [0, 0, 0, 0] },
    { arms: ["up", "up"], hip: -1 },
  ] },
  "c-walk": { ms: 110, visor: 3, frames: [
    { feet: [1, 0, -1, 0], toes: [-1, 1] },
    { dip: 1, feet: [0, 0, 0, 0], toes: [1, -1] },
    { travel: -1, feet: [1, 0, 0, 1], toes: [-1, 1] },
    { travel: -1, lean: 1, feet: [0, 0, 1, 0], toes: [1, 1] },
    { travel: -1, dip: 1, feet: [0, 0, -1, 1], toes: [-1, -1] },
    { travel: -1, feet: [1, 0, -2, 0], toes: [-1, 1] },
    { lean: -1, feet: [1, 1, -2, 0], toes: [-1, 1] },
    { dip: 1, feet: [0, 0, 0, 0], toes: [-1, 1] },
  ] },
  "toe-stand": { ms: 115, visor: 4, frames: [
    { dip: 1, toes: [-1, 1] },
    { feet: [1, 0, -1, 0] },
    { tiptoe: true },
    { tiptoe: true },
    { tiptoe: true },
    { feet: [1, 0, -1, 0] },
    { dip: 1 },
  ] },
  "anti-gravity-lean": { ms: 125, visor: 3, frames: [
    {}, { tilt: 1 }, { tilt: 2 }, { tilt: 3 }, { tilt: 4 },
    { tilt: 4 }, { tilt: 4 }, { tilt: 3 }, { tilt: 1 },
  ] },
  spin: { ms: 85, visor: 5, frames: [
    { arms: ["out", "out"], dip: 1 },
    { arms: ["tuck", "tuck"], feet: [1, 0, -1, 0] },
    { facing: "right", arms: ["tuck", "drop"], feet: [2, 0, -1, 1] },
    { facing: "back", arms: ["drop", "drop"], feet: [2, 0, -2, 1] },
    { facing: "left", arms: ["drop", "tuck"], feet: [2, 0, -3, 1] },
    { arms: ["out", "out"], feet: [1, 0, -1, 0] },
    { arms: ["tuck", "point"], lean: -1 },
    { arms: ["tuck", "point"], lean: -1 },
    { arms: ["tuck", "point"], lean: -1 },
  ] },
  "side-glide": { ms: 105, visor: 3, frames: [
    { travel: -3, feet: [1, 0, -1, 0], toes: [-1, 1] },
    { travel: -2, lean: -1, feet: [0, 0, 0, 1], toes: [1, 1] },
    { travel: -1, lean: -1, feet: [-1, 0, 0, 0], toes: [1, 1] },
    { feet: [0, 1, -1, 0], toes: [1, 1] },
    { travel: 1, feet: [1, 0, -2, 0], toes: [-1, 1] },
    { travel: 2, lean: -1, feet: [0, 0, 0, 1], toes: [1, 1] },
    { travel: 3, lean: -1, feet: [-1, 0, 0, 0], toes: [1, 1] },
    { travel: 3, dip: 1, feet: [0, 1, -1, 0], toes: [1, 1] },
  ] },
  shuffle: { ms: 95, visor: 4, frames: [
    { travel: -1, feet: [-1, 1, -1, 0] },
    { travel: -1, dip: 1, feet: [0, 0, -2, 0] },
    { jump: 1, feet: [2, 0, -1, 1] },
    { feet: [1, 0, 1, 1] },
  ] },
}

const dark = "color-mix(in srgb, var(--body) 48%, black)"

function Headphones() {
  return <g fill="black">
    <rect x="1" y="1" width="7" height="1" />
    {[-1, 8].map(x => <g key={x}>
      <rect x={x === -1 ? 0 : 8} y="2" width="1" height="3" />
      <rect x={x} y="4" width="2" height="3" />
    </g>)}
  </g>
}

function Deck() {
  return <g fill={dark}>
    <rect x="-1" y="10.5" width="11" height="3" />
    {[0, 6].map(x => <g key={x} fill="#9299a2">
      <rect x={x} y="11.5" width="3" height="1" />
      <rect x={x + 1} y="10.5" width="1" height="2" />
    </g>)}
    <rect x="4" y="11.5" width="1" height="1" fill="var(--light)" />
  </g>
}

function ArmPixels({ side, pose, weights = false }: { side: number, pose: Arm, weights?: boolean }) {
  const [ex, ey, fx, fy] = arms[pose]
  const x = weights ? 4 : 4 + side * 3
  const pixels = []
  for (const [a, b, c, d] of [[0, 0, ex, ey], [ex, ey, fx, fy]]) {
    const steps = Math.max(Math.abs(c - a), Math.abs(d - b))
    for (let i = 0; i < steps; i++) {
      pixels.push(<rect key={pixels.length} x={x - 0.2 + side * Math.round(a + (c - a) * i / steps)}
        y={6.8 + Math.round(b + (d - b) * i / steps)} width="1.4" height="1.4" />)
    }
  }
  return <g fill="color-mix(in srgb, var(--body) 78%, black)">
    {pixels}
    <g transform={`translate(${x + side * fx} ${7 + fy})`}>
      {weights && <g fill={dark}>
        <rect x="-2" y="0" width="5" height="1" />
        <rect x="-2" y="-1" width="1" height="3" />
        <rect x="2" y="-1" width="1" height="3" />
      </g>}
      <rect x="-0.2" y="-0.2" width="1.4" height="1.4" fill="var(--light)" />
    </g>
  </g>
}

export function isMove(name: string): name is Move {
  return Object.hasOwn(moves, name)
}

export function Dance({ name, speed, subtle, onCycle }: {
  name: Move, speed: number, subtle: boolean, onCycle: () => void
}) {
  const { frames, ms, visor } = moves[name]
  const [tick, setTick] = useState(0)
  const advance = useEffectEvent(() => {
    const next = (tick + 1) % (2 * frames.length)
    setTick(next)
    if (next === 0) onCycle()
  })
  useEffect(() => {
    if (!speed) return
    const timer = window.setInterval(() => advance(), ms / speed)
    return () => window.clearInterval(timer)
  }, [frames, ms, speed])

  const beat = speed ? tick % frames.length : 0
  const dir = name !== "bicep-curls" && speed && tick >= frames.length ? -1 : 1
  const { tiptoe, tilt, facing, arms, curl, travel = 0, hip = 0, lean = 0, dip = 0, jump = 0,
    feet: [lx, ly, rx, ry] = tiptoe ? [1, 0, -1, 0] : [0, 0, 0, 0], toes, behind } = frames[beat]
  if (curl) {
    return <g className="figure" transform="translate(-1 0)">
      <rect x="3" y="0" width="1" height="2" />
      <rect x="1" y="2" width="6" height="5" />
      <rect x="4" y="4" width={visor} height="1" fill="var(--light)" />
      <rect x="2" y="7" width="4" height="2" />
      <g fill="color-mix(in srgb, var(--body) 85%, black)">
        <rect x="2" y="9" width="1" height="1" />
        <rect x="5" y="9" width="1" height="1" />
      </g>
      <ArmPixels side={1} pose={curl} weights />
    </g>
  }
  // Shift each pixel row around the planted feet, keeping the exported SVG on-grid.
  if (tilt) {
    const offset = (y: number) => dir * Math.round((9 - y) * tilt / (subtle ? 18 : 9))
    return <g className="figure">
      {Array.from({ length: 9 }, (_, y) => {
        const width = y < 2 ? 1 : y < 7 ? 7 : 5
        return <rect key={y} x={(9 - width) / 2 + offset(y)} y={y} width={width} height="1" />
      })}
      <rect x={3 + offset(4) + dir} y="4" width="3" height="1" fill="var(--light)" />
      <rect x="2" y="9" width="1" height="1" />
      <rect x="6" y="9" width="1" height="1" />
    </g>
  }
  const profile = facing === "left" || facing === "right"
  const rise = tiptoe && !subtle ? 1 : 0
  const left = arms && <ArmPixels side={-dir} pose={arms[0]} />
  const width = profile ? 2 : dip === 2 ? 1 : visor
  const facingRight = (facing === "right") === (dir > 0)
  const look = profile ? (facingRight ? 2 : -1)
    : width === 4 ? Number(dir > 0) : width === 5 ? 0 : dir * lean
  const sway = subtle ? 0 : hip
  return <g className="figure" transform={`translate(${dir * (subtle ? 0 : travel)} ${subtle ? 0 : -jump - rise})`}>
    <g transform={`translate(${dir * sway} 0)`}>
      {behind && left}
      <rect x="2" y="7" width="5" height="2" />
      <g transform={`translate(${dir * lean} ${subtle ? 0 : dip})`}>
        <rect x={name === "dj" ? 4 : 4 - dir * (dip || jump)} y="0" width="1" height="2" fill={name !== "dj" && beat === 1 ? "var(--light)" : "var(--body)"} />
        <rect x={profile ? 2 : 1} y="2" width={profile ? 5 : 7} height="5" />
        {name === "dj" && <Headphones />}
        {facing !== "back" && <rect x={4 - Math.floor(width / 2) + look}
          y={4 + Number(name !== "dj" && dip > 0)} width={width} height="1" fill="var(--light)" />}
      </g>
      <g fill="color-mix(in srgb, var(--body) 85%, black)">
        <rect x={4 + dir * (lx - 2 - sway)} y={9 - ly} width="1" height={1 + rise} />
        <rect x={4 + dir * (rx + 2 - sway)} y={9 - ry} width="1" height={1 + rise} />
        {toes && <>
          <rect x={4 + dir * (lx - 2 - sway + toes[0])} y={9 - ly} width="1" height="1" />
          <rect x={4 + dir * (rx + 2 - sway + toes[1])} y={9 - ry} width="1" height="1" />
        </>}
      </g>
      {name === "dj" && <Deck />}
      {!behind && left}
      {arms && <ArmPixels side={dir} pose={arms[1]} />}
    </g>
  </g>
}
