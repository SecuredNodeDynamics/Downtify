package com.securednodedynamics.downtify;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNull;

import org.junit.Test;

public class AutoArtworkTest {

    @Test
    public void sampleSizeDoublesUntilUnderLimit() {
        assertEquals(1, AutoArtwork.sampleSize(400, 400, 512));
        assertEquals(2, AutoArtwork.sampleSize(2000, 2000, 512));
        assertEquals(8, AutoArtwork.sampleSize(5000, 5000, 512));
        assertEquals(1, AutoArtwork.sampleSize(512, 256, 512));
    }

    @Test
    public void scaleToJpegReturnsNullForEmptyInput() {
        assertNull(AutoArtwork.scaleToJpeg(null));
        assertNull(AutoArtwork.scaleToJpeg(new byte[0]));
        assertNull(AutoArtwork.loadScaledJpeg(null));
    }
}
