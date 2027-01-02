import { Icon } from '@/components/icons';
import { Grain } from '@/components/sketch';

function Palm() {
  return (
    <g>
      <path d="M24 297Q26 181 85 63 Q43 180 43 297Z" fill="#262421" />
      <path
        d="M28 291Q33 188 78 80M26 275l16-5m-14-14 16-5m-13-13 14-4m-11-14 13-3m-10-13 13-3m-9-12 11-2m-7-11 10-2m-6-11 9-2m-6-11 9-2m-4-10 8-1m-3-12 6-1m-2-10 6-1m-2-10 6-1m-2-9 5-1"
        strokeWidth="1.1"
      />
      <g fill="#222421" strokeWidth="1.7">
        {[
          [-1, 27, 66],
          [-1, 1, 81],
          [-1, -34, 67],
          [1, -28, 72],
          [1, -3, 91],
          [1, 30, 75],
          [1, 63, 52],
        ].map(([side, angle, size]) => (
          <g key={angle} transform={`translate(84 68) scale(${side} 1) rotate(${angle}) scale(${size / 84})`}>
            <path d="M0 0Q34 -52 84 -1Q73 -7 65 -7L61 -14 61 -8 53 -9 47 -16 48 -9 37 -9 30 -14 31 -8 20 -6 16 -10 16 -5Z" />
            <path d="M0 0Q39 -36 82 -2M27 -13l4 -9m9 7 3 -8m11 9 2 -5M65 -10l1 -4" strokeWidth="1.05" />
          </g>
        ))}
      </g>
      <path d="M72 76q-10 12-1 14q7 0 10-15m-3 6q5 14 11 7q3-6-6-13M4 299q20-4 56-1m-39-4-14-18q14 6 17 15m20 2q3-15 16-22l-10 21q7-9 20-10l-14 11M10 306h22m5-2h16m13-6h19" />
      <path d="M55 123l14 4m-15 0 13 4m-14 0 12 4m-11-1q-11 7-8 15t-3 7m11-23q-18 7-12 10t12-10" />
    </g>
  );
}
export function Agents() {
  return (
    <section className="subscriptions band" id="subscriptions">
      <div>
        <h2>
          Bring your <em>own sub.</em>
        </h2>
        <p>
          Cabana runs on the plan you already pay for. Pick a different agent for each project, and different models for the lead
          and its helpers.
        </p>
      </div>
      <div className="hammock">
        <svg aria-hidden="true" viewBox="0 0 544 326" className="palms">
          <defs>
            <Grain id="pencil-palms" seed={9} />
          </defs>
          <g
            stroke="currentColor"
            strokeWidth="1.65"
            fill="none"
            strokeLinejoin="round"
            strokeLinecap="round"
            filter="url(#pencil-palms)"
          >
            <Palm />
            <g transform="translate(544 0) scale(-1 1)">
              <Palm />
            </g>
            <path d="M63 130L120 157M64 130L118 171M63 131L119 185M481 130L424 157M480 130L426 171M481 131L425 185" />
            <path d="M120 157Q272 218 424 157L425 185Q273 325 119 185Z" fill="#413532" />
            <path d="M180 49q10-3 15 6 1-9 13-11m13-15q6 0 10 5 2-7 10-8m95 22q8-1 13 7 3-10 14-9" opacity=".66" />
          </g>
        </svg>
        <ul aria-label="Supported subscriptions">
          {(
            [
              ['claude', 'Claude Code'],
              ['codex', 'Codex'],
              ['cursor', 'Grok Build'],
            ] as const
          ).map(([id, name]) => (
            <li key={id} className={id}>
              <span className="token">
                <Icon name={id} />
              </span>
              <span className="provider">{name}</span>
            </li>
          ))}
        </ul>
        <svg aria-hidden="true" viewBox="0 0 544 326" className="sling">
          <g
            fill="none"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinejoin="round"
            strokeLinecap="round"
            filter="url(#pencil-palms)"
          >
            <path d="M117 175Q272 268 427 175L425 186Q272 326 119 186Z" fill="#322723" />
            {Array.from({ length: 15 }, (_, i) => {
              const x = (i + 0.5) / 15;
              const y = x * (1 - x);
              return (
                <path
                  key={i}
                  d={`M${117 + 310 * x} ${178 + 186 * y}l${(0.5 - x) * 4} ${5 + 94 * y}`}
                  stroke="#bf765c"
                  strokeWidth="5.5"
                />
              );
            })}
            <path d="M117 175Q272 268 427 175M119 186Q272 326 425 186M115 154l2 36h5l-2-36Zm314 0-2 36h-5l2-36Z" fill="none" />
          </g>
        </svg>
      </div>
    </section>
  );
}
