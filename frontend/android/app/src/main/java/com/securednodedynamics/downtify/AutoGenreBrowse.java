package com.securednodedynamics.downtify;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Spotify-style browse genre consolidation for Android Auto.
 *
 * Mirrors {@code downtify/genres.py} browse rules so Auto genre folders match
 * the in-app Library grouping instead of raw ID3 micro-genres.
 */
final class AutoGenreBrowse {

    /** Minimum tracks before a genre appears in Android Auto browse. */
    static final int MIN_GENRE_TRACKS = 20;

    static final String OTHER_GENRE = "Other";

    private static final String[][] BROWSE_RULES = {
        { "Hip-Hop", "hip hop", "hip-hop", "rap", "trap", "drill", "grime", "gangsta" },
        { "R&B", "r&b", "rnb", "neo soul", "contemporary r&b" },
        { "Soul", "soul", "motown" },
        { "Funk", "funk", "boogie" },
        {
            "Electronic",
            "electronic",
            "edm",
            "house",
            "techno",
            "trance",
            "dubstep",
            "ambient",
            "synth",
            "electro",
            "downtempo",
            "idm",
            "chillout",
            "chillwave",
            "drum and bass",
            "dnb",
            "garage",
        },
        { "Dance", "dance", "disco", "eurodance" },
        {
            "Latin",
            "latin",
            "reggaeton",
            "salsa",
            "bachata",
            "cumbia",
            "merengue",
            "latin pop",
        },
        {
            "Jazz",
            "jazz",
            "bebop",
            "swing",
            "smooth jazz",
            "easy listening",
            "lounge",
            "exotica",
        },
        {
            "Classical",
            "classical",
            "orchestral",
            "symphony",
            "baroque",
            "opera",
            "chamber",
            "romantic",
            "modern classical",
            "classical crossover",
            "cinematic classical",
        },
        { "Country", "country", "bluegrass", "americana", "country rap" },
        {
            "Metal",
            "metal",
            "hardcore",
            "death metal",
            "thrash",
            "black metal",
            "heavy metal",
        },
        { "Punk", "punk", "post-punk", "emo" },
        { "Indie", "indie", "indie rock", "indie pop", "shoegaze" },
        { "Folk", "folk", "acoustic", "singer-songwriter" },
        { "Reggae", "reggae", "dub", "ska", "dancehall" },
        { "Blues", "blues", "delta blues" },
        {
            "Rock",
            "rock",
            "alternative",
            "grunge",
            "post-rock",
            "hard rock",
            "classic rock",
            "progressive rock",
            "psychedelic",
        },
        {
            "Pop",
            "pop",
            "k-pop",
            "j-pop",
            "synth-pop",
            "dance pop",
            "art pop",
            "oldies",
            "adult contemporary",
            "soft rock",
            "ballad",
            "children",
            "kids",
            "nursery",
        },
        {
            "Soundtrack",
            "soundtrack",
            "score",
            "film score",
            "film",
            "game soundtrack",
            "ost",
        },
        {
            "World",
            "world",
            "afrobeat",
            "celtic",
            "flamenco",
            "bossa nova",
            "new age",
            "comedy",
            "spoken",
            "spoken word",
            "audiobook",
        },
        {
            "Christmas",
            "holiday",
            "christmas",
            "xmas",
            "x-mas",
            "noel",
            "weihnachten",
            "christmas music",
        },
        {
            "Christian",
            "gospel",
            "christian",
            "worship",
            "ccm",
            "contemporary christian",
            "christian rock",
            "christian pop",
            "praise",
        },
        {
            "Russian",
            "russian",
            "russian pop",
            "russian rock",
            "russian rap",
            "russian hip hop",
            "russisch",
        },
    };

    private AutoGenreBrowse() {}

    static String slug(String value) {
        String text = value == null ? "" : value.trim().toLowerCase(Locale.US);
        text = text.replace('&', ' ');
        text = text.replaceAll("[^a-z0-9]+", " ");
        return text.trim().replaceAll("\\s+", " ");
    }

    /**
     * Map a raw/canonical genre label to a browse bucket, or empty when unknown.
     * Unmapped micro-genres are NOT kept as their own folders.
     */
    static String browseGenre(String value) {
        String preferred = preferBrowseField(value);
        if (preferred.isEmpty()) return "";
        String exactParent = exactBrowseParent(preferred);
        if (!exactParent.isEmpty()) return exactParent;
        return mapSlug(slug(preferred));
    }

    /**
     * Prefer an already-normalized browse_genre from the server library index,
     * otherwise fall back to the raw tagged genre.
     */
    static String preferBrowseField(String browseOrRaw) {
        return browseOrRaw == null ? "" : browseOrRaw.trim();
    }

