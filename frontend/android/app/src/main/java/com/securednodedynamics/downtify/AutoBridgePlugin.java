package com.securednodedynamics.downtify;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/**
 * Lets the Vue app push connection mode / server URL / session token so
 * {@link DowntifyAutoService} can browse the same library as the APK UI.
 */
@CapacitorPlugin(name = "AutoBridge")
public class AutoBridgePlugin extends Plugin {

    @PluginMethod
    public void syncLibrarySource(PluginCall call) {
        String mode = call.getString("mode", AutoLibraryConfig.MODE_DEVICE);
        String baseUrl = call.getString("baseUrl", "");
        String authToken = call.getString("authToken", "");
        AutoLibraryConfig.write(getContext(), mode, baseUrl, authToken);
        DowntifyAutoService.requestLibraryRescan(getContext());
        JSObject ret = new JSObject();
        AutoLibraryConfig cfg = AutoLibraryConfig.read(getContext());
        ret.put("mode", cfg.mode);
        ret.put("baseUrl", cfg.baseUrl);
        ret.put("serverMode", cfg.isServerMode());
        call.resolve(ret);
    }

    @PluginMethod
    public void getLibrarySource(PluginCall call) {
        AutoLibraryConfig cfg = AutoLibraryConfig.read(getContext());
        JSObject ret = new JSObject();
        ret.put("mode", cfg.mode);
        ret.put("baseUrl", cfg.baseUrl);
        ret.put("serverMode", cfg.isServerMode());
        ret.put("hasToken", !cfg.authToken.isEmpty());
        call.resolve(ret);
    }
}
