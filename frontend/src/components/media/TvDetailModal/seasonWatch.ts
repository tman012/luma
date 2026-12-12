/** What a season's Watch plays: the season itself when Plex has it. While Plex's season list hasn't answered, an owned
 *  show plays from where it was left; once it has, a season that isn't in it has no Watch (key null). */
export function seasonWatch(
  plexSeasons: { index: number; ratingKey: number }[] | null | undefined, season: number, ownedShowKey: number | null | undefined,
): { key: number | null; isSeason: boolean } {
  const key = plexSeasons?.find(s => s.index === season)?.ratingKey;
  if (key) return { key, isSeason: true };
  return { key: plexSeasons?.length ? null : ownedShowKey ?? null, isSeason: false };
}
