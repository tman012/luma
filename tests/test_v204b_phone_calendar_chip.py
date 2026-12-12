"""v204 (Taylor's phone picks on the home 'TV calendar' sheet): Luma's own TV calendar data (not Sonarr),
day-nav A, air times in ET, a tap opens the series page; and the movie modal's watchlist button and picker."""
import pathlib


ROOT = pathlib.Path(__file__).resolve().parents[1]
SHEET = (ROOT / 'frontend/src/components/calendar/TvCalendarSheet.tsx').read_text()
CAL = (ROOT / 'frontend/src/components/library/TvCalendar.tsx').read_text()


def test_sheet_reads_luma_calendar_not_sonarr():
    assert '/api/sonarr/calendar' not in SHEET and 'sonarr' not in SHEET.lower().replace('sonarr is not read', '')
    # TvCalendar loads /api/tv/calendar (loadCalendar) and is forced to the phone layout: day-nav A + Q2a chip
    assert '<TvCalendar today={today} week={week} onWeek={setWeek} toolbar={false} phone ' in SHEET   # v334: + reveal prop
    assert 'const phone = forcePhone || isPhone;' in CAL
    assert '<DayHeader day={day} today={today} onStep={step} />' in CAL
    # v322 (option C, replaces U3Row): no quality chip; the status dot is the only got-it indicator
    card = CAL[CAL.index('function GlassCard('):]
    assert '<QualityChip' not in card and '<Stripe' not in card and 'tv-glass-dot' in card


def test_tap_opens_the_series_page():
    assert '<OpenShowContext.Provider value={openSeries}>' in SHEET
    assert 'TvEpisodePage' not in SHEET
    assert '<TvSeriesDetail key={seriesId} seriesId={seriesId} episodeId={null} wide={false} phone' in SHEET
    assert 'onBack={() => setSeriesId(null)}' in SHEET
    # the phone card links to the series route and does not pass an episode id
    assert 'openShow(seriesId)' in CAL and 'seriesPath(seriesId)' in CAL
    # desktop cards still open that episode
    assert 'const go = () => openShow(e.series_id, e.episode_id);' in CAL


def test_u3_replaces_t2_headers():
    """v211 (Taylor's pick U3): no air-time group headers. v319 (Taylor 11:13 PM): the time column is gone; the ET time sits centered on top."""
    assert 'airGroups' not in CAL and 'tv-time-head' not in CAL and 'tv-time-group' not in CAL
    assert "timeZone: 'America/New_York'" in CAL and '<GlassCard key={g.key}' in CAL   # v322 option C
    assert 'data-testid="tv-glass-time"' in CAL


def test_native_watchlist_remove_api():
    s = (ROOT / 'frontend/src/services/watchlistApi.ts').read_text()
    i = s.index('export async function removeFromWatchlist')
    assert "${NATIVE_WATCHLIST_URL}/${tmdbId}`, { method: 'DELETE' }" in s[i:i + 300]


def test_expanded_watchlist_pill_is_prods():
    f = 'frontend/src/components/media/MovieDetailModal/ExpandedLayout.tsx'
    test = (ROOT / f).read_text()
    assert "label={inWatchlist ? 'In Watchlist' : 'Watchlist'}" in test
    i = test.index("label={inWatchlist ? 'In Watchlist' : 'Watchlist'}")
    assert 'primary\n' in test[i - 1500:i] and "tone={inWatchlist ? undefined : 'blue'}" not in test


def test_picker_sheet_is_native():
    f = 'frontend/src/components/media/MovieDetailModal/MobileUpgradeSheet.tsx'
    s = (ROOT / f).read_text()
    assert "apiFetch('/api/movies/watchlist/profiles')" in s
    assert 'addToNativeWatchlist({ tmdbId, title, year, profileId: opt?.id ?? null })' in s


def test_settings_movies_picker_option():
    s = (ROOT / 'frontend/src/components/movies/MoviesSettings.tsx').read_text()
    assert '>Watchlist picker</h3>' in s and 'put({ picker_profiles: all }' in s


def test_v211_tv_calendar_sheet_runs_to_the_bottom_edge():
    """Designer: like v210's Settings sheet, the backdrop fills the screen and the inset is
    only inside the scroll content (no band below the sheet). v266: .luma-fullscreen / --luma-screen-h."""
    shell = (ROOT / 'frontend/src/components/layout/SimpleSheet.tsx').read_text()
    assert 'rootClassName="luma-fullscreen"' in SHEET
    assert "bottom: 'calc(-1 * var(--luma-bleed))'" not in SHEET
    assert "rootStyle={{ inset: 'auto', top: 0, left: 0, right: 0 }}" in SHEET
    assert "position: 'fixed', inset: 0" in shell
    i = SHEET.index('data-scroll-container')
    assert SHEET.index("var(--luma-end-pad) + 12px", i) > i