    static String resolveBrowseGenre(String browseGenre, String rawGenre) {
        String fromBrowse = browseGenre(browseGenre);
        if (!fromBrowse.isEmpty()) return fromBrowse;
        String fromRaw = browseGenre(rawGenre);
        if (!fromRaw.isEmpty()) return fromRaw;
        String fallback = AutoLibraryTags.displayGenre(rawGenre);
        if (
            fallback.isEmpty() ||
            "Unknown genre".equals(fallback) ||
            OTHER_GENRE.equalsIgnoreCase(fallback)
        ) {
            return OTHER_GENRE;
        }
        String mapped = browseGenre(fallback);
        // Never keep micro-genres as their own Auto folders — fold into Other.
        return mapped.isEmpty() ? OTHER_GENRE : mapped;
    }

    private static String exactBrowseParent(String value) {
        String folded = value.trim().toLowerCase(Locale.US);
        for (String[] rule : BROWSE_RULES) {
            if (rule[0].toLowerCase(Locale.US).equals(folded)) return rule[0];
        }
        if (
            folded.equals("r&b") ||
            folded.equals("rnb") ||
            folded.equals("r and b")
        ) {
            return "R&B";
        }
        if (folded.equals("hip hop") || folded.equals("hip-hop") || folded.equals("hiphop")) {
            return "Hip-Hop";
        }
        return "";
    }

    private static String mapSlug(String slug) {
        if (slug.isEmpty()) return "";
        String bestParent = "";
        int bestLen = -1;
        for (String[] rule : BROWSE_RULES) {
            String parent = rule[0];
            for (int i = 1; i < rule.length; i++) {
                String key = slug(rule[i]);
                if (key.isEmpty()) continue;
                if (slug.equals(key) || slug.contains(key)) {
                    if (key.length() > bestLen) {
                        bestLen = key.length();
                        bestParent = parent;
                    }
                }
            }
        }
        return bestParent;
    }

    static String titleCase(String value) {
        String raw = value == null ? "" : value.trim().replaceAll("\\s+", " ");
        if (raw.isEmpty()) return "";
        String folded = raw.toLowerCase(Locale.US).replace('-', ' ');
        if (
            folded.equals("r&b") ||
            folded.equals("rnb") ||
            folded.equals("r and b") ||
            folded.equals("r b")
        ) {
            return "R&B";
        }
        if (folded.equals("hip hop") || folded.equals("hiphop")) return "Hip-Hop";
        if (folded.equals("edm") || folded.equals("idm")) {
            return raw.toUpperCase(Locale.US);
        }
        StringBuilder out = new StringBuilder(raw.length());
        boolean cap = true;
        for (int i = 0; i < raw.length(); i++) {
            char c = raw.charAt(i);
            if (Character.isLetter(c)) {
                out.append(cap ? Character.toUpperCase(c) : Character.toLowerCase(c));
                cap = false;
            } else {
                out.append(c);
                cap = c == ' ' || c == '-' || c == '/';
            }
        }
        return out.toString();
    }

    /**
     * Keep only genre buckets that meet {@link #MIN_GENRE_TRACKS}. Sparse genre
     * tracks are merged into {@link #OTHER_GENRE} when that bucket itself meets
     * the minimum; otherwise they are omitted from the Genres tab only.
     */
    static <T> Map<String, List<T>> filterSparseGenres(
        Map<String, List<T>> byGenre,
        Map<String, String> genreNames,
        String otherGenreId
    ) {
        Map<String, List<T>> kept = new LinkedHashMap<>();
        List<T> overflow = new ArrayList<>();
        List<String> removeIds = new ArrayList<>();
        for (Map.Entry<String, List<T>> entry : byGenre.entrySet()) {
            List<T> tracks = entry.getValue();
            int count = tracks == null ? 0 : tracks.size();
            String name = genreNames.get(entry.getKey());
            boolean isOther = OTHER_GENRE.equals(name);
            if (count >= MIN_GENRE_TRACKS && !isOther) {
                kept.put(entry.getKey(), tracks);
            } else if (tracks != null) {
                overflow.addAll(tracks);
                removeIds.add(entry.getKey());
            }
        }
        for (String id : removeIds) {
            genreNames.remove(id);
        }
        if (overflow.size() >= MIN_GENRE_TRACKS && otherGenreId != null) {
            kept.put(otherGenreId, overflow);
            genreNames.put(otherGenreId, OTHER_GENRE);
        }
        return kept;
    }

    /** Back-compat overload used by older call sites/tests. */
    static <T> Map<String, List<T>> filterSparseGenres(
        Map<String, List<T>> byGenre,
        Map<String, String> genreNames
    ) {
        String otherId = null;
        for (Map.Entry<String, String> entry : genreNames.entrySet()) {
            if (OTHER_GENRE.equals(entry.getValue())) {
                otherId = entry.getKey();
                break;
            }
        }
        if (otherId == null) {
            otherId = "downtify:auto:genre:other";
        }
        return filterSparseGenres(byGenre, genreNames, otherId);
    }
}
