/** The robot from `mockup/robot/` blinks when idle and fades its visor in the closed dock. */
export const Robot = ({ className }: { className?: string }) => (
  <svg viewBox="1 0 7 10" shapeRendering="crispEdges" aria-hidden="true" className={className}>
    <path className="fill-robot" d="M4 0h1v2h3v5h-1v3h-1v-1h-3v1h-1v-3h-1v-5h3z" />
    <rect className="animate-blink fill-robot-light rail:animate-robot-fade" x="2" y="4" width="5" height="1" />
  </svg>
);
