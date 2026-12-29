import React, { useEffect, useRef, useState } from "react"
import { Dance, isMove, type DanceName } from "./Dance"
import "./Robot.css"

export const palettes = {
  original: ["#59779A", "#76EDF2"],
  graphite: ["#444B56", "#E2E8F0"],
  midnight: ["#303B63", "#8BAFFF"],
  forest: ["#46705A", "#A3F7BF"],
  lavender: ["#8875B5", "#E0C6FF"],
  sunset: ["#BC6553", "#FFD28A"],
  bubblegum: ["#BC7095", "#FFD1E8"],
  ocean: ["#286B80", "#62FFE3"],
  sand: ["#A18A69", "#FFF1BD"],
  monochrome: ["#525252", "#FFFFFF"],
  cobalt: ["#244BC4", "#73E9FF"],
  sky: ["#3098D8", "#BCFFFF"],
  ember: ["#AF460F", "#FFDF98"],
  tangerine: ["#F5741C", "#FFF9AC"],
  violet: ["#6335BF", "#F1C0FF"],
  lilac: ["#AC80E9", "#FFF0FF"],
  jade: ["#087358", "#8CFFD3"],
  lime: ["#7BAA24", "#F4FFAC"],
} as const

export const states = [
  "idle", "thinking", "hover", "fade", "attention", "error", "sleeping",
  "listening", "offline", "curious", "booting", "waking", "shutting-down",
  "acknowledging", "success", "dj", "bicep-curls", "progress-bar",
] as const
export type RobotState = typeof states[number] | DanceName
export type RobotProps = {
  state?: RobotState | readonly DanceName[]
  size?: number
  palette?: keyof typeof palettes
  motion?: "off" | "subtle" | "normal"
  speed?: 0.5 | 1 | 1.5 | 2
  expression?: "success" | "acknowledging" | "waking" | "booting" | "shutting-down"
}

const durations = { success: 900, acknowledging: 400, waking: 1000, booting: 600, "shutting-down": 600 }

export function Robot({ state = "idle", size = 50, palette = "original",
  motion = "normal", speed = 1, expression }: RobotProps) {
  const [body, light] = palettes[palette]
  const pixels = Math.max(1, Math.round(size / 10)) * 10
  const svg = useRef<SVGSVGElement>(null)
  const [reduced, setReduced] = useState(() =>
    typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches)
  const [finished, setFinished] = useState(false)
  const [reacting, setReacting] = useState(Boolean(expression))
  const [blink, setBlink] = useState<"blink" | "signal">()
  const [current, setCurrent] = useState<DanceName>()
  const pose = typeof state === "string" ? state
    : current && state.includes(current) ? current : state[0] ?? "idle"

  function nextDance() {
    if (typeof state === "string") return
    const others = state.filter(name => name !== pose)
    if (others.length) setCurrent(others[Math.floor(Math.random() * others.length)])
  }

  const active = reacting && expression ? expression : finished
    ? state === "shutting-down" ? "offline" : "idle"
    : pose
  const animate = motion !== "off" && !reduced
  const duration = active in durations ? durations[active as keyof typeof durations] : undefined

  useEffect(() => {
    const media = window.matchMedia("(prefers-reduced-motion: reduce)")
    const update = () => setReduced(media.matches)
    media.addEventListener("change", update)
    return () => media.removeEventListener("change", update)
  }, [])

  useEffect(() => {
    setFinished(false)
    if (typeof state === "string" || (current && !state.includes(current))) setCurrent(undefined)
  }, [state, current])
  useEffect(() => setReacting(Boolean(expression)), [expression])

  useEffect(() => {
    if (!duration) return
    const timer = window.setTimeout(() => {
      if (reacting) setReacting(false)
      else setFinished(true)
    }, animate ? duration / speed : 0)
    return () => window.clearTimeout(timer)
  }, [duration, active, reacting, animate, speed])

  useEffect(() => {
    if (!animate || active !== "idle") {
      setBlink(undefined)
      return
    }
    const timer = window.setTimeout(() => {
      setBlink(blink ? undefined : Math.random() < 0.3 ? "signal" : "blink")
    }, (blink ? 300 : 4000 + Math.random() * 3000) / speed)
    return () => window.clearTimeout(timer)
  }, [active, animate, blink, speed])

  useEffect(() => {
    if (!animate || active !== "curious") return
    function glance(event: PointerEvent) {
      const node = svg.current!
      const bounds = node.getBoundingClientRect()
      const dx = event.clientX - bounds.left - bounds.width / 2
      const dy = event.clientY - bounds.top - bounds.height / 2
      node.style.setProperty("--look-x", Math.abs(dx) < bounds.width / 2 ? "0px" : Math.sign(dx) + "px")
      node.style.setProperty("--look-y", Math.abs(dy) < bounds.height / 2 ? "0px" : Math.sign(dy) + "px")
    }
    window.addEventListener("pointermove", glance)
    return () => window.removeEventListener("pointermove", glance)
  }, [active, animate])

  return (
    <svg ref={svg} className="robot" data-pose={active === "idle" && blink ? blink : active}
      data-motion={animate ? motion : "off"} role="img" aria-label={`Robot, ${active}`}
      style={{ "--body": body, "--light": light, "--speed": speed } as React.CSSProperties}
      viewBox="0 0 10 10" width={pixels} height={pixels} overflow="visible"
      shapeRendering="crispEdges" fill={body}>
      {isMove(active)
        ? <Dance key={active} onCycle={nextDance} name={active} speed={animate ? speed : 0} subtle={motion === "subtle"} />
        : <g className="figure" key={active}>
        <g className="upper">
          <rect className="antenna" x="4" y="0" width="1" height="2" />
          <rect className="head" x="1" y="2" width="7" height="5" />
          {active === "progress-bar" && <rect x="2" y="4" width="5" height="1" fill="black" opacity=".35" />}
          <rect className="visor" x="2" y="4" width={active === "progress-bar" ? 3 : 5} height="1" fill={light} />
        </g>
        {active === "sleeping" && [0, 1].map(i => (
          <g key={i} className="sleep-z" transform={`translate(${9 + i * 2} ${1 - i * 3})`}>
            <rect width="2.5" height=".5" />
            <rect x="1.5" y=".5" width="1" height=".5" />
            <rect x=".75" y="1" width="1" height=".5" />
            <rect y="1.5" width="1" height=".5" />
            <rect y="2" width="2.5" height=".5" />
          </g>
        ))}
        <rect className="torso" x="2" y="7" width="5" height="2" />
        <rect className="left-foot" x="2" y="9" width="1" height="1" />
        <rect className="right-foot" x="6" y="9" width="1" height="1" />
      </g>}
    </svg>
  )
}
