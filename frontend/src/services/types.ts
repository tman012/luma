// Hero movies from /api/hero/content and /api/library/recent
export interface HeroMovie {
  ratingKey: number;
  title: string;
  year: number | null;
  tmdbId: number | null;
  imdbId: string | null;
  summary: string;
  contentRating: string;
  duration: number;
  rating: number | null;
  audienceRating: number | null;
  genres: string[];
  posterUrl: string | null;
  backdropUrl: string | null;
  tmdbBackdropUrl: string | null;
  clearlogoUrl: string | null;
  addedAt: number;
  addedDate: string | null;
  libraryName: string;
}

export interface HeroContentResponse {
  success: boolean;
  movies: RawHeroMovie[];
}

// Raw API response (snake_case) — mapped to HeroMovie in hooks
export interface RawHeroMovie {
  rating_key: number;
  title: string;
  year: number | null;
  tmdb_id: number | null;
  imdb_id: string | null;
  summary?: string;
  content_rating?: string;
  duration?: number;
  rating?: number | null;
  audience_rating?: number | null;
  rt_score?: number | null;
  genres?: string[];
  poster_url?: string | null;
  backdrop_url?: string | null;
  tmdb_backdrop_url?: string | null;
  clearlogo_url?: string | null;
  clearart_url?: string | null;
  added_at?: number;
  added_date?: string | null;
  library_name?: string;
  is_owned?: boolean;
}
