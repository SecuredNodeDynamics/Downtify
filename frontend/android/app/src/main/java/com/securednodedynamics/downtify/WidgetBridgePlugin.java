package com.securednodedynamics.downtify;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/**
 * Lets the Vue app push now-playing / queue status into the home-screen widget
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
        Integer queueCount = call.getInt("queueCount", 0);
        String queueLabel = call.getString("queueLabel", "");
        boolean serverOk = Boolean.TRUE.equals(call.getBoolean("serverOk", false));
        String coverUrl = call.getString("coverUrl", "");

        WidgetSnapshot.putSnapshot(
            getContext(),
            title,
            artist,
            playing,
            hasTrack,
            queueCount == null ? 0 : queueCount,
            queueLabel,
            serverOk,
            coverUrl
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
