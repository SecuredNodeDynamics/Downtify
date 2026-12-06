package com.securednodedynamics.downtify;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertTrue;

import java.util.List;
import org.junit.Test;

public class AutoRemoteLibraryTest {

    @Test
    public void parsesLibraryJsonAndPathFallbacks() throws Exception {
        String body =
            "[" +
            "{\"file\":\"Nirvana/Nevermind/Smells.mp3\",\"title\":\"Smells Like Teen Spirit\"," +
            "\"artist\":\"\",\"album\":\"\",\"genre\":\"Grunge\",\"browse_genre\":\"Rock\"}," +
            "{\"file\":\"flat-track.mp3\",\"name\":\"Only Name\",\"artists\":[\"A\",\"B\"]}" +
            "]";
        List<AutoRemoteLibrary.RemoteTrack> tracks =
            AutoRemoteLibrary.parseTracks(body);
        assertEquals(2, tracks.size());

        AutoRemoteLibrary.RemoteTrack first = tracks.get(0);
        assertEquals("Nirvana/Nevermind/Smells.mp3", first.file);
        assertEquals("Smells Like Teen Spirit", first.title);
        assertEquals("Nirvana", first.artist);
        assertEquals("Nevermind", first.album);
        assertEquals("Rock", first.browseGenre);
        assertEquals("Grunge", first.genre);

        AutoRemoteLibrary.RemoteTrack second = tracks.get(1);
        assertEquals("Only Name", second.title);
        assertEquals("A, B", second.artist);
        assertEquals("Unknown album", second.album);
    }

    @Test
    public void ignoresEntriesWithoutFile() throws Exception {
        List<AutoRemoteLibrary.RemoteTrack> tracks =
            AutoRemoteLibrary.parseTracks("[{\"title\":\"Nope\"}]");
        assertTrue(tracks.isEmpty());
    }
}
