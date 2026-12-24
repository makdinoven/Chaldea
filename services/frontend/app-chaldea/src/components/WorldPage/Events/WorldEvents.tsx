import type { ComponentType } from 'react';
import SectionTitle from '../../HomePage/SectionTitle';
import ChronicleTimeline from './ChronicleTimeline';

interface WorldEventsSection {
  key: string;
  title: string;
  /** one line under the title, describing the block */
  hint: string;
  Component: ComponentType;
}

/**
 * FEAT-262: the blocks of «События мира». More (the newspaper, news) are added by appending an entry here;
 * if they ever need to be separate sub-tabs, this list is already the source for them.
 */
const SECTIONS: readonly WorldEventsSection[] = [
  {
    key: 'chronicle',
    title: 'Хроника мира',
    hint: 'Свершившиеся мировые события и поверженные чудовища — от последних к давним.',
    Component: ChronicleTimeline,
  },
];

/** FEAT-262: /world?tab=events — what has happened in the world */
const WorldEvents = () => (
  <div className="mx-auto flex w-full max-w-[960px] flex-col gap-10">
    {SECTIONS.map(({ key, title, hint, Component }) => (
      <section key={key} className="flex flex-col gap-3">
        <SectionTitle label={title} />
        <p className="font-serif text-base italic text-white/80 [text-shadow:0_1px_3px_rgba(0,0,0,0.8)] sm:text-lg">{hint}</p>
        <Component />
      </section>
    ))}
  </div>
);

export default WorldEvents;
