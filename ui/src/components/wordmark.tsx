import { Grain, useFrame } from '@/components/sketch';

const A = 'M-4 60Q2 55 6 42L18 8C21-2 31-2 35 7C42 21 47 49 60 59C65 63 57 66 49 65C38 65 36 56 30 49Q24 41 14 39C10 47 22 59 15 63C9 67-10 66-4 60ZM15 35Q23 35 32 43L24 19Q22 13 20 20Z';

const Letters = () => (
  <>
    <path d="M51 18C53 32 37 31 35 22C28-11 6 18 18 45C24 59 35 57 44 43C50 34 57 41 52 50C36 79-2 64 0 32C2-4 46-12 51 18Z" />
    <path transform="translate(52)" d={A} />
    <path transform="translate(106)" d="M1 8C-2 2 13 1 26 0C53-2 63 17 40 30C63 33 63 62 33 64C19 66-6 67 0 59C9 44 6 20 1 8ZM17 10L20 30C36 26 44 3 22 6Q17 7 17 10ZM20 36C19 46 20 61 29 59C47 54 39 28 20 36Z" />
    <path transform="translate(164)" d={A} />
    <path transform="translate(218)" d="M-1 59C5 52 4 25 0 9C-2 1 13-5 20 6L45 43C48 31 43 15 40 7C38 0 62-2 59 4C55 13 55 43 59 56C62 65 48 69 42 61Q32 47 14 22C10 35 16 47 20 56C25 66-7 69-1 59Z" />
    <path transform="translate(277)" d={A} />
  </>
);

/** The moving pencil grain of the drawings, for lettering. It changes every `hold` tenths of a second. */
export function WordmarkGrain({ hold = 2 }: { hold?: number }) {
  const f = useFrame(4 * hold, 0);
  return <defs><Grain id="wordmark-pencil" seed={[8, 13, 4, 13][Math.floor(f / hold)]} /></defs>;
}

/** The name in the Cove lettering, with the grain unless it is plain. */
export function Wordmark({ className, plain = false }: { className?: string; plain?: boolean }) {
  return (
    <svg role="img" aria-label="Cabana" viewBox="0 0 151 32" className={className}>
      {!plain && <WordmarkGrain />}
      <g filter={plain ? undefined : 'url(#wordmark-pencil)'}>
        {/* Scaled inside the filter, so the grain is as coarse on screen as in the drawings. */}
        <g transform="translate(.9 1.3) scale(.44)" className="fill-robot-cream" fillRule="evenodd">
          <Letters />
        </g>
      </g>
    </svg>
  );
}

const lines = 'fill-none stroke-robot-cream';

/** A sun over the waves, the name, and "Work" as a signature. The signature is always plain. */
export const FullLogo = ({ filter }: { filter?: string }) => (
  <>
    {/* Scaled inside the filter, so the grain is as coarse on screen as in the drawings. */}
    <g filter={filter}>
      <g transform="scale(.5)">
        <path className={lines} strokeLinecap="round" strokeLinejoin="round" strokeWidth="3.4" d="M117 54C138 43 162 62 184 56Q215 48 231 53M154 45C158 23 188 23 194 45M174 20V3M156 25L146 11M191 25L202 11M144 33L130 26M204 33L219 26" />
        <g transform="translate(4 67)" className="fill-robot-cream" fillRule="evenodd">
          <Letters />
        </g>
      </g>
    </g>
    <g transform="scale(.5)" className={lines} strokeLinecap="round" strokeLinejoin="round">
      <g transform="translate(204 143) rotate(-4) scale(.98 .92)" strokeWidth="5">
        <path d="M2 18C5 10 18-4 17 7C16 16 6 47 14 48C20 49 30 28 35 15C31 31 28 49 34 48C43 47 59 13 54 6C51 2 46 12 50 19Q55 28 64 26" />
        <path d="M71 26C62 18 49 47 61 47C71 47 78 25 71 25C65 25 70 42 88 27M78 47Q84 36 87 24Q86 31 99 24Q101 36 111 26" />
        <path d="M102 47C110 31 130 7 124 3C118-1 111 22 104 42Q125 17 128 26Q130 31 112 36C122 36 114 56 138 42" />
      </g>
    </g>
  </>
);
