package com.securednodedynamics.downtify;

import java.text.Normalizer;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/** Pure helpers for Android Auto browse sharding and binder-safe caps. */
final class AutoBrowseHelpers {

    static final int MAX_CHILDREN = 150;
    static final int RECENTS_MAX = 50;

    private AutoBrowseHelpers() {}

    static String normalize(String value) {
        String base = value == null ? "" : value;
        return Normalizer.normalize(base, Normalizer.Form.NFD)
            .replaceAll("\\p{InCombiningDiacriticalMarks}+", "")
            .toLowerCase(Locale.US)
            .trim();
    }

    static String safeIdPart(String value) {
        String normalized = normalize(value);
        return normalized.replaceAll("[^a-z0-9]+", "-").replaceAll("(^-|-$)", "");
    }

    /** Bucket label for browse letters: A–Z or # for digits/symbols. */
    static String letterBucket(String name) {
        String normalized = normalize(name);
        if (normalized.isEmpty()) return "#";
        char c = normalized.charAt(0);
        if (c >= 'a' && c <= 'z') {
            return String.valueOf(Character.toUpperCase(c));
        }
        return "#";
    }

    static int pageIndexFromId(String mediaId, String pageMarker) {
        int idx = mediaId.lastIndexOf(pageMarker);
        if (idx < 0) return 0;
        String suffix = mediaId.substring(idx + pageMarker.length());
        try {
            return Math.max(0, Integer.parseInt(suffix));
        } catch (NumberFormatException ignored) {
            return 0;
        }
    }

    static String stripPageSuffix(String mediaId, String pageMarker) {
        int idx = mediaId.lastIndexOf(pageMarker);
        return idx < 0 ? mediaId : mediaId.substring(0, idx);
    }

    static String withPage(String baseId, String pageMarker, int page) {
        if (page <= 0) return baseId;
        return baseId + pageMarker + page;
    }

    /**
     * Return one page of items (max {@link #MAX_CHILDREN}), excluding the trailing
     * "More" slot when another page exists. Callers append a More node when
     * {@link #hasMorePage(int, int)} is true.
     */
    static <T> List<T> pageSlice(List<T> items, int page) {
        if (items == null || items.isEmpty()) return new ArrayList<>();
        int from = page * MAX_CHILDREN;
        if (from >= items.size()) return new ArrayList<>();
        int to = Math.min(from + MAX_CHILDREN, items.size());
        return new ArrayList<>(items.subList(from, to));
    }

    static boolean hasMorePage(int total, int page) {
        return (page + 1) * MAX_CHILDREN < total;
    }
}
