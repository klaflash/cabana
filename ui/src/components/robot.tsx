import { useId } from 'react';
import { cn } from '@/lib/utils';
import './robot.css';

/** What it plays once, and for how many ms. */
export const REACTIONS = { waking: 1000, acknowledging: 400, success: 900 };
export type Reaction = keyof typeof REACTIONS;
export type Pose = 'idle' | 'offline' | 'progress-bar' | 'error' | 'attention' | 'thinking' | Reaction;

/** The robot from `mockup/robot/`. Idle, it blinks, and fades its visor in the closed dock. Another
    `turn` plays the same pose again. */
export const Robot = ({ className, pose = 'idle', turn }: { className?: string; pose?: Pose; turn?: number }) => {
  const paint = useId();
  return (
    <svg viewBox="1 0 7 10" shapeRendering="crispEdges" aria-hidden="true" data-pose={pose} className={cn('robot', className)}>
      <defs>
        <linearGradient id={paint} gradientUnits="userSpaceOnUse" x1="3" y1="0" x2="4.2" y2="10">
          <stop stopColor="var(--robot-top)" />
          <stop offset=".56" stopColor="var(--robot)" />
          <stop offset="1" stopColor="var(--robot-bottom)" />
        </linearGradient>
      </defs>
      <g key={`${pose}${turn ?? ''}`} className="figure" fill={`url(#${paint})`}>
        <g className="upper">
          <rect className="antenna" x="4" y="0" width="1" height="2" />
          <rect x="1" y="2" width="7" height="5" />
          {pose === 'progress-bar' && <rect x="2" y="4" width="5" height="1" fill="black" opacity=".35" />}
          <rect
            className={cn('visor fill-robot-light', pose === 'idle' && 'animate-blink rail:animate-robot-fade')}
            x="2"
            y="4"
            width="5"
            height="1"
          />
        </g>
        <rect className="torso" x="2" y="7" width="5" height="2" />
        <rect className="left-foot" x="2" y="9" width="1" height="1" />
        <rect className="right-foot" x="6" y="9" width="1" height="1" />
      </g>
    </svg>
  );
};
