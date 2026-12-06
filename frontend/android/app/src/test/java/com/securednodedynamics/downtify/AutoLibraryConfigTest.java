package com.securednodedynamics.downtify;

import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public class AutoLibraryConfigTest {

    @Test
    public void unsetConfigDoesNotPretendToBeDeviceOrServer() {
        AutoLibraryConfig cfg = new AutoLibraryConfig("", "", "", false);
        assertTrue(cfg.needsUiSync());
        assertFalse(cfg.isDeviceMode());
        assertFalse(cfg.isServerMode());
        assertFalse(cfg.isBrokenServerMode());
    }

    @Test
    public void serverModeRequiresUrl() {
        AutoLibraryConfig broken = new AutoLibraryConfig(
            AutoLibraryConfig.MODE_SERVER,
            "",
            "token",
            true
        );
        assertTrue(broken.isBrokenServerMode());
        assertFalse(broken.isServerMode());

        AutoLibraryConfig ok = new AutoLibraryConfig(
            AutoLibraryConfig.MODE_SERVER,
            "http://10.0.0.5:8000",
            "token",
            true
        );
        assertTrue(ok.isServerMode());
        assertFalse(ok.isBrokenServerMode());
        assertTrue(
            ok.libraryFilesUrl(true).endsWith("/api/library/files?refresh=true")
        );
    }

    @Test
    public void deviceModeIgnoresUrlForModeChecks() {
        AutoLibraryConfig cfg = new AutoLibraryConfig(
            AutoLibraryConfig.MODE_DEVICE,
            "http://example",
            "",
            true
        );
        assertTrue(cfg.isDeviceMode());
        assertFalse(cfg.isServerMode());
        assertFalse(cfg.needsUiSync());
    }
}
