package com.sektvideo.app;

import android.os.Bundle;

import com.getcapacitor.BridgeActivity;

public class MainActivity extends BridgeActivity {
    @Override
    public void onCreate(Bundle savedInstanceState) {
        registerPlugin(SektMediaPlugin.class); // our own plugin (share to SEKT, native uploads) lives in this app
        super.onCreate(savedInstanceState);
    }
}
