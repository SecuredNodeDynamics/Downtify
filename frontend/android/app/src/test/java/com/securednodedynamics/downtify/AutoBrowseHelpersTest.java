package com.securednodedynamics.downtify;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import java.util.ArrayList;
import java.util.List;
import org.junit.Test;

public class AutoBrowseHelpersTest {

    @Test
    public void letterBucketUsesInitialLetterOrHash() {
        assertEquals("A", AutoBrowseHelpers.letterBucket("Abba"));
        assertEquals("Z", AutoBrowseHelpers.letterBucket("zeppelin"));
        assertEquals("#", AutoBrowseHelpers.letterBucket("123 Numbers"));
        assertEquals("#", AutoBrowseHelpers.letterBucket(""));
        assertEquals("E", AutoBrowseHelpers.letterBucket("Éclair"));
    }

    @Test
    public void pageSliceCapsChildrenAndDetectsMore() {
        List<Integer> items = new ArrayList<>();
        for (int i = 0; i < AutoBrowseHelpers.MAX_CHILDREN + 20; i++) {
            items.add(i);
        }
        List<Integer> page0 = AutoBrowseHelpers.pageSlice(items, 0);
        assertEquals(AutoBrowseHelpers.MAX_CHILDREN, page0.size());
        assertEquals(Integer.valueOf(0), page0.get(0));
        assertTrue(AutoBrowseHelpers.hasMorePage(items.size(), 0));

        List<Integer> page1 = AutoBrowseHelpers.pageSlice(items, 1);
        assertEquals(20, page1.size());
        assertFalse(AutoBrowseHelpers.hasMorePage(items.size(), 1));
    }

    @Test
    public void pageIdRoundTrip() {
        String base = "downtify:auto:artist-letter:A";
        assertEquals(0, AutoBrowseHelpers.pageIndexFromId(base, ":p"));
        String p2 = AutoBrowseHelpers.withPage(base, ":p", 2);
        assertEquals(base + ":p2", p2);
        assertEquals(2, AutoBrowseHelpers.pageIndexFromId(p2, ":p"));
        assertEquals(base, AutoBrowseHelpers.stripPageSuffix(p2, ":p"));
    }

    @Test
    public void preferKeepsTaggedValues() {
        assertEquals("Tagged", AutoLibraryTags.prefer("Tagged", "Path"));
        assertEquals("Path", AutoLibraryTags.prefer("  ", "Path"));
        assertEquals("Path", AutoLibraryTags.prefer(null, "Path"));
    }

    @Test
    public void shuffleContextIdsKeepBrowseTarget() {
        String albumId = "downtify:auto:album:nevermind:nirvana";
        String shuffleId = "downtify:auto:shuffle:" + albumId;
        assertTrue(shuffleId.startsWith("downtify:auto:shuffle:"));
        assertEquals(
            albumId,
            shuffleId.substring("downtify:auto:shuffle:".length())
        );
    }
}
