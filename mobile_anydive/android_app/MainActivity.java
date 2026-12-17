package org.masslab.anydive;

import android.Manifest;
import android.app.Activity;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Bundle;
import android.view.WindowManager;
import android.webkit.*;
import java.io.ByteArrayInputStream;
import java.io.IOException;

public final class MainActivity extends Activity {
    private static final String ORIGIN = "http://127.0.0.1:8765";
    private static final int MIC = 17;
    private WebView view;
    private PermissionRequest pending;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        view = new WebView(this);
        android.widget.FrameLayout frame = new android.widget.FrameLayout(this);
        frame.addView(view);
        setContentView(frame);
        frame.setOnApplyWindowInsetsListener((v, insets) -> {
            v.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                         insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            return insets.consumeSystemWindowInsets();
        });
        WebSettings settings = view.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setCacheMode(WebSettings.LOAD_NO_CACHE);
        view.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                return !r.getUrl().toString().equals(ORIGIN + "/");
            }

            @Override public WebResourceResponse shouldInterceptRequest(WebView v, WebResourceRequest r) {
                Uri uri = r.getUrl();
                String path = uri.getPath();
                if (path != null && uri.toString().equals(ORIGIN + path) &&
                    (path.equals("/") || path.equals("/app.js") || path.equals("/pcm.js") || path.equals("/style.css"))) {
                    String mime = path.equals("/") ? "text/html" :
                                  path.endsWith(".css") ? "text/css" : "application/javascript";
                    String file = path.equals("/") ? "index.html" : path.substring(1);
                    try {
                        return new WebResourceResponse(mime, "UTF-8", getAssets().open(file));
                    } catch (IOException ignored) {}
                }
                return new WebResourceResponse("text/plain", "UTF-8", new ByteArrayInputStream(new byte[0]));
            }
        });
        view.setWebChromeClient(new WebChromeClient() {
            @Override public void onPermissionRequest(PermissionRequest r) {
                String[] resources = r.getResources();
                if (pending != null || !ORIGIN.equals(r.getOrigin().toString().replaceFirst("/$", "")) ||
                    resources.length != 1 || !PermissionRequest.RESOURCE_AUDIO_CAPTURE.equals(resources[0])) {
                    r.deny();
                    return;
                }
                if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
                    r.grant(resources);
                } else {
                    pending = r;
                    requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, MIC);
                }
            }

            @Override public void onPermissionRequestCanceled(PermissionRequest r) {
                if (pending == r) pending = null;
            }
        });
        view.loadUrl(ORIGIN + "/");
    }

    @Override public void onRequestPermissionsResult(int request, String[] names, int[] results) {
        super.onRequestPermissionsResult(request, names, results);
        if (request == MIC && pending != null) {
            if (results.length == 1 && results[0] == PackageManager.PERMISSION_GRANTED)
                pending.grant(new String[]{PermissionRequest.RESOURCE_AUDIO_CAPTURE});
            else pending.deny();
            pending = null;
        }
    }

    @Override protected void onStop() {
        if (pending != null) { pending.deny(); pending = null; }
        setContentView(new android.view.View(this));
        view.destroy();
        view = null;
        super.onStop();
        finish();
    }
}
