// Flatten the live frame so the SVG needs neither React nor the page stylesheet.
export function downloadFrame(svg: SVGSVGElement, filename: string) {
  const ns = "http://www.w3.org/2000/svg"
  const frame = document.createElementNS(ns, "svg")
  const scale = svg.width.baseVal.value / 10
  let bottom = 10, top = 0, minX = 0, maxX = 10
  for (const part of svg.querySelectorAll("rect")) {
    const { x, y, width, height } = part.getBBox()
    const transform = svg.getScreenCTM()!.inverse().multiply(part.getScreenCTM()!)
    const left = x + Math.round(transform.e)
    const row = y + Math.round(transform.f)
    bottom = Math.max(bottom, Math.ceil(row + height))
    top = Math.min(top, Math.floor(row))
    minX = Math.min(minX, Math.floor(left))
    maxX = Math.max(maxX, Math.ceil(left + width))
    const { fill, opacity } = getComputedStyle(part)
    const rect = document.createElementNS(ns, "rect")
    for (const [name, value] of Object.entries({ x: left, y: row, width, height, fill, opacity })) {
      rect.setAttribute(name, String(value))
    }
    frame.append(rect)
  }
  frame.setAttribute("viewBox", `${minX} ${top} ${maxX - minX} ${bottom - top}`)
  frame.setAttribute("width", String((maxX - minX) * scale))
  frame.setAttribute("height", String((bottom - top) * scale))
  frame.setAttribute("shape-rendering", "crispEdges")
  frame.setAttribute("opacity", getComputedStyle(svg).opacity)
  const link = document.createElement("a")
  const data = new XMLSerializer().serializeToString(frame)
  link.href = URL.createObjectURL(new Blob([data], { type: "image/svg+xml" }))
  link.download = filename + ".svg"
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}
