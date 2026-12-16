/** Settings > Automation: every automation's card, shown together. Each card loads its own settings; until all of them
 *  have answered (or REVEAL_CAP_MS has passed) the page stays transparent, then it fades in once. Before (Dec 16) each
 *  card appeared as its answer came, its 120 px placeholder became a 66 px bar, and every card below it jumped. */
import { AutomationReveal } from './CardLoading';
import { GenreRouletteSettings } from './GenreRouletteSettings';
import { AnticipatedSettings } from './AnticipatedSettings';
import { TrendingTvSettings } from './TrendingTvSettings';
import { WhatsMissingSettings } from './WhatsMissingSettings';
import { WymListSettings } from './WymListSettings';
import { DownloadsGuardSettings } from './DownloadsGuardSettings';
import { Remux4kSettings } from './Remux4kSettings';
import { LatestGrabSettings } from './LatestGrabSettings';

export function AutomationPage({ wide }: { wide: boolean }) {
  return (
    <AutomationReveal>
      <GenreRouletteSettings wide={wide} />
      <AnticipatedSettings wide={wide} />
      <LatestGrabSettings wide={wide} />
      <TrendingTvSettings wide={wide} />
      <WhatsMissingSettings wide={wide} />
      <WymListSettings wide={wide} />
      <DownloadsGuardSettings wide={wide} />
      <section aria-labelledby="auto-4k-group" data-testid="auto-4k-group" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <h2 id="auto-4k-group" style={{ margin: 0, fontSize: 13, fontWeight: 700, letterSpacing: '0.02em', color: '#a5b4fc' }}>4K &amp; upgrades</h2>
        <Remux4kSettings wide={wide} />
      </section>
    </AutomationReveal>
  );
}
