package com.securednodedynamics.downtify;

import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.webkit.WebSettings;
import android.webkit.WebView;
import androidx.annotation.Nullable;
import com.getcapacitor.BridgeActivity;
import java.lang.ref.WeakReference;
import org.json.JSONObject;

public class MainActivity extends BridgeActivity {

    private static WeakReference<MainActivity> liveInstance = new WeakReference<>(
        null
    );

    @Override
    public void onCreate(Bundle savedInstanceState) {
        registerPlugin(ApkInstallerPlugin.class);
        registerPlugin(FolderPickerPlugin.class);
        registerPlugin(EmbeddedServerPlugin.class);
        registerPlugin(WidgetBridgePlugin.class);
        registerPlugin(AutoBridgePlugin.class);
        super.onCreate(savedInstanceState);
        liveInstance = new WeakReference<>(this);
        // The embedded backend is started on demand by the web layer (only in
        // on-device mode) via EmbeddedServer.start().
        allowMixedContent();
        handleWidgetIntent(getIntent(), false);
    }

    @Override
    public void onStart() {
        super.onStart();
        liveInstance = new WeakReference<>(this);
        allowMixedContent();
    }

    @Override
    public void onDestroy() {
        MainActivity current = liveInstance.get();
        if (current == this) {
            liveInstance = new WeakReference<>(null);
        }
        super.onDestroy();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handleWidgetIntent(intent, true);
    }

    @Override
    public void onResume() {
        super.onResume();
        liveInstance = new WeakReference<>(this);
        dispatchPendingWidgetAction();
    }

    /**
     * Deliver a widget transport/open action to the live WebView without
     * bringing the activity to the foreground. Returns false if no bridge.
     */
    public static boolean dispatchWidgetActionIfAlive(
        @Nullable String action,
        @Nullable String route
    ) {
        MainActivity activity = liveInstance.get();
        if (activity == null) return false;
        if (activity.getBridge() == null) return false;
        WebView webView = activity.getBridge().getWebView();
        if (webView == null) return false;

        final String safeAction = action == null ? "" : action;
        final String safeRoute = route == null ? "" : route;
        activity.runOnUiThread(() -> {
            try {
                JSONObject detail = new JSONObject();
                detail.put("action", safeAction);
                detail.put("route", safeRoute);
                String js =
                    "window.dispatchEvent(new CustomEvent('downtify-widget'," +
                    "{detail:" +
                    detail +
                    "}));";
                webView.evaluateJavascript(js, null);
            } catch (Exception ignored) {
                // Best-effort bridge into the SPA.
            }
        });
        return true;
    }

    public static boolean isAlive() {
        MainActivity activity = liveInstance.get();
        return (
            activity != null &&
            activity.getBridge() != null &&
            activity.getBridge().getWebView() != null
        );
    }

    private void handleWidgetIntent(Intent intent, boolean fromNewIntent) {
        if (intent == null) return;
        String route = intent.getStringExtra(WidgetSnapshot.EXTRA_ROUTE);
        Uri data = intent.getData();
        if (
            (route == null || route.isEmpty()) &&
            data != null &&
            "downtify".equals(data.getScheme())
        ) {
            String path = data.getPath();
            if (path != null && path.startsWith("/")) {
                path = path.substring(1);
            }
            if (path != null && !path.isEmpty()) {
                route = path;
            } else if (data.getHost() != null) {
                route = data.getHost();
            }
        }
        if (route != null && !route.isEmpty()) {
            // Prefer preserving an existing playback action if the widget
            // already queued one before launching us.
            String existing = WidgetSnapshot.prefs(this).getString(
                "pending_action",
                ""
            );
            if (
                existing == null ||
                existing.isEmpty() ||
                "open".equals(existing)
            ) {
                WidgetSnapshot.setPendingAction(this, "open", route);
            } else if (
                WidgetSnapshot.prefs(this)
                    .getString("pending_route", "")
                    .isEmpty()
            ) {
                WidgetSnapshot.setPendingAction(this, existing, route);
            }
        }
        if (fromNewIntent) {
            dispatchPendingWidgetAction();
        }
    }

    private void dispatchPendingWidgetAction() {
        String action = WidgetSnapshot.prefs(this).getString(
            "pending_action",
            ""
        );
        String route = WidgetSnapshot.prefs(this).getString("pending_route", "");
        if (
            (action == null || action.isEmpty()) &&
            (route == null || route.isEmpty())
        ) {
            return;
        }
        // Leave prefs for WidgetBridge.consumePending(); also notify live JS.
        try {
            JSONObject detail = new JSONObject();
            detail.put("action", action == null ? "" : action);
            detail.put("route", route == null ? "" : route);
            String js =
                "window.dispatchEvent(new CustomEvent('downtify-widget'," +
                "{detail:" +
                detail +
                "}));";
            if (getBridge() != null && getBridge().getWebView() != null) {
                getBridge()
                    .getWebView()
                    .post(() ->
                        getBridge().getWebView().evaluateJavascript(js, null)
                    );
            }
        } catch (Exception ignored) {
            // Best-effort bridge into the SPA.
        }
    }

    private void allowMixedContent() {
        if (getBridge() == null || getBridge().getWebView() == null) {
            return;
        }
        getBridge()
            .getWebView()
            .getSettings()
            .setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
    }
}
