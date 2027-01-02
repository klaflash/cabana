import { Icon } from '@/components/icons';
import phone from './art/shots/phone.png';

/** `demo` is drawn in the style of the app, not captured from it. */
const features = [
  {
    title: 'Several repositories, one task',
    text: 'Each push waits until the one before it is merged and its pipeline has passed.',
    demo: (
      <>
        <span>
          <b>Repository: api</b>
          <i className="ok">
            <Icon name="ok" />
            Merged
          </i>
        </span>
        <span>
          <b>Repository: website</b>
          <i className="need">Approve push</i>
        </span>
      </>
    ),
  },
  {
    title: 'Old failures don’t block you',
    text: 'If a test was already broken before the agent’s change, the push can still go ahead. Set up per project.',
    demo: (
      <span className="need">
        <Icon name="bad" />1 test fails, preexisting
      </span>
    ),
  },
  {
    title: 'Conflicts get resolved',
    text: 'Your approval still counts if the changed lines stay the same.',
    demo: (
      <>
        <span className="ok">
          <Icon name="ok" />
          Conflict resolved
        </span>
        <span>Merges when checks pass</span>
      </>
    ),
  },
  {
    title: 'Out of usage? Switch agents',
    text: 'Another agent continues on the same branch.',
    demo: (
      <>
        <span className="label">Continue on…</span>
        <span>
          <Icon name="codex" />
          <b>Codex</b>
        </span>
        <span>
          <Icon name="cursor" />
          <b>Grok Build</b>
        </span>
      </>
    ),
  },
  {
    title: 'Change your mind',
    text: 'Undo an answer, or have a merged task reverted.',
    demo: (
      <span className="toast">
        <b>Answer saved</b>
        <u>Undo</u>
      </span>
    ),
  },
  {
    title: 'Start it later',
    text: 'At a set time, every weekday, or once another task is done.',
    demo: (
      <>
        <code>/at every weekday 9am</code>
        <code>/after T12</code>
      </>
    ),
  },
  {
    title: 'GitHub, GitLab or neither',
    text: 'Without a remote, Cabana merges into your local branch.',
    demo: (
      <span className="hosts">
        <Icon name="github" />
        <Icon name="gitlab" />
        <Icon name="folder" />
      </span>
    ),
  },
];
export function More() {
  return (
    <section className="more" aria-labelledby="more">
      <h2 id="more">
        And it handles <em>the messy parts.</em>
      </h2>
      <ul>
        <li className="on-phone">
          <h3>Approve from your phone</h3>
          <p>Free through Tailscale, while your Mac is awake.</p>
          <div className="handset">
            <img src={phone} loading="lazy" alt="A push request in Cabana on a phone, with its risk and test results." />
          </div>
        </li>
        {features.map(({ title, text, demo }) => (
          <li key={title}>
            <div className="demo" aria-hidden="true">
              {demo}
            </div>
            <h3>{title}</h3>
            <p>{text}</p>
          </li>
        ))}
      </ul>
    </section>
  );
}

const questions = [
  [
    'What does it cost?',
    'Cabana on your Mac is free and open source under the MIT license. You only pay for the agent plan you already have.',
  ],
  ['Which agents work?', 'Claude Code, Codex and Grok Build. You need a subscription to one of them.'],
  [
    'Where does my code go?',
    'Cabana runs on your Mac. Your agent sends its maker the code it reads, as it does without Cabana. Work done on your Mac is not pushed until you approve, unless you turn on automerge.',
  ],
  ['What if my Mac sleeps?', 'Tasks pause until it wakes.'],
  ['Does it run on Windows or Linux?', 'No, only on a Mac.'],
];
export const Questions = () => (
  <section className="faq band" id="faq">
    <h2>Questions</h2>
    <dl>
      {questions.map(([q, a]) => (
        <div key={q}>
          <dt>{q}</dt>
          <dd>{a}</dd>
        </div>
      ))}
    </dl>
  </section>
);
