package com.securednodedynamics.downtify;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/**
 * Lets the Vue app push now-playing state into the home-screen media widget
 * and consume pending widget button actions.
 */
@CapacitorPlugin(name = "WidgetBridge")
public class WidgetBridgePlugin extends Plugin {

    @PluginMethod
    public void updateSnapshot(PluginCall call) {
        String title = call.getString("title", "");
        String artist = call.getString("artist", "");
        boolean playing = Boolean.TRUE.equals(call.getBoolean("playing", false));
        boolean hasTrack = Boolean.TRUE.equals(call.getBoolean("hasTrack", false));
        String coverUrl = call.getString("coverUrl", "");
        String coverBase64 = call.getString("coverBase64", "");

        WidgetSnapshot.putSnapshot(
            getContext(),
            title,
            artist,
            playing,
            hasTrack,
            coverUrl,
            coverBase64
        );
        DowntifyAppWidget.requestUpdate(getContext());
        call.resolve();
    }

    @PluginMethod
    public void consumePending(PluginCall call) {
        String action = WidgetSnapshot.takePendingAction(getContext());
        String route = WidgetSnapshot.takePendingRoute(getContext());
        JSObject ret = new JSObject();
        ret.put("action", action);
        ret.put("route", route);
        call.resolve(ret);
    }
}
