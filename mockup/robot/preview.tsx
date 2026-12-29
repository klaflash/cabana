import React, { useRef, useState } from "react"
import { createRoot } from "react-dom/client"
import { palettes, Robot, states, type RobotProps, type RobotState } from "./Robot"
import { dances, type DanceName } from "./Dance"
import { downloadFrame } from "./snapshot"
import "./preview.css"

const names = Object.keys(palettes) as (keyof typeof palettes)[]
const reactions = ["acknowledging", "success", "booting", "waking", "shutting-down"] as const
const label = (name: string) => name === "dj" ? "DJ" : name === "c-walk" ? "C-Walk"
  : name === "anti-gravity-lean" ? "Anti-gravity lean" : name.replaceAll("-", " ").replace(/^./, c => c.toUpperCase())

function Choices<T extends number | string>({ title, options, value, onChange, suffix = "" }: {
  title: string, options: readonly T[], value: T, onChange: (option: T) => void, suffix?: string
}) {
  return <div className="choices" role="group" aria-label={title}>
    {options.map(option => <button key={option} aria-pressed={value === option}
      onClick={() => onChange(option)}>{label(String(option))}{suffix}</button>)}
  </div>
}

function Preview() {
  const [state, setState] = useState<RobotState | DanceName[]>("hover")
  const selected = typeof state === "string" ? [] : state
  const [palette, setPalette] = useState<keyof typeof palettes>("original")
  const [motion, setMotion] = useState<Required<RobotProps>["motion"]>("normal")
  const [speed, setSpeed] = useState<Required<RobotProps>["speed"]>(1)
  const [size, setSize] = useState(50)
  const [background, setBackground] = useState("grid")
  const [expression, setExpression] = useState<RobotProps["expression"]>()
  const [run, setRun] = useState(0)
  const [copied, setCopied] = useState("")
  const stage = useRef<HTMLDivElement>(null)
  const code = `<Robot palette="${palette}" state=${selected.length > 1 ? `{${JSON.stringify(selected)}}` : `"${state}"`} size={${size}}
  motion="${motion}" speed={${speed}}${expression ? ` expression="${expression}"` : ""} />`

  function play(next: typeof state, reaction?: RobotProps["expression"]) {
    setState(next)
    setExpression(reaction)
    setRun(n => n + 1)
  }

  function toggleDance(name: DanceName) {
    const next = selected.includes(name) ? selected.filter(d => d !== name) : [...selected, name]
    if (!next.length) play("idle")
    else if (!selected.length || expression) play(next)
    else setState(next)
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(code)
      setCopied(code)
      setTimeout(() => setCopied(""), 1800)
    } catch {
      const selection = window.getSelection()!
      selection.selectAllChildren(document.querySelector("code")!)
    }
  }

  return <>
    <header>
      <Robot motion="off" size={30} />
      <h1>Robot studio</h1>
      <button className="primary" onClick={() => {
        const svg = stage.current!.querySelector("svg")!
        downloadFrame(svg, `robot-${palette}-${selected.length ? svg.dataset.pose : state}`)
      }}>↓ &nbsp; Download SVG</button>
    </header>
    <div className="layout">
      <section className="preview">
        <div className="panel">
          <div className="toolbar">
            <Choices title="Background" options={["grid", "light", "dark"]} value={background} onChange={setBackground} />
            <button onClick={() => play(state, expression)}>↻ &nbsp;Replay</button>
          </div>
          <div className={`stage ${background}`} ref={stage}>
            <Robot key={run} {...{ state, palette, motion, speed, size, expression }} />
          </div>
          <div className="toolbar">
            <strong>Size <small>px</small></strong>
            <Choices title="Size" options={[20, 30, 40, 50, 80, 120]} value={size} onChange={setSize} />
          </div>
        </div>
        <div className="panel snippet">
          <div className="toolbar"><strong>React</strong>
            <button onClick={copy}>{copied === code ? "Copied" : "Copy code"}</button>
          </div>
          <pre><code>{code}</code></pre>
        </div>
      </section>
      <section className="panel controls">
        <div>
          <h2>Palette <small>{palettes[palette].join(" / ")}</small></h2>
          <div className="palettes">
            {names.map(name => <button key={name} aria-pressed={name === palette}
              onClick={() => setPalette(name)}>
              <span aria-hidden="true"><Robot palette={name} size={30} motion="off" /></span>
              {label(name)}
            </button>)}
          </div>
        </div>
        <div>
          <h2>State</h2>
          <Choices title="State" options={states} value={typeof state === "string" ? state : state[0]} onChange={next => play(next)} />
        </div>
        <div>
          <h2>Dance <small>Select multiple moves to shuffle</small></h2>
          <div className="choices" role="group" aria-label="Dance">
            {dances.map(name => <button key={name} aria-pressed={selected.includes(name)}
              onClick={() => toggleDance(name)}>{label(name)}</button>)}
          </div>
        </div>
        <div className="tuning">
          <div><h2>Motion</h2>
            <Choices title="Motion" options={["off", "subtle", "normal"] as const} value={motion} onChange={setMotion} />
          </div>
          <div><h2>Speed</h2>
            <Choices title="Speed" options={[0.5, 1, 1.5, 2] as const} value={speed} onChange={setSpeed} suffix="×" />
          </div>
        </div>
        <div>
          <h2>Expression <small>Plays once, then resumes the state</small></h2>
          <Choices title="Expression" options={["none", ...reactions] as const} value={expression ?? "none"}
            onChange={next => play(state, next === "none" ? undefined : next)} />
        </div>
      </section>
    </div>
  </>
}

createRoot(document.querySelector("main")!).render(<Preview />)
