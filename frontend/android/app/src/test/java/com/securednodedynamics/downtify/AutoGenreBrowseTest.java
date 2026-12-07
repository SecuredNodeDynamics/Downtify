package com.securednodedynamics.downtify;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.junit.Test;

public class AutoGenreBrowseTest {

    @Test
    public void mapsMicroGenresIntoBrowseParents() {
        assertEquals("Hip-Hop", AutoGenreBrowse.resolveBrowseGenre("", "Trap"));
        assertEquals("Indie", AutoGenreBrowse.resolveBrowseGenre("", "Shoegaze"));
        assertEquals("Rock", AutoGenreBrowse.resolveBrowseGenre("Rock", ""));
        assertEquals(
            "Electronic",
            AutoGenreBrowse.resolveBrowseGenre("chillwave", "ambient")
        );
        assertEquals("Christmas", AutoGenreBrowse.resolveBrowseGenre("", "xmas"));
        assertEquals("Christian", AutoGenreBrowse.resolveBrowseGenre("", "gospel"));
        assertEquals(
            "Russian",
            AutoGenreBrowse.resolveBrowseGenre("", "russian pop")
        );
    }

    @Test
    public void foldsUnknownAndUnmappedIntoOther() {
        assertEquals(
            AutoGenreBrowse.OTHER_GENRE,
            AutoGenreBrowse.resolveBrowseGenre("", "")
        );
        assertEquals(
            AutoGenreBrowse.OTHER_GENRE,
            AutoGenreBrowse.resolveBrowseGenre("", "Unknown genre")
        );
        assertEquals(
            AutoGenreBrowse.OTHER_GENRE,
            AutoGenreBrowse.resolveBrowseGenre("", "completely-made-up-tag")
        );
    }

    @Test
    public void prefersServerBrowseGenreWhenPresent() {
        assertEquals(
            "Jazz",
            AutoGenreBrowse.resolveBrowseGenre("Jazz", "smooth jazz fusion")
        );
    }

    @Test
    public void dropsSparseGenresAndMergesOtherWhenDenseEnough() {
        Map<String, List<String>> byGenre = new LinkedHashMap<>();
        Map<String, String> names = new LinkedHashMap<>();
        byGenre.put("g:rock", listOfSize(25));
        names.put("g:rock", "Rock");
        byGenre.put("g:tiny", listOfSize(3));
        names.put("g:tiny", "Tiny");
        byGenre.put("g:small", listOfSize(18));
        names.put("g:small", "Small");

        Map<String, List<String>> kept = AutoGenreBrowse.filterSparseGenres(
            byGenre,
            names,
            "g:other"
        );

        assertTrue(kept.containsKey("g:rock"));
        assertFalse(kept.containsKey("g:tiny"));
        assertFalse(kept.containsKey("g:small"));
        assertTrue(kept.containsKey("g:other"));
        assertEquals(21, kept.get("g:other").size());
        assertEquals(AutoGenreBrowse.OTHER_GENRE, names.get("g:other"));
        assertEquals("Rock", names.get("g:rock"));
    }

    @Test
    public void omitsSparseOverflowWhenOtherWouldStayThin() {
        Map<String, List<String>> byGenre = new LinkedHashMap<>();
        Map<String, String> names = new LinkedHashMap<>();
        byGenre.put("g:rock", listOfSize(40));
        names.put("g:rock", "Rock");
        byGenre.put("g:tiny", listOfSize(5));
        names.put("g:tiny", "Tiny");

        Map<String, List<String>> kept = AutoGenreBrowse.filterSparseGenres(
            byGenre,
            names,
            "g:other"
        );

        assertTrue(kept.containsKey("g:rock"));
        assertFalse(kept.containsKey("g:other"));
        assertFalse(names.containsKey("g:tiny"));
    }

    private static List<String> listOfSize(int n) {
        List<String> out = new ArrayList<>(n);
        for (int i = 0; i < n; i++) out.add("t" + i);
        return out;
    }
}
