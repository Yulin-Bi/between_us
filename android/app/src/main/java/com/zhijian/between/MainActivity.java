package com.zhijian.between.tokyo;

import android.os.Bundle;
import android.webkit.WebView;
import com.getcapacitor.BridgeActivity;

public class MainActivity extends BridgeActivity {
    private void lockWebViewTextZoom() {
        if (getBridge() == null) return;
        WebView webView = getBridge().getWebView();
        if (webView != null && webView.getSettings().getTextZoom() != 100) {
            webView.getSettings().setTextZoom(100);
        }
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        registerPlugin(PrivateExportPlugin.class);
        super.onCreate(savedInstanceState);
        lockWebViewTextZoom();
    }

    @Override
    public void onResume() {
        super.onResume();
        lockWebViewTextZoom();
    }
}
